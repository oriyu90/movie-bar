import Darwin
import Foundation

/// Raw HTTP/1.1-over-AF_UNIX transport. `URLSession` has no unix-domain-socket
/// support on macOS, so the management API (design doc §14.1, UDS-only) is spoken
/// directly over a POSIX socket here. One socket per request, `Connection: close`,
/// read to EOF — simple and adequate for a low-QPS control plane.
enum UDSTransportError: Error, LocalizedError {
    case socketCreateFailed(Int32)
    case pathTooLong(String)
    case connectFailed(Int32, String)
    case writeFailed(Int32)
    case malformedResponse(String)

    var errorDescription: String? {
        switch self {
        case .socketCreateFailed(let e): return "socket() failed (errno \(e))"
        case .pathTooLong(let p): return "UDS path exceeds 104 bytes: \(p)"
        case .connectFailed(let e, let p): return "connect() to \(p) failed (errno \(e)) — is the Coordinator running?"
        case .writeFailed(let e): return "write() failed (errno \(e))"
        case .malformedResponse(let s): return "malformed HTTP response: \(s)"
        }
    }
}

struct HTTPResponseHead {
    let status: Int
    let headers: [String: String]
}

enum UDSTransport {
    /// Opens a fresh AF_UNIX connection to `socketPath`. Caller owns the fd and
    /// must close it (`Darwin.close(fd)`).
    static func connect(socketPath: String) throws -> Int32 {
        let bytes = Array(socketPath.utf8)
        guard bytes.count < 104 else { throw UDSTransportError.pathTooLong(socketPath) }

        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else { throw UDSTransportError.socketCreateFailed(errno) }

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        withUnsafeMutableBytes(of: &addr.sun_path) { rawPtr in
            let base = rawPtr.baseAddress!.assumingMemoryBound(to: CChar.self)
            for (i, b) in bytes.enumerated() { base[i] = CChar(bitPattern: b) }
            base[bytes.count] = 0
        }

        let result = withUnsafePointer(to: &addr) { ptr -> Int32 in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sockPtr in
                Darwin.connect(fd, sockPtr, socklen_t(MemoryLayout<sockaddr_un>.size))
            }
        }
        guard result == 0 else {
            let e = errno
            Darwin.close(fd)
            throw UDSTransportError.connectFailed(e, socketPath)
        }
        return fd
    }

    static func writeAll(_ fd: Int32, _ data: Data) throws {
        try data.withUnsafeBytes { (rawBuf: UnsafeRawBufferPointer) in
            var offset = 0
            let base = rawBuf.baseAddress!
            while offset < rawBuf.count {
                let n = Darwin.write(fd, base + offset, rawBuf.count - offset)
                if n < 0 {
                    if errno == EINTR { continue }
                    throw UDSTransportError.writeFailed(errno)
                }
                if n == 0 { break }
                offset += n
            }
        }
    }

    /// Reads until the peer closes the connection (works because every request
    /// sends `Connection: close`).
    static func readToEOF(_ fd: Int32) -> Data {
        var out = Data()
        var buf = [UInt8](repeating: 0, count: 65536)
        while true {
            let n = buf.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, $0.count) }
            if n <= 0 { break }
            out.append(contentsOf: buf[0..<n])
        }
        return out
    }

    /// Reads one line (up to and including `\n`) with a byte-at-a-time recv —
    /// only used by SSEClient, where we must stop at each event boundary rather
    /// than waiting for EOF.
    static func readLine(_ fd: Int32) -> String? {
        var bytes: [UInt8] = []
        var b: UInt8 = 0
        while true {
            let n = Darwin.read(fd, &b, 1)
            if n <= 0 { return bytes.isEmpty ? nil : String(decoding: bytes, as: UTF8.self) }
            if b == 0x0A { break } // \n
            if b != 0x0D { bytes.append(b) } // skip \r
        }
        return String(decoding: bytes, as: UTF8.self)
    }

    static func buildRequest(method: String, path: String, headers: [String: String], body: Data?) -> Data {
        var lines = "\(method) \(path) HTTP/1.1\r\n"
        lines += "Host: localhost\r\n"
        lines += "Connection: close\r\n"
        for (k, v) in headers { lines += "\(k): \(v)\r\n" }
        if let body {
            lines += "Content-Type: application/json\r\n"
            lines += "Content-Length: \(body.count)\r\n"
        }
        lines += "\r\n"
        var data = Data(lines.utf8)
        if let body { data.append(body) }
        return data
    }

    static func splitHeadAndBody(_ raw: Data) throws -> (HTTPResponseHead, Data) {
        let separator = Data("\r\n\r\n".utf8)
        guard let range = raw.range(of: separator) else {
            throw UDSTransportError.malformedResponse("no header/body separator found")
        }
        let headBytes = raw.subdata(in: raw.startIndex..<range.lowerBound)
        let bodyBytes = raw.subdata(in: range.upperBound..<raw.endIndex)
        guard let headText = String(data: headBytes, encoding: .utf8) else {
            throw UDSTransportError.malformedResponse("non-utf8 headers")
        }
        var headerLines = headText.components(separatedBy: "\r\n")
        let statusLine = headerLines.removeFirst()
        let parts = statusLine.split(separator: " ", maxSplits: 2)
        guard parts.count >= 2, let status = Int(parts[1]) else {
            throw UDSTransportError.malformedResponse(statusLine)
        }
        var headers: [String: String] = [:]
        for line in headerLines {
            guard let colon = line.firstIndex(of: ":") else { continue }
            let key = line[line.startIndex..<colon].trimmingCharacters(in: .whitespaces)
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            headers[key.lowercased()] = value
        }
        return (HTTPResponseHead(status: status, headers: headers), bodyBytes)
    }
}

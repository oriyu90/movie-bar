import Darwin
import Foundation

/// Streams Server-Sent Events from `/api/v1/jobs/{id}/events` (design doc §9.1,
/// §14.1) over the same raw UDS transport `CoordinatorClient` uses. Kept open
/// (no `Connection: close` reuse assumption here beyond "server closes when the
/// job reaches a terminal state", matching `JobEventBus`'s `done`/`error` break).
struct SSEEvent {
    let event: String
    let data: JSONObject
}

final class SSEClient {
    private var fd: Int32 = -1
    private var cancelled = false
    private let lock = NSLock()

    func connect(socketPath: String, path: String, onEvent: @escaping (SSEEvent) -> Void, onDone: @escaping (Error?) -> Void) {
        DispatchQueue.global(qos: .utility).async { [weak self] in
            guard let self else { return }
            do {
                let fd = try UDSTransport.connect(socketPath: socketPath)
                self.lock.lock(); self.fd = fd; self.lock.unlock()

                let request = UDSTransport.buildRequest(
                    method: "GET", path: path,
                    headers: ["Accept": "text/event-stream"], body: nil
                )
                try UDSTransport.writeAll(fd, request)

                // Skip the HTTP response headers, then stream SSE lines.
                var sawEmptyLine = false
                while !sawEmptyLine {
                    guard let line = UDSTransport.readLine(fd) else {
                        onDone(nil); return
                    }
                    if line.isEmpty { sawEmptyLine = true }
                }

                var currentEvent = "message"
                var dataLines: [String] = []
                while true {
                    self.lock.lock(); let isCancelled = self.cancelled; self.lock.unlock()
                    if isCancelled { onDone(nil); return }

                    guard let line = UDSTransport.readLine(fd) else {
                        onDone(nil); return
                    }
                    if line.isEmpty {
                        if !dataLines.isEmpty {
                            let joined = dataLines.joined(separator: "\n")
                            if let json = try? JSONSerialization.jsonObject(with: Data(joined.utf8)) as? JSONObject {
                                onEvent(SSEEvent(event: currentEvent, data: json))
                                if currentEvent == "done" || currentEvent == "error" {
                                    onDone(nil); return
                                }
                            }
                        }
                        currentEvent = "message"
                        dataLines = []
                    } else if line.hasPrefix("event:") {
                        currentEvent = line.dropFirst("event:".count).trimmingCharacters(in: .whitespaces)
                    } else if line.hasPrefix("data:") {
                        dataLines.append(String(line.dropFirst("data:".count).trimmingCharacters(in: .whitespaces)))
                    }
                }
            } catch {
                onDone(error)
            }
        }
    }

    func cancel() {
        lock.lock()
        cancelled = true
        if fd >= 0 { Darwin.close(fd); fd = -1 }
        lock.unlock()
    }
}

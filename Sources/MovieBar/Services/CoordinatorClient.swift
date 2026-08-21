import Darwin
import Foundation

/// UDS HTTP client for the management API (design doc §14.1, §21). Every method
/// below is a thin, side-effect-free wrapper around one `/api/v1/*` call — no
/// business logic lives here (design doc §6.3 R6): GUI and CLI are both plain
/// clients of the same Coordinator.
///
/// ★ Path templates are written as literal `"{param}"` strings (not Swift string
/// interpolation) so `Tests/contract/test_surface_parity.py`'s static regex scan
/// can find them; the `{param}` is substituted at call time.
typealias JSONObject = [String: Any]

struct APIError: Error, LocalizedError {
    let httpStatus: Int
    let code: String
    let message: String
    let hint: String?
    let retryable: Bool

    var errorDescription: String? {
        if let hint, !hint.isEmpty { return "\(message) (\(hint))" }
        return message
    }
}

enum CoordinatorClientTimeout {
    /// Design doc §20: management API should give a first response within 200ms
    /// for anything that isn't a long-running job (those return `job_id` immediately).
    static let defaultSeconds: Double = 15
    static let longRunningSeconds: Double = 120
}

final class CoordinatorClient {
    static let shared = CoordinatorClient()

    let socketPath: String

    init(socketPath: String? = nil) {
        if let socketPath {
            self.socketPath = socketPath
        } else {
            let support = FileManager.default.urls(for: .libraryDirectory, in: .userDomainMask)[0]
                .appendingPathComponent("Application Support/MovieBar/control/coordinator.sock")
            self.socketPath = support.path
        }
    }

    // MARK: - transport

    private func call(_ method: String, _ path: String, body: JSONObject? = nil) async throws -> JSONObject {
        let data = try await callRaw(method, path, body: body)
        guard !data.isEmpty else { return [:] }
        guard let obj = try JSONSerialization.jsonObject(with: data) as? JSONObject else { return [:] }
        return obj
    }

    private func callRaw(_ method: String, _ path: String, body: JSONObject? = nil) async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            DispatchQueue.global(qos: .userInitiated).async { [socketPath] in
                do {
                    let fd = try UDSTransport.connect(socketPath: socketPath)
                    defer { Darwin.close(fd) }
                    var bodyData: Data?
                    if let body { bodyData = try JSONSerialization.data(withJSONObject: body) }
                    let request = UDSTransport.buildRequest(method: method, path: path, headers: [:], body: bodyData)
                    try UDSTransport.writeAll(fd, request)
                    let raw = UDSTransport.readToEOF(fd)
                    let (head, respBody) = try UDSTransport.splitHeadAndBody(raw)
                    if head.status >= 400 {
                        throw Self.decodeAPIError(status: head.status, body: respBody)
                    }
                    continuation.resume(returning: respBody)
                } catch {
                    continuation.resume(throwing: error)
                }
            }
        }
    }

    private static func decodeAPIError(status: Int, body: Data) -> APIError {
        guard let obj = try? JSONSerialization.jsonObject(with: body) as? JSONObject else {
            return APIError(httpStatus: status, code: "MB_HTTP_\(status)", message: "HTTP \(status)", hint: nil, retryable: false)
        }
        // moviebar.errors.MovieBarError -> {"error": {...}} directly.
        // fastapi.HTTPException(detail=...) -> {"detail": "..."} or {"detail": {"error": {...}}}.
        var errObj = obj["error"] as? JSONObject
        if errObj == nil {
            if let detail = obj["detail"] as? JSONObject {
                errObj = detail["error"] as? JSONObject
            } else if let detailString = obj["detail"] as? String {
                return APIError(httpStatus: status, code: "MB_HTTP_\(status)", message: detailString, hint: nil, retryable: false)
            }
        }
        guard let e = errObj else {
            return APIError(httpStatus: status, code: "MB_HTTP_\(status)", message: "HTTP \(status)", hint: nil, retryable: false)
        }
        return APIError(
            httpStatus: status,
            code: e["code"] as? String ?? "MB_UNKNOWN",
            message: e["message"] as? String ?? "unknown error",
            hint: e["hint"] as? String,
            retryable: e["retryable"] as? Bool ?? false
        )
    }

    private func path(_ template: String, _ params: [String: String]) -> String {
        var result = template
        for (k, v) in params {
            result = result.replacingOccurrences(of: "{\(k)}", with: v)
        }
        return result
    }

    private func withQuery(_ path: String, _ query: [String: String?]) -> String {
        let items = query.compactMap { (k, v) -> String? in
            guard let v else { return nil }
            let encoded = v.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? v
            return "\(k)=\(encoded)"
        }
        guard !items.isEmpty else { return path }
        return "\(path)?\(items.joined(separator: "&"))"
    }

    // MARK: - health / status

    func health() async throws -> JSONObject { try await call("GET", "/api/v1/health") }
    func status() async throws -> JSONObject { try await call("GET", "/api/v1/status") }
    func diagnostics() async throws -> JSONObject { try await call("GET", "/api/v1/diagnostics") }

    // MARK: - models

    func listModels() async throws -> JSONObject { try await call("GET", "/api/v1/models") }

    func addModel(source: String, asModel: Bool = true, quantization: String? = nil, name: String? = nil) async throws -> JSONObject {
        var body: JSONObject = ["source": source, "as_model": asModel]
        if let quantization { body["quantization"] = quantization }
        if let name { body["name"] = name }
        return try await call("POST", "/api/v1/models", body: body)
    }

    func loadModel(modelId: String, params: JSONObject = [:]) async throws -> JSONObject {
        let p = path("/api/v1/models/{model_id}/load", ["model_id": modelId])
        return try await call("POST", p, body: params)
    }

    func modelRuntimes(modelId: String) async throws -> JSONObject {
        let p = path("/api/v1/models/{model_id}/runtimes", ["model_id": modelId])
        return try await call("GET", p)
    }

    func pinModelRuntime(modelId: String, runtimeId: String) async throws -> JSONObject {
        let p = path("/api/v1/models/{model_id}/pin-runtime", ["model_id": modelId])
        return try await call("PUT", p, body: ["runtime_id": runtimeId])
    }

    func setModelMemory(modelId: String, maxBytes: Int64?, cacheBytes: Int64?, wiredBytes: Int64?) async throws -> JSONObject {
        let p = path("/api/v1/models/{model_id}/memory", ["model_id": modelId])
        var body: JSONObject = [:]
        if let maxBytes { body["max"] = maxBytes }
        if let cacheBytes { body["cache"] = cacheBytes }
        if let wiredBytes { body["wired"] = wiredBytes }
        return try await call("PUT", p, body: body)
    }

    // MARK: - runtimes

    func listRuntimes() async throws -> JSONObject { try await call("GET", "/api/v1/runtimes") }

    func addRuntime(url: String, ref: String?, manifest: JSONObject, confirmed: Bool, activate: Bool = true) async throws -> JSONObject {
        var body: JSONObject = ["url": url, "manifest": manifest, "activate": activate, "confirmed": confirmed]
        if let ref { body["ref"] = ref }
        return try await call("POST", "/api/v1/runtimes", body: body)
    }

    func probeRuntime(runtimeId: String) async throws -> JSONObject {
        let p = path("/api/v1/runtimes/{runtime_id}/probe", ["runtime_id": runtimeId])
        return try await call("POST", p)
    }

    func rollbackRuntime(runtimeId: String) async throws -> JSONObject {
        let p = path("/api/v1/runtimes/{runtime_id}/rollback", ["runtime_id": runtimeId])
        return try await call("POST", p)
    }

    func runtimeSlots(runtimeId: String) async throws -> JSONObject {
        let p = path("/api/v1/runtimes/{runtime_id}/slots", ["runtime_id": runtimeId])
        return try await call("GET", p)
    }

    // MARK: - generate / jobs / queue

    func generate(modelId: String, params: JSONObject) async throws -> JSONObject {
        var body = params
        body["model_id"] = modelId
        return try await call("POST", "/api/v1/generate", body: body)
    }

    func listJobs(state: String? = nil) async throws -> JSONObject {
        try await call("GET", withQuery("/api/v1/jobs", ["state": state]))
    }

    func getJob(jobId: String) async throws -> JSONObject {
        let p = path("/api/v1/jobs/{job_id}", ["job_id": jobId])
        return try await call("GET", p)
    }

    func cancelJob(jobId: String) async throws -> JSONObject {
        let p = path("/api/v1/jobs/{job_id}/cancel", ["job_id": jobId])
        return try await call("POST", p)
    }

    /// Raw path template for `SSEClient`, which needs to keep the connection open
    /// rather than go through `call()`'s read-to-EOF transport.
    func jobEventsPath(jobId: String) -> String {
        path("/api/v1/jobs/{job_id}/events", ["job_id": jobId])
    }

    func reorderQueue(jobIds: [String]) async throws -> JSONObject {
        try await call("PUT", "/api/v1/queue/order", body: ["job_ids": jobIds])
    }

    func promoteJob(jobId: String) async throws -> JSONObject {
        let p = path("/api/v1/queue/{job_id}/promote", ["job_id": jobId])
        return try await call("POST", p)
    }

    // MARK: - memory

    func memoryStatus() async throws -> JSONObject { try await call("GET", "/api/v1/memory") }

    func setMemoryBudget(
        totalBytes: Int64? = nil, perModelBytes: Int64? = nil, cacheBytes: Int64? = nil,
        multiLoadEnabled: Bool? = nil, multiLoadBudget: Int64? = nil, multiLoadMaxModels: Int? = nil
    ) async throws -> JSONObject {
        var body: JSONObject = [:]
        if let totalBytes { body["total"] = totalBytes }
        if let perModelBytes { body["per_model"] = perModelBytes }
        if let cacheBytes { body["cache"] = cacheBytes }
        if let multiLoadEnabled { body["multi_load_enabled"] = multiLoadEnabled }
        if let multiLoadBudget { body["multi_load_budget"] = multiLoadBudget }
        if let multiLoadMaxModels { body["multi_load_max_models"] = multiLoadMaxModels }
        return try await call("PUT", "/api/v1/memory/budget", body: body)
    }

    func memoryEstimate(modelId: String, width: Int, height: Int, numFrames: Int, steps: Int = 40, family: String = "", quantization: String = "q4") async throws -> JSONObject {
        let q = withQuery("/api/v1/memory/estimate", [
            "model_id": modelId, "width": String(width), "height": String(height),
            "num_frames": String(numFrames), "steps": String(steps),
            "family": family, "quantization": quantization,
        ])
        return try await call("GET", q)
    }

    // MARK: - prompt rewriter

    func promptRewrite(prompt: String, negativePrompt: String? = nil, modelId: String? = nil, family: String? = nil, context: JSONObject = [:]) async throws -> JSONObject {
        var body: JSONObject = ["prompt": prompt, "context": context]
        if let negativePrompt { body["negative_prompt"] = negativePrompt }
        if let modelId { body["model_id"] = modelId }
        if let family { body["family"] = family }
        return try await call("POST", "/api/v1/prompt/rewrite", body: body)
    }

    func listPromptRules() async throws -> JSONObject { try await call("GET", "/api/v1/prompt/rules") }

    func addPromptRule(ruleId: String, content: String) async throws -> JSONObject {
        try await call("POST", "/api/v1/prompt/rules", body: ["rule_id": ruleId, "content": content])
    }

    func deletePromptRule(ruleId: String) async throws -> JSONObject {
        let p = path("/api/v1/prompt/rules/{rule_id}", ["rule_id": ruleId])
        return try await call("DELETE", p)
    }

    func bindPromptRule(match: JSONObject, ruleId: String) async throws -> JSONObject {
        try await call("PUT", "/api/v1/prompt/rules/bindings", body: ["match": match, "rule": ruleId])
    }

    func testPromptProvider() async throws -> JSONObject {
        try await call("POST", "/api/v1/prompt/provider/test")
    }

    // MARK: - settings

    func getSettings() async throws -> JSONObject { try await call("GET", "/api/v1/settings") }

    func putSettings(_ body: JSONObject) async throws -> JSONObject {
        try await call("PUT", "/api/v1/settings", body: body)
    }
}

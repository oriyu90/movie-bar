import Foundation
import SwiftUI

/// Menu-bar states from design doc §13.1. ★ Every case pairs a symbol with text —
/// never color alone (accessibility).
enum MenuBarState: Equatable {
    case stopped
    case starting
    case idle
    case loading(model: String)
    case loaded(model: String)
    case generating(step: Int, totalSteps: Int)
    case queued(count: Int)
    case memoryPressure(ratio: Double)
    case error(String)

    var symbolName: String {
        switch self {
        case .stopped: return "moon.zzz"
        case .starting: return "arrow.triangle.2.circlepath"
        case .idle: return "film"
        case .loading: return "arrow.down.circle"
        case .loaded: return "checkmark.circle"
        case .generating: return "waveform"
        case .queued: return "tray.full"
        case .memoryPressure: return "exclamationmark.triangle"
        case .error: return "xmark.octagon"
        }
    }

    var shortLabel: String {
        switch self {
        case .stopped: return LS("menubar.state.stopped")
        case .starting: return LS("menubar.state.starting")
        case .idle: return LS("menubar.state.idle")
        case .loading(let model): return LS("menubar.state.loading") + " " + model
        case .loaded(let model): return model
        case .generating(let step, let total): return "\(step)/\(total)"
        case .queued(let count): return "\(count)"
        case .memoryPressure(let ratio): return String(format: "%.0f%%", ratio * 100)
        case .error(let message): return message
        }
    }
}

@MainActor
final class MenuBarViewModel: ObservableObject {
    @Published var state: MenuBarState = .starting
    @Published var status: JSONObject = [:]
    @Published var models: [JSONObject] = []
    @Published var runtimes: [JSONObject] = []
    @Published var jobs: [JSONObject] = []
    @Published var memory: JSONObject = [:]
    @Published var lastError: String?

    let client = CoordinatorClient.shared
    private var pollTask: Task<Void, Never>?

    init() {
        startPolling()
    }

    func startPolling() {
        pollTask?.cancel()
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                await self?.refresh()
                // design doc §20: idle-time polling at 2s.
                try? await Task.sleep(nanoseconds: 2_000_000_000)
            }
        }
    }

    func refresh() async {
        do {
            async let statusCall = client.status()
            async let jobsCall = client.listJobs()
            async let memoryCall = client.memoryStatus()
            let (s, j, m) = try await (statusCall, jobsCall, memoryCall)
            status = s
            jobs = (j["jobs"] as? [JSONObject]) ?? []
            memory = m
            lastError = nil
            state = Self.deriveState(status: s, jobs: jobs, memory: m)
        } catch {
            lastError = error.localizedDescription
            state = .stopped
        }
    }

    func refreshCatalogs() async {
        async let modelsCall = try? client.listModels()
        async let runtimesCall = try? client.listRuntimes()
        if let m = await modelsCall { models = (m["models"] as? [JSONObject]) ?? [] }
        if let r = await runtimesCall { runtimes = (r["runtimes"] as? [JSONObject]) ?? [] }
    }

    private static func deriveState(status: JSONObject, jobs: [JSONObject], memory: JSONObject) -> MenuBarState {
        let workers = (status["workers"] as? [JSONObject]) ?? []
        let byState = (status["jobs"] as? JSONObject)?["by_state"] as? JSONObject ?? [:]

        if (status["admission_paused"] as? Bool) == true {
            return .memoryPressure(ratio: 1.0)
        }
        if let failedWorker = workers.first(where: { ($0["state"] as? String) == "failed" }) {
            return .error((failedWorker["model_id"] as? String) ?? LS("menubar.state.workerFailed"))
        }
        if jobs.contains(where: { ($0["state"] as? String) == "running" }) {
            // Per-step progress arrives only via the job's SSE stream, not `/status`.
            return .generating(step: 0, totalSteps: 0)
        }
        if let loadingWorker = workers.first(where: { ($0["state"] as? String) == "starting" }) {
            return .loading(model: (loadingWorker["model_id"] as? String) ?? "")
        }
        if let queuedCount = byState["queued"] as? Int, queuedCount > 0 {
            return .queued(count: queuedCount)
        }
        if let loadedWorker = workers.first(where: { ($0["state"] as? String) == "loaded" }) {
            return .loaded(model: (loadedWorker["model_id"] as? String) ?? "")
        }
        return .idle
    }
}

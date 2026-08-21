import SwiftUI

/// キュー画面 (design doc §13.3): 待ち理由つき一覧, ドラッグ並べ替え, 削除, 優先実行,
/// 実行中の進捗とキャンセル.
struct QueueView: View {
    @EnvironmentObject var menuModel: MenuBarViewModel
    @State private var jobs: [JSONObject] = []
    @State private var progressByJob: [String: (step: Int, total: Int)] = [:]
    @State private var sseClients: [String: SSEClient] = [:]
    @State private var errorText: String?

    var body: some View {
        List {
            ForEach(jobs.indices, id: \.self) { i in
                jobRow(jobs[i])
            }
            .onMove(perform: move)
        }
        .toolbar {
            ToolbarItem { Button(LS("queue.refresh")) { Task { await refresh() } } }
        }
        .task {
            await refresh()
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 2_000_000_000)
                await refresh()
            }
        }
        .onDisappear { sseClients.values.forEach { $0.cancel() } }
        .overlay(alignment: .bottom) {
            if let errorText {
                Text(errorText).foregroundStyle(.red).padding(8)
            }
        }
    }

    @ViewBuilder
    private func jobRow(_ job: JSONObject) -> some View {
        let id = (job["id"] as? String) ?? ""
        let state = (job["state"] as? String) ?? ""
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text((job["model_id"] as? String) ?? "?").bold()
                Spacer()
                Text(stateLabel(state)).foregroundStyle(.secondary)
            }
            if let reason = job["queue_reason"] as? String, !reason.isEmpty {
                Text(reason).font(.caption).foregroundStyle(.orange)
            }
            if state == "running", let progress = progressByJob[id] {
                ProgressView(value: Double(progress.step), total: Double(max(progress.total, 1)))
                Text("\(progress.step)/\(progress.total)").font(.caption).monospacedDigit()
            }
            if let error = job["error"] as? JSONObject, let message = error["message"] as? String {
                Text(message).font(.caption).foregroundStyle(.red)
            }
            HStack {
                if state == "queued" || state == "admitted" {
                    Button(LS("queue.promote")) { Task { await promote(id) } }
                }
                if !["succeeded", "failed", "canceled"].contains(state) {
                    Button(LS("queue.cancel"), role: .destructive) { Task { await cancel(id) } }
                }
            }
            .buttonStyle(.borderless)
            .font(.caption)
        }
        .padding(.vertical, 4)
        .onAppear {
            if state == "running" { subscribe(id) }
        }
    }

    private func stateLabel(_ state: String) -> String {
        LS("queue.state.\(state)")
    }

    private func refresh() async {
        do {
            let result = try await menuModel.client.listJobs()
            jobs = (result["jobs"] as? [JSONObject]) ?? []
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }

    private func move(from: IndexSet, to: Int) {
        jobs.move(fromOffsets: from, toOffset: to)
        let ids = jobs.compactMap { $0["id"] as? String }
        Task { try? await menuModel.client.reorderQueue(jobIds: ids) }
    }

    private func promote(_ jobId: String) async {
        _ = try? await menuModel.client.promoteJob(jobId: jobId)
        await refresh()
    }

    private func cancel(_ jobId: String) async {
        _ = try? await menuModel.client.cancelJob(jobId: jobId)
        await refresh()
    }

    private func subscribe(_ jobId: String) {
        guard sseClients[jobId] == nil else { return }
        let sse = SSEClient()
        sseClients[jobId] = sse
        sse.connect(
            socketPath: menuModel.client.socketPath,
            path: menuModel.client.jobEventsPath(jobId: jobId),
            onEvent: { event in
                guard event.event == "progress" else { return }
                let step = (event.data["step"] as? NSNumber)?.intValue ?? 0
                let total = (event.data["total_steps"] as? NSNumber)?.intValue ?? 0
                Task { @MainActor in progressByJob[jobId] = (step, total) }
            },
            onDone: { _ in
                Task { @MainActor in sseClients[jobId] = nil }
            }
        )
    }
}

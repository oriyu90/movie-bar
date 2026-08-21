import SwiftUI

/// メモリ画面 (design doc §13.3): 全体予算、1モデル上限、セッションキャッシュ上限、
/// 同時ロード ON/OFF・上限・最大数。
struct MemoryBudgetView: View {
    @EnvironmentObject var menuModel: MenuBarViewModel

    @State private var totalText = ""
    @State private var perModelText = ""
    @State private var cacheText = ""
    @State private var multiLoadEnabled = false
    @State private var multiLoadBudgetText = ""
    @State private var multiLoadMaxModels = 2
    @State private var restartRequired = false
    @State private var saveError: String?
    @State private var loaded = false

    var body: some View {
        Form {
            Section(LS("memory.section.usage")) {
                MemoryGaugeView(usedBytes: usedBytes, totalBytes: totalBudgetBytes)
                if !perWorkerUsage.isEmpty {
                    ForEach(perWorkerUsage.indices, id: \.self) { i in
                        let w = perWorkerUsage[i]
                        HStack {
                            Text((w["model_id"] as? String) ?? "?")
                            Spacer()
                            Text(ByteFormatting.humanReadable((w["counted_bytes"] as? NSNumber)?.int64Value))
                                .foregroundStyle(.secondary)
                        }
                        .font(.caption)
                    }
                }
            }

            Section(LS("memory.section.budget")) {
                TextField(LS("memory.total"), text: $totalText, prompt: Text("45GiB"))
                TextField(LS("memory.perModel"), text: $perModelText, prompt: Text("24GiB"))
                TextField(LS("memory.cache"), text: $cacheText, prompt: Text("4GiB"))
            }

            Section(LS("memory.section.multiLoad")) {
                Toggle(LS("memory.multiLoad.enabled"), isOn: $multiLoadEnabled)
                TextField(LS("memory.multiLoad.budget"), text: $multiLoadBudgetText, prompt: Text("40GiB"))
                    .disabled(!multiLoadEnabled)
                Stepper(value: $multiLoadMaxModels, in: 1...4) {
                    Text("\(LS("memory.multiLoad.maxModels")): \(multiLoadMaxModels)")
                }
                .disabled(!multiLoadEnabled)
            }

            if restartRequired {
                Text(LS("memory.restartRequired")).foregroundStyle(.orange)
            }
            if let saveError {
                Text(saveError).foregroundStyle(.red)
            }
            Button(LS("memory.save")) { Task { await save() } }
        }
        .formStyle(.grouped)
        .task {
            guard !loaded else { return }
            await load()
            loaded = true
        }
    }

    private var totalBudgetBytes: Int64 {
        ByteFormatting.parseBytes(totalText) ?? 0
    }

    /// Backed by real per-worker `mx.get_active_memory()`/`get_peak_memory()`
    /// readings relayed over the worker heartbeat (`Coordinator/moviebar/
    /// workers/supervisor.py:heartbeat_loop`), refreshed every 2s by
    /// `MenuBarViewModel.refresh()` — not a placeholder.
    private var usedBytes: Int64 {
        (menuModel.memory["used_bytes"] as? NSNumber)?.int64Value ?? 0
    }

    private var perWorkerUsage: [JSONObject] {
        (menuModel.memory["per_worker"] as? [JSONObject]) ?? []
    }

    private func load() async {
        var budgetOrNil = menuModel.memory["budget"] as? JSONObject
        if budgetOrNil == nil {
            let fetched = try? await menuModel.client.memoryStatus()
            budgetOrNil = fetched?["budget"] as? JSONObject
        }
        let budget = budgetOrNil ?? [:]
        totalText = ByteFormatting.humanReadable((budget["totalBudgetBytes"] as? NSNumber)?.int64Value)
        perModelText = ByteFormatting.humanReadable((budget["defaultPerModelMaxBytes"] as? NSNumber)?.int64Value)
        cacheText = ByteFormatting.humanReadable((budget["defaultSessionCacheBytes"] as? NSNumber)?.int64Value)
        if let multiLoad = budget["multiLoad"] as? JSONObject {
            multiLoadEnabled = (multiLoad["enabled"] as? Bool) ?? false
            multiLoadBudgetText = ByteFormatting.humanReadable((multiLoad["budgetBytes"] as? NSNumber)?.int64Value)
            multiLoadMaxModels = (multiLoad["maxModels"] as? NSNumber)?.intValue ?? 2
        }
    }

    private func save() async {
        do {
            let result = try await menuModel.client.setMemoryBudget(
                totalBytes: ByteFormatting.parseBytes(totalText),
                perModelBytes: ByteFormatting.parseBytes(perModelText),
                cacheBytes: ByteFormatting.parseBytes(cacheText),
                multiLoadEnabled: multiLoadEnabled,
                multiLoadBudget: ByteFormatting.parseBytes(multiLoadBudgetText),
                multiLoadMaxModels: multiLoadMaxModels
            )
            restartRequired = (result["restart_required"] as? Bool) ?? false
            saveError = nil
        } catch {
            saveError = error.localizedDescription
        }
    }
}

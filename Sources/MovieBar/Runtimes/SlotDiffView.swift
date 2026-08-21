import SwiftUI

/// スロット差分表示 (design doc §13.3): probe 結果、現用/直前マーク、
/// ロールバック導線。
struct SlotDiffView: View {
    let runtimeId: String
    @EnvironmentObject var menuModel: MenuBarViewModel

    @State private var slots: [JSONObject] = []
    @State private var active: JSONObject = [:]
    @State private var probeResult: JSONObject?
    @State private var errorText: String?
    @State private var isBusy = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text(runtimeId).font(.title3)
                Spacer()
                Button(LS("runtimes.probe")) { Task { await probe() } }
                Button(LS("runtimes.rollback")) { Task { await rollback() } }
            }
            .disabled(isBusy)

            List(slots.indices, id: \.self) { i in
                let slot = slots[i]
                let slotId = (slot["slot_id"] as? String) ?? (slot["id"] as? String) ?? "?"
                HStack {
                    Text(slotId)
                    if slotId == (active["active_slot"] as? String) {
                        Text(LS("runtimes.active")).font(.caption).foregroundStyle(.blue)
                    }
                    Spacer()
                    if let tier = slot["tier"] as? NSNumber {
                        Text("Tier \(tier.intValue)").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }

            if let probeResult {
                GroupBox(LS("runtimes.probeResult")) {
                    Text(prettyJSON(probeResult)).font(.system(.caption, design: .monospaced))
                }
            }

            if let errorText {
                Text(errorText).foregroundStyle(.red)
            }
            Spacer()
        }
        .padding()
        .task(id: runtimeId) { await load() }
    }

    private func load() async {
        do {
            let result = try await menuModel.client.runtimeSlots(runtimeId: runtimeId)
            slots = (result["slots"] as? [JSONObject]) ?? []
            active = (result["active"] as? JSONObject) ?? [:]
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }

    private func probe() async {
        isBusy = true
        defer { isBusy = false }
        do {
            probeResult = try await menuModel.client.probeRuntime(runtimeId: runtimeId)
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }

    private func rollback() async {
        isBusy = true
        defer { isBusy = false }
        do {
            _ = try await menuModel.client.rollbackRuntime(runtimeId: runtimeId)
            await load()
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }

    private func prettyJSON(_ obj: JSONObject) -> String {
        guard let data = try? JSONSerialization.data(withJSONObject: obj, options: [.prettyPrinted, .sortedKeys]),
              let text = String(data: data, encoding: .utf8) else { return "" }
        return text
    }
}

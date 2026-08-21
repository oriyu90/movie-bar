import SwiftUI

/// ランタイム画面 (design doc §13.3): スロット一覧、現用マーク、Tier 表示、
/// URL 追加、probe、ロールバック。
struct RuntimeManagerView: View {
    @EnvironmentObject var menuModel: MenuBarViewModel
    @State private var showAddSheet = false
    @State private var selected: String?
    @State private var errorText: String?

    var body: some View {
        NavigationSplitView {
            List(menuModel.runtimes.indices, id: \.self, selection: $selected) { i in
                let r = menuModel.runtimes[i]
                let id = (r["id"] as? String) ?? ""
                HStack {
                    VStack(alignment: .leading) {
                        Text((r["display_name"] as? String) ?? id)
                        Text((r["active_slot"] as? String) ?? LS("runtimes.noActiveSlot"))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    if (r["is_bundled"] as? Bool) == true {
                        Image(systemName: "checkmark.seal").foregroundStyle(.blue)
                    }
                }
                .tag(id)
            }
            .toolbar {
                ToolbarItem { Button(LS("runtimes.add")) { showAddSheet = true } }
                ToolbarItem { Button(LS("runtimes.refresh")) { Task { await menuModel.refreshCatalogs() } } }
            }
        } detail: {
            if let selected {
                SlotDiffView(runtimeId: selected).environmentObject(menuModel)
            } else {
                Text(LS("runtimes.selectHint")).foregroundStyle(.secondary)
            }
        }
        .task { await menuModel.refreshCatalogs() }
        .sheet(isPresented: $showAddSheet) {
            RuntimeAddSheet { url, ref, manifest, confirmed in
                await addRuntime(url: url, ref: ref, manifest: manifest, confirmed: confirmed)
            }
        }
        .overlay(alignment: .bottom) {
            if let errorText {
                Text(errorText).foregroundStyle(.red).padding(8)
            }
        }
    }

    private func addRuntime(url: String, ref: String?, manifest: JSONObject, confirmed: Bool) async {
        do {
            _ = try await menuModel.client.addRuntime(url: url, ref: ref, manifest: manifest, confirmed: confirmed)
            await menuModel.refreshCatalogs()
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }
}

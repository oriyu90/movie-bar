import SwiftUI

/// モデル画面 (design doc §13.3): 一覧、追加シート、モデル別メモリ上限。
/// ★ The current Coordinator build only exposes list/add/load-preview/memory-limit
/// endpoints (no delete/scan/probe/convert yet — see HANDOFF.md §4), so this view
/// only surfaces what's actually callable.
struct ModelCatalogView: View {
    @EnvironmentObject var menuModel: MenuBarViewModel
    @State private var showAddSheet = false
    @State private var selected: String?
    @State private var errorText: String?

    var body: some View {
        NavigationSplitView {
            List(menuModel.models.indices, id: \.self, selection: $selected) { i in
                let m = menuModel.models[i]
                let id = (m["model_id"] as? String) ?? ""
                VStack(alignment: .leading) {
                    Text((m["display_name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? id)
                    Text("\((m["family"] as? String) ?? "?") · \((m["quantization"] as? String) ?? "?")")
                        .font(.caption).foregroundStyle(.secondary)
                }
                .tag(id)
            }
            .toolbar {
                ToolbarItem { Button(LS("models.add")) { showAddSheet = true } }
                ToolbarItem { Button(LS("models.refresh")) { Task { await menuModel.refreshCatalogs() } } }
            }
        } detail: {
            if let selected, let entry = menuModel.models.first(where: { ($0["model_id"] as? String) == selected }) {
                ModelDetailView(entry: entry)
                    .environmentObject(menuModel)
            } else {
                Text(LS("models.selectHint")).foregroundStyle(.secondary)
            }
        }
        .task { await menuModel.refreshCatalogs() }
        .sheet(isPresented: $showAddSheet) {
            ModelAddSheet { source, name in
                await addModel(source: source, name: name)
            }
        }
        .overlay(alignment: .bottom) {
            if let errorText {
                Text(errorText).foregroundStyle(.red).padding(8)
            }
        }
    }

    private func addModel(source: String, name: String) async {
        do {
            _ = try await menuModel.client.addModel(source: source, name: name.isEmpty ? nil : name)
            await menuModel.refreshCatalogs()
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }
}

private struct ModelDetailView: View {
    let entry: JSONObject
    @EnvironmentObject var menuModel: MenuBarViewModel
    @State private var maxText = ""
    @State private var cacheText = ""
    @State private var saveError: String?
    @State private var saveOK = false
    @State private var pinRuntimeId = ""
    @State private var pinError: String?
    @State private var pinOK = false

    var body: some View {
        Form {
            Section(LS("models.detail.info")) {
                LabeledContent(LS("models.detail.id"), value: (entry["model_id"] as? String) ?? "")
                LabeledContent(LS("models.detail.path"), value: (entry["path"] as? String) ?? "")
                LabeledContent(LS("models.detail.family"), value: (entry["family"] as? String) ?? "?")
                LabeledContent(LS("models.detail.runtimeHint"), value: (entry["runtime_hint"] as? String) ?? "?")
                LabeledContent(LS("models.detail.quantization"), value: (entry["quantization"] as? String) ?? "?")
                LabeledContent(LS("models.detail.modes"), value: (entry["modes"] as? [String])?.joined(separator: ", ") ?? "")
            }
            Section(LS("models.detail.runtime")) {
                Picker(LS("models.detail.pinRuntime"), selection: $pinRuntimeId) {
                    Text(LS("models.detail.pinRuntime.auto")).tag("")
                    ForEach(menuModel.runtimes.indices, id: \.self) { i in
                        let id = (menuModel.runtimes[i]["id"] as? String) ?? ""
                        Text(id).tag(id)
                    }
                }
                Button(LS("models.detail.pinRuntime.save")) { Task { await pinRuntime() } }
                    .disabled(pinRuntimeId.isEmpty)
                if pinOK { Text(LS("models.detail.saved")).foregroundStyle(.green) }
                if let pinError { Text(pinError).foregroundStyle(.red) }
            }
            Section(LS("models.detail.memory")) {
                TextField(LS("models.detail.maxBytes"), text: $maxText, prompt: Text("24GiB"))
                TextField(LS("models.detail.cacheBytes"), text: $cacheText, prompt: Text("4GiB"))
                Button(LS("models.detail.save")) { Task { await save() } }
                if saveOK { Text(LS("models.detail.saved")).foregroundStyle(.green) }
                if let saveError { Text(saveError).foregroundStyle(.red) }
            }
        }
        .formStyle(.grouped)
        .task { await menuModel.refreshCatalogs() }
    }

    private func pinRuntime() async {
        guard let modelId = entry["model_id"] as? String else { return }
        pinOK = false
        do {
            _ = try await menuModel.client.pinModelRuntime(modelId: modelId, runtimeId: pinRuntimeId)
            pinOK = true
            pinError = nil
        } catch {
            pinError = error.localizedDescription
        }
    }

    private func save() async {
        guard let modelId = entry["model_id"] as? String else { return }
        saveOK = false
        do {
            _ = try await menuModel.client.setModelMemory(
                modelId: modelId,
                maxBytes: ByteFormatting.parseBytes(maxText),
                cacheBytes: ByteFormatting.parseBytes(cacheText),
                wiredBytes: nil
            )
            saveOK = true
            saveError = nil
        } catch {
            saveError = error.localizedDescription
        }
    }
}

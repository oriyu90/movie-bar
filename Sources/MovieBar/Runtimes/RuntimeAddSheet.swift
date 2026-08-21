import SwiftUI

/// ランタイム追加シート — URL 入力・任意コード実行の確認 (design doc §19.1 MUST):
/// R2 でランタイムを URL から入れることは本質的に任意コード実行なので、
/// URL・commit SHA・導入されるパッケージを見せてから確認させる。
struct RuntimeAddSheet: View {
    @Environment(\.dismiss) private var dismiss
    let onAdd: (String, String?, JSONObject, Bool) async -> Void

    @State private var manifestURL: URL?
    @State private var manifest: JSONObject?
    @State private var parseError: String?
    @State private var understood = false
    @State private var isSubmitting = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(LS("runtimeAdd.title")).font(.headline)
            Text(LS("runtimeAdd.explainer"))
                .font(.caption)
                .foregroundStyle(.secondary)

            HStack {
                Text(manifestURL?.lastPathComponent ?? LS("runtimeAdd.noFile"))
                Spacer()
                Button(LS("runtimeAdd.chooseManifest")) { chooseManifest() }
            }

            if let manifest {
                GroupBox(LS("runtimeAdd.confirm")) {
                    VStack(alignment: .leading, spacing: 4) {
                        LabeledContent(LS("runtimeAdd.id"), value: (manifest["id"] as? String) ?? "?")
                        let source = manifest["source"] as? JSONObject
                        LabeledContent(LS("runtimeAdd.url"), value: (source?["url"] as? String) ?? "?")
                        LabeledContent(LS("runtimeAdd.ref"), value: (source?["ref"] as? String) ?? "?")
                        if let install = manifest["install"] as? JSONObject, let spec = install["spec"] as? String {
                            LabeledContent(LS("runtimeAdd.dependencies"), value: spec)
                        }
                    }
                }
                Toggle(LS("runtimeAdd.iUnderstand"), isOn: $understood)
            }

            if let parseError {
                Text(parseError).foregroundStyle(.red).font(.caption)
            }

            HStack {
                Spacer()
                Button(LS("runtimeAdd.cancel")) { dismiss() }
                Button(LS("runtimeAdd.add")) {
                    guard let manifest, let source = manifest["source"] as? JSONObject,
                          let url = source["url"] as? String else { return }
                    Task {
                        isSubmitting = true
                        await onAdd(url, source["ref"] as? String, manifest, understood)
                        isSubmitting = false
                        dismiss()
                    }
                }
                .disabled(manifest == nil || !understood || isSubmitting)
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(minWidth: 460)
    }

    private func chooseManifest() {
        guard let url = FileSelectionService.chooseFile(prompt: LS("runtimeAdd.chooseManifest"), allowedTypes: ["json"]) else { return }
        manifestURL = url
        do {
            let data = try Data(contentsOf: url)
            guard let obj = try JSONSerialization.jsonObject(with: data) as? JSONObject else {
                parseError = LS("runtimeAdd.parseError")
                manifest = nil
                return
            }
            manifest = obj
            parseError = nil
            understood = false
        } catch {
            parseError = error.localizedDescription
            manifest = nil
        }
    }
}

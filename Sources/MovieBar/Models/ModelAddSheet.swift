import SwiftUI

/// モデル追加シート (design doc §13.3). The backend's `POST /api/v1/models`
/// currently resolves `hf_repo` and `local_folder` sources only (design doc
/// deviation — GitHub/direct-URL model sources return 400; those remain a
/// runtime-only path, see `Coordinator/moviebar/catalog/resolver.py`), so this
/// sheet exposes exactly those two, rather than the three-tab layout the design
/// doc sketches for a backend that isn't built yet.
struct ModelAddSheet: View {
    @Environment(\.dismiss) private var dismiss
    let onAdd: (String, String) async -> Void

    @State private var kind = Kind.huggingFace
    @State private var hfRepo = ""
    @State private var localPath = ""
    @State private var displayName = ""
    @State private var isSubmitting = false

    enum Kind: String, CaseIterable { case huggingFace, local }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(LS("modelAdd.title")).font(.headline)

            Picker(LS("modelAdd.source"), selection: $kind) {
                Text(LS("modelAdd.source.huggingFace")).tag(Kind.huggingFace)
                Text(LS("modelAdd.source.local")).tag(Kind.local)
            }
            .pickerStyle(.segmented)

            if kind == .huggingFace {
                TextField(LS("modelAdd.hfRepo"), text: $hfRepo, prompt: Text("Wan-AI/Wan2.2-TI2V-5B"))
            } else {
                HStack {
                    TextField(LS("modelAdd.localPath"), text: $localPath)
                    Button(LS("modelAdd.browse")) {
                        if let url = FileSelectionService.chooseFolder(prompt: LS("modelAdd.browse")) {
                            localPath = url.path
                        }
                    }
                }
            }

            TextField(LS("modelAdd.displayName"), text: $displayName)

            HStack {
                Spacer()
                Button(LS("modelAdd.cancel")) { dismiss() }
                Button(LS("modelAdd.add")) {
                    Task {
                        isSubmitting = true
                        await onAdd(kind == .huggingFace ? hfRepo : localPath, displayName)
                        isSubmitting = false
                        dismiss()
                    }
                }
                .disabled(isSubmitting || (kind == .huggingFace ? hfRepo.isEmpty : localPath.isEmpty))
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(minWidth: 420)
    }
}

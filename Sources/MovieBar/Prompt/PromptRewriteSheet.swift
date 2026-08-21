import SwiftUI

/// 書き換え差分シート (design doc §12.4 手順4: `mode == "suggest"` のとき
/// 元/書き換え後の差分を表示し、採用・破棄を選ばせる)。
struct PromptRewriteSheet: View {
    let original: String
    let originalNegative: String
    let suggestion: (prompt: String, negativePrompt: String?, notes: String?)?
    let onAccept: () -> Void
    let onDiscard: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(LS("rewrite.title")).font(.headline)

            diffBlock(title: LS("rewrite.prompt"), before: original, after: suggestion?.prompt ?? original)

            if let negativeAfter = suggestion?.negativePrompt {
                diffBlock(title: LS("rewrite.negativePrompt"), before: originalNegative, after: negativeAfter)
            }

            if let notes = suggestion?.notes, !notes.isEmpty {
                GroupBox(LS("rewrite.notes")) {
                    Text(notes).font(.caption)
                }
            }

            HStack {
                Spacer()
                Button(LS("rewrite.discard"), role: .cancel) { onDiscard() }
                Button(LS("rewrite.accept")) { onAccept() }
                    .keyboardShortcut(.defaultAction)
            }
        }
        .padding(20)
        .frame(minWidth: 480)
    }

    @ViewBuilder
    private func diffBlock(title: String, before: String, after: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title).font(.subheadline).bold()
            HStack(alignment: .top, spacing: 12) {
                VStack(alignment: .leading) {
                    Text(LS("rewrite.before")).font(.caption).foregroundStyle(.secondary)
                    Text(before).font(.body).foregroundStyle(.secondary)
                        .strikethrough(before != after)
                }
                VStack(alignment: .leading) {
                    Text(LS("rewrite.after")).font(.caption).foregroundStyle(.secondary)
                    Text(after).font(.body)
                        .foregroundStyle(before == after ? .secondary : .primary)
                }
            }
        }
    }
}

import SwiftUI

/// ルール文書管理 (design doc §12.3): txt アップロード登録、モデル/ファミリへの束縛。
/// ★ The backend has no "get rule content" endpoint, only list/add/delete/bind
/// (`Coordinator/moviebar/api/management.py`), so existing rule bodies can't be
/// previewed here — only replaced or removed by id.
struct RuleBookManagerView: View {
    @EnvironmentObject var menuModel: MenuBarViewModel

    @State private var rules: [String] = []
    @State private var newRuleId = ""
    @State private var newRuleContent = ""
    @State private var bindFamily = ""
    @State private var bindModelId = ""
    @State private var bindRule = ""
    @State private var errorText: String?
    @State private var statusText: String?

    var body: some View {
        Form {
            Section(LS("rules.section.list")) {
                if rules.isEmpty {
                    Text(LS("rules.empty")).foregroundStyle(.secondary)
                } else {
                    ForEach(rules, id: \.self) { ruleId in
                        HStack {
                            Text(ruleId)
                            Spacer()
                            Button(LS("rules.delete"), role: .destructive) { Task { await delete(ruleId) } }
                        }
                    }
                }
                Button(LS("rules.refresh")) { Task { await load() } }
            }

            Section(LS("rules.section.add")) {
                TextField(LS("rules.newId"), text: $newRuleId, prompt: Text("my-custom"))
                HStack {
                    Button(LS("rules.chooseFile")) { chooseFile() }
                    if !newRuleContent.isEmpty {
                        Text(LS("rules.charsLoaded", newRuleContent.count))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                Button(LS("rules.add")) { Task { await add() } }
                    .disabled(newRuleId.isEmpty || newRuleContent.isEmpty)
            }

            Section(LS("rules.section.bind")) {
                TextField(LS("rules.bindFamily"), text: $bindFamily, prompt: Text("wan2.2-ti2v-5b"))
                TextField(LS("rules.bindModelId"), text: $bindModelId, prompt: Text("hf_repo:ab12…"))
                Picker(LS("rules.bindRule"), selection: $bindRule) {
                    Text("").tag("")
                    ForEach(rules, id: \.self) { Text($0).tag($0) }
                }
                Button(LS("rules.bind")) { Task { await bind() } }
                    .disabled(bindRule.isEmpty || (bindFamily.isEmpty && bindModelId.isEmpty))
            }

            if let statusText { Text(statusText).foregroundStyle(.green) }
            if let errorText { Text(errorText).foregroundStyle(.red) }
        }
        .formStyle(.grouped)
        .task { await load() }
    }

    private func load() async {
        do {
            let result = try await menuModel.client.listPromptRules()
            rules = (result["rules"] as? [String]) ?? []
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }

    private func chooseFile() {
        guard let url = FileSelectionService.chooseFile(prompt: LS("rules.chooseFile"), allowedTypes: ["txt"]),
              let content = try? String(contentsOf: url, encoding: .utf8) else { return }
        newRuleContent = content
        if newRuleId.isEmpty { newRuleId = url.deletingPathExtension().lastPathComponent }
    }

    private func add() async {
        do {
            _ = try await menuModel.client.addPromptRule(ruleId: newRuleId, content: newRuleContent)
            newRuleId = ""; newRuleContent = ""
            statusText = LS("rules.added")
            errorText = nil
            await load()
        } catch {
            errorText = error.localizedDescription
        }
    }

    private func delete(_ ruleId: String) async {
        do {
            _ = try await menuModel.client.deletePromptRule(ruleId: ruleId)
            await load()
        } catch {
            errorText = error.localizedDescription
        }
    }

    private func bind() async {
        var match: JSONObject = [:]
        if !bindModelId.isEmpty { match["model_id"] = bindModelId }
        else if !bindFamily.isEmpty { match["family"] = bindFamily }
        do {
            _ = try await menuModel.client.bindPromptRule(match: match, ruleId: bindRule)
            statusText = LS("rules.bound")
            errorText = nil
        } catch {
            errorText = error.localizedDescription
        }
    }
}

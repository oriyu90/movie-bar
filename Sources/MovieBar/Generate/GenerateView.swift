import SwiftUI

/// 生成画面 (design doc §13.3): mode, prompt (+rewrite), negative, resolution
/// presets, frame count (4n+1 only), steps, guidance, seed, output path.
/// Shows estimated memory before submit; over-budget submissions queue rather
/// than being rejected outright (handled server-side by `admit()`).
struct GenerateView: View {
    @EnvironmentObject var menuModel: MenuBarViewModel
    @StateObject private var vm = GenerateViewModel()

    var body: some View {
        Form {
            Section(LS("generate.section.basics")) {
                Picker(LS("generate.mode"), selection: $vm.mode) {
                    Text(LS("generate.mode.t2v")).tag("t2v")
                    Text(LS("generate.mode.i2v")).tag("i2v")
                }
                Picker(LS("generate.model"), selection: $vm.modelId) {
                    Text(LS("generate.model.none")).tag("")
                    ForEach(menuModel.models.indices, id: \.self) { i in
                        let m = menuModel.models[i]
                        let id = (m["model_id"] as? String) ?? ""
                        Text((m["display_name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? id).tag(id)
                    }
                }
                if vm.mode == "i2v" {
                    HStack {
                        TextField(LS("generate.imagePath"), text: $vm.imagePath)
                        Button(LS("generate.browse")) {
                            if let url = FileSelectionService.chooseFile(prompt: LS("generate.browse")) {
                                vm.imagePath = url.path
                            }
                        }
                    }
                }
            }

            Section(LS("generate.section.prompt")) {
                TextEditor(text: $vm.prompt).frame(minHeight: 70)
                HStack {
                    Button(LS("generate.rewrite")) { Task { await vm.requestRewrite() } }
                        .disabled(vm.prompt.isEmpty || vm.rewriteInFlight)
                    if vm.rewriteInFlight { ProgressView().controlSize(.small) }
                }
                if let rewriteError = vm.rewriteError {
                    Text(rewriteError).foregroundStyle(.orange).font(.caption)
                }
                TextField(LS("generate.negativePrompt"), text: $vm.negativePrompt)
            }

            Section(LS("generate.section.params")) {
                Picker(LS("generate.resolution"), selection: $vm.resolution) {
                    ForEach(resolutionPresets) { preset in
                        Text(preset.label).tag(preset)
                    }
                }
                Stepper(value: $vm.numFrames, in: 5...241, step: 4) {
                    HStack {
                        Text(LS("generate.frames"))
                        Text("\(vm.numFrames)")
                        if !vm.framesHint.isEmpty {
                            Text(vm.framesHint).foregroundStyle(.red).font(.caption)
                        }
                    }
                }
                Stepper(value: $vm.steps, in: 1...100) {
                    Text("\(LS("generate.steps")): \(vm.steps)")
                }
                HStack {
                    Text(LS("generate.guidance"))
                    Slider(value: $vm.guidanceValue, in: 0...20, step: 0.5)
                    Text(String(format: "%.1f", vm.guidanceValue)).monospacedDigit()
                }
                TextField(LS("generate.seed"), value: $vm.seed, formatter: NumberFormatter())
                TextField(LS("generate.outputPath"), text: $vm.outputPath)
            }

            Section(LS("generate.section.estimate")) {
                HStack {
                    Text(LS("generate.estimatedMemory"))
                    Spacer()
                    if vm.isEstimating {
                        ProgressView().controlSize(.small)
                    } else {
                        Text(ByteFormatting.humanReadable(vm.estimatedBytes))
                    }
                }
                if let over = overBudgetHint {
                    Text(over).foregroundStyle(.orange).font(.caption)
                }
            }

            if let submitError = vm.submitError {
                Text(submitError).foregroundStyle(.red)
            }
            if let jobId = vm.lastJobId {
                Text(LS("generate.submitted") + ": \(jobId) (\(vm.lastQueueStatus ?? ""))")
                    .foregroundStyle(.secondary)
            }

            Button(LS("generate.submit")) { Task { await vm.submit() } }
                .keyboardShortcut(.return, modifiers: [.command])
                .disabled(vm.isSubmitting || vm.modelId.isEmpty || vm.prompt.isEmpty)
        }
        .formStyle(.grouped)
        .sheet(isPresented: $vm.rewriteSheetShown) {
            PromptRewriteSheet(
                original: vm.prompt,
                originalNegative: vm.negativePrompt,
                suggestion: vm.rewriteSuggestion,
                onAccept: vm.acceptRewrite,
                onDiscard: vm.discardRewrite
            )
        }
        .onAppear { Task { await menuModel.refreshCatalogs() } }
        .onChange(of: vm.modelId) { Task { await vm.refreshEstimate() } }
        .onChange(of: vm.resolution) { Task { await vm.refreshEstimate() } }
        .onChange(of: vm.numFrames) { Task { await vm.refreshEstimate() } }
        .onChange(of: vm.steps) { Task { await vm.refreshEstimate() } }
    }

    private var overBudgetHint: String? {
        guard let estimatedBytes = vm.estimatedBytes,
              let totalBudget = (menuModel.memory["budget"] as? JSONObject)?["totalBudgetBytes"] as? NSNumber
        else { return nil }
        return estimatedBytes > totalBudget.int64Value ? LS("generate.willQueueHint") : nil
    }
}

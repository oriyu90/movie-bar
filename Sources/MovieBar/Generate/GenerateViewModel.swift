import Foundation
import SwiftUI

/// Resolution presets shown in the Generate screen (design doc §13.3: "解像度プリセット
/// （モデル制約で選択肢を制限）"). v1.0 does not yet fetch per-model constraints from
/// the Coordinator, so this is the Wan2.2/LTX-2 common set from §3 — any future
/// per-model filtering plugs in here without changing the view.
struct ResolutionPreset: Identifiable, Hashable {
    let id = UUID()
    let label: String
    let width: Int
    let height: Int
}

let resolutionPresets: [ResolutionPreset] = [
    ResolutionPreset(label: "832×480", width: 832, height: 480),
    ResolutionPreset(label: "1280×704", width: 1280, height: 704),
    ResolutionPreset(label: "1280×720", width: 1280, height: 720),
]

@MainActor
final class GenerateViewModel: ObservableObject {
    @Published var mode: String = "t2v" // t2v | i2v | a2v
    @Published var prompt: String = ""
    @Published var negativePrompt: String = ""
    @Published var modelId: String = ""
    @Published var imagePath: String = ""
    @Published var resolution: ResolutionPreset = resolutionPresets[1]
    @Published var numFrames: Int = 81
    @Published var fps: Int = 24
    @Published var steps: Int = 40
    @Published var guidanceValue: Double = 5.0
    @Published var shift: Double = 5.0
    @Published var seed: Int = -1
    @Published var outputPath: String = ""

    @Published var estimatedBytes: Int64?
    @Published var estimateBasis: String?
    @Published var isEstimating = false
    @Published var isSubmitting = false
    @Published var submitError: String?
    @Published var lastJobId: String?
    @Published var lastQueueStatus: String?

    @Published var rewriteSheetShown = false
    @Published var rewriteSuggestion: (prompt: String, negativePrompt: String?, notes: String?)?
    @Published var rewriteInFlight = false
    @Published var rewriteError: String?

    private let client = CoordinatorClient.shared

    var framesHint: String {
        (numFrames - 1) % 4 == 0 ? "" : LS("generate.frames.invalidHint")
    }

    func params() -> JSONObject {
        [
            "mode": mode,
            "prompt": prompt,
            "negative_prompt": negativePrompt.isEmpty ? NSNull() : negativePrompt,
            "image_path": imagePath.isEmpty ? NSNull() : imagePath,
            "width": resolution.width,
            "height": resolution.height,
            "num_frames": numFrames,
            "fps": fps,
            "steps": steps,
            "guidance": ["kind": "single", "value": guidanceValue],
            "shift": shift,
            "seed": seed,
            "output_path": outputPath.isEmpty ? NSNull() : outputPath,
        ]
    }

    func refreshEstimate() async {
        guard !modelId.isEmpty else { estimatedBytes = nil; return }
        isEstimating = true
        defer { isEstimating = false }
        do {
            let result = try await client.memoryEstimate(
                modelId: modelId, width: resolution.width, height: resolution.height,
                numFrames: numFrames, steps: steps
            )
            estimatedBytes = (result["estimated_bytes"] as? NSNumber)?.int64Value
            estimateBasis = result["basis"] as? String
        } catch {
            estimatedBytes = nil
            estimateBasis = nil
        }
    }

    func submit() async {
        guard !modelId.isEmpty else {
            submitError = LS("generate.error.noModel")
            return
        }
        isSubmitting = true
        submitError = nil
        defer { isSubmitting = false }
        do {
            let result = try await client.generate(modelId: modelId, params: params())
            lastJobId = result["job_id"] as? String
            lastQueueStatus = result["state"] as? String
        } catch {
            submitError = error.localizedDescription
        }
    }

    func requestRewrite() async {
        guard !prompt.isEmpty else { return }
        rewriteInFlight = true
        rewriteError = nil
        defer { rewriteInFlight = false }
        do {
            let context: JSONObject = [
                "mode": mode, "width": resolution.width, "height": resolution.height,
                "num_frames": numFrames, "fps": fps,
            ]
            let result = try await client.promptRewrite(
                prompt: prompt,
                negativePrompt: negativePrompt.isEmpty ? nil : negativePrompt,
                modelId: modelId.isEmpty ? nil : modelId,
                context: context
            )
            if let warning = result["warning"] as? String, !warning.isEmpty {
                rewriteError = warning
            }
            rewriteSuggestion = (
                prompt: result["prompt"] as? String ?? prompt,
                negativePrompt: result["negative_prompt"] as? String,
                notes: result["notes"] as? String
            )
            rewriteSheetShown = true
        } catch {
            rewriteError = error.localizedDescription
        }
    }

    func acceptRewrite() {
        guard let suggestion = rewriteSuggestion else { return }
        prompt = suggestion.prompt
        if let np = suggestion.negativePrompt { negativePrompt = np }
        rewriteSheetShown = false
    }

    func discardRewrite() {
        rewriteSheetShown = false
    }
}

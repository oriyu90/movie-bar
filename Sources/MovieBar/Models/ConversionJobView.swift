import SwiftUI

/// 変換ジョブ画面 (design doc §13.3, §8.5 PyTorch→MLX 変換).
/// `POST /api/v1/models/{id}/convert` is not implemented in this backend build
/// (see `HANDOFF.md` §4, "未着手タスク") — the CLI equivalent
/// (`moviebarctl model convert`) has no working target either. Rather than
/// wire a button to a 404, this stays an honest placeholder until the endpoint
/// lands; use `python -m mlx_video.models.wan_2.convert` directly until then
/// (design doc §3, as done in Phase 0).
struct ConversionJobView: View {
    var body: some View {
        VStack(spacing: 12) {
            Image(systemName: "arrow.triangle.2.circlepath.circle")
                .font(.largeTitle)
                .foregroundStyle(.secondary)
            Text(LS("conversion.notAvailable"))
                .multilineTextAlignment(.center)
                .foregroundStyle(.secondary)
                .frame(maxWidth: 360)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .padding()
    }
}

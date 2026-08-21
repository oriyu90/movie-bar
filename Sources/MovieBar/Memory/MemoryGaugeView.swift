import SwiftUI

/// メモリ使用率ゲージ (design doc §13.2 の `████████░░ 31.4 / 45.0 GB` 相当)。
/// ★ 色だけに依存せず数値を併記する。
struct MemoryGaugeView: View {
    let usedBytes: Int64
    let totalBytes: Int64

    private var ratio: Double {
        guard totalBytes > 0 else { return 0 }
        return min(Double(usedBytes) / Double(totalBytes), 1.0)
    }

    private var tint: Color {
        if ratio >= 0.95 { return .red }
        if ratio >= 0.85 { return .orange }
        return .accentColor
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            ProgressView(value: ratio).tint(tint)
            Text("\(ByteFormatting.humanReadable(usedBytes)) / \(ByteFormatting.humanReadable(totalBytes))")
                .font(.caption)
                .monospacedDigit()
        }
    }
}

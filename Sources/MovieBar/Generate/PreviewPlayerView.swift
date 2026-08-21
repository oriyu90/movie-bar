import AVKit
import SwiftUI

/// Inline mp4 preview for a finished job's output (design doc §13.3 キュー画面).
struct PreviewPlayerView: View {
    let outputPath: String
    @State private var player: AVPlayer?

    var body: some View {
        Group {
            if let player {
                VideoPlayer(player: player)
            } else {
                ContentUnavailableView(LS("preview.unavailable"), systemImage: "video.slash")
            }
        }
        .onAppear {
            guard !outputPath.isEmpty else { return }
            player = AVPlayer(url: URL(fileURLWithPath: outputPath))
        }
        .onDisappear { player?.pause() }
    }
}

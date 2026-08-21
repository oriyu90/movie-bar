import AppKit
import Foundation

/// Wraps `NSOpenPanel` and persists security-scoped bookmarks so folder access
/// (custom model folders, manifest files) survives relaunches under a future
/// App Sandbox (design doc §19.4 item 7).
enum FileSelectionService {
    static func chooseFolder(prompt: String) -> URL? {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.prompt = prompt
        guard panel.runModal() == .OK, let url = panel.url else { return nil }
        storeBookmark(for: url)
        return url
    }

    static func chooseFile(prompt: String, allowedTypes: [String] = []) -> URL? {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.canChooseFiles = true
        panel.allowsMultipleSelection = false
        panel.prompt = prompt
        if !allowedTypes.isEmpty {
            panel.allowedContentTypes = allowedTypes.compactMap { .init(filenameExtension: $0) }
        }
        guard panel.runModal() == .OK, let url = panel.url else { return nil }
        storeBookmark(for: url)
        return url
    }

    private static func bookmarksKey(for url: URL) -> String {
        "bookmark:\(url.path)"
    }

    static func storeBookmark(for url: URL) {
        guard let data = try? url.bookmarkData(options: .withSecurityScope) else { return }
        UserDefaults.standard.set(data, forKey: bookmarksKey(for: url))
    }

    /// Resolves a previously-chosen folder, re-establishing the security scope.
    /// Caller is responsible for calling `stopAccessingSecurityScopedResource()`.
    static func resolveBookmark(path: String) -> URL? {
        let url = URL(fileURLWithPath: path)
        guard let data = UserDefaults.standard.data(forKey: bookmarksKey(for: url)) else { return nil }
        var isStale = false
        guard let resolved = try? URL(
            resolvingBookmarkData: data, options: .withSecurityScope,
            relativeTo: nil, bookmarkDataIsStale: &isStale
        ) else { return nil }
        _ = resolved.startAccessingSecurityScopedResource()
        return resolved
    }
}

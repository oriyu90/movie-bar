import AppKit
import SwiftUI

/// Menu content (design doc §13.2). Each row opens the matching screen window;
/// heavy logic stays in the view models / Coordinator, this is just navigation.
struct MenuBarView: View {
    @EnvironmentObject var model: MenuBarViewModel
    @Environment(\.openWindow) private var openWindow

    var body: some View {
        StatusHeader().environmentObject(model)

        Divider()

        Button(LS("menu.generate")) { openWindow(id: "generate") }
            .keyboardShortcut("n")
        Button(queueLabel) { openWindow(id: "queue") }
            .keyboardShortcut("q")
        Button(LS("menu.openOutputs")) { openOutputsFolder() }
            .keyboardShortcut("o")

        Divider()

        Menu(LS("menu.models")) {
            ForEach(model.models.indices, id: \.self) { i in
                let m = model.models[i]
                Text(displayName(m))
            }
            if model.models.isEmpty {
                Text(LS("menu.models.empty"))
            }
            Divider()
            Button(LS("menu.models.manage")) { openWindow(id: "models") }
        }
        .onAppear { Task { await model.refreshCatalogs() } }

        Menu(LS("menu.runtimes")) {
            ForEach(model.runtimes.indices, id: \.self) { i in
                let r = model.runtimes[i]
                Text((r["display_name"] as? String) ?? (r["id"] as? String) ?? "?")
            }
            if model.runtimes.isEmpty {
                Text(LS("menu.runtimes.empty"))
            }
            Divider()
            Button(LS("menu.runtimes.manage")) { openWindow(id: "runtimes") }
        }

        Divider()

        Button(LS("menu.promptRules")) { openWindow(id: "rules") }
        Button(LS("menu.memory")) { openWindow(id: "memory") }

        Divider()

        SettingsLink {
            Text(LS("menu.settings"))
        }
        .keyboardShortcut(",")

        Button(LS("menu.copyDiagnostics")) {
            Task { await copyDiagnostics() }
        }

        Divider()

        Button(LS("menu.quit")) {
            NSApplication.shared.terminate(nil)
        }
        .keyboardShortcut("q", modifiers: [.command, .shift])
    }

    private var queueLabel: String {
        let count = model.jobs.filter { ["queued", "admitted"].contains($0["state"] as? String ?? "") }.count
        return count > 0 ? "\(LS("menu.queue")) (\(count))" : LS("menu.queue")
    }

    private func displayName(_ m: JSONObject) -> String {
        (m["display_name"] as? String).flatMap { $0.isEmpty ? nil : $0 }
            ?? (m["model_id"] as? String) ?? "?"
    }

    private func openOutputsFolder() {
        let dir = (try? FileManager.default.url(for: .moviesDirectory, in: .userDomainMask, appropriateFor: nil, create: false))?
            .appendingPathComponent("MovieBar")
        if let dir { NSWorkspace.shared.open(dir) }
    }

    private func copyDiagnostics() async {
        guard let diagnostics = try? await model.client.diagnostics(),
              let data = try? JSONSerialization.data(withJSONObject: diagnostics, options: [.prettyPrinted, .sortedKeys]),
              let text = String(data: data, encoding: .utf8) else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(text, forType: .string)
    }
}

private struct StatusHeader: View {
    @EnvironmentObject var model: MenuBarViewModel

    var body: some View {
        HStack {
            Image(systemName: model.state.symbolName)
            Text(statusText)
        }
    }

    private var statusText: String {
        switch model.state {
        case .stopped: return LS("menubar.state.stopped")
        case .starting: return LS("menubar.state.starting")
        case .idle: return LS("menubar.state.idle")
        case .loading(let m): return "\(LS("menubar.state.loading")) \(m)"
        case .loaded(let m): return "\(LS("menubar.state.loaded")) \(m)"
        case .generating: return LS("menubar.state.generating")
        case .queued(let count): return LS("menubar.state.queued", count)
        case .memoryPressure: return LS("menubar.state.memoryPressure")
        case .error(let message): return "\(LS("menubar.state.error")): \(message)"
        }
    }
}

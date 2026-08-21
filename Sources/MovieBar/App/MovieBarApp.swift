import SwiftUI

@main
struct MovieBarApp: App {
    @StateObject private var menuBarModel = MenuBarViewModel()

    var body: some Scene {
        MenuBarExtra {
            MenuBarView()
                .environmentObject(menuBarModel)
        } label: {
            MenuBarLabel()
                .environmentObject(menuBarModel)
        }
        .menuBarExtraStyle(.menu)

        Settings {
            MovieBarSettingsView()
                .environmentObject(menuBarModel)
                .frame(minWidth: 520, minHeight: 420)
        }

        Window(LS("window.generate"), id: "generate") {
            GenerateView()
                .environmentObject(menuBarModel)
                .frame(minWidth: 480, minHeight: 560)
        }

        Window(LS("window.queue"), id: "queue") {
            QueueView()
                .environmentObject(menuBarModel)
                .frame(minWidth: 480, minHeight: 420)
        }

        Window(LS("window.models"), id: "models") {
            ModelCatalogView()
                .environmentObject(menuBarModel)
                .frame(minWidth: 560, minHeight: 420)
        }

        Window(LS("window.runtimes"), id: "runtimes") {
            RuntimeManagerView()
                .environmentObject(menuBarModel)
                .frame(minWidth: 560, minHeight: 420)
        }

        Window(LS("window.memory"), id: "memory") {
            MemoryBudgetView()
                .environmentObject(menuBarModel)
                .frame(minWidth: 460, minHeight: 420)
        }

        Window(LS("window.rules"), id: "rules") {
            RuleBookManagerView()
                .environmentObject(menuBarModel)
                .frame(minWidth: 520, minHeight: 420)
        }
    }
}

/// Menu-bar icon + short status text (design doc §13.1). ★ Never relies on color
/// alone — every state pairs a distinct SF Symbol with text, for accessibility.
struct MenuBarLabel: View {
    @EnvironmentObject var model: MenuBarViewModel

    var body: some View {
        Label(model.state.shortLabel, systemImage: model.state.symbolName)
            .labelStyle(.iconOnly)
    }
}

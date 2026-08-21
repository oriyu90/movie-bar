import SwiftUI

/// 設定画面 (design doc §13.3): 一般・API・拡張（プロンプト書き換え）・セキュリティ・ログ・言語。
/// ★ Secrets never round-trip through `config.json` as plaintext (§19.3) — API keys
/// are written to Keychain locally and only a `keychain:<service>` reference is
/// sent to the Coordinator.
struct MovieBarSettingsView: View {
    @EnvironmentObject var menuModel: MenuBarViewModel

    @State private var launchAtLogin = false
    @State private var keepServiceOnGuiQuit = true
    @State private var guiLanguage = "auto"
    @State private var outputDir = "~/Movies/MovieBar"

    @State private var apiEnabled = true
    @State private var apiBind = "127.0.0.1"
    @State private var apiPort = "11470"
    @State private var apiKeyInput = ""

    @State private var rewriterEnabled = false
    @State private var rewriterBaseUrl = "http://127.0.0.1:11435/v1"
    @State private var rewriterModel = ""
    @State private var rewriterApiKeyInput = ""
    @State private var rewriterMode = "suggest"
    @State private var rewriterFailurePolicy = "passthrough"
    @State private var providerTestResult: String?

    @State private var allowRemoteImageUrls = false
    @State private var allowDirectUrlModels = false

    @State private var loggingLevel = "info"
    @State private var redactPrompts = false

    @State private var restartRequired = false
    @State private var saveError: String?
    @State private var loaded = false
    /// Full settings object as last fetched from the Coordinator. `PUT /settings`
    /// shallow-merges top-level keys only (`Coordinator/moviebar/api/management.py`),
    /// so any nested field this view has no control for (e.g. `provider.timeoutSec`)
    /// must be echoed back from here rather than silently reset to its default.
    @State private var settingsSnapshot: JSONObject = [:]

    private static let apiKeyService = "com.yukiorita.MovieBar.api"
    private static let rewriterKeyService = "com.yukiorita.MovieBar.rewriter"

    var body: some View {
        TabView {
            generalTab.tabItem { Text(LS("settings.tab.general")) }
            apiTab.tabItem { Text(LS("settings.tab.api")) }
            rewriterTab.tabItem { Text(LS("settings.tab.extensions")) }
            securityTab.tabItem { Text(LS("settings.tab.security")) }
            loggingTab.tabItem { Text(LS("settings.tab.logging")) }
        }
        .padding(20)
        .task {
            guard !loaded else { return }
            await load()
            loaded = true
        }
        .safeAreaInset(edge: .bottom) {
            VStack(spacing: 4) {
                if restartRequired { Text(LS("settings.restartRequired")).foregroundStyle(.orange) }
                if let saveError { Text(saveError).foregroundStyle(.red) }
                Button(LS("settings.save")) { Task { await save() } }
                    .keyboardShortcut("s", modifiers: .command)
            }
            .padding(.top, 8)
        }
    }

    private var generalTab: some View {
        Form {
            Toggle(LS("settings.launchAtLogin"), isOn: $launchAtLogin)
            Toggle(LS("settings.keepServiceOnGuiQuit"), isOn: $keepServiceOnGuiQuit)
            Picker(LS("settings.language"), selection: $guiLanguage) {
                Text(LS("settings.language.auto")).tag("auto")
                Text(LS("settings.language.ja")).tag("ja")
                Text(LS("settings.language.en")).tag("en")
            }
            HStack {
                TextField(LS("settings.outputDir"), text: $outputDir)
                Button(LS("settings.browse")) {
                    if let url = FileSelectionService.chooseFolder(prompt: LS("settings.browse")) {
                        outputDir = url.path
                    }
                }
            }
        }
        .formStyle(.grouped)
    }

    private var apiTab: some View {
        Form {
            Toggle(LS("settings.api.enabled"), isOn: $apiEnabled)
            TextField(LS("settings.api.bind"), text: $apiBind)
            TextField(LS("settings.api.port"), text: $apiPort)
            SecureField(LS("settings.api.apiKey"), text: $apiKeyInput, prompt: Text(LS("settings.api.apiKeyPlaceholder")))
            Text(LS("settings.api.publicNote")).font(.caption).foregroundStyle(.secondary)
        }
        .formStyle(.grouped)
    }

    private var rewriterTab: some View {
        Form {
            Toggle(LS("settings.rewriter.enabled"), isOn: $rewriterEnabled)
            TextField(LS("settings.rewriter.baseUrl"), text: $rewriterBaseUrl)
            TextField(LS("settings.rewriter.model"), text: $rewriterModel)
            SecureField(LS("settings.rewriter.apiKey"), text: $rewriterApiKeyInput, prompt: Text(LS("settings.api.apiKeyPlaceholder")))
            Picker(LS("settings.rewriter.mode"), selection: $rewriterMode) {
                Text(LS("settings.rewriter.mode.suggest")).tag("suggest")
                Text(LS("settings.rewriter.mode.auto")).tag("auto")
            }
            Picker(LS("settings.rewriter.failurePolicy"), selection: $rewriterFailurePolicy) {
                Text(LS("settings.rewriter.failurePolicy.passthrough")).tag("passthrough")
                Text(LS("settings.rewriter.failurePolicy.block")).tag("block")
            }
            HStack {
                Button(LS("settings.rewriter.test")) { Task { await testProvider() } }
                if let providerTestResult { Text(providerTestResult).font(.caption) }
            }
            if !rewriterBaseUrl.lowercased().contains("localhost") && !rewriterBaseUrl.contains("127.0.0.1") {
                Text(LS("settings.rewriter.remoteWarning")).font(.caption).foregroundStyle(.orange)
            }
        }
        .formStyle(.grouped)
    }

    private var securityTab: some View {
        Form {
            Toggle(LS("settings.security.allowRemoteImageUrls"), isOn: $allowRemoteImageUrls)
            Toggle(LS("settings.security.allowDirectUrlModels"), isOn: $allowDirectUrlModels)
        }
        .formStyle(.grouped)
    }

    private var loggingTab: some View {
        Form {
            Picker(LS("settings.logging.level"), selection: $loggingLevel) {
                Text("debug").tag("debug")
                Text("info").tag("info")
                Text("warning").tag("warning")
                Text("error").tag("error")
            }
            Toggle(LS("settings.logging.redactPrompts"), isOn: $redactPrompts)
        }
        .formStyle(.grouped)
    }

    private func load() async {
        do {
            let settings = try await menuModel.client.getSettings()
            settingsSnapshot = settings
            if let general = settings["general"] as? JSONObject {
                launchAtLogin = (general["launchAtLogin"] as? Bool) ?? false
                keepServiceOnGuiQuit = (general["keepServiceOnGuiQuit"] as? Bool) ?? true
                guiLanguage = (general["guiLanguage"] as? String) ?? "auto"
                outputDir = (general["outputDir"] as? String) ?? outputDir
            }
            if let api = settings["api"] as? JSONObject {
                apiEnabled = (api["enabled"] as? Bool) ?? true
                apiBind = (api["bind"] as? String) ?? apiBind
                apiPort = String((api["port"] as? NSNumber)?.intValue ?? 11470)
            }
            if let extensions = settings["extensions"] as? JSONObject,
               let rewriter = extensions["promptRewriter"] as? JSONObject {
                rewriterEnabled = (rewriter["enabled"] as? Bool) ?? false
                rewriterMode = (rewriter["mode"] as? String) ?? "suggest"
                rewriterFailurePolicy = (rewriter["failurePolicy"] as? String) ?? "passthrough"
                if let provider = rewriter["provider"] as? JSONObject {
                    rewriterBaseUrl = (provider["baseUrl"] as? String) ?? rewriterBaseUrl
                    rewriterModel = (provider["model"] as? String) ?? ""
                }
            }
            if let security = settings["security"] as? JSONObject {
                allowRemoteImageUrls = (security["allowRemoteImageUrls"] as? Bool) ?? false
                allowDirectUrlModels = (security["allowDirectUrlModels"] as? Bool) ?? false
            }
            if let logging = settings["logging"] as? JSONObject {
                loggingLevel = (logging["level"] as? String) ?? "info"
                redactPrompts = (logging["redactPrompts"] as? Bool) ?? false
            }
            saveError = nil
        } catch {
            saveError = error.localizedDescription
        }
    }

    private func testProvider() async {
        do {
            let result = try await menuModel.client.testPromptProvider()
            providerTestResult = ((result["ok"] as? Bool) ?? false) ? LS("settings.rewriter.test.ok") : LS("settings.rewriter.test.failed")
        } catch {
            providerTestResult = error.localizedDescription
        }
    }

    private func save() async {
        if !apiKeyInput.isEmpty {
            KeychainService.set(service: Self.apiKeyService, value: apiKeyInput)
            apiKeyInput = ""
        }
        if !rewriterApiKeyInput.isEmpty {
            KeychainService.set(service: Self.rewriterKeyService, value: rewriterApiKeyInput)
            rewriterApiKeyInput = ""
        }

        var body = settingsSnapshot

        var general = (body["general"] as? JSONObject) ?? [:]
        general["launchAtLogin"] = launchAtLogin
        general["keepServiceOnGuiQuit"] = keepServiceOnGuiQuit
        general["guiLanguage"] = guiLanguage
        general["outputDir"] = outputDir
        body["general"] = general

        var api = (body["api"] as? JSONObject) ?? [:]
        api["enabled"] = apiEnabled
        api["bind"] = apiBind
        api["port"] = Int(apiPort) ?? 11470
        if let ref = KeychainService.get(service: Self.apiKeyService).map({ _ in KeychainService.makeRef(service: Self.apiKeyService) }) {
            api["apiKeyRef"] = ref
        }
        body["api"] = api

        var extensions = (body["extensions"] as? JSONObject) ?? [:]
        var rewriter = (extensions["promptRewriter"] as? JSONObject) ?? [:]
        rewriter["enabled"] = rewriterEnabled
        rewriter["mode"] = rewriterMode
        rewriter["failurePolicy"] = rewriterFailurePolicy
        var provider = (rewriter["provider"] as? JSONObject) ?? [:]
        provider["baseUrl"] = rewriterBaseUrl
        provider["model"] = rewriterModel
        if let ref = KeychainService.get(service: Self.rewriterKeyService).map({ _ in KeychainService.makeRef(service: Self.rewriterKeyService) }) {
            provider["apiKeyRef"] = ref
        }
        rewriter["provider"] = provider
        extensions["promptRewriter"] = rewriter
        body["extensions"] = extensions

        var security = (body["security"] as? JSONObject) ?? [:]
        security["allowRemoteImageUrls"] = allowRemoteImageUrls
        security["allowDirectUrlModels"] = allowDirectUrlModels
        body["security"] = security

        var logging = (body["logging"] as? JSONObject) ?? [:]
        logging["level"] = loggingLevel
        logging["redactPrompts"] = redactPrompts
        body["logging"] = logging

        do {
            let result = try await menuModel.client.putSettings(body)
            restartRequired = (result["restart_required"] as? Bool) ?? false
            saveError = nil
        } catch {
            saveError = error.localizedDescription
        }
    }
}

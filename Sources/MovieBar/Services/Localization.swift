import Foundation

/// ★ MUST: `Text("キー")` alone only ever looks in `Bundle.main`, which for an SPM
/// executable target does not carry the .lproj bundles the way an .app target does.
/// This mirrors the MLXBar pitfall recorded in the design doc §13.4: always resolve
/// strings through `LS()`, which explicitly targets `Bundle.module`.
enum Localization {
    /// Overridable for tests / `general.guiLanguage` != "auto".
    static var languageOverride: String?

    private static func bundle() -> Bundle {
        if let override = languageOverride,
           let path = Bundle.module.path(forResource: override, ofType: "lproj"),
           let overrideBundle = Bundle(path: path) {
            return overrideBundle
        }
        return Bundle.module
    }

    static func string(_ key: String, comment: String = "") -> String {
        NSLocalizedString(key, tableName: nil, bundle: bundle(), value: key, comment: comment)
    }

    static func string(_ key: String, _ args: CVarArg...) -> String {
        String(format: string(key), arguments: args)
    }
}

/// Short-hand matching the design doc's `LS()` naming (§13.4, §21).
func LS(_ key: String) -> String {
    Localization.string(key)
}

func LS(_ key: String, _ args: CVarArg...) -> String {
    String(format: Localization.string(key), arguments: args)
}

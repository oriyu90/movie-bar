import Foundation

/// Byte-size formatting/parsing helpers shared by the memory and model-size UI (design doc §13.3).
enum ByteFormatting {
    private static let gib: Double = 1024 * 1024 * 1024
    private static let mib: Double = 1024 * 1024

    /// e.g. 25_769_803_776 -> "24.0 GiB"
    static func humanReadable(_ bytes: Int64?) -> String {
        guard let bytes else { return "—" }
        if bytes <= 0 { return "0 GiB" }
        let value = Double(bytes)
        if value >= gib {
            return String(format: "%.1f GiB", value / gib)
        }
        return String(format: "%.0f MiB", value / mib)
    }

    static func humanReadable(_ bytes: Int?) -> String {
        humanReadable(bytes.map { Int64($0) })
    }

    /// Parses "24GiB" / "24 GB" / "512MiB" / a bare byte count into bytes.
    /// Accepts the same units as `moviebarctl` (design doc §15): GiB / GB / MiB / raw bytes.
    static func parseBytes(_ text: String) -> Int64? {
        let trimmed = text.trimmingCharacters(in: .whitespaces)
        guard !trimmed.isEmpty else { return nil }
        let upper = trimmed.uppercased()
        let unitMultipliers: [(String, Double)] = [
            ("GIB", gib), ("GB", 1_000_000_000),
            ("MIB", mib), ("MB", 1_000_000),
            ("B", 1),
        ]
        for (unit, multiplier) in unitMultipliers {
            if upper.hasSuffix(unit) {
                let numberPart = String(upper.dropLast(unit.count)).trimmingCharacters(in: .whitespaces)
                guard let number = Double(numberPart) else { continue }
                return Int64(number * multiplier)
            }
        }
        return Int64(trimmed)
    }
}

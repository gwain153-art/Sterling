import Foundation

/// Where Sterling is. It's typed once, and can be changed later in the iPhone's Settings. A copy of the app made for one
/// house can have it inside already (see ios/README.md); the one in the public repo never does.
enum Address {
    private static let key = "address"      // also the name in Settings.bundle

    static var saved: URL? {
        get {
            let typed = read(UserDefaults.standard.string(forKey: key) ?? "")
            return typed ?? read(Bundle.main.object(forInfoDictionaryKey: "SterlingAddress") as? String ?? "")
        }
        set { UserDefaults.standard.set(newValue?.absoluteString, forKey: key) }
    }

    /// "box.local", "192.168.1.20:8000" and "http://192.168.1.20:8000/phone" all do. nil: that isn't an address.
    static func read(_ text: String) -> URL? {
        var t = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty { return nil }
        if !t.contains("://") { t = "http://" + t }
        guard let typed = URLComponents(string: t), let scheme = typed.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = typed.host, !host.isEmpty, !host.contains(" ") else { return nil }
        var c = URLComponents()
        c.scheme = scheme
        c.host = host
        c.port = typed.port ?? (scheme == "http" ? 8000 : nil)
        return c.url
    }

    /// Whether a link goes to Sterling itself. Everything else belongs in Safari.
    static func isSterling(_ url: URL, _ home: URL?) -> Bool {
        guard let home else { return false }
        return url.scheme?.lowercased() == home.scheme && url.host?.lowercased() == home.host?.lowercased() && url.port == home.port
    }
}

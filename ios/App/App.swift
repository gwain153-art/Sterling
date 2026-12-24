// Sterling's phone page as an app of its own. The page still comes from the box, so when Sterling is upgraded this is too.
// All that's here is what a page can't do for itself: find Sterling, say so when it can't, ask "are you sure?", open other
// people's links in Safari, and get going again if iOS stops the page.
import UIKit

@main
final class AppDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication, configurationForConnecting session: UISceneSession,
                     options: UIScene.ConnectionOptions) -> UISceneConfiguration {
        let c = UISceneConfiguration(name: nil, sessionRole: session.role)
        c.delegateClass = SceneDelegate.self
        return c
    }
}

final class SceneDelegate: UIResponder, UIWindowSceneDelegate {
    var window: UIWindow?
    private let page = PageViewController()

    func scene(_ scene: UIScene, willConnectTo session: UISceneSession, options: UIScene.ConnectionOptions) {
        guard let scene = scene as? UIWindowScene else { return }
        let w = UIWindow(windowScene: scene)
        w.overrideUserInterfaceStyle = .dark
        w.backgroundColor = .back
        w.rootViewController = page
        w.makeKeyAndVisible()
        window = w
    }

    func sceneDidBecomeActive(_ scene: UIScene) { page.cameBack() }
}

extension UIColor {
    // The same as look.js: the back, the panels, the words and the quieter words.
    static let back = UIColor(red: 0x12 / 255, green: 0x14 / 255, blue: 0x16 / 255, alpha: 1)
    static let panel = UIColor(red: 0x1C / 255, green: 0x1F / 255, blue: 0x22 / 255, alpha: 1)
    static let words = UIColor(red: 0xEC / 255, green: 0xEA / 255, blue: 0xE4 / 255, alpha: 1)
    static let quiet = UIColor(red: 0x9A / 255, green: 0x9F / 255, blue: 0xA3 / 255, alpha: 1)
}

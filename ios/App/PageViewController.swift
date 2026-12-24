import UIKit
import WebKit

/// The page, over the whole screen, with a plain panel in front of it until there's a page to show.
final class PageViewController: UIViewController, WKNavigationDelegate, WKUIDelegate {
    private let web: WKWebView
    private let panel = PanelView()
    private var opened: URL?                // the address it was last opened at
    private var again: Timer?
    private var stops: [Date] = []          // when iOS has stopped the page

    init() {
        let c = WKWebViewConfiguration()
        c.applicationNameForUserAgent = "SterlingApp"
        c.allowsInlineMediaPlayback = true
        web = WKWebView(frame: .zero, configuration: c)
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) { fatalError("There's no storyboard") }

    override var preferredStatusBarStyle: UIStatusBarStyle { .lightContent }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .back
        web.navigationDelegate = self
        web.uiDelegate = self
        web.isOpaque = false                                    // no white flash before the page is drawn
        web.backgroundColor = .back
        web.underPageBackgroundColor = .back
        web.scrollView.backgroundColor = .back
        web.scrollView.contentInsetAdjustmentBehavior = .never  // the page keeps clear of the notch itself
        web.scrollView.bounces = false
        web.allowsLinkPreview = false
        for v in [web, panel] {
            v.frame = view.bounds
            v.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            view.addSubview(v)
        }
        panel.onAddress = { [weak self] in self?.use($0) }
        panel.onAgain = { [weak self] in self?.open() }
        open()
    }

    /// The app is in front again. If there's no page, try now rather than in a few seconds; if the address was changed in
    /// Settings, go there.
    func cameBack() {
        guard isViewLoaded else { return }
        if panel.isLost || Address.saved != opened { open() }
    }

    private func use(_ text: String) {
        guard let a = Address.read(text) else { return panel.ask(text, wrong: true) }
        Address.saved = a
        open()
    }

    private func open() {
        again?.invalidate()
        opened = Address.saved
        guard let a = opened else { return panel.ask("") }
        panel.look(for: a)
        web.load(URLRequest(url: a.appending(path: "phone"), timeoutInterval: 10))
    }

    /// Say so, and keep trying: the wifi or Tailscale may only just be waking up.
    private func lost(_ why: String) {
        panel.lost(opened, why)
        again?.invalidate()
        again = Timer.scheduledTimer(withTimeInterval: 5, repeats: false) { [weak self] _ in
            Task { @MainActor [weak self] in if self?.panel.isLost == true { self?.open() } }
        }
    }

    // MARK: finding Sterling

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) { panel.found() }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let e = error as NSError
        if e.code == NSURLErrorCancelled || (e.domain == "WebKitErrorDomain" && e.code == 102) { return }   // it was told to stop, not turned away
        lost(e.localizedDescription)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse) async -> WKNavigationResponsePolicy {
        let code = (navigationResponse.response as? HTTPURLResponse)?.statusCode ?? 200
        if navigationResponse.isForMainFrame && code != 200 {
            lost("Something answered, but not with Sterling's page (error \(code)).")
            return .cancel
        }
        return .allow
    }

    /// iOS stops a page that uses too much memory, or one that's been left in the background. Open it again, but not for ever.
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        stops = stops.filter { $0.timeIntervalSinceNow > -60 } + [Date()]
        if stops.count > 4 { stops = []; panel.stopped() } else { open() }
    }

    // MARK: links

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction) async -> WKNavigationActionPolicy {
        guard let url = navigationAction.request.url else { return .cancel }
        if Address.isSterling(url, opened) || url.absoluteString == "about:blank" { return .allow }
        if ["http", "https"].contains(url.scheme?.lowercased()) && navigationAction.navigationType == .linkActivated {
            await UIApplication.shared.open(url)
        }
        return .cancel
    }

    // MARK: "are you sure?" A web view leaves these to the app, and without them every question is answered no.

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo) async -> Bool {
        await question(message, buttons: [("Cancel", .cancel, false), ("OK", .default, true)])
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo) async {
        _ = await question(message, buttons: [("OK", .default, true)])
    }

    private func question(_ message: String, buttons: [(String, UIAlertAction.Style, Bool)]) async -> Bool {
        if presentedViewController != nil { return false }
        return await withCheckedContinuation { answer in
            let a = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            for (name, style, means) in buttons {
                a.addAction(UIAlertAction(title: name, style: style) { _ in answer.resume(returning: means) })
            }
            present(a, animated: true)
        }
    }
}

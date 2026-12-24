import UIKit

/// What's on the screen when there's no page: "where is Sterling?" the first time, and "can't reach it" after that.
final class PanelView: UIView, UITextFieldDelegate {
    var onAddress: (String) -> Void = { _ in }
    var onAgain: () -> Void = {}
    private(set) var isLost = false

    private let title = UILabel(), words = UILabel(), field = UITextField(), wait = UIActivityIndicatorView(style: .medium)
    private lazy var go: UIButton = self.button("", .words, .back, #selector(goTapped))
    private lazy var change: UIButton = self.button("Change the address", .panel, .words, #selector(changeTapped))
    private var at = ""

    init() {
        super.init(frame: .zero)
        backgroundColor = .back
        title.font = .systemFont(ofSize: 30, weight: .medium)
        title.textColor = .words
        words.font = .preferredFont(forTextStyle: .body)
        words.textColor = .quiet
        for l in [title, words] { l.numberOfLines = 0; l.textAlignment = .center }
        field.backgroundColor = .panel
        field.textColor = .words
        field.tintColor = .words
        field.font = .systemFont(ofSize: 19)
        field.textAlignment = .center
        field.layer.cornerRadius = 15
        field.keyboardType = .URL
        field.autocapitalizationType = .none
        field.autocorrectionType = .no
        field.returnKeyType = .go
        field.clearButtonMode = .whileEditing
        field.accessibilityLabel = "Address"
        field.delegate = self
        wait.color = .quiet
        let all = UIStackView(arrangedSubviews: [title, words, field, wait, go, change])
        all.axis = .vertical
        all.spacing = 18
        all.translatesAutoresizingMaskIntoConstraints = false
        addSubview(all)
        let middle = all.centerYAnchor.constraint(equalTo: centerYAnchor, constant: -30)
        middle.priority = .defaultHigh                            // unless the keyboard is in the way
        NSLayoutConstraint.activate([
            middle,
            all.bottomAnchor.constraint(lessThanOrEqualTo: keyboardLayoutGuide.topAnchor, constant: -20),
            all.centerXAnchor.constraint(equalTo: centerXAnchor),
            all.widthAnchor.constraint(equalTo: widthAnchor, constant: -56),
            field.heightAnchor.constraint(equalToConstant: 54), go.heightAnchor.constraint(equalToConstant: 54), change.heightAnchor.constraint(equalToConstant: 54),
        ])
    }

    required init?(coder: NSCoder) { fatalError("There's no storyboard") }

    private func button(_ text: String, _ back: UIColor, _ front: UIColor, _ act: Selector) -> UIButton {
        var c = UIButton.Configuration.filled()
        c.title = text
        c.baseBackgroundColor = back
        c.baseForegroundColor = front
        c.background.cornerRadius = 15
        let b = UIButton(configuration: c)
        b.addTarget(self, action: act, for: .touchUpInside)
        return b
    }

    private func show(_ heading: String, _ text: String, go name: String?, address: Bool = false, change other: Bool = false, waiting: Bool = false) {
        isHidden = false
        title.text = heading
        words.text = text
        words.isHidden = text.isEmpty
        field.isHidden = !address
        go.isHidden = name == nil
        go.configuration?.title = name
        change.isHidden = !other
        waiting ? wait.startAnimating() : wait.stopAnimating()
        if !address { field.resignFirstResponder() }
    }

    func ask(_ text: String, wrong: Bool = false) {
        isLost = false
        field.text = text
        show("Where is Sterling?", wrong ? "That doesn't look like an address. It should be like http://192.168.1.20:8000"
             : "Type the address you open it with in Safari, like http://192.168.1.20:8000", go: "Connect", address: true)
        UIAccessibility.post(notification: .screenChanged, argument: title)
    }

    /// While it's being looked for. If it had just been lost, the words stay as they are: they'd only flicker.
    func look(for address: URL) {
        if isLost || isHidden { return }
        show("Finding Sterling", "", go: nil, waiting: true)
    }

    func found() {
        isLost = false
        isHidden = true
        field.resignFirstResponder()
    }

    func lost(_ address: URL?, _ why: String) {
        at = address?.absoluteString ?? ""
        isLost = true
        show("Can't reach Sterling", "\(why)\n\nIt's meant to be at \(at). If you're out, check that Tailscale is on. It keeps trying by itself.",
             go: "Try now", change: true)
    }

    func stopped() {
        isLost = false
        show("Sterling's page keeps stopping", "The iPhone has closed it several times in the last minute.", go: "Open it again")
    }

    @objc private func goTapped() { field.isHidden ? onAgain() : onAddress(field.text ?? "") }
    @objc private func changeTapped() { ask(at) }
    func textFieldShouldReturn(_ textField: UITextField) -> Bool { goTapped(); return true }
}

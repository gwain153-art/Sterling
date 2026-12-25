// Real taps in a simulated iPhone, against a real Sterling with an invented room and a scripted Claude (core/tests/e2e/look_core.py).
// They run in this order, and carry on from each other: the first one is a phone that has never seen Sterling.
import XCTest

final class SterlingUITests: XCTestCase {
    private let app = XCUIApplication(), here = "127.0.0.1:8014"
    private var page: XCUIElement { app.webViews.firstMatch }
    private var talk: XCUIElement { page.buttons["Talk to Sterling"] }

    override func setUp() { continueAfterFailure = false }

    private func shot(_ name: String) {
        let a = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        a.name = name
        a.lifetime = .keepAlways
        add(a)
    }

    private func type(address: String) {
        let field = app.textFields["Address"]
        XCTAssertTrue(field.waitForExistence(timeout: 15), "there's somewhere to type the address")
        field.tap()
        if let was = field.value as? String, !was.isEmpty { field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: was.count)) }
        field.typeText(address)
    }

    /// Changes the pretend Sterling part-way through: see look_core.py.
    private func poke(_ json: String) {
        var r = URLRequest(url: URL(string: "http://\(here)/p")!)
        r.httpMethod = "POST"
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.httpBody = Data(json.utf8)
        let done = expectation(description: "poked")
        URLSession.shared.dataTask(with: r) { _, _, _ in done.fulfill() }.resume()
        wait(for: [done], timeout: 20)
    }

    private func says(_ words: String, within seconds: TimeInterval = 15) -> Bool {
        app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", words)).firstMatch.waitForExistence(timeout: seconds)
    }

    func test1_theFirstTime() {
        app.launch()
        XCTAssertTrue(says("Where is Sterling?"), "the first time, it asks where Sterling is")
        shot("1 where is it")
        type(address: "http://")
        app.buttons["Connect"].tap()
        XCTAssertTrue(says("doesn't look like an address"), "nonsense is caught")
        type(address: "127.0.0.1:8099")                              // nothing's there
        app.buttons["Connect"].tap()
        XCTAssertTrue(says("Can't reach Sterling", within: 25), "it says when it can't reach it")
        shot("2 can't reach it")
        app.buttons["Change the address"].tap()
        type(address: here + "/phone")
        app.buttons["Connect"].tap()
        let pin = page.textFields["PIN"]
        XCTAssertTrue(pin.waitForExistence(timeout: 30), "the right address brings the page, which asks for the PIN")
        shot("3 the PIN")
        pin.tap()
        pin.typeText("1234")
        page.buttons["Pair"].tap()
        XCTAssertTrue(talk.waitForExistence(timeout: 30), "and then it's in")
        sleep(6)
        shot("4 calm")
    }

    func test2_everyDay() {
        app.launch()
        XCTAssertTrue(talk.waitForExistence(timeout: 30), "it remembers the address and the PIN")
        page.buttons["Dashboard"].tap()
        XCTAssertTrue(page.buttons["Inbox"].waitForExistence(timeout: 10), "one tap shows everything")
        sleep(3)
        shot("5 dashboard")
        page.buttons["Back to the room"].tap()
        talk.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 10), "the talk button brings the keyboard up in the same tap")
        shot("6 typing")
        app.typeText("hello")
        page.buttons["Send"].firstMatch.tap()
        XCTAssertTrue(says("Hello there."), "and it answers")
        sleep(2)
        shot("7 an answer")
    }

    func test3_areYouSure() {
        app.launch()
        XCTAssertTrue(talk.waitForExistence(timeout: 30))
        page.buttons["Dashboard"].tap()
        page.buttons["Memory"].tap()
        XCTAssertTrue(says("Likes his tea strong"), "what it remembers is there")
        for answer in ["Cancel", "OK"] {
            page.buttons["Delete"].firstMatch.tap()
            XCTAssertTrue(app.alerts.firstMatch.waitForExistence(timeout: 10), "deleting asks first")
            if answer == "Cancel" { shot("8 are you sure") }
            app.alerts.buttons[answer].tap()
            sleep(2)
            XCTAssertEqual(says("Likes his tea strong", within: 2), answer == "Cancel", "\(answer) does what it says")
        }
    }

    func test4_awayAndBack() {
        app.launch()
        XCTAssertTrue(talk.waitForExistence(timeout: 30))
        XCUIDevice.shared.press(.home)
        sleep(20)
        app.activate()
        XCTAssertTrue(talk.waitForExistence(timeout: 20), "it's still there when he comes back")
        talk.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 10))
        app.typeText("hello")
        page.buttons["Send"].firstMatch.tap()
        XCTAssertTrue(says("Hello there."), "and it still answers")
        shot("9 back again")
    }

    /// A page that's busy, as it is while it first draws the room, mustn't lose a tap.
    func test5_aBusyPage() {
        poke("[[\"busy\", 1500]]")
        defer { poke("[[\"busy\", 0]]") }
        app.launch()
        XCTAssertTrue(talk.waitForExistence(timeout: 30))
        sleep(4)
        page.buttons["Dashboard"].tap()
        XCTAssertTrue(page.buttons["Inbox"].waitForExistence(timeout: 10), "a tap while it's busy still counts")
        sleep(3)
        page.buttons["Back to the room"].tap()
        sleep(3)
        talk.tap()
        XCTAssertTrue(app.keyboards.firstMatch.waitForExistence(timeout: 10), "and still brings the keyboard up")
        shot("10 a busy page")
    }
}

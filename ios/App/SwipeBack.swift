// The swipe from the left edge does what Android's back button does. A page follows the finger, and the page before lies
// under it; a sheet or a menu only closes. The page says where it is and where the way back leads (web: lib/swipeBack).
import UIKit
import WebKit

final class SwipeBack: NSObject, UIGestureRecognizerDelegate, WKScriptMessageHandler {
    /// Turns the swipe on. The web view keeps it alive.
    static func start(on web: WKWebView) {
        let swipe = SwipeBack(web)
        web.configuration.userContentController.add(swipe, name: "swipeBack")
        swipe.edge.addTarget(swipe, action: #selector(move))
        swipe.edge.edges = .left
        swipe.edge.delegate = swipe
        web.addGestureRecognizer(swipe.edge)
        web.scrollView.panGestureRecognizer.require(toFail: swipe.edge)
    }

    /// The swipe on the screen: the page that goes and the one before, over the real page.
    private struct Stage { let all: UIView, moving: UIView, before: UIView?, shade: UIView }

    private weak var web: WKWebView?
    private let edge = UIScreenEdgePanGestureRecognizer()
    private var page = "", layer = 0, to: String?, back = false
    /// the page is still as the finger found it: the same one, with the same sheet on top or none
    private var same = false
    /// the pages on the way back, as they were when they were left
    private var pictures: [String: UIView] = [:]
    private var stage: Stage?
    private var leaving = false
    /// a pull this long closes a sheet
    private let near: CGFloat = 60

    private init(_ web: WKWebView) {
        self.web = web
        super.init()
        NotificationCenter.default.addObserver(self, selector: #selector(forget), name: UIApplication.didReceiveMemoryWarningNotification, object: nil)
    }

    @objc private func forget() { pictures = [:] }

    /// The message comes before the next page's first frame, so the screen still shows the page that is left.
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let web, let said = message.body as? [String: Any], let next = said["page"] as? String else { return }
        let nextTo = said["to"] as? String, nextBack = said["back"] as? Bool ?? false, nextLayer = said["layer"] as? Int ?? 0
        if next != page {
            if next == to { pictures[next] = nil } else { pictures[page] = stage == nil ? web.snapshotView(afterScreenUpdates: false) : nil }
        }
        if next != page || nextTo != to || nextBack != back || nextLayer != layer {
            same = false
            // ⚠️ nothing may lie over an alarm that comes under the finger
            if stage != nil, !(leaving && (next == to || next == page)) { drop() }
        }
        page = next
        to = nextTo
        back = nextBack
        layer = nextLayer
    }

    func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
        same = true
        return true
    }

    /// Without a way back the touch stays the page's. ⚠️ A finger that came down before an alarm does not put it aside, and
    /// one that came down on a sheet that closes does not leave the page under it.
    func gestureRecognizerShouldBegin(_ gesture: UIGestureRecognizer) -> Bool { back && stage == nil && same }

    @objc private func move(_ finger: UIScreenEdgePanGestureRecognizer) {
        guard let web else { return }
        let x = max(0, finger.translation(in: web).x), speed = finger.velocity(in: web).x, width = web.bounds.width
        switch finger.state {
        case .began, .changed:
            if finger.state == .began, let to { set(pictures[to]) }
            show(x)
        case .ended:
            // where the finger would come to rest, as a scroll view reckons it
            let far = x + speed * 0.2 > width / 2
            if stage != nil { end(far, from: x, speed: speed) } else if to == nil ? x > near : far, same { leave {} }
        default:
            if stage != nil { end(false, from: x, speed: 0) }
        }
    }

    private func leave(_ done: @escaping () -> Void) {
        web?.callAsyncJavaScript("window.swipeBack(page, layer); await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))", arguments: ["page": page, "layer": layer], in: nil, in: .page) { _ in done() }
    }

    private func drop() {
        stage?.all.removeFromSuperview()
        stage = nil
        leaving = false
        // the finger that is still down moves nothing any more
        edge.isEnabled = false
        edge.isEnabled = true
    }

    private func set(_ picture: UIView?) {
        guard let web, let now = web.snapshotView(afterScreenUpdates: false) else { return }
        let all = UIView(frame: web.bounds)
        all.clipsToBounds = true
        all.backgroundColor = web.backgroundColor
        // turned since then: the page before comes when the swipe ends
        let before = picture?.bounds.size == web.bounds.size ? picture : nil
        if let before {
            before.transform = .identity
            before.frame = all.bounds
            all.addSubview(before)
        }
        let shade = UIView(frame: all.bounds)
        shade.backgroundColor = .black
        all.addSubview(shade)
        let moving = UIView(frame: all.bounds)
        moving.layer.shadowPath = UIBezierPath(rect: moving.bounds).cgPath
        moving.layer.shadowRadius = 8
        moving.layer.shadowOffset = .zero
        moving.layer.shadowOpacity = 0.2
        moving.addSubview(now)
        all.addSubview(moving)
        web.addSubview(all)
        stage = Stage(all: all, moving: moving, before: before, shade: shade)
    }

    private func show(_ x: CGFloat) {
        guard let stage else { return }
        let width = stage.all.bounds.width, rest = 1 - min(1, x / width)
        stage.moving.transform = CGAffineTransform(translationX: width * (1 - rest), y: 0)
        // it starts a little to the left, as in Apple's own apps
        stage.before?.transform = CGAffineTransform(translationX: -0.3 * width * rest, y: 0)
        stage.shade.alpha = 0.1 * rest
    }

    /// The page runs on with the finger's speed. The real one steps back at the same time, under the picture.
    private func end(_ away: Bool, from x: CGFloat, speed: CGFloat) {
        guard let stage else { return }
        let width = stage.all.bounds.width, way = away ? width - x : x
        let push = way > 1 ? min(30, max(0, (away ? speed : -speed) / way)) : 0
        let run = UIViewPropertyAnimator(duration: 0.35, timingParameters: UISpringTimingParameters(dampingRatio: 1, initialVelocity: CGVector(dx: push, dy: 0)))
        run.addAnimations { self.show(away ? width : 0) }
        var open = away ? 2 : 1
        let ready = { [weak self] in
            open -= 1
            guard open == 0, self?.stage?.all === stage.all else { return }
            // the stage stays known until it is gone: an alarm can come in between
            UIView.animate(withDuration: away ? 0.12 : 0, animations: { stage.all.alpha = 0 }) { _ in
                stage.all.removeFromSuperview()
                guard self?.stage?.all === stage.all else { return }
                self?.stage = nil
                self?.leaving = false
            }
        }
        run.addCompletion { _ in ready() }
        run.startAnimation()
        guard away else { return }
        leaving = true
        leave(ready)
        // a page that hangs must not keep the picture on the screen
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in if self?.stage?.all === stage.all { self?.drop() } }
    }
}

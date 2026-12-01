// kdrec — capture and input helper for the walkthrough recorder.
//
// Every subcommand prints ONE JSON object per line on stdout. Errors print {"error": "..."}
// and exit nonzero. All times are CACurrentMediaTime() seconds (the mach host clock), which
// is also the clock ScreenCaptureKit stamps its sample buffers with, so an event logged with
// `kdrec now` can be placed on a captured frame (see `record` below).
//
//   kdrec now                                  {"host_time"}
//   kdrec selftest                             checks the record frame-slot arithmetic
//   kdrec perms                                {"screen_recording", "accessibility"}  (no prompt)
//   kdrec front                                {"app", "pid", "title", "bounds", "windows": [{"title", "layer", "bounds"}], ...}
//   kdrec record --title-contains T [--bundle ID] --fps 60 --out F.mov [--codec hevc|prores]
//       first frame: {"started_host_time", "first_pts", "fps", "width", "height", "scale", ...}
//       on SIGINT:   {"stopped_host_time", "frames", "captured", "duplicated", "dropped", "shifted", "max_shift_slots", ...}
//   kdrec move --x X --y Y --ms D              cubic in-out glide, 120 Hz mouseMoved
//   kdrec click [--count N] [--bundle ID]      left click at the current pointer position
//   kdrec type --text S --cps 9 [--seed N] [--bundle ID]   ±25 % jitter from a fixed seed
//   kdrec key --combo cmd+opt+r [--bundle ID]
//
// Input commands refuse (rather than silently doing nothing) when Accessibility is not
// granted. They check with AXIsProcessTrusted(), which never shows a prompt.
//
// --bundle ID (the frontmost guard): immediately before EVERY posted mouse-down/up and
// key-down/up, the frontmost application must be ID, and so must the owner of the frontmost
// on-screen layer-0 window. On a mismatch nothing more is posted: anything this process is
// holding down (a mouse button, a key, a modifier) is released, and it exits 5 with
// {"error": "... input not posted"}. Events go to the global HID tap, so without the guard a
// click or a Return would land in whatever app took focus mid-command.

import AVFoundation
import AppKit
import ApplicationServices
import CoreGraphics
import CoreMedia
import CoreVideo
import Foundation
import QuartzCore
import ScreenCaptureKit

// MARK: - output

func emit(_ obj: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys]),
          let s = String(data: data, encoding: .utf8) else {
        FileHandle.standardOutput.write("{\"error\": \"json encoding failed\"}\n".data(using: .utf8)!)
        return
    }
    FileHandle.standardOutput.write((s + "\n").data(using: .utf8)!)
}

func fail(_ msg: String, code: Int32 = 1) -> Never {
    emit(["error": msg])
    exit(code)
}

// MARK: - arguments

struct Args {
    let values: [String: String]

    init(_ argv: ArraySlice<String>) {
        var v: [String: String] = [:]
        var i = argv.startIndex
        while i < argv.endIndex {
            let a = argv[i]
            guard a.hasPrefix("--") else { fail("unexpected argument \(a)") }
            let next = argv.index(after: i)
            guard next < argv.endIndex else { fail("\(a) needs a value") }
            v[String(a.dropFirst(2))] = argv[next]
            i = argv.index(after: next)
        }
        values = v
    }

    func string(_ k: String) -> String {
        guard let s = values[k] else { fail("missing --\(k)") }
        return s
    }

    func double(_ k: String, default d: Double? = nil) -> Double {
        guard let s = values[k] else {
            if let d = d { return d }
            fail("missing --\(k)")
        }
        guard let x = Double(s), x.isFinite else { fail("--\(k) is not a number: \(s)") }
        return x
    }
}

// MARK: - timing

func sleepUntil(_ hostTime: Double) {
    let dt = hostTime - CACurrentMediaTime()
    if dt > 0 { usleep(useconds_t(dt * 1_000_000)) }
}

func requireAccessibility() {
    if !AXIsProcessTrusted() {
        fail("Accessibility not granted to this terminal (System Settings > Privacy & Security > Accessibility)", code: 3)
    }
}

// MARK: - now / perms

func cmdNow() {
    emit(["host_time": CACurrentMediaTime()])
}

func cmdPerms() {
    emit(["screen_recording": CGPreflightScreenCaptureAccess(),
          "accessibility": AXIsProcessTrusted()])
}

// MARK: - front

func cmdFront() {
    guard let app = NSWorkspace.shared.frontmostApplication else { fail("no frontmost application") }
    let pid = app.processIdentifier
    let info = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                           kCGNullWindowID) as? [[String: Any]]) ?? []
    // The list is front-to-back. `windows` is EVERY on-screen window of the app at any layer,
    // so a floating/modal dialog (alert, sheet, sign-in, AutoRecover, update links) shows up;
    // `title`/`bounds` are the app's frontmost layer-0 (document) window.
    var windows: [[String: Any]] = []
    var title: String? = nil
    var bounds: [String: Double]? = nil
    for w in info {
        guard (w[kCGWindowOwnerPID as String] as? Int32) == pid else { continue }
        let layer = (w[kCGWindowLayer as String] as? Int) ?? 0
        let name = (w[kCGWindowName as String] as? String) ?? ""
        var rect: [String: Double] = [:]
        if let b = w[kCGWindowBounds as String] as? [String: Double] {
            rect = ["x": b["X"] ?? 0, "y": b["Y"] ?? 0, "w": b["Width"] ?? 0, "h": b["Height"] ?? 0]
        }
        windows.append(["title": name, "layer": layer, "bounds": rect])
        if layer == 0 && title == nil {
            title = name
            bounds = rect
        }
    }
    var out: [String: Any] = [
        "app": app.bundleIdentifier ?? "",
        "pid": Int(pid),
        "title": title ?? "",
        "windows": windows,
        // Without Screen Recording, macOS blanks other apps' window titles; say so.
        "titles_visible": CGPreflightScreenCaptureAccess(),
        "host_time": CACurrentMediaTime(),
    ]
    if let b = bounds { out["bounds"] = b }
    emit(out)
}

// MARK: - frontmost guard

var frontGuard: String? = nil
var heldMouse: CGPoint? = nil
var heldKeys: [CGKeyCode] = []        // in press order (modifiers first)

func setFrontGuard(_ a: Args) {
    guard let b = a.values["bundle"] else { return }
    guard !b.isEmpty else { fail("--bundle is empty") }
    frontGuard = b
}

/// The frontmost app's bundle id, read fresh. A command-line tool has no running main loop,
/// so NSWorkspace's KVO-backed frontmostApplication could lag; spin the run loop once to
/// deliver pending activation changes before reading it.
func frontmostBundle() -> String {
    _ = RunLoop.current.run(mode: .default, before: Date())
    return NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? ""
}

/// The bundle id owning the frontmost on-screen layer-0 window (stateless, from the window
/// server), or "" when there is none.
func frontWindowBundle() -> String {
    let info = (CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                           kCGNullWindowID) as? [[String: Any]]) ?? []
    for w in info where ((w[kCGWindowLayer as String] as? Int) ?? 0) == 0 {
        guard let pid = w[kCGWindowOwnerPID as String] as? Int32 else { continue }
        return NSRunningApplication(processIdentifier: pid)?.bundleIdentifier ?? ""
    }
    return ""
}

func releaseHeld() {
    if let p = heldMouse { rawPostMouse(.leftMouseUp, p) }
    heldMouse = nil
    for code in heldKeys.reversed() { rawPostKey(code, down: false, flags: []) }
    heldKeys = []
}

/// Called immediately before every posted click/key event when --bundle was given.
func requireFrontBundle() {
    guard let want = frontGuard else { return }
    let app = frontmostBundle()
    let win = frontWindowBundle()
    if app == want && win == want { return }
    releaseHeld()
    fail("frontmost app is \(app.isEmpty ? "?" : app) (front window owner \(win.isEmpty ? "?" : win)), "
         + "not \(want): input not posted", code: 5)
}

// MARK: - move / click

func easeInOutCubic(_ t: Double) -> Double {
    t < 0.5 ? 4 * t * t * t : 1 - pow(-2 * t + 2, 3) / 2
}

func currentPointer() -> CGPoint {
    CGEvent(source: nil)?.location ?? .zero
}

/// Every click event goes through here: guarded (when --bundle is set) immediately before it
/// is posted. Pointer moves are not guarded (a glide clicks nothing; 120 Hz checks would
/// cost the glide its timing).
func postMouse(_ type: CGEventType, _ p: CGPoint, clickState: Int64 = 1) {
    if type != .mouseMoved { requireFrontBundle() }
    rawPostMouse(type, p, clickState: clickState)
    if type == .leftMouseDown { heldMouse = p }
    if type == .leftMouseUp { heldMouse = nil }
}

func rawPostMouse(_ type: CGEventType, _ p: CGPoint, clickState: Int64 = 1) {
    let src = CGEventSource(stateID: .hidSystemState)
    guard let e = CGEvent(mouseEventSource: src, mouseType: type, mouseCursorPosition: p,
                          mouseButton: .left) else { fail("could not create mouse event") }
    if type != .mouseMoved { e.setIntegerValueField(.mouseEventClickState, value: clickState) }
    e.post(tap: .cghidEventTap)
}

func cmdMove(_ a: Args) {
    let target = CGPoint(x: a.double("x"), y: a.double("y"))
    let ms = a.double("ms")
    guard ms >= 0 else { fail("--ms must be >= 0") }
    requireAccessibility()
    let from = currentPointer()
    let hz = 120.0
    let steps = max(1, Int((ms / 1000.0 * hz).rounded()))
    let t0 = CACurrentMediaTime()
    for i in 1...steps {
        let e = easeInOutCubic(Double(i) / Double(steps))
        let p = CGPoint(x: from.x + (target.x - from.x) * e, y: from.y + (target.y - from.y) * e)
        if steps > 1 { sleepUntil(t0 + Double(i) / hz) }
        postMouse(.mouseMoved, p)
    }
    let t1 = CACurrentMediaTime()
    emit(["from": ["x": Double(from.x), "y": Double(from.y)],
          "to": ["x": Double(target.x), "y": Double(target.y)],
          "steps": steps, "start_host_time": t0, "end_host_time": t1])
}

func cmdClick(_ a: Args) {
    let countD = a.double("count", default: 1)
    guard [1.0, 2.0, 3.0].contains(countD) else { fail("--count must be 1, 2 or 3") }
    let count = Int(countD)
    setFrontGuard(a)
    requireAccessibility()
    let p = currentPointer()
    let t0 = CACurrentMediaTime()
    for n in 1...count {
        postMouse(.leftMouseDown, p, clickState: Int64(n))
        usleep(45_000)
        postMouse(.leftMouseUp, p, clickState: Int64(n))
        if n < count { usleep(70_000) }
    }
    emit(["x": Double(p.x), "y": Double(p.y), "count": count,
          "start_host_time": t0, "end_host_time": CACurrentMediaTime()])
}

// MARK: - keyboard

let keyCodes: [String: CGKeyCode] = [
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25, "7": 26,
    "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35,
    "return": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44,
    "n": 45, "m": 46, ".": 47, "tab": 48, "space": 49, "`": 50, "delete": 51, "esc": 53,
    "enter": 76,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111,
    "home": 115, "pageup": 116, "fdelete": 117, "end": 119, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
]

let modifiers: [String: (code: CGKeyCode, flag: CGEventFlags)] = [
    "cmd": (55, .maskCommand), "shift": (56, .maskShift), "opt": (58, .maskAlternate),
    "alt": (58, .maskAlternate), "ctrl": (59, .maskControl),
]

/// Every key event goes through here: guarded (when --bundle is set) immediately before it
/// is posted, so each character of `type` and the Return after it are checked.
func postKey(_ code: CGKeyCode, down: Bool, flags: CGEventFlags, unicode: String? = nil) {
    requireFrontBundle()
    rawPostKey(code, down: down, flags: flags, unicode: unicode)
    if down {
        heldKeys.append(code)
    } else if let i = heldKeys.lastIndex(of: code) {
        heldKeys.remove(at: i)
    }
}

func rawPostKey(_ code: CGKeyCode, down: Bool, flags: CGEventFlags, unicode: String? = nil) {
    let src = CGEventSource(stateID: .hidSystemState)
    guard let e = CGEvent(keyboardEventSource: src, virtualKey: code, keyDown: down) else {
        fail("could not create key event")
    }
    e.flags = flags
    if let u = unicode {
        let utf16 = Array(u.utf16)
        e.keyboardSetUnicodeString(stringLength: utf16.count, unicodeString: utf16)
    }
    e.post(tap: .cghidEventTap)
}

func cmdKey(_ a: Args) {
    let parts = a.string("combo").lowercased().split(separator: "+", omittingEmptySubsequences: false).map(String.init)
    guard let keyName = parts.last, !parts.contains(where: { $0.isEmpty }) else {
        fail("bad --combo \(a.string("combo"))")
    }
    guard let code = keyCodes[keyName] else { fail("unknown key \(keyName)") }
    var mods: [(code: CGKeyCode, flag: CGEventFlags)] = []
    for m in parts.dropLast() {
        guard let mod = modifiers[m] else { fail("unknown modifier \(m)") }
        mods.append(mod)
    }
    setFrontGuard(a)
    requireAccessibility()
    let t0 = CACurrentMediaTime()
    var flags: CGEventFlags = []
    for m in mods { flags.insert(m.flag); postKey(m.code, down: true, flags: flags); usleep(8_000) }
    postKey(code, down: true, flags: flags)
    usleep(30_000)
    postKey(code, down: false, flags: flags)
    for m in mods.reversed() { usleep(8_000); flags.remove(m.flag); postKey(m.code, down: false, flags: flags) }
    emit(["combo": parts.joined(separator: "+"), "start_host_time": t0,
          "end_host_time": CACurrentMediaTime()])
}

/// SplitMix64: tiny, deterministic, the same sequence on every run for a given seed.
struct SplitMix64 {
    var state: UInt64
    mutating func next() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var z = state
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }
    mutating func unit() -> Double { Double(next() >> 11) / Double(1 << 53) }
}

func cmdType(_ a: Args) {
    let text = a.string("text")
    let cps = a.double("cps", default: 9)
    let seedText = a.values["seed"] ?? "842"
    guard let seed = UInt64(seedText), seed <= UInt64(Int.max) else {
        fail("--seed must be a whole number 0..\(Int.max), got \(seedText)")
    }
    guard !text.isEmpty else { fail("--text is empty") }
    guard cps > 0 else { fail("--cps must be > 0") }
    setFrontGuard(a)
    requireAccessibility()
    var rng = SplitMix64(state: seed)
    let base = 1.0 / cps
    let t0 = CACurrentMediaTime()
    var due = t0
    var n = 0
    for ch in text {
        sleepUntil(due)
        let s = String(ch)
        switch s {
        case "\n", "\r":
            postKey(36, down: true, flags: []); usleep(20_000); postKey(36, down: false, flags: [])
        case "\t":
            postKey(48, down: true, flags: []); usleep(20_000); postKey(48, down: false, flags: [])
        default:
            postKey(0, down: true, flags: [], unicode: s)
            usleep(20_000)
            postKey(0, down: false, flags: [], unicode: s)
        }
        n += 1
        due += base * (1.0 + (rng.unit() * 0.5 - 0.25))   // ±25 %
    }
    emit(["chars": n, "cps": cps, "seed": Int(seed), "start_host_time": t0,
          "end_host_time": CACurrentMediaTime()])
}

// MARK: - record

/// Frame-slot arithmetic for `record`, kept pure so `kdrec selftest` can check it.
///
/// Output frame n shows the window as of PTS first_pts + n/fps. A captured sample goes in
/// slot round((pts - first_pts) * fps), or the next free slot if that one is taken (a late
/// sample is shifted, never thrown away). Slots ScreenCaptureKit leaves empty (it sends
/// nothing while the window is unchanged) are filled with repeats of the newest picture:
/// mostly by a frame-rate timer that only fills slots LAG behind "now" (so it never takes
/// a slot a real sample is about to claim; LAG adapts to the worst arrival latency seen in
/// the last second, plus a 2-slot margin, never below 3), plus at most MAX_FRAME_FILL repeats of the
/// PREVIOUS picture just before a real sample. There are never long bursts, so the writer
/// is not driven un-ready right before a real frame. A slot that cannot be filled is
/// harmless: the timestamps are on the slot grid, so the previous frame simply holds.
struct SlotPlan {
    static let minLag: Int64 = 3
    static let lagMargin: Int64 = 2
    static let maxFrameFill: Int64 = 2
    static let maxTickFill: Int64 = 4

    let fps: Double
    let firstPTS: Double
    /// host time minus PTS: 0 when PTS is on the host clock (|arrival latency| <= 0.5 s),
    /// else the observed offset, mirroring kdrec.py's frame_for_host_time.
    let hostOffset: Double

    init(fps: Double, firstPTS: Double, firstArrivalHost: Double) {
        self.fps = fps
        self.firstPTS = firstPTS
        let d = firstArrivalHost - firstPTS
        hostOffset = abs(d) <= 0.5 ? 0 : d
    }

    func slot(pts: Double) -> Int64 { Int64(((pts - firstPTS) * fps).rounded()) }
    func slot(host: Double) -> Int64 { slot(pts: host - hostOffset) }

    /// A real sample in `slot` after `lastSlot`: the repeat slots to append first (with the
    /// previous picture) and the slot the real sample takes.
    static func onFrame(lastSlot: Int64, slot: Int64) -> (repeats: [Int64], real: Int64) {
        let real = max(slot, lastSlot + 1)
        let first = max(lastSlot + 1, real - maxFrameFill)
        return (first < real ? Array(first..<real) : [], real)
    }

    /// Arrival latency of a sample, in slots (host clock, offset-corrected).
    func latencySlots(pts: Double, arrivalHost: Double) -> Double {
        ((arrivalHost - hostOffset) - pts) * fps
    }

    /// How far behind "now" the timer must stay so real samples find their slot free.
    static func lag(latencySlots: Double) -> Int64 {
        let l = latencySlots.isFinite ? max(0, latencySlots) : 0
        return max(minLag, Int64(l.rounded(.up)) + lagMargin)
    }

    /// Timer tick at `nowSlot`: repeat slots to append (with the newest picture), never past
    /// `limit` (the last slot before a requested stop).
    static func onTick(lastSlot: Int64, nowSlot: Int64, lag: Int64 = minLag,
                       limit: Int64 = Int64.max) -> [Int64] {
        let last = min(nowSlot - lag, lastSlot + maxTickFill, limit)
        return last > lastSlot ? Array((lastSlot + 1)...last) : []
    }
}

/// The largest value among the last `size` samples (arrival latencies, in slots).
struct RecentMax {
    let size: Int
    var values: [Double] = []
    init(size: Int) { self.size = size }
    mutating func add(_ v: Double) {
        values.append(v)
        if values.count > size { values.removeFirst(values.count - size) }
    }
    var max: Double { values.max() ?? 0 }
}

func cmdSelftest() {
    var checks = 0
    func check(_ ok: Bool, _ what: String) {
        checks += 1
        if !ok { fail("selftest failed: \(what)") }
    }
    let p = SlotPlan(fps: 60, firstPTS: 1000.0, firstArrivalHost: 1000.017)
    check(p.hostOffset == 0, "host-clock PTS gives zero offset")
    check(p.slot(pts: 1000.5) == 30, "slot(pts)")
    check(p.slot(host: 1001.0) == 60, "slot(host)")
    let q = SlotPlan(fps: 60, firstPTS: 55.5, firstArrivalHost: 1000.0)
    check(q.slot(host: 1000.5) == 30, "non-host PTS falls back to arrival time")
    var r = SlotPlan.onFrame(lastSlot: -1, slot: 0)
    check(r.repeats == [] && r.real == 0, "first frame")
    r = SlotPlan.onFrame(lastSlot: 5, slot: 6)
    check(r.repeats == [] && r.real == 6, "next slot, no repeats")
    r = SlotPlan.onFrame(lastSlot: 5, slot: 9)
    check(r.repeats == [7, 8] && r.real == 9, "gap: at most two repeats, real frame last")
    r = SlotPlan.onFrame(lastSlot: 5, slot: 40)
    check(r.repeats == [38, 39] && r.real == 40, "big gap stays bounded")
    r = SlotPlan.onFrame(lastSlot: 5, slot: 5)
    check(r.repeats == [] && r.real == 6, "late sample shifted, not dropped")
    r = SlotPlan.onFrame(lastSlot: 9, slot: 4)
    check(r.repeats == [] && r.real == 10, "very late sample still kept")
    check(SlotPlan.onTick(lastSlot: 5, nowSlot: 10) == [6, 7], "tick fills up to now - lag")
    check(SlotPlan.onTick(lastSlot: 5, nowSlot: 8) == [], "tick never takes a slot within lag")
    check(SlotPlan.onTick(lastSlot: 5, nowSlot: 100) == [6, 7, 8, 9], "tick burst is capped")
    check(SlotPlan.onTick(lastSlot: 5, nowSlot: 100, limit: 7) == [6, 7], "tick stops at a requested stop")
    check(SlotPlan.lag(latencySlots: 0.9) == 3, "lag floor is 3")
    check(SlotPlan.lag(latencySlots: 1.2) == 4, "lag = ceil(latency) + 2")
    check(SlotPlan.lag(latencySlots: 6.0) == 8, "100 ms latency at 60 fps -> lag 8")
    check(SlotPlan.lag(latencySlots: -.infinity) == 3 && SlotPlan.lag(latencySlots: .nan) == 3, "bad latency -> floor")
    check(abs(p.latencySlots(pts: 1000.5, arrivalHost: 1000.6) - 6.0) < 1e-6, "latency in slots")
    // 100 ms latency: with the adaptive lag the timer leaves the late sample's slot free.
    var win = RecentMax(size: 3)
    for v in [1.0, 6.0, 2.0] { win.add(v) }
    check(win.max == 6.0, "recent max")
    win.add(1.0); win.add(1.0); win.add(1.0)
    check(win.max == 1.0, "old latencies age out")
    // Timer ticks once per slot from slot 51 to 66; the sample for slot 60 arrives at 66.
    func lastAfterTicks(lag: Int64) -> Int64 {
        var last: Int64 = 50
        for now in Int64(51)...66 {
            if let top = SlotPlan.onTick(lastSlot: last, nowSlot: now, lag: lag).last { last = top }
        }
        return last
    }
    let late = SlotPlan.onFrame(lastSlot: lastAfterTicks(lag: SlotPlan.lag(latencySlots: 6.0)), slot: 60)
    check(late.real == 60, "adaptive lag: a 6-slot-late sample keeps its own slot")
    let fixed = SlotPlan.onFrame(lastSlot: lastAfterTicks(lag: 3), slot: 60)
    check(fixed.real > 60, "(a fixed lag of 3 would have shifted it)")
    emit(["ok": true, "checks": checks])
}

final class Recorder: NSObject, SCStreamOutput, SCStreamDelegate {
    let fps: Int32
    let writer: AVAssetWriter
    let input: AVAssetWriterInput
    let adaptor: AVAssetWriterInputPixelBufferAdaptor
    let queue = DispatchQueue(label: "kdrec.capture")
    var stream: SCStream?
    var meta: [String: Any] = [:]

    var plan: SlotPlan?
    var lastSlot: Int64 = -1
    var lastBuffer: CVPixelBuffer?     // the NEWEST complete picture, appended or not
    var timer: DispatchSourceTimer?
    var captured = 0, duplicated = 0, dropped = 0, shifted = 0, afterStop = 0
    var maxShift: Int64 = 0
    var latency = RecentMax(size: 60)            // the last ~second of real samples
    var maxLatencySlots: Double = 0
    var stopSlot: Int64?                         // set the moment SIGINT arrives
    var stopping = false

    init(out: URL, width: Int, height: Int, fps: Int32, codec: AVVideoCodecType) throws {
        self.fps = fps
        try? FileManager.default.removeItem(at: out)
        writer = try AVAssetWriter(outputURL: out, fileType: .mov)
        var settings: [String: Any] = [
            AVVideoCodecKey: codec,
            AVVideoWidthKey: width,
            AVVideoHeightKey: height,
            AVVideoColorPropertiesKey: [
                AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
                AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
            ],
        ]
        if codec == .hevc {
            // ~0.12 bits per pixel per frame: screen content is sharp text, keep it clean.
            let bps = Double(width * height) * Double(fps) * 0.12
            settings[AVVideoCompressionPropertiesKey] = [
                AVVideoAverageBitRateKey: Int(bps),
                AVVideoExpectedSourceFrameRateKey: Int(fps),
                AVVideoMaxKeyFrameIntervalKey: Int(fps),
                AVVideoAllowFrameReorderingKey: false,
            ]
        }
        guard writer.canApply(outputSettings: settings, forMediaType: .video) else {
            throw NSError(domain: "kdrec", code: 1,
                          userInfo: [NSLocalizedDescriptionKey: "writer rejects \(codec.rawValue) settings"])
        }
        input = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
        input.expectsMediaDataInRealTime = true
        input.mediaTimeScale = CMTimeScale(fps * 100)
        adaptor = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: input, sourcePixelBufferAttributes: nil)
        guard writer.canAdd(input) else {
            throw NSError(domain: "kdrec", code: 2, userInfo: [NSLocalizedDescriptionKey: "cannot add video input"])
        }
        writer.add(input)
        writer.movieTimeScale = CMTimeScale(fps * 100)
    }

    private func append(_ buf: CVPixelBuffer, slot: Int64) -> Bool {
        guard slot > lastSlot, input.isReadyForMoreMediaData else { return false }
        guard adaptor.append(buf, withPresentationTime: CMTime(value: slot, timescale: fps)) else {
            return false
        }
        lastSlot = slot
        return true
    }

    /// Repeat `buf` into `slots`, stopping at the first one the writer will not take.
    private func repeatFrame(_ buf: CVPixelBuffer?, _ slots: [Int64]) {
        guard let buf = buf else { return }
        for s in slots {
            guard append(buf, slot: s) else { break }
            duplicated += 1
        }
    }

    private func tick() {
        guard !stopping, let plan = plan else { return }
        repeatFrame(lastBuffer, SlotPlan.onTick(lastSlot: lastSlot,
                                                nowSlot: plan.slot(host: CACurrentMediaTime()),
                                                lag: SlotPlan.lag(latencySlots: latency.max),
                                                limit: stopSlot.map { $0 - 1 } ?? Int64.max))
    }

    /// Called on SIGINT, before stopCapture: nothing at or after the stop instant is written.
    func requestStop(at stopHost: Double) {
        queue.async {
            if self.stopSlot == nil, let plan = self.plan { self.stopSlot = plan.slot(host: stopHost) }
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, !stopping, sb.isValid else { return }
        guard let atts = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = atts.first?[.status] as? Int,
              let status = SCFrameStatus(rawValue: raw) else { return }
        guard status == .complete, let pixels = sb.imageBuffer else { return }
        let pts = sb.presentationTimeStamp.seconds
        let host = CACurrentMediaTime()
        if plan == nil {
            guard writer.startWriting() else {
                fail("writer failed to start: \(writer.error?.localizedDescription ?? "unknown")")
            }
            writer.startSession(atSourceTime: .zero)
            plan = SlotPlan(fps: Double(fps), firstPTS: pts, firstArrivalHost: host)
            var m = meta
            m["started_host_time"] = host        // CACurrentMediaTime when the first sample arrived
            m["first_pts"] = pts                 // that sample's PTS; output frame 0 == this time
            m["arrival_latency"] = host - pts    // ~one frame when PTS is on the host clock
            emit(m)
            let t = DispatchSource.makeTimerSource(queue: queue)
            t.schedule(deadline: .now(), repeating: 1.0 / Double(fps), leeway: .milliseconds(2))
            t.setEventHandler { [weak self] in self?.tick() }
            t.resume()
            timer = t
        }
        guard let plan = plan else { return }
        let slot = plan.slot(pts: pts)
        if let stop = stopSlot, slot >= stop { afterStop += 1; return }
        let lat = plan.latencySlots(pts: pts, arrivalHost: host)
        latency.add(lat)
        maxLatencySlots = max(maxLatencySlots, lat)
        let step = SlotPlan.onFrame(lastSlot: lastSlot, slot: slot)
        let previous = lastBuffer
        lastBuffer = pixels                  // later repeats show THIS picture even if it drops
        if step.real != slot {
            shifted += 1
            maxShift = max(maxShift, step.real - slot)
        }
        repeatFrame(previous, step.repeats)
        if append(pixels, slot: step.real) { captured += 1 } else { dropped += 1 }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        queue.async {
            if self.stopping { return }
            fail("capture stopped: \(error.localizedDescription)")
        }
    }

    func stop(at stopHost: Double) {
        queue.async {
            self.stopping = true
            self.timer?.cancel()
            self.timer = nil
            guard let plan = self.plan else {
                fail("stopped before the first frame arrived")
            }
            // Hold the last frame up to the stop instant so the file lasts as long as the take.
            // endSession sets the duration, so any slot the writer will not take just holds.
            let endSlot = max(self.lastSlot + 1, self.stopSlot ?? plan.slot(host: stopHost))
            if endSlot - 1 > self.lastSlot {
                self.repeatFrame(self.lastBuffer, Array((self.lastSlot + 1)...(endSlot - 1)))
            }
            self.lastBuffer = nil
            self.input.markAsFinished()
            self.writer.endSession(atSourceTime: CMTime(value: endSlot, timescale: self.fps))
            self.writer.finishWriting {
                if self.writer.status != .completed {
                    fail("writer did not complete: \(self.writer.error?.localizedDescription ?? "status \(self.writer.status.rawValue)")")
                }
                emit(["stopped_host_time": stopHost,
                      "frames": Int(endSlot),
                      "duration": Double(endSlot) / Double(self.fps),
                      "captured": self.captured, "duplicated": self.duplicated,
                      "dropped": self.dropped, "shifted": self.shifted,
                      "max_shift_slots": Int(self.maxShift),
                      "max_latency_slots": self.maxLatencySlots,
                      "after_stop": self.afterStop])
                exit(0)
            }
        }
    }
}

var activeRecorder: Recorder?       // kept alive for the life of the process
var sigintSource: DispatchSourceSignal?

func cmdRecord(_ a: Args) {
    let needle = a.string("title-contains")
    let bundle = a.values["bundle"]          // optional: only windows owned by this app
    if let b = bundle, b.isEmpty { fail("--bundle is empty") }
    let fpsD = a.double("fps", default: 60)
    guard fpsD >= 1, fpsD <= 120, fpsD == fpsD.rounded() else { fail("--fps must be a whole number 1..120") }
    let fps = Int32(fpsD)
    let out = URL(fileURLWithPath: a.string("out"))
    let codecName = a.values["codec"] ?? "hevc"
    let codec: AVVideoCodecType
    switch codecName {
    case "hevc": codec = .hevc
    case "prores": codec = .proRes422
    default: fail("--codec must be hevc or prores")
    }

    // A bare CLI has no WindowServer connection; ScreenCaptureKit's CG calls then abort with
    // "Assertion failed: (did_initialize), function CGS_REQUIRE_INIT". Creating the shared
    // NSApplication opens that connection; .prohibited keeps kdrec out of the Dock and from
    // ever taking focus from Excel. The run loop stays dispatchMain(); NSApp is never run.
    _ = NSApplication.shared
    NSApp.setActivationPolicy(.prohibited)

    SCShareableContent.getExcludingDesktopWindows(true, onScreenWindowsOnly: true) { content, error in
        guard let content = content else {
            fail("no shareable content (Screen Recording granted?): \(error?.localizedDescription ?? "unknown")", code: 3)
        }
        let matches = content.windows.filter {
            $0.isOnScreen && $0.windowLayer == 0 && ($0.title ?? "").contains(needle)
                && (bundle == nil || $0.owningApplication?.bundleIdentifier == bundle)
        }
        guard matches.count == 1, let win = matches.first else {
            let titles = matches.map { "\($0.owningApplication?.bundleIdentifier ?? "?"): \($0.title ?? "")" }
            fail("need exactly one on-screen window titled *\(needle)*\(bundle.map { " owned by \($0)" } ?? ""), found \(matches.count): \(titles)")
        }
        let filter = SCContentFilter(desktopIndependentWindow: win)
        let scale = Double(filter.pointPixelScale)
        let width = Int((Double(win.frame.width) * scale).rounded())
        let height = Int((Double(win.frame.height) * scale).rounded())

        let cfg = SCStreamConfiguration()
        cfg.width = width
        cfg.height = height
        cfg.minimumFrameInterval = CMTime(value: 1, timescale: fps)
        cfg.showsCursor = true
        cfg.pixelFormat = kCVPixelFormatType_32BGRA
        cfg.colorSpaceName = CGColorSpace.sRGB
        cfg.queueDepth = 8
        cfg.scalesToFit = false

        let rec: Recorder
        do {
            rec = try Recorder(out: out, width: width, height: height, fps: fps, codec: codec)
        } catch {
            fail("cannot create writer: \(error.localizedDescription)")
        }
        rec.meta = [
            "fps": Int(fps), "width": width, "height": height, "scale": scale,
            "codec": codecName, "out": out.path, "title": win.title ?? "",
            "app": win.owningApplication?.bundleIdentifier ?? "",
            "window_frame": ["x": Double(win.frame.origin.x), "y": Double(win.frame.origin.y),
                             "w": Double(win.frame.width), "h": Double(win.frame.height)],
            "clock": "frame n shows the window at host time first_pts + n/fps",
        ]
        let stream = SCStream(filter: filter, configuration: cfg, delegate: rec)
        do {
            try stream.addStreamOutput(rec, type: .screen, sampleHandlerQueue: rec.queue)
        } catch {
            fail("cannot add stream output: \(error.localizedDescription)")
        }
        rec.stream = stream
        activeRecorder = rec
        stream.startCapture { err in
            if let err = err { fail("startCapture failed: \(err.localizedDescription)", code: 3) }
        }
    }

    signal(SIGINT, SIG_IGN)
    let src = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
    src.setEventHandler {
        guard let rec = activeRecorder else { fail("interrupted before capture started") }
        let stopHost = CACurrentMediaTime()
        src.cancel()
        rec.requestStop(at: stopHost)        // stop filling at once, not when capture ends
        let stream = rec.stream
        stream?.stopCapture { _ in rec.stop(at: stopHost) }
    }
    src.resume()
    sigintSource = src
    dispatchMain()
}

// MARK: - main

let argv = CommandLine.arguments
guard argv.count >= 2 else { fail("usage: kdrec now|perms|front|record|move|click|type|key [--opt value ...]") }
let rest = argv.dropFirst(2)
switch argv[1] {
case "now": cmdNow()
case "perms": cmdPerms()
case "selftest": cmdSelftest()
case "front": cmdFront()
case "record": cmdRecord(Args(rest))
case "move": cmdMove(Args(rest))
case "click": cmdClick(Args(rest))
case "type": cmdType(Args(rest))
case "key": cmdKey(Args(rest))
default: fail("unknown subcommand \(argv[1])")
}

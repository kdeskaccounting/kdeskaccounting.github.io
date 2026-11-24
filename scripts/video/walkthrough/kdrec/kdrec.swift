// kdrec — capture and input helper for the walkthrough recorder.
//
// Every subcommand prints ONE JSON object per line on stdout. Errors print {"error": "..."}
// and exit nonzero. All times are CACurrentMediaTime() seconds (the mach host clock), which
// is also the clock ScreenCaptureKit stamps its sample buffers with, so an event logged with
// `kdrec now` can be placed on a captured frame (see `record` below).
//
//   kdrec now                                  {"host_time"}
//   kdrec perms                                {"screen_recording", "accessibility"}  (no prompt)
//   kdrec front                                {"app", "pid", "title", "windows", "bounds", ...}
//   kdrec record --title-contains T --fps 60 --out F.mov [--codec hevc|prores]
//       first frame: {"started_host_time", "first_pts", "fps", "width", "height", "scale", ...}
//       on SIGINT:   {"stopped_host_time", "frames", "captured", "duplicated", "dropped", ...}
//   kdrec move --x X --y Y --ms D              cubic in-out glide, 120 Hz mouseMoved
//   kdrec click [--count N]                    left click at the current pointer position
//   kdrec type --text S --cps 9 [--seed N]     ±25 % jitter from a fixed seed
//   kdrec key --combo cmd+opt+r
//
// Input commands refuse (rather than silently doing nothing) when Accessibility is not
// granted. They check with AXIsProcessTrusted(), which never shows a prompt.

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
    // The list is front-to-back, so the first layer-0 window of the app is its front window.
    var titles: [String] = []
    var bounds: [String: Double]? = nil
    for w in info {
        guard (w[kCGWindowOwnerPID as String] as? Int32) == pid,
              (w[kCGWindowLayer as String] as? Int) == 0 else { continue }
        let title = (w[kCGWindowName as String] as? String) ?? ""
        if bounds == nil, let b = w[kCGWindowBounds as String] as? [String: Double] {
            bounds = ["x": b["X"] ?? 0, "y": b["Y"] ?? 0, "w": b["Width"] ?? 0, "h": b["Height"] ?? 0]
        }
        titles.append(title)
    }
    var out: [String: Any] = [
        "app": app.bundleIdentifier ?? "",
        "pid": Int(pid),
        "title": titles.first ?? "",
        "windows": titles,
        // Without Screen Recording, macOS blanks other apps' window titles; say so.
        "titles_visible": CGPreflightScreenCaptureAccess(),
        "host_time": CACurrentMediaTime(),
    ]
    if let b = bounds { out["bounds"] = b }
    emit(out)
}

// MARK: - move / click

func easeInOutCubic(_ t: Double) -> Double {
    t < 0.5 ? 4 * t * t * t : 1 - pow(-2 * t + 2, 3) / 2
}

func currentPointer() -> CGPoint {
    CGEvent(source: nil)?.location ?? .zero
}

func postMouse(_ type: CGEventType, _ p: CGPoint, clickState: Int64 = 1) {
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
    let count = Int(a.double("count", default: 1))
    guard (1...3).contains(count) else { fail("--count must be 1..3") }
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

func postKey(_ code: CGKeyCode, down: Bool, flags: CGEventFlags, unicode: String? = nil) {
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
    let seed = UInt64(a.double("seed", default: 842))
    guard !text.isEmpty else { fail("--text is empty") }
    guard cps > 0 else { fail("--cps must be > 0") }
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

/// Writes a constant-frame-rate movie. Output frame n is the screen as of host time
/// first_pts + n/fps: each captured sample is snapped to its nearest frame slot, and any slot
/// ScreenCaptureKit left empty (it sends nothing new while the window is unchanged) repeats
/// the previous frame. So a host time T maps to frame round((T - first_pts) * fps).
final class Recorder: NSObject, SCStreamOutput, SCStreamDelegate {
    let fps: Int32
    let writer: AVAssetWriter
    let input: AVAssetWriterInput
    let adaptor: AVAssetWriterInputPixelBufferAdaptor
    let queue = DispatchQueue(label: "kdrec.capture")
    var stream: SCStream?
    var meta: [String: Any] = [:]

    var firstPTS: Double = -1
    var lastSlot: Int64 = -1
    var lastBuffer: CVPixelBuffer?
    var captured = 0, duplicated = 0, dropped = 0, skipped = 0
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
        guard input.isReadyForMoreMediaData else { dropped += 1; return false }
        if adaptor.append(buf, withPresentationTime: CMTime(value: slot, timescale: fps)) {
            lastSlot = slot
            return true
        }
        dropped += 1
        return false
    }

    /// Repeat the last frame into every empty slot before `slot` (exclusive).
    private func fill(upTo slot: Int64) {
        guard let last = lastBuffer else { return }
        var s = lastSlot + 1
        while s < slot {
            if append(last, slot: s) { duplicated += 1 }
            s += 1
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, !stopping, sb.isValid else { return }
        guard let atts = CMSampleBufferGetSampleAttachmentsArray(sb, createIfNecessary: false) as? [[SCStreamFrameInfo: Any]],
              let raw = atts.first?[.status] as? Int,
              let status = SCFrameStatus(rawValue: raw) else { return }
        guard status == .complete, let pixels = sb.imageBuffer else { return }
        let pts = sb.presentationTimeStamp.seconds
        if firstPTS < 0 {
            let host = CACurrentMediaTime()
            guard writer.startWriting() else {
                fail("writer failed to start: \(writer.error?.localizedDescription ?? "unknown")")
            }
            writer.startSession(atSourceTime: .zero)
            firstPTS = pts
            var m = meta
            m["started_host_time"] = host        // CACurrentMediaTime when the first sample arrived
            m["first_pts"] = pts                 // that sample's PTS; output frame 0 == this time
            m["arrival_latency"] = host - pts    // ~one frame when PTS is on the host clock
            emit(m)
        }
        let slot = Int64(((pts - firstPTS) * Double(fps)).rounded())
        guard slot > lastSlot else { skipped += 1; return }   // two samples in one slot: keep the first
        fill(upTo: slot)
        if append(pixels, slot: slot) { captured += 1; lastBuffer = pixels }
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
            guard self.firstPTS >= 0 else {
                fail("stopped before the first frame arrived")
            }
            // Hold the last frame up to the stop instant so the file lasts as long as the take.
            let endSlot = max(self.lastSlot + 1, Int64(((stopHost - self.firstPTS) * Double(self.fps)).rounded()))
            self.fill(upTo: endSlot)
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
                      "dropped": self.dropped, "skipped": self.skipped])
                exit(0)
            }
        }
    }
}

var activeRecorder: Recorder?       // kept alive for the life of the process
var sigintSource: DispatchSourceSignal?

func cmdRecord(_ a: Args) {
    let needle = a.string("title-contains")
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

    SCShareableContent.getExcludingDesktopWindows(true, onScreenWindowsOnly: true) { content, error in
        guard let content = content else {
            fail("no shareable content (Screen Recording granted?): \(error?.localizedDescription ?? "unknown")", code: 3)
        }
        let matches = content.windows.filter {
            $0.isOnScreen && $0.windowLayer == 0 && ($0.title ?? "").contains(needle)
        }
        guard matches.count == 1, let win = matches.first else {
            let titles = matches.map { "\($0.owningApplication?.bundleIdentifier ?? "?"): \($0.title ?? "")" }
            fail("need exactly one on-screen window titled *\(needle)*, found \(matches.count): \(titles)")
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
case "front": cmdFront()
case "record": cmdRecord(Args(rest))
case "move": cmdMove(Args(rest))
case "click": cmdClick(Args(rest))
case "type": cmdType(Args(rest))
case "key": cmdKey(Args(rest))
default: fail("unknown subcommand \(argv[1])")
}

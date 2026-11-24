"""Frame pipeline: decode the capture, mask, affine onto the backdrop, bubble, captions,
cards, encode; plus the audio mix and the .srt.

render(rec_mov, segments, keys, captions, spec, out_mp4, ...) streams:
  ffmpeg (capture .mov -> rgb24 at a constant SRC_FPS) -> for each 30 fps output frame:
  retime.src_time(segments, t) -> nearest source frame -> account mask (window coords) ->
  PIL AFFINE/BICUBIC of the window (camera.at(keys, t), float, sub-pixel) over a soft shadow
  onto the navy backdrop, rounded corners -> photo bubble -> active caption ->
  ffmpeg libx264 (CRF 18, -preset slow, yuv420p). The title card is prepended and the end
  card appended (each <= MAX_CARD_S), crossfading over XFADE_S. A second ffmpeg pass muxes
  the audio with `-c:v copy`.

`captions` is [(start, end, png)] on the narration timeline: full-frame transparent PNGs
from cards.caption_png (cropped to their plate here). `keys` and `segments` are on the
narration timeline too; output t = TITLE_S + narration t.

The account mask (mask.json): {"rect": [x, y, w, h], "fill": [r, g, b]} in captured-window
pixels, calibrated by calibrate_mask() in the proof stage: from MASK_X_FRAC of the title bar
to the window's right edge, the title bar's height, filled with the title-bar colour sampled
at its left end. It is painted on the source frame BEFORE the transform, so it moves and
scales with the window.

Audio: narration WAVs concatenated, delayed by TITLE_S. With a `bed:` in
marketing/video/walkthrough-audio.yaml the voice ducks the bed through
make_short.audio_steps; without one it is the plain master loudnorm (-16 LUFS, -1.5 dBTP).
With no narration at all (proof) the track is silent.

Module top is stdlib-only; PIL and numpy are imported inside functions.
"""
import json
import math
import os
import pathlib
import subprocess
import sys
import time

from . import camera, retime

OUT_W, OUT_H = camera.FRAME_W, camera.FRAME_H
FPS = 30
SRC_FPS = 60
CRF, PRESET = 18, "slow"
BACKDROP_INNER = (0x24, 0x40, 0x6A)
BACKDROP_OUTER = (0x0E, 0x1B, 0x2E)
BACKDROP_REACH = 0.75          # the outer colour is reached at 75% of the centre-corner span
CORNER_OUT_PX = 16             # window corner radius in the wide shot (output px)
SHADOW_BLUR_OUT_PX = 40
SHADOW_DY_OUT_PX = 26
SHADOW_OPACITY = 0.55
SHADOW_DOWNSAMPLE = 4          # the shadow is a blur: computed and transformed at 1/4 res
MIP_BELOW = 0.75               # output px per window px below which the source is first
                               # box-reduced 2x: AFFINE/BICUBIC does not antialias, so a
                               # Retina window shrunk ~0.5x would shimmer in motion
BUBBLE_D_FRAC = 0.09           # spec: "roughly 9% of frame height"
BUBBLE_RING_PX = 4
BUBBLE_MARGIN_PX = 44
BUBBLE_SHADOW_BLUR_PX = 10
BUBBLE_SHADOW_DY_PX = 6
BUBBLE_SHADOW_OPACITY = 0.45
TITLE_S = 2.5
END_S = 3.0
MAX_CARD_S = 3.0
XFADE_S = 0.4
CAPTION_FADE_S = 0.2
MASK_X_FRAC = 0.60             # account area: from here to the window's right edge
TITLE_BAR_MIN_PT, TITLE_BAR_MAX_PT = 20, 40
MASK_COLOUR_TOL = 10
PHOTO = os.path.expanduser("~/kdesk-analytics/private/linkedin-photo.jpg")
ROOT = pathlib.Path(__file__).resolve().parents[3]
AUDIO_YAML = ROOT / "marketing" / "video" / "walkthrough-audio.yaml"


class ComposeError(RuntimeError):
    pass


# ---- stills ---------------------------------------------------------------------------------

def backdrop():
    """The navy radial gradient (#24406A -> #0E1B2E) at 1920x1080, lightly dithered so
    H.264 does not band it."""
    import numpy as np
    from PIL import Image
    ax, ay = camera.anchor()
    y, x = np.mgrid[0:OUT_H, 0:OUT_W].astype(np.float32)
    span = math.hypot(max(ax, OUT_W - ax), max(ay, OUT_H - ay)) * BACKDROP_REACH
    t = np.clip(np.hypot(x - ax, y - ay) / span, 0.0, 1.0)[..., None]
    inner = np.array(BACKDROP_INNER, np.float32)
    outer = np.array(BACKDROP_OUTER, np.float32)
    rgb = inner + (outer - inner) * t
    rgb += np.random.default_rng(842).uniform(-0.5, 0.5, rgb.shape).astype(np.float32)
    return Image.fromarray(np.clip(np.rint(rgb), 0, 255).astype(np.uint8), "RGB")


def _circle_mask(d, ss=4):
    from PIL import Image, ImageDraw
    big = Image.new("L", (d * ss, d * ss), 0)
    ImageDraw.Draw(big).ellipse((0, 0, d * ss - 1, d * ss - 1), fill=255)
    return big.resize((d, d), Image.LANCZOS)


def bubble(photo):
    """(RGBA image, (x, y)): the photo in a circle with a white ring and a soft shadow,
    bottom-left. None when the photo is missing."""
    if not photo or not os.path.exists(photo):
        return None
    from PIL import Image, ImageFilter
    d = int(round(OUT_H * BUBBLE_D_FRAC))
    ring = BUBBLE_RING_PX
    outer = d + 2 * ring
    pad = BUBBLE_SHADOW_BLUR_PX * 3 + BUBBLE_SHADOW_DY_PX
    canvas = Image.new("RGBA", (outer + 2 * pad, outer + 2 * pad), (0, 0, 0, 0))
    sh = Image.new("L", canvas.size, 0)
    sh.paste(_circle_mask(outer), (pad, pad + BUBBLE_SHADOW_DY_PX))
    sh = sh.filter(ImageFilter.GaussianBlur(BUBBLE_SHADOW_BLUR_PX))
    sh = sh.point(lambda v: int(v * BUBBLE_SHADOW_OPACITY))
    canvas.paste((0, 0, 0, 255), (0, 0) + canvas.size, sh)
    canvas.paste((255, 255, 255, 255), (pad, pad, pad + outer, pad + outer), _circle_mask(outer))
    img = Image.open(photo).convert("RGB")
    side = min(img.size)
    left, top = (img.width - side) // 2, (img.height - side) // 2
    img = img.crop((left, top, left + side, top + side)).resize((d, d), Image.LANCZOS)
    canvas.paste(img, (pad + ring, pad + ring), _circle_mask(d))
    x = BUBBLE_MARGIN_PX - pad
    y = OUT_H - BUBBLE_MARGIN_PX - outer - pad
    return canvas, (x, y)


def load_overlay(png):
    """A full-frame transparent PNG -> (RGBA cropped to its visible box, (x, y))."""
    from PIL import Image
    img = Image.open(png).convert("RGBA")
    if img.size != (OUT_W, OUT_H):
        raise ComposeError(f"{png}: overlay is {img.size}, expected {(OUT_W, OUT_H)}")
    box = img.getchannel("A").getbbox()
    if box is None:
        return None
    return img.crop(box), box[:2]


def load_card(png):
    from PIL import Image
    img = Image.open(png).convert("RGB")
    if img.size != (OUT_W, OUT_H):
        img = img.resize((OUT_W, OUT_H), Image.LANCZOS)
    return img


# ---- account mask -----------------------------------------------------------------------------

def apply_mask(img, mask):
    """Paint the account rect (window px) with its fill, in place, before any transform."""
    if not mask:
        return img
    x, y, w, h = (float(v) for v in mask["rect"])
    box = (int(math.floor(x)), int(math.floor(y)), int(math.ceil(x + w)), int(math.ceil(y + h)))
    img.paste(tuple(int(v) for v in mask["fill"]), box)
    return img


def calibrate_mask(img, scale):
    """mask.json for a captured window frame: the title bar's height is where the colour
    sampled at the bar's left end stops; the rect runs from MASK_X_FRAC of the width to the
    right edge."""
    import numpy as np
    a = np.asarray(img.convert("RGB")).astype(int)
    h, w = a.shape[:2]
    sx = int(round(6 * scale))            # left end of the bar, clear of the corner curve
    y0 = int(round(14 * scale))           # mid-bar, below the rounded top edge
    fill = a[y0, sx]
    lo, hi = int(round(TITLE_BAR_MIN_PT * scale)), int(round(TITLE_BAR_MAX_PT * scale))
    bar = hi
    for y in range(y0, min(hi, h)):
        if np.abs(a[y, sx] - fill).max() > MASK_COLOUR_TOL:
            bar = y
            break
    bar = max(lo, min(bar, hi))
    x0 = int(round(w * MASK_X_FRAC))
    return {"rect": [x0, 0, w - x0, bar], "fill": [int(v) for v in fill],
            "scale": float(scale), "window": [w, h]}


# ---- the window stage -------------------------------------------------------------------------

class Stage:
    """Everything that depends only on the window size, built once; per-camera transforms of
    the corner alpha and the shadow are cached (they repeat across every held frame)."""

    def __init__(self, win_w, win_h, photo=None):
        from PIL import Image, ImageDraw, ImageFilter
        self.w, self.h = int(win_w), int(win_h)
        self.base = camera.base_scale(self.w, self.h)
        self.backdrop = backdrop()
        r = CORNER_OUT_PX / self.base
        self.alpha = Image.new("L", (self.w, self.h), 0)
        ImageDraw.Draw(self.alpha).rounded_rectangle((0, 0, self.w - 1, self.h - 1),
                                                     radius=r, fill=255)
        self.alpha_half = self.alpha.reduce(2)
        ds = SHADOW_DOWNSAMPLE
        blur = SHADOW_BLUR_OUT_PX / self.base
        self.pad = 3 * blur + SHADOW_DY_OUT_PX / self.base
        sw, shh = int(math.ceil((self.w + 2 * self.pad) / ds)), int(math.ceil((self.h + 2 * self.pad) / ds))
        sh = Image.new("L", (sw, shh), 0)
        dy = SHADOW_DY_OUT_PX / self.base
        ImageDraw.Draw(sh).rounded_rectangle(
            (self.pad / ds, (self.pad + dy) / ds, (self.pad + self.w) / ds,
             (self.pad + dy + self.h) / ds), radius=r / ds, fill=255)
        sh = sh.filter(ImageFilter.GaussianBlur(blur / ds))
        self.shadow = sh.point(lambda v: int(round(v * SHADOW_OPACITY)))
        self.bubble = bubble(photo)
        self._key = None
        self._cached = None

    def _geometry(self, cam):
        if cam == self._key:
            return self._cached
        from PIL import Image
        x0, y0, x1, y1 = camera.window_box(cam, self.w, self.h)
        box = _clip((x0, y0, x1, y1))
        s = self.base * cam[0]
        p = self.pad * s
        sbox = _clip((x0 - p, y0 - p, x1 + p, y1 + p))
        geo = {"box": box, "sbox": sbox, "mip": s < MIP_BELOW}
        if box:
            data = camera.affine(cam, self.w, self.h, origin=box[:2])
            alpha = self.alpha
            if geo["mip"]:
                data = tuple(v / 2.0 for v in data)
                alpha = self.alpha_half
            geo["data"] = data
            geo["alpha"] = alpha.transform(_size(box), Image.AFFINE, data, Image.BICUBIC)
        if sbox:
            a, b, c, d, e, f = camera.affine(cam, self.w, self.h, origin=sbox[:2])
            ds = SHADOW_DOWNSAMPLE
            sdata = (a / ds, b, (c + self.pad) / ds, d, e / ds, (f + self.pad) / ds)
            geo["shadow"] = self.shadow.transform(_size(sbox), Image.AFFINE, sdata,
                                                  Image.BILINEAR)
        self._key, self._cached = cam, geo
        return geo

    def frame(self, win, cam, overlays=()):
        """One output frame (RGB 1920x1080) for window image `win` (RGB, window px, already
        masked) under camera `cam` = (scale, cx, cy)."""
        from PIL import Image
        if win.size != (self.w, self.h):
            raise ComposeError(f"window frame is {win.size}, stage is {(self.w, self.h)}")
        cam = tuple(float(v) for v in cam)
        geo = self._geometry(cam)
        out = self.backdrop.copy()
        if geo["sbox"]:
            out.paste((0, 0, 0), geo["sbox"], geo["shadow"])
        if geo["box"]:
            if geo["mip"]:
                win = win.reduce(2)
            moved = win.transform(_size(geo["box"]), Image.AFFINE, geo["data"], Image.BICUBIC)
            out.paste(moved, geo["box"], geo["alpha"])
        if self.bubble:
            img, xy = self.bubble
            out.paste(img, xy, img)
        for item in overlays:
            if item:
                img, xy = item
                out.paste(img, xy, img)
        return out


def _clip(box):
    x0, y0, x1, y1 = box
    b = (max(0, int(math.floor(x0))), max(0, int(math.floor(y0))),
         min(OUT_W, int(math.ceil(x1))), min(OUT_H, int(math.ceil(y1))))
    return b if b[2] > b[0] and b[3] > b[1] else None


def _size(box):
    return (box[2] - box[0], box[3] - box[1])


# ---- decode / encode --------------------------------------------------------------------------

def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    st = j["streams"][0]
    return int(st["width"]), int(st["height"]), float(j["format"]["duration"])


class FrameSource:
    """Forward-only reader of the capture at a constant SRC_FPS: get(i) is source frame i
    (time i / SRC_FPS). Holds the last frame past the end; never seeks backwards."""

    def __init__(self, path, w, h):
        import tempfile
        self.size = w * h * 3
        self.err = tempfile.TemporaryFile()      # a file, not a pipe: it can never fill up
        self.proc = subprocess.Popen(
            ["ffmpeg", "-v", "error"] + (["-hwaccel", "videotoolbox"]
                                         if sys.platform == "darwin" else [])
            + ["-i", str(path), "-vf", f"fps={SRC_FPS}", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-"],
            stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=self.err,
            bufsize=self.size)
        self.index = -1
        self.buf = None
        self.eof = False

    def get(self, i):
        while self.index < i and not self.eof:
            data = self.proc.stdout.read(self.size)
            if len(data) < self.size:
                self.eof = True
                break
            self.buf, self.index = data, self.index + 1
        if self.buf is None:
            self.proc.wait()
            self.err.seek(0)
            err = self.err.read().decode("utf-8", "replace").strip()
            raise ComposeError(f"the capture decoded to no frames: {err[-400:]}")
        return self.buf

    def close(self):
        self.proc.terminate()      # an early stop is expected: drop its broken-pipe noise
        if self.proc.stdout:
            self.proc.stdout.close()
        self.proc.wait()
        self.err.close()


def _encoder(path):
    return subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-s", f"{OUT_W}x{OUT_H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
         "-crf", str(CRF), "-preset", PRESET, "-pix_fmt", "yuv420p",
         "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
         "-movflags", "+faststart", str(path)],
        stdin=subprocess.PIPE)


def _caption_at(caps, t):
    """The caption overlay showing at narration time t, faded over CAPTION_FADE_S."""
    for start, end, item in caps:
        if item and start <= t < end:
            f = min(1.0, (t - start) / CAPTION_FADE_S, (end - t) / CAPTION_FADE_S)
            if f >= 1.0:
                return item
            img, xy = item
            faded = img.copy()
            faded.putalpha(img.getchannel("A").point(lambda v: int(v * f)))
            return faded, xy
    return None


def narration_seconds(audio_dir):
    from . import timeline
    b = timeline.beat_bounds(audio_dir)
    return b[-1][1] if b else 0.0


# Worker processes: each holds its own Stage and caption overlays; the parent decodes,
# dispatches (source frame, camera, t) in order with a bounded number in flight, and
# writes the finished frames to x264 in order. Streaming end to end: at most
# 2 x workers source frames are in memory.
_W = {}


def _worker_init(w, h, photo, captions, mask):
    _W["stage"] = Stage(w, h, photo)
    _W["caps"] = [(float(s), float(e), load_overlay(p)) for s, e, p in captions]
    _W["mask"] = mask
    _W["size"] = (w, h)


def _worker_frame(buf, cam, t):
    from PIL import Image
    win = Image.frombytes("RGB", _W["size"], buf)
    apply_mask(win, _W["mask"])
    return _W["stage"].frame(win, cam, (_caption_at(_W["caps"], t),)).tobytes()


def default_workers():
    return max(1, min(6, (os.cpu_count() or 2) - 2))


def render(rec_mov, segments, keys, captions, spec, out_mp4, *, mask=None, photo=PHOTO,
           title_png=None, end_png=None, duration=None, audio_dir=None, bed=None,
           workers=None, log=print):
    """Compose the walkthrough. Returns {frames, seconds, fps, out}. `workers` = compositor
    processes (default: cpu count - 2, at most 6; 0 = in this process)."""
    import collections
    import concurrent.futures
    import multiprocessing
    from PIL import Image
    if TITLE_S > MAX_CARD_S or END_S > MAX_CARD_S:
        raise ComposeError("cards are capped at MAX_CARD_S")
    out_mp4 = pathlib.Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    w, h, _ = probe(rec_mov)
    if duration is None:
        duration = narration_seconds(audio_dir) if audio_dir else segments[-1]["dst_end"]
    captions = [(float(s), float(e), str(p)) for s, e, p in captions]
    title = load_card(title_png) if title_png else None
    end = load_card(end_png) if end_png else None
    n_title = camera.frame_count(TITLE_S, FPS) if title else 0
    n_end = camera.frame_count(END_S, FPS) if end else 0
    n_body = camera.frame_count(duration, FPS)
    n_x = camera.frame_count(XFADE_S, FPS)
    workers = default_workers() if workers is None else int(workers)
    video = out_mp4.with_name(out_mp4.stem + ".video.mp4")
    pool = None
    if workers > 0:
        # An executor, not multiprocessing.Pool: a worker that dies raises BrokenProcessPool
        # here instead of leaving its frame's result to wait forever.
        pool = concurrent.futures.ProcessPoolExecutor(
            workers, mp_context=multiprocessing.get_context("spawn"),
            initializer=_worker_init, initargs=(w, h, photo, captions, mask))
        submit = lambda *a: pool.submit(_worker_frame, *a)          # noqa: E731
    else:
        _worker_init(w, h, photo, captions, mask)

        class _Done:
            def __init__(self, v):
                self.v = v

            def result(self):
                return self.v
        submit = lambda *a: _Done(_worker_frame(*a))                # noqa: E731
    enc = _encoder(video)
    src = FrameSource(rec_mov, w, h)
    t_start = time.monotonic()
    last = None
    pending = collections.deque()
    k_out = 0

    def emit(data):
        nonlocal last, k_out
        if title and k_out < n_x:
            frame = Image.blend(title, Image.frombytes("RGB", (OUT_W, OUT_H), data),
                                (k_out + 1) / (n_x + 1))
            data = frame.tobytes()
        if end and k_out == n_body - 1:
            last = Image.frombytes("RGB", (OUT_W, OUT_H), data)
        enc.stdin.write(data)
        k_out += 1

    try:
        if title:
            tb = title.tobytes()
            for _ in range(n_title):
                enc.stdin.write(tb)
        for k in range(n_body):
            t = k / FPS
            idx = int(round(retime.src_time(segments, t) * SRC_FPS))
            pending.append(submit(src.get(max(0, idx)), camera.at(keys, t), t))
            while len(pending) >= max(2, 2 * workers):
                emit(pending.popleft().result())
        while pending:
            emit(pending.popleft().result())
        if end:
            for j in range(n_end):
                frame = end if (last is None or j >= n_x) else \
                    Image.blend(last, end, (j + 1) / (n_x + 1))
                enc.stdin.write(frame.tobytes())
    finally:
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)
        src.close()
        enc.stdin.close()
        rc = enc.wait()
    elapsed = time.monotonic() - t_start
    if rc:
        raise ComposeError(f"x264 encode failed (rc {rc})")
    frames = n_title + n_body + n_end
    total = frames / FPS
    mux(video, out_mp4, total, n_title / FPS, audio_dir, bed)
    video.unlink()
    fps = frames / elapsed if elapsed > 0 else float("inf")
    log(f"composed {frames} frames ({total:.2f} s) in {elapsed:.1f} s = {fps:.1f} fps "
        f"-> {out_mp4}")
    return {"frames": frames, "seconds": total, "fps": fps, "out": str(out_mp4)}


# ---- audio ------------------------------------------------------------------------------------

def _make_short():
    here = str(pathlib.Path(__file__).resolve().parents[1])
    if here not in sys.path:
        sys.path.insert(0, here)
    import make_short
    return make_short


def load_bed(path=AUDIO_YAML):
    """make_short.Bed from walkthrough-audio.yaml's `bed:` ({src, lufs, target_lufs?,
    fade_in?, fade_out?}, src repo-relative), or None when there is no file or no bed. A
    configured bed whose file is missing refuses, by name."""
    path = pathlib.Path(path)
    if not path.exists():
        return None
    import yaml
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    raw = data.get("bed")
    if not raw:
        return None
    ms = _make_short()
    if raw.get("lufs") is None or float(raw["lufs"]) >= 0:
        raise ComposeError(f"{path}: bed.lufs must be the measured (negative) LUFS")
    src = pathlib.Path(os.path.expanduser(str(raw["src"])))
    src = src if src.is_absolute() else ROOT / src
    if not src.exists():
        raise ComposeError(f"{path}: bed.src {src} does not exist")
    return ms.Bed(src=str(src), lufs=float(raw["lufs"]),
                  target_lufs=float(raw.get("target_lufs", -22.0)),
                  fade_in=float(raw.get("fade_in", 0.6)),
                  fade_out=float(raw.get("fade_out", 1.2)))


def scene_wavs(audio_dir):
    from . import timeline
    n = len(timeline.beat_bounds(audio_dir))
    wavs = [os.path.join(audio_dir, f"scene_{i:02d}.wav") for i in range(n)]
    missing = [p for p in wavs if not os.path.exists(p)]
    if missing:
        raise ComposeError(f"narration WAVs missing: {missing}")
    return wavs


def audio_graph(n_voice, total, delay_s, bed):
    """(filter_complex, bed_input_index) for n_voice WAV inputs at 1..n_voice."""
    ms = _make_short()
    ms_delay = int(round(delay_s * 1000))
    ins = "".join(f"[{i}:a]" for i in range(1, n_voice + 1))
    steps = [f"{ins}concat=n={n_voice}:v=0:a=1,aformat=sample_rates=48000:"
             f"channel_layouts=stereo,adelay={ms_delay}|{ms_delay},"
             f"apad=whole_dur={total:.3f},atrim=0:{total:.3f}[voice]"]
    master = ms.Master()
    if bed is None:
        steps.append(f"[voice]{ms.loudnorm_filter(master)}[aout]")
        return ";".join(steps), None
    mix = ms.AudioMix(bed=bed, duck=ms.Duck(), sfx=None, master=master)
    bed_index = n_voice + 1
    steps += ms.audio_steps(mix, runtime=total, cuts=[], bed_index=bed_index, sfx_indexes=[],
                            voice="voice")
    return ";".join(steps), bed_index


def mux(video, out_mp4, total, delay_s, audio_dir=None, bed=None):
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(video)]
    if audio_dir:
        wavs = scene_wavs(audio_dir)
        for p in wavs:
            cmd += ["-i", p]
        graph, bed_index = audio_graph(len(wavs), total, delay_s, bed)
        if bed_index is not None:
            cmd += ["-stream_loop", "-1", "-i", bed.src]
        cmd += ["-filter_complex", graph, "-map", "0:v", "-map", "[aout]"]
    else:
        cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a"]
    cmd += ["-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{total:.3f}",
            "-movflags", "+faststart", str(out_mp4)]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode:
        raise ComposeError(f"audio mux failed: {res.stderr.strip()[-600:]}")


# ---- subtitles --------------------------------------------------------------------------------

SRT_MAX_WORDS = 9
SRT_MAX_S = 4.0


def _ts(t):
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def srt_cues(audio_dir, offset=TITLE_S):
    """[(start, end, text)] for the whole narration: words.json grouped into short cues,
    broken at sentence ends, SRT_MAX_WORDS words or SRT_MAX_S seconds."""
    from . import timeline
    out = []

    def flush(cur, s0):
        if cur:
            out.append((s0 + float(cur[0]["start"]) + offset, s0 + float(cur[-1]["end"]) + offset,
                        " ".join(str(x["text"]).strip() for x in cur)))

    for i, (s0, _end) in enumerate(timeline.beat_bounds(audio_dir)):
        with open(os.path.join(audio_dir, f"scene_{i:02d}.words.json"), encoding="utf-8") as f:
            words = json.load(f) or []
        cur = []
        for w in words:
            cur.append(w)
            text = str(w["text"]).strip()
            if (text.endswith((".", "?", "!")) or len(cur) >= SRT_MAX_WORDS
                    or float(w["end"]) - float(cur[0]["start"]) >= SRT_MAX_S):
                flush(cur, s0)
                cur = []
        flush(cur, s0)
    return out


def write_srt(audio_dir, out, offset=TITLE_S):
    lines = []
    for n, (s, e, text) in enumerate(srt_cues(audio_dir, offset), start=1):
        lines += [str(n), f"{_ts(s)} --> {_ts(e)}", text, ""]
    pathlib.Path(out).write_text("\n".join(lines), encoding="utf-8")
    return str(out)

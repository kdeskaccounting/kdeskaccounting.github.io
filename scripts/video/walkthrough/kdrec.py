"""Python side of kdrec, the Swift capture/input helper (kdrec/kdrec.swift).

Every kdrec subcommand prints one JSON object on stdout; an error prints {"error": ...} and
exits nonzero. Times are CACurrentMediaTime seconds (mach host clock), so an event logged
with `now()` and a frame captured by `record` share one clock: see frame_for_host_time().

Stdlib only. Nothing here touches the screen until a function actually runs the binary.
"""
import json
import pathlib
import signal
import subprocess
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SRC = HERE / "kdrec" / "kdrec.swift"
BIN = HERE.parent / "build" / "walkthrough" / "bin" / "kdrec"   # gitignored: scripts/video/build/
FRAMEWORKS = ("ScreenCaptureKit", "AVFoundation", "AppKit")  # the rest auto-link via import

MODIFIERS = {"cmd", "opt", "alt", "ctrl", "shift"}
KEYS = ({chr(c) for c in range(ord("a"), ord("z") + 1)} | {str(d) for d in range(10)}
        | {"return", "enter", "tab", "space", "esc", "delete", "fdelete", "up", "down",
           "left", "right", "home", "end", "pageup", "pagedown"}
        | {f"f{n}" for n in range(1, 13)}
        | set("-=[];',./`\\"))


class KdrecError(RuntimeError):
    pass


# ---- argument builders (pure) -------------------------------------------------------------

def _num(v):
    """Render a number without a trailing .0 so args stay stable and readable."""
    f = float(v)
    return str(int(f)) if f.is_integer() else repr(f)


def args_for_move(x, y, ms):
    if float(ms) < 0:
        raise ValueError(f"move duration must be >= 0 ms, got {ms}")
    return ["move", "--x", _num(x), "--y", _num(y), "--ms", _num(ms)]


def _bundle_args(bundle):
    """`--bundle ID`: kdrec checks the frontmost app is ID immediately before every posted
    mouse-down/up and key-down/up, and exits nonzero without posting on a mismatch."""
    if bundle is None:
        return []
    if not bundle:
        raise ValueError("bundle must be a non-empty bundle id")
    return ["--bundle", bundle]


def args_for_click(bundle=None):
    return ["click"] + _bundle_args(bundle)


def args_for_type(text, cps=9, seed=None, bundle=None):
    """Keystroke timing jitters ±25 % from a fixed seed (kdrec's default 842), so runs repeat."""
    if not text:
        raise ValueError("type needs non-empty text")
    if float(cps) <= 0:
        raise ValueError(f"cps must be > 0, got {cps}")
    args = ["type", "--text", text, "--cps", _num(cps)]
    if seed is not None:
        if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2 ** 63:
            raise ValueError(f"seed must be an int 0..2**63-1, got {seed!r}")
        args += ["--seed", str(seed)]
    return args + _bundle_args(bundle)


def normalise_combo(combo):
    parts = [p.strip().lower() for p in (combo or "").split("+")]
    if not parts or any(not p for p in parts):
        raise ValueError(f"bad key combo {combo!r}")
    *mods, key = parts
    bad = [m for m in mods if m not in MODIFIERS]
    if bad:
        raise ValueError(f"unknown modifier(s) {bad} in {combo!r}; allowed {sorted(MODIFIERS)}")
    if key not in KEYS:
        raise ValueError(f"unknown key {key!r} in {combo!r}")
    return "+".join(mods + [key])


def args_for_key(combo, bundle=None):
    return ["key", "--combo", normalise_combo(combo)] + _bundle_args(bundle)


def args_for_record(title_contains, fps, out, bundle=None):
    """`bundle` (e.g. com.microsoft.Excel) restricts the title match to that app's windows,
    so a browser tab with the same title cannot make the match ambiguous."""
    if not title_contains:
        raise ValueError("record needs a window-title substring")
    args = ["record", "--title-contains", title_contains]
    if bundle is not None:
        if not bundle:
            raise ValueError("bundle must be a non-empty bundle id")
        args += ["--bundle", bundle]
    return args + ["--fps", _num(fps), "--out", str(out)]


def frame_for_host_time(host_time, start, fps):
    """Frame index in a kdrec recording for a CACurrentMediaTime value.

    `start` is record's first JSON line. kdrec writes constant frame rate with output frame n
    showing the window as of first_pts + n/fps. ScreenCaptureKit stamps samples on the host
    clock, so first_pts is directly comparable with `now()`; started_host_time (when that
    sample reached kdrec) trails it by about a frame. If first_pts is ever NOT on the host
    clock (more than HOST_CLOCK_TOLERANCE away), fall back to started_host_time.
    """
    first = float(start["first_pts"])
    arrived = float(start["started_host_time"])
    base = first if abs(arrived - first) <= HOST_CLOCK_TOLERANCE else arrived
    return round((float(host_time) - base) * fps)


HOST_CLOCK_TOLERANCE = 0.5   # s; a real arrival latency is ~1 frame


def build_command(src, out):
    cmd = ["swiftc", "-O"]
    for fw in FRAMEWORKS:
        cmd += ["-framework", fw]
    return cmd + [str(src), "-o", str(out)]


# ---- running ------------------------------------------------------------------------------

def build(force=False):
    """Compile kdrec.swift into BIN if missing or older than the source. Returns the path."""
    if force or not BIN.exists() or BIN.stat().st_mtime < SRC.stat().st_mtime:
        BIN.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(build_command(SRC, BIN), capture_output=True, text=True)
        if r.returncode != 0:
            raise KdrecError(f"swiftc failed (rc {r.returncode}):\n{r.stderr}")
    return str(BIN)


def _parse(line, rc=0):
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        raise KdrecError(f"kdrec printed non-JSON (rc {rc}): {line!r}")
    if not isinstance(obj, dict):
        raise KdrecError(f"kdrec printed a non-object: {line!r}")
    if "error" in obj:
        raise KdrecError(obj["error"])
    if rc != 0:
        raise KdrecError(f"kdrec exited {rc}: {line!r}")
    return obj


def run(*args, binary=None, timeout=60):
    """Run one short-lived subcommand and return its JSON object."""
    r = subprocess.run([binary or str(BIN), *map(str, args)], capture_output=True, text=True,
                       timeout=timeout)
    lines = [l for l in r.stdout.splitlines() if l.strip()]
    if not lines:
        raise KdrecError(f"kdrec printed nothing (rc {r.returncode}): {r.stderr.strip()}")
    return _parse(lines[-1], r.returncode)


def now(binary=None):
    return float(run("now", binary=binary)["host_time"])


class Recording:
    """`kdrec record` as a background process: start() blocks until the first frame."""

    def __init__(self, title_contains, fps, out, binary=None, bundle=None):
        self.cmd = [binary or str(BIN), *args_for_record(title_contains, fps, out, bundle=bundle)]
        self.proc = None
        self.start_info = None
        self._err = None

    def _stderr(self):
        self._err.seek(0)
        return self._err.read().decode("utf-8", "replace").strip()

    def start(self, timeout=15):
        # stderr goes to a temp file, not a pipe nobody drains during a long take.
        self._err = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, stderr=self._err,
                                     text=True)
        import selectors
        sel = selectors.DefaultSelector()
        sel.register(self.proc.stdout, selectors.EVENT_READ)
        if not sel.select(timeout):
            self.proc.kill()
            self.proc.wait()
            raise KdrecError(f"record produced no first frame in {timeout}s")
        line = self.proc.stdout.readline()
        if not line:
            rc = self.proc.wait()
            raise KdrecError(f"record exited {rc} before the first frame: {self._stderr()}")
        try:
            self.start_info = _parse(line)
        except KdrecError:
            self.proc.kill()
            self.proc.wait()
            raise
        return self.start_info

    def stop(self, timeout=30):
        self.proc.send_signal(signal.SIGINT)
        try:
            out, _ = self.proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.communicate()
            raise KdrecError(f"record did not finish within {timeout}s of SIGINT; killed "
                             f"(the .mov is likely unusable): {self._stderr()}")
        lines = [l for l in out.splitlines() if l.strip()]
        if not lines:
            raise KdrecError(f"record printed nothing on stop (rc {self.proc.returncode}): "
                             f"{self._stderr()}")
        return _parse(lines[-1], self.proc.returncode)

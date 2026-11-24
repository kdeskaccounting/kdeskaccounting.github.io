"""Drive real Microsoft Excel for Mac through osascript, on a TEMP COPY of a pinned workbook.

The safety contract: open_copy() checks the source MD5, copies it into a fresh
`<tmp>/kdesk-wt-*/` directory and opens only that copy; every path handed to Excel or deleted
afterwards goes through assert_temp(), which refuses anything outside such a directory (and
names the original-workbook folders explicitly). close_no_save() always closes `saving no`.

The copy gets a unique name (`kdesk-wt-<rand>-<original name>`) because Excel addresses
workbooks by name; after opening, its `full name` must resolve to the temp copy.

Geometry: cell_rect() is AppleScript range geometry (sheet points; a single cell's merge
area) placed through the window's freeze/scroll state, x zoom/100, plus a per-sheet grid
origin in global screen points. pin() calibrates every visible sheet once per run by
selecting a candidate cell (A1 first; merged/oversized ones are skipped) and finding its green
selection border in one captured frame (calibrate()).

Pure parts (guards, script builders, parsers, geometry, border detection) are unit-tested;
anything that runs osascript or kdrec is live-only. Stdlib at module top; PIL/numpy are
imported inside the functions that need them.
"""
import hashlib
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from dataclasses import dataclass

from . import kdrec

EXCEL_APP = "Microsoft Excel"
EXCEL_BUNDLE = "com.microsoft.Excel"
TEMP_PREFIX = "kdesk-wt-"

# Folders that hold ORIGINAL workbooks. assert_temp() already refuses everything outside a
# kdesk-wt-* temp dir; these are named so the refusal says what it caught.
ORIGINAL_ROOTS = (
    pathlib.Path.home() / "kdeskaccountingtemplates",
    pathlib.Path.home() / "kdeskaccounting.github.io" / "dist" / "templates",
)

# Window top -> top of A1 in screen points. Collapsed ribbon: title/toolbar + tab row +
# formula bar + column header, ~130-170 pt; an expanded ribbon adds ~90. Tune live.
RIBBON_EXPANDED_ABOVE_PT = 200.0
DIALOG_MIN_SIDE_PT = 40          # untitled windows smaller than this are tooltips/cursors
CALIBRATION_TOL = (4.0, 0.03)    # px, fraction: measured size vs geometry x zoom x scale
# Tried in order until one is unmerged-or-small, fully on screen, and its border is found.
# A1 first (the brief), but on the pinned workbooks A1 is a merged title cell on every sheet.
CALIBRATION_CELLS = ("A1", "C5", "B8", "D6", "C10", "E12", "B14")
CHROME_PT = (120.0, 300.0)       # generous window chrome: row headers + scrollbar; ribbon etc.

_state = {}                      # path, dir, name, zoom, window, cal {sheet: Calibration}


class ExcelError(RuntimeError):
    pass


class SourceMismatch(ExcelError):
    pass


class NotATempCopy(ExcelError):
    pass


class AppearanceError(ExcelError):
    pass


class CalibrationError(ExcelError):
    pass


@dataclass(frozen=True)
class Calibration:
    origin_x: float      # global screen points of A1's top-left, unscrolled, no freeze
    origin_y: float
    zoom: int


# ---- source guard --------------------------------------------------------------------------

def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_md5(path, expected):
    got = md5_file(path)
    if got.lower() != str(expected).lower():
        raise SourceMismatch(f"md5 of {path} is {got}, spec pins {expected}: refusing to open")


def _under(path, root):
    try:
        pathlib.Path(path).relative_to(root)
        return True
    except ValueError:
        return False


def assert_temp(path):
    """Return the resolved path if it lies inside a `<tmp>/kdesk-wt-*/` dir; raise otherwise.

    Resolves symlinks and `..` first, so neither can smuggle an original past the check.
    """
    real = os.path.realpath(os.path.expanduser(str(path)))
    for root in ORIGINAL_ROOTS:
        if _under(real, os.path.realpath(root)):
            raise NotATempCopy(f"{path} resolves into the originals folder {root}: refusing")
    tmp = os.path.realpath(tempfile.gettempdir())
    if not _under(real, tmp):
        raise NotATempCopy(f"{path} is not under the temp dir {tmp}: refusing")
    parts = pathlib.Path(real).relative_to(tmp).parts
    if len(parts) < 2 or not parts[0].startswith(TEMP_PREFIX):
        raise NotATempCopy(f"{path} is not inside a {TEMP_PREFIX}* run dir under {tmp}")
    return real


# ---- refs and AppleScript builders (pure) --------------------------------------------------

_CELLS = re.compile(r"^\$?[A-Z]{1,3}\$?[1-9]\d*(:\$?[A-Z]{1,3}\$?[1-9]\d*)?$")


def parse_ref(ref):
    """'Setup!C11' -> ('Setup', 'C11'); "'Lease Schedule'!B5" -> ('Lease Schedule', 'B5');
    'c11' -> (None, 'C11')."""
    ref = (ref or "").strip()
    sheet = None
    if ref.startswith("'"):
        m = re.match(r"^'((?:[^']|'')+)'!(.*)$", ref)
        if not m:
            raise ValueError(f"bad cell reference {ref!r}")
        sheet, cells = m.group(1).replace("''", "'"), m.group(2)
    elif "!" in ref:
        sheet, cells = ref.split("!", 1)
        if not sheet:
            raise ValueError(f"bad cell reference {ref!r}")
    else:
        cells = ref
    cells = cells.upper()
    if not _CELLS.match(cells):
        raise ValueError(f"bad cell reference {ref!r}")
    return sheet, cells


def as_string(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _wb(name):
    return f"workbook {as_string(name)}"


def _sheet_expr(sheet, name):
    if sheet is None:
        return f"active sheet of {_wb(name)}"
    return f"worksheet {as_string(sheet)} of {_wb(name)}"


def _range_expr(ref, name):
    sheet, cells = parse_ref(ref)
    return f"range {as_string(cells)} of {_sheet_expr(sheet, name)}"


def _tell(*lines):
    body = "\n".join("    " + l for l in lines)
    return f'tell application "{EXCEL_APP}"\n{body}\nend tell'


def script_exists(name):
    return _tell(f"exists {_wb(name)}")


def script_full_name(name):
    return _tell(f"get full name of {_wb(name)}")


def script_visible_sheets(name):
    """Names of the workbook's visible worksheets, in tab order, one per line."""
    return _tell(f"set wb to {_wb(name)}",
                 'set out to ""',
                 # Excel answers a for-each repeat over (worksheets of wb) with a -50
                 # Parameter error: iterate by index (verified live 2026-11-23).
                 "set n to count of worksheets of wb",
                 "repeat with i from 1 to n",
                 "    set ws to worksheet i of wb",
                 "    if visible of ws is sheet visible then set out to out & name of ws & linefeed",
                 "end repeat",
                 "return out")


def script_active_sheet_name(name):
    return _tell(f"get name of active sheet of {_wb(name)}")


def script_activate_sheet(sheet, name):
    return _tell(f"activate object {_sheet_expr(sheet, name)}")


def script_value(ref, name):
    return _tell(f"get value of {_range_expr(ref, name)}")


GEOMETRY_KEYS = ("left", "top", "width", "height", "frozen", "split_row", "split_col",
                 "scroll_left", "scroll_top", "frozen_w", "frozen_h")


def script_geometry(ref, name):
    """Sheet-point geometry of the range (its MERGE AREA for a single cell, since that is
    what a selection outlines) plus the window state needed to place it on screen: freeze
    flag, split row/column, the scroll cell's left/top (scroll row/column are the SCROLLING
    pane's top-left when panes are frozen) and the frozen block's size. Order: GEOMETRY_KEYS.
    Errors if the ref's sheet isn't active: the window state belongs to the active sheet."""
    sheet, cells = parse_ref(ref)
    sh = _sheet_expr(sheet, name)
    lines = []
    if sheet is not None:
        lines.append(f"if name of active sheet is not {as_string(sheet)} then "
                     f"error {as_string(f'sheet {sheet} is not the active sheet')}")
    rng = _range_expr(ref, name)
    lines.append(f"set r to merge area of {rng}" if ":" not in cells else f"set r to {rng}")
    lines += [
        "set w to active window",
        "if freeze panes of w then",
        "    set fz to 1",
        "else",
        "    set fz to 0",
        "end if",
        "set spr to split row of w",
        "set spc to split column of w",
        # Positions come from column/row objects, never `get offset` from A1: when A1 is
        # merged (a title banner), Excel offsets from the merge area's far edge (C5 -> V5).
        f"set sh to {sh}",
        "set tlx to left position of column (scroll column of w) of sh",
        "set tly to top of row (scroll row of w) of sh",
        "set fbx to left position of column (spc + 1) of sh",
        "set fby to top of row (spr + 1) of sh",
        "return {left position of r, top of r, width of r, height of r, fz, spr, spc, "
        "tlx, tly, fbx, fby}",
    ]
    return _tell(*lines)


def script_select(ref, name, home=False):
    sheet, cells = parse_ref(ref)
    lines = []
    if sheet is not None:
        lines.append(f"activate object {_sheet_expr(sheet, name)}")
    if home:
        lines += ["set scroll row of active window to 1",
                  "set scroll column of active window to 1"]
    lines.append(f"select {_range_expr(ref, name)}")
    return _tell(*lines)


def _col_number(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n


def script_scroll_to(ref, name):
    """Scroll the active window so the ref's top-left cell is the scroll cell (top-left of
    the scrolling pane). The ref's sheet must already be active."""
    sheet, cells = parse_ref(ref)
    m = re.match(r"^\$?([A-Z]{1,3})\$?(\d+)", cells)
    lines = []
    if sheet is not None:
        lines.append(f"if name of active sheet is not {as_string(sheet)} then "
                     f"error {as_string(f'sheet {sheet} is not the active sheet')}")
    lines += [f"set scroll row of active window to {int(m.group(2))}",
              f"set scroll column of active window to {_col_number(m.group(1))}"]
    return _tell(*lines)


def script_scroll_state(name):
    """{scroll row, scroll column} of the active window (the scrolling pane's top-left)."""
    return _tell("return {scroll row of active window, scroll column of active window}")


def script_grid_signature(name):
    """The active window's usable (grid) area in points. An in-window message bar
    (Protected View, update links, sign-in) takes height from it, shifting the grid.

    READ-ONLY: it runs before every recorded action, so it must never `activate object` the
    workbook. Re-activating the workbook re-asserts the sheet AppleScript last activated
    (pin()'s starting sheet) and undoes a tab the recorder has just clicked (live proof,
    attempt 5). The recorder's front check already proves the workbook is the front window."""
    return _tell("return {usable width of active window, usable height of active window}")


def script_pin(name, x, y, width, height, zoom):
    x, y, width, height, zoom = (int(v) for v in (x, y, width, height, zoom))
    return _tell(
        "activate",
        f"activate object {_wb(name)}",
        "try",
        f"    set bounds of active window to {{{x}, {y}, {x + width}, {y + height}}}",
        "on error",
        f"    set left position of active window to {x}",
        f"    set top of active window to {y}",
        f"    set width of active window to {width}",
        f"    set height of active window to {height}",
        "end try",
        "set display formula bar to true",
        "set display status bar to true",
        f"set wb to {_wb(name)}",
        "set first_sheet to active sheet",
        "set n to count of worksheets of wb",                # index loop: a for-each
        "repeat with i from 1 to n",                         # over the collection is -50
        "    set ws to worksheet i of wb",
        "    if visible of ws is sheet visible then",      # hidden sheets can't be activated
        "        activate object ws",
        f"        set zoom of active window to {zoom}",
        "        set scroll row of active window to 1",
        "        set scroll column of active window to 1",
        "    end if",
        "end repeat",
        "activate object first_sheet",
    )


def script_close(name):
    return _tell(f"close {_wb(name)} saving no")


# ---- osascript output parsers (pure) -------------------------------------------------------

def parse_as_value(out):
    """Parse `osascript -s s` output for one value (source form: strings come quoted)."""
    out = out.strip()
    if out == "missing value":
        return None
    if out in ("true", "false"):
        return out == "true"
    if len(out) >= 2 and out[0] == '"' and out[-1] == '"':
        return re.sub(r'\\(.)', r"\1", out[1:-1])
    try:
        return float(out)
    except ValueError:
        return out


def parse_numbers(out):
    return [float(t) for t in re.findall(r"-?\d+(?:\.\d+)?(?:[Ee][-+]?\d+)?", out)]


# ---- geometry (pure) -----------------------------------------------------------------------

def geometry_from_numbers(nums):
    if len(nums) != len(GEOMETRY_KEYS):
        raise ExcelError(f"expected {len(GEOMETRY_KEYS)} geometry numbers, got {nums}")
    g = dict(zip(GEOMETRY_KEYS, (float(n) for n in nums)))
    g["frozen"] = bool(g["frozen"])
    return g


def view_offset(g):
    """(x, y) of the range's top-left in sheet points from the grid origin as displayed.

    Per axis: with no freeze the view starts at the scroll cell. With frozen panes the
    frozen block (from row/column 1) is always shown unscrolled, and the scrolling pane
    starts right after it at the scroll cell. Split-but-not-frozen windows are refused.
    """
    if not g["frozen"] and (g["split_row"] or g["split_col"]):
        raise ExcelError("window is split without frozen panes: unsupported")

    def axis(pos, frozen_size, scroll_pos):
        if g["frozen"] and pos < frozen_size:
            return pos                               # inside the frozen block
        return (frozen_size if g["frozen"] else 0.0) + pos - scroll_pos

    return (axis(g["left"], g["frozen_w"], g["scroll_left"]),
            axis(g["top"], g["frozen_h"], g["scroll_top"]))


def rect_from_geometry(g, cal):
    """Geometry dict (GEOMETRY_KEYS, sheet points) -> (x, y, w, h) in global screen points."""
    vx, vy = view_offset(g)
    f = cal.zoom / 100.0
    return (cal.origin_x + vx * f, cal.origin_y + vy * f, g["width"] * f, g["height"] * f)


def px_to_points(px, py, frame, scale):
    return (float(frame["x"]) + px / scale, float(frame["y"]) + py / scale)


def fits_for_calibration(g, zoom, win_w, win_h):
    """Is this selection small enough and wholly inside the visible grid of a win_w x win_h
    window (points), allowing CHROME_PT for headers, scrollbars, ribbon and formula bar?"""
    f = zoom / 100.0
    vx, vy = view_offset(g)
    w, h = g["width"] * f, g["height"] * f
    return (vx >= 0 and vy >= 0 and 20 <= w <= 600 and 10 <= h <= 150
            and vx * f + w <= win_w - CHROME_PT[0] and vy * f + h <= win_h - CHROME_PT[1])


def origin_from_cell(edges, g, zoom, frame, scale):
    """Grid origin from a selected cell's detected border (frame pixels, centre lines).

    Uses the RIGHT and BOTTOM edges only: a row-1 / column-A cell's left/top edges touch the
    header highlight, which merges into the border and drags those centre lines outwards.
    """
    w, h = g["width"], g["height"]
    vx, vy = view_offset(g)
    f = zoom / 100.0
    tol_px, tol_frac = CALIBRATION_TOL
    for what, measured, want in (("width", edges["right"] - edges["left"], w * f * scale),
                                 ("height", edges["bottom"] - edges["top"], h * f * scale)):
        if abs(measured - want) > max(tol_px, tol_frac * want):
            raise CalibrationError(
                f"selection {what} on screen is {measured:.1f} px, geometry x zoom x scale says "
                f"{want:.1f} px: Excel's points-to-screen mapping is not zoom/100 here")
    rx, by = px_to_points(edges["right"], edges["bottom"], frame, scale)
    return Calibration(origin_x=rx - (vx + w) * f, origin_y=by - (vy + h) * f, zoom=int(zoom))


def ribbon_expanded(grid_top_from_window_top):
    return grid_top_from_window_top > RIBBON_EXPANDED_ABOVE_PT


# ---- selection border detection (pure; numpy/PIL inside) -----------------------------------

def _rgb_array(img):
    import numpy as np
    if isinstance(img, (str, os.PathLike)):
        from PIL import Image
        with Image.open(img) as im:
            return np.asarray(im.convert("RGB"))
    if hasattr(img, "convert") and not isinstance(img, np.ndarray):
        return np.asarray(img.convert("RGB"))
    arr = np.asarray(img)
    return arr[..., :3]


def selection_green_mask(arr):
    """Excel's selection green (~#217346 / #107C41) with tolerance for capture colour drift."""
    a = arr.astype("int16")
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    return (r <= 90) & (g >= 90) & (g <= 175) & (g - r >= 50) & (g - b >= 25)


def _bars(mask, min_len, max_thick):
    """Thin bars of long runs along axis 1: [(c0, c1, e0, e1)] with c the row span
    (inclusive) and e the union of the runs' extents (end exclusive)."""
    import numpy as np
    done, open_ = [], []
    for y in range(mask.shape[0]):
        row = mask[y]
        if not row.any():
            done += open_
            open_ = []
            continue
        d = np.diff(np.concatenate(([0], row.astype("int8"), [0])))
        starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        segs = [(int(s), int(e)) for s, e in zip(starts, ends) if e - s >= min_len]
        nxt = []
        for s, e in segs:
            for bar in open_:
                ls, le = bar["last"]
                ov = min(e, le) - max(s, ls)
                if ov >= 0.8 * min(e - s, le - ls):
                    open_.remove(bar)
                    bar.update(c1=y, e0=min(bar["e0"], s), e1=max(bar["e1"], e), last=(s, e))
                    nxt.append(bar)
                    break
            else:
                nxt.append({"c0": y, "c1": y, "e0": s, "e1": e, "last": (s, e)})
        done += open_
        open_ = nxt
    done += open_
    return [(b["c0"], b["c1"], b["e0"], b["e1"]) for b in done
            if b["c1"] - b["c0"] + 1 <= max_thick]


def find_selection_edges(img, expect_w_px, expect_h_px, tol=0.25, max_thick=20, near=8):
    """Centre lines {left, top, right, bottom} (frame pixels) of the green selection border
    whose size best matches expect_w_px x expect_h_px. Raises CalibrationError if none.

    The border is found as four thin bars (two horizontal, two vertical) that close a
    rectangle, so solid green fills, header highlights and the fill handle do not match.
    """
    arr = _rgb_array(img)
    mask = selection_green_mask(arr)
    W, H = float(expect_w_px), float(expect_h_px)
    hbars = [(c0, c1, e0, e1, (c0 + c1) / 2.0)
             for c0, c1, e0, e1 in _bars(mask, (1 - tol) * W, max_thick)]
    vbars = [(c0, c1, e0, e1, (c0 + c1) / 2.0)
             for c0, c1, e0, e1 in _bars(mask.T, (1 - tol) * H, max_thick)]
    best = None
    for t in hbars:
        for b in hbars:
            dh = b[4] - t[4]
            if dh <= 0 or abs(dh - H) > tol * H:
                continue
            for l in vbars:
                if abs(l[4] - t[2]) > near or l[2] > t[4] + near or l[3] < b[4] - near:
                    continue
                for r in vbars:
                    dw = r[4] - l[4]
                    if dw <= 0 or abs(dw - W) > tol * W:
                        continue
                    if abs(r[4] - t[3]) > near or r[2] > t[4] + near or r[3] < b[4] - near:
                        continue
                    err = abs(dw - W) + abs(dh - H)
                    if best is None or err < best[0]:
                        best = (err, {"left": l[4], "top": t[4], "right": r[4],
                                      "bottom": b[4]})
    if best is None:
        raise CalibrationError(
            f"no selection border of ~{W:.0f}x{H:.0f} px found in the frame "
            f"({len(hbars)} horizontal / {len(vbars)} vertical green bars)")
    return best[1]


TAB_BAND_PT = 100       # the sheet-tab strip + status bar lie in the window's bottom 100 pt
TAB_BG_TOL = 6          # a pixel within this (max channel) of the strip's mode colour is bg
TAB_MIN_W_PT = 20       # narrower runs are glyphs (scroll arrows, "+"), not tabs
TAB_MIN_H_PT = 10       # a strip is at least this tall (a lone border row is not)
TAB_MAX_GAP_PT = 24     # tabs sit a few pt apart; a wider gap ends the strip (before "+")
TAB_ROW_MAX_MODE = 0.6  # a strip row is mostly tabs: its mode colour covers < 60 % of it


def _row_mode(row):
    import numpy as np
    vals, counts = np.unique(row, axis=0, return_counts=True)
    k = counts.argmax()
    return vals[k], counts[k] / float(len(row))


def _row_neutral_mode(row):
    """The most common NEUTRAL grey (channels within 4, mean 200-248) in a pixel row and its
    share of the row, or (None, 0.0). A strip of colour-coded tabs can be mostly colour, so its
    plain mode is a tab colour; the strip background is still its commonest grey."""
    import numpy as np
    vals, counts = np.unique(row, axis=0, return_counts=True)
    v = vals.astype("int16")
    ok = ((v.max(axis=1) - v.min(axis=1)) <= 4) & (v.mean(axis=1) >= 200) & (v.mean(axis=1) <= 248)
    if not ok.any():
        return None, 0.0
    k = np.flatnonzero(ok)[counts[ok].argmax()]
    return vals[k], counts[k] / float(len(row))


def _runs(flags, min_w):
    import numpy as np
    e = np.diff(np.concatenate(([0], flags.astype("int8"), [0])))
    return [(int(a), int(b)) for a, b in zip(np.flatnonzero(e == 1), np.flatnonzero(e == -1))
            if b - a >= min_w]


def find_tab_blocks(img, scale, band_pt=TAB_BAND_PT, neutral_bg=False):
    """Sheet tabs as pixel boxes [(x0, y0, x1, y1)] (ends exclusive), left to right (R21).

    Tabs may be colour-coded, so colour says nothing about which tab is which: the strip is
    segmented instead. In the frame's bottom band, a strip row has a neutral-grey mode
    colour that covers well under all of it, and at least two wide non-background runs; the
    LOWEST contiguous block of such rows at least TAB_MIN_H_PT tall (above the status bar)
    is the strip. A column is
    tab if it is non-background in most of the strip's rows (so tab text and the pointer do
    not split a tab). Runs narrower than TAB_MIN_W_PT are glyphs; the strip ends at the
    first gap wider than TAB_MAX_GAP_PT (the "+" and anything right of it)."""
    import numpy as np
    arr = _rgb_array(img).astype("int16")
    top = max(0, arr.shape[0] - int(round(band_pt * float(scale))))
    min_w = TAB_MIN_W_PT * float(scale)
    rows = []
    for y in range(top, arr.shape[0]):
        if neutral_bg:                      # mostly-coloured strip: bg = commonest grey
            mode, frac = _row_neutral_mode(arr[y])
            if mode is None or frac >= TAB_ROW_MAX_MODE:
                continue
            mode = mode.astype("int16")
        else:
            mode, frac = _row_mode(arr[y])
            neutral = int(mode.max()) - int(mode.min()) <= 4 and 200 <= int(mode.mean()) <= 248
            if not neutral or frac >= TAB_ROW_MAX_MODE:
                continue
        nonbg = np.abs(arr[y] - mode).max(axis=1) > TAB_BG_TOL
        if len(_runs(nonbg, min_w)) >= 2:
            rows.append((y, tuple(int(v) for v in mode)))
    blocks = []
    for y, mode in rows:
        if blocks and y - blocks[-1][-1][0] <= 2:
            blocks[-1].append((y, mode))
        else:
            blocks.append([(y, mode)])
    tall = [b for b in blocks if b[-1][0] - b[0][0] + 1 >= TAB_MIN_H_PT * float(scale)]
    if not tall:
        return []
    block = tall[-1]                    # the lowest tall block: the strip, not a border row
    ys = sorted(y for y, _ in block)
    mode = np.array(max(set(m for _, m in block), key=[m for _, m in block].count))
    strip = arr[ys[0]:ys[-1] + 1]
    votes = (np.abs(strip - mode).max(axis=2) > TAB_BG_TOL).mean(axis=0) >= 0.5
    runs = _runs(votes, min_w)
    tabs = runs[:1]
    for a, b in runs[1:]:
        if a - tabs[-1][1] > TAB_MAX_GAP_PT * float(scale):
            break
        tabs.append((a, b))
    return [(a, ys[0], b, ys[-1] + 1) for a, b in tabs]


TAB_DIVIDER_MAX_PT = 3   # a divider between plain (uncoloured) tabs is a thin vertical line
TAB_DIVIDER_FRAC = 0.85  # ...that is non-background in nearly every row of the strip
TAB_PLAIN_MIN_W_PT = 35  # a plain tab holds a sheet name; status-bar icon gaps are narrower


def find_plain_tab_blocks(img, scale, n, band_pt=TAB_BAND_PT):
    """Fallback for workbooks whose tabs are NOT colour-coded: inactive tabs share the strip's
    background and are separated only by thin divider lines; the active tab is a lighter block.
    The strip is the lowest block (>= TAB_MIN_H_PT tall) of neutral-grey rows above the status
    bar; inside its middle rows, dividers are thin full-height non-background columns and the
    active tab is a wide one. Tabs are the first `n` intervals between consecutive boundaries
    (left scroll arrows sit before the first divider; "+" comes after the last tab)."""
    import numpy as np
    arr = _rgb_array(img).astype("int16")
    s = float(scale)
    top = max(0, arr.shape[0] - int(round(band_pt * s)))
    rows = []
    for y in range(top, arr.shape[0]):
        mode, frac = _row_mode(arr[y])
        neutral = int(mode.max()) - int(mode.min()) <= 4 and 200 <= int(mode.mean()) <= 248
        if neutral and frac < 0.85:
            rows.append((y, tuple(int(v) for v in mode)))
    blocks = []
    for y, mode in rows:
        if blocks and y - blocks[-1][-1][0] <= 2:
            blocks[-1].append((y, mode))
        else:
            blocks.append([(y, mode)])
    tall = [b for b in blocks if b[-1][0] - b[0][0] + 1 >= TAB_MIN_H_PT * s]
    for block in reversed(tall):            # lowest first
        ys = [y for y, _ in block]
        mode = np.array(max(set(m for _, m in block), key=[m for _, m in block].count))
        cut = max(1, len(ys) // 6)
        y0, y1 = ys[cut], ys[-cut - 1] + 1
        strip = arr[y0:y1]
        dark = (np.abs(strip - mode).max(axis=2) > TAB_BG_TOL).mean(axis=0) >= TAB_DIVIDER_FRAC
        cols = _runs(dark, 1)
        points, thin = [], 0
        for a, b in cols:
            if b - a <= TAB_DIVIDER_MAX_PT * s:
                points.append((a + b) // 2)
                thin += 1
            elif b - a >= TAB_MIN_W_PT * s:
                points += [a, b]
        if thin < max(2, n - 2):            # a tab strip has a divider between most tabs
            continue
        points = sorted(set(points))
        ivals = [(a, b) for a, b in zip(points, points[1:]) if b - a >= TAB_PLAIN_MIN_W_PT * s]
        if len(ivals) >= n:
            return [(a, ys[0], b, ys[-1] + 1) for a, b in ivals[:n]]
    return []


def tabs_from_frame(img, frame, scale, sheets):
    """{sheet: (x, y, w, h) global points}: tab blocks mapped in order onto `sheets` (the
    visible sheets in tab order). Refuses unless there is exactly one block per sheet.
    Colour-coded tabs are segmented by colour; plain tabs fall back to divider lines."""
    blocks = find_tab_blocks(img, scale)
    if len(blocks) != len(sheets):
        # tabs so wide they are most of the strip: take the strip's grey as background
        wide = find_tab_blocks(img, scale, neutral_bg=True)
        if len(wide) == len(sheets):
            blocks = wide
    if not blocks:                          # no colour-coded tabs at all: plain strip
        blocks = find_plain_tab_blocks(img, scale, len(sheets))
    if len(blocks) != len(sheets):
        raise CalibrationError(
            f"found {len(blocks)} sheet tab(s) in the tab strip but the workbook has "
            f"{len(sheets)} visible sheet(s) {list(sheets)}: is the strip scrolled or too "
            "narrow for every tab?")
    out = {}
    for sheet, (x0, y0, x1, y1) in zip(sheets, blocks):
        x, y = px_to_points(x0, y0, frame, scale)
        out[sheet] = (x, y, (x1 - x0) / scale, (y1 - y0) / scale)
    return out


# ---- appearance / dialogs ------------------------------------------------------------------

def _read_interface_style():
    r = subprocess.run(["defaults", "read", "-g", "AppleInterfaceStyle"],
                       capture_output=True, text=True)
    if r.returncode != 0:            # key absent: Light
        return None
    return r.stdout.strip() or None


def check_light_appearance():
    """Raise if macOS is in Dark appearance. Never changes it: that is Stephen's setting."""
    style = _read_interface_style()
    if style and style.lower() == "dark":
        raise AppearanceError(
            "macOS appearance is Dark; the walkthrough needs Light. Ask Stephen to switch "
            "(System Settings > Appearance > Light) - this pipeline never changes it.")


def dialog_from_front(front, workbook_name):
    """Title of any frontmost-app window that isn't the workbook window, else None."""
    if front.get("app") != EXCEL_BUNDLE:
        return f"frontmost app is {front.get('app') or '?'}, not Excel"
    if not front.get("titles_visible", True):
        raise ExcelError("window titles are hidden: grant Screen Recording to this terminal")
    stem = os.path.splitext(workbook_name)[0]
    for w in front.get("windows", []):
        title = w.get("title") or ""
        if title and (workbook_name in title or stem in title):
            continue
        b = w.get("bounds") or {}
        if not title:
            if min(b.get("w", 0), b.get("h", 0)) < DIALOG_MIN_SIDE_PT:
                continue
            return (f"untitled layer-{w.get('layer')} window "
                    f"{b.get('w', 0):.0f}x{b.get('h', 0):.0f}")
        return title
    return None


# ---- live ----------------------------------------------------------------------------------

DEBUG_ENV = "KDESK_WT_DEBUG"


def debug_on():
    return os.environ.get(DEBUG_ENV) == "1"


def debug(msg):
    """Opt-in step log (KDESK_WT_DEBUG=1): stderr, monotonic-stamped. Off by default."""
    if debug_on():
        import sys
        print(f"[wt {time.monotonic():.3f}] {msg}", file=sys.stderr, flush=True)


def _osascript_raw(script):
    return subprocess.run(["osascript", "-s", "s", "-"], input=script, capture_output=True,
                          text=True, timeout=60)


def _debug_state():
    """Active sheet at workbook AND app level, plus the active workbook (debug only)."""
    name = _state.get("name")
    wb = f"name of active sheet of {_wb(name)}" if name else '"-"'
    r = _osascript_raw(_tell(f"return {{{wb}, name of active sheet, name of active workbook}}"))
    return (r.stdout or r.stderr).strip()


def osascript(script):
    t0 = time.monotonic()
    r = _osascript_raw(script)
    if debug_on():
        body = " | ".join(l.strip() for l in script.splitlines()[1:-1])
        out = (r.stdout.strip() if r.returncode == 0 else f"ERROR {r.stderr.strip()}")
        debug(f"osascript {time.monotonic() - t0:.3f}s: {body[:200]} -> {out[:160]} "
              f"|| state {_debug_state()}")
    if r.returncode != 0:
        raise ExcelError(f"osascript failed (rc {r.returncode}): {r.stderr.strip()}")
    return r.stdout.strip()


def _name():
    if "name" not in _state:
        raise ExcelError("no workbook open: call open_copy() first")
    return _state["name"]


def full_name_to_posix(full):
    """Excel's `full name` may be POSIX or HFS ('Macintosh HD:private:var:...')."""
    full = str(full)
    if full.startswith("/") or ":" not in full:
        return full
    return "/" + "/".join(full.split(":")[1:])


def launch_in_excel(path):
    """Open through LaunchServices (`open -a`), so a sandboxed Excel gets file access
    without an extra grant-access prompt."""
    r = subprocess.run(["open", "-a", EXCEL_APP, assert_temp(path)], capture_output=True,
                       text=True, timeout=60)
    if r.returncode != 0:
        raise ExcelError(f"open -a {EXCEL_APP} failed (rc {r.returncode}): {r.stderr.strip()}")


def wait_for_workbook(name, timeout):
    deadline = time.monotonic() + timeout
    while osascript(script_exists(name)) != "true":
        if time.monotonic() > deadline:
            try:
                seen = dialog_from_front(front(), name)
            except Exception as e:                       # report the timeout regardless
                seen = f"(front check failed: {e})"
            raise ExcelError(f"Excel did not open {name} within {timeout}s"
                             + (f"; Excel shows: {seen}" if seen else ""))
        time.sleep(0.5)


QUARANTINE = "com.apple.quarantine"


def check_no_external_links(path):
    """Refuse a workbook Excel would open with an "update links" bar or prompt (R13): an
    .xlsx is a zip, and external links live under xl/externalLinks/."""
    if not zipfile.is_zipfile(path):
        raise ExcelError(f"{path} is not an .xlsx (zip) workbook: refusing")
    with zipfile.ZipFile(path) as z:
        links = [n for n in z.namelist() if n.startswith("xl/externalLinks/")]
    if links:
        raise ExcelError(f"workbook has external links ({', '.join(links)}): Excel would "
                         "show an update-links bar mid-recording; remove them from the source")


def strip_quarantine(path, run=subprocess.run):
    """Remove com.apple.quarantine so Excel does not open the copy in Protected View (R13).
    Absent already is fine; still present afterwards raises."""
    run(["xattr", "-d", QUARANTINE, path], capture_output=True, text=True)
    left = run(["xattr", path], capture_output=True, text=True)
    if QUARANTINE in (left.stdout or "").split():
        raise ExcelError(f"could not remove {QUARANTINE} from {path}: Excel would open it in "
                         "Protected View")


def copy_name(src, name=None):
    """The file name the temp copy gets (Ruling R20): `name` if given, else the source's
    basename. It is what Excel's title bar shows on camera, so it is a clean name; the
    uniqueness lives in the kdesk-wt-* directory. A name without an extension takes the
    source's; a different extension, a path, or a dot-file is refused."""
    base = os.path.basename(src)
    if name is None:
        return base
    name = str(name).strip()
    if not name or "/" in name or "\\" in name or ":" in name or name.startswith("."):
        raise ValueError(f"workbook name {name!r} must be a plain file name")
    ext = os.path.splitext(base)[1]
    got = os.path.splitext(name)[1]
    if not got:
        return name + ext
    if got.lower() != ext.lower():
        raise ValueError(f"workbook name {name!r} must keep the source extension {ext}")
    return name


def open_copy(src, md5, timeout=30, launch=None, wait=None, name=None):
    """Check src's MD5, copy it into a fresh, unique kdesk-wt-* temp dir under a clean file
    name (copy_name: `name`, else the source basename), open the copy in Excel, and prove
    Excel's workbook of that name IS the copy.

    Excel addresses workbooks by name, so a same-named workbook already open (an original,
    say) is refused up front, and after opening, the workbook's `full name` must resolve to
    the temp copy or we abort without closing anything.
    """
    launch = launch or launch_in_excel
    wait = wait or wait_for_workbook
    src = os.path.expanduser(src)
    name = copy_name(src, name)
    check_md5(src, md5)
    d = tempfile.mkdtemp(prefix=TEMP_PREFIX)
    copy = os.path.join(d, name)
    shutil.copyfile(src, copy)
    copy = assert_temp(copy)
    check_md5(copy, md5)
    try:
        check_no_external_links(copy)
        strip_quarantine(copy)
    except ExcelError:
        shutil.rmtree(d, ignore_errors=True)
        raise
    _state.clear()
    if osascript(script_exists(name)) == "true":
        shutil.rmtree(d, ignore_errors=True)
        raise ExcelError(f"a workbook named {name} is already open in Excel: refusing")
    launch(copy)
    wait(name, timeout)
    opened = full_name_to_posix(parse_as_value(osascript(script_full_name(name))))
    if os.path.realpath(opened) != copy:
        # Not ours: never touch it (no close), just stop.
        raise ExcelError(f"Excel's workbook {name} is {opened}, not the temp copy {copy}: "
                         f"aborting without closing anything")
    _state.update(path=copy, dir=d, name=name)
    return copy


def front():
    return kdrec.run("front")


def workbook_name():
    return _name()


def grid_signature():
    return tuple(parse_numbers(osascript(script_grid_signature(_name()))))


def scroll_state():
    """(scroll row, scroll column) of the active window: changes whenever the sheet scrolls,
    including side effects (Enter, arrow keys, selecting a range)."""
    return tuple(int(v) for v in parse_numbers(osascript(script_scroll_state(_name()))))


def scroll_to(ref):
    osascript(script_scroll_to(ref, _name()))


def tab_rect(sheet):
    """(x, y, w, h) of the sheet's tab in global screen points (R5/R21): the tab strip is
    segmented once in pin() and its blocks mapped in order to the visible sheets."""
    tabs = _state.get("tabs") or {}
    if sheet not in tabs:
        raise ExcelError(f"no calibrated tab for sheet {sheet!r} (calibrated: "
                         f"{sorted(tabs)}); pin() measures every visible sheet's tab")
    return tabs[sheet]


TAB_CHAR_PT = 6.5        # rough width of a tab-label character at the strip's font size
TAB_PAD_PT = 30          # lock icon + padding around a tab label


def tab_truncated(sheet):
    """True if the sheet's measured tab is much narrower than its name needs: the strip is
    too narrow for every tab and this one is cut off at the edge. Clicking it makes Excel
    scroll the strip, which moves every other tab."""
    w = tab_rect(sheet)[2]
    return w < 0.6 * (len(sheet) * TAB_CHAR_PT + TAB_PAD_PT)


def remeasure_tabs(active):
    """Re-segment the tab strip from a fresh frame after Excel scrolled it. The strip shows a
    contiguous run of the visible sheets that includes `active`: ending at it when it is near
    the end (Excel scrolled right to reveal it), else starting at the first sheet."""
    sheets = visible_sheets()
    png, meta = grab_frame()
    scale = float(meta["scale"])
    blocks = find_tab_blocks(png, scale)
    if not 0 < len(blocks) <= len(sheets):
        blocks = find_tab_blocks(png, scale, neutral_bg=True)
    if not 0 < len(blocks) <= len(sheets):
        raise CalibrationError(f"re-measuring the tab strip found {len(blocks)} tab(s) for "
                               f"{len(sheets)} sheet(s)")
    m, i = len(blocks), sheets.index(active)
    start = i - m + 1 if i >= m - 1 else 0
    run = sheets[start:start + m]
    tabs = {}
    for sheet, (x0, y0, x1, y1) in zip(run, blocks):
        x, y = px_to_points(x0, y0, meta["window_frame"], scale)
        tabs[sheet] = (x, y, (x1 - x0) / scale, (y1 - y0) / scale)
    _state["tabs"] = tabs
    return tabs


def dialog_present():
    return dialog_from_front(front(), _name())


def value(ref):
    return parse_as_value(osascript(script_value(ref, _name())))


def select(ref, home=False):
    osascript(script_select(ref, _name(), home=home))


def visible_sheets():
    return [l for l in parse_as_value(osascript(script_visible_sheets(_name()))).splitlines()
            if l]


def active_sheet():
    return parse_as_value(osascript(script_active_sheet_name(_name())))


def activate_sheet(sheet):
    osascript(script_activate_sheet(sheet, _name()))


def geometry(ref):
    return geometry_from_numbers(parse_numbers(osascript(script_geometry(ref, _name()))))


def cell_rect(ref):
    """(x, y, w, h) of the cell (its merge area) or range in global screen points.
    Needs the ref's sheet to be active and calibrated (pin() calibrates every visible one)."""
    cals = _state.get("cal") or {}
    sheet, _ = parse_ref(ref)
    if not cals:
        raise ExcelError("grid origin unknown: calibrate() once per run first")
    sheet = sheet or active_sheet()
    if sheet not in cals:
        raise ExcelError(f"sheet {sheet!r} was not calibrated: calibrate() it first")
    return rect_from_geometry(geometry(ref), cals[sheet])


def set_live_capture(meta):
    """While a take is recording, grab_frame must not start a second kdrec: when that second
    kdrec exits, replayd stops EVERY session of the (bundle-less) kdrec client, the take
    included ("application connection being interrupted"). Pass the take's start meta to
    switch grab_frame to /usr/sbin/screencapture of the window's region; None switches back."""
    _state["live_meta"] = meta


def grab_frame(out_dir=None, seconds=0.4):
    """One captured frame of the workbook window -> (png path, record meta incl.
    window_frame and scale)."""
    out_dir = out_dir or _state.get("dir") or tempfile.mkdtemp(prefix=TEMP_PREFIX)
    live = _state.get("live_meta")
    if live:
        png = os.path.join(out_dir, "live.png")
        if os.path.exists(png):
            os.remove(png)
        f = live["window_frame"]
        r = subprocess.run(["screencapture", "-x", "-R",
                            f"{f['x']},{f['y']},{f['w']},{f['h']}", png],
                           capture_output=True, text=True)
        if r.returncode != 0 or not os.path.exists(png):
            raise ExcelError(f"screencapture failed during the take: {r.stderr.strip()}")
        return png, live
    mov = os.path.join(out_dir, "calib.mov")
    png = os.path.join(out_dir, "calib.png")
    rec = kdrec.Recording(os.path.splitext(_name())[0], 60, mov)
    meta = rec.start()
    time.sleep(seconds)
    rec.stop()
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-sseof", "-0.1", "-i", mov,
                        "-frames:v", "1", "-update", "1", png], capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(png):
        raise ExcelError(f"could not extract a frame from {mov}: {r.stderr.strip()}")
    return png, meta


def calibrate(cells=CALIBRATION_CELLS):
    """Calibrate the ACTIVE sheet: scroll home, then select candidate cells in turn until
    one (merge area included) fits on screen and its border is found in one frame. The
    origin is per sheet because the row-header width depends on the row numbers shown."""
    zoom, win = _state.get("zoom"), _state.get("window")
    if zoom is None or win is None:
        raise ExcelError("call pin() before calibrate(): zoom/window unknown")
    sheet = active_sheet()
    select("A1", home=True)
    reasons = []
    for cell in cells:
        g = geometry(cell)
        if not fits_for_calibration(g, zoom, win[0], win[1]):
            reasons.append(f"{cell}: {g['width']:.0f}x{g['height']:.0f} pt doesn't fit")
            continue
        select(cell)
        time.sleep(0.3)
        png, meta = grab_frame()
        scale = float(meta["scale"])
        f = zoom / 100.0
        try:
            edges = find_selection_edges(png, g["width"] * f * scale, g["height"] * f * scale)
            cal = origin_from_cell(edges, g, zoom, meta["window_frame"], scale)
        except CalibrationError as e:
            reasons.append(f"{cell}: {e}")
            continue
        _state.setdefault("cal", {})[sheet] = cal
        _state["window_frame"] = meta["window_frame"]
        _state["last_frame"] = (png, meta)
        select("A1", home=True)
        return cal
    raise CalibrationError(f"could not calibrate sheet {sheet!r}: " + "; ".join(reasons))


MIN_WINDOW_H = 800.0      # pt; Excel picks its own top/height (R17), but not below this
BOUNDS_TOL_PT = 2.0


def accept_bounds(actual, want):
    """Ruling R17: Excel ignores the requested top and clamps the height (on the 1512x982 pt
    display {36,60,1440,900} comes back as y 33, h 888). x and w must match within
    BOUNDS_TOL_PT; y and h are taken as Excel reports them, provided h >= MIN_WINDOW_H.
    Returns the actual bounds as floats {x, y, w, h}."""
    try:
        b = {k: float(actual[k]) for k in ("x", "y", "w", "h")}
    except (KeyError, TypeError, ValueError):
        raise ExcelError(f"window bounds are {actual}: unreadable, wanted {want}")
    for k in ("x", "w"):
        if abs(b[k] - float(want[k])) > BOUNDS_TOL_PT:
            raise ExcelError(f"window bounds are {actual}, wanted {want}: {k} differs")
    if b["h"] < MIN_WINDOW_H:
        raise ExcelError(f"window bounds are {actual}, wanted {want}: height under "
                         f"{MIN_WINDOW_H:.0f} pt")
    return b


def pin(width=1440, height=860, zoom=125, x=36, y=33):
    """Window bounds + zoom on every visible sheet + formula bar on; refuse Dark appearance;
    collapse the ribbon (cmd+opt+r via kdrec) if it is expanded. Calibrates every visible
    sheet, then returns to the sheet that was active. Excel may move the top and clamp the
    height (accept_bounds); the ACTUAL bounds are kept in _state["bounds"] and used."""
    check_light_appearance()
    osascript(script_pin(_name(), x, y, width, height, zoom))
    _state["zoom"] = int(zoom)
    _state["cal"] = {}
    _state["tabs"] = {}
    time.sleep(0.5)
    b = accept_bounds(front().get("bounds") or {}, {"x": x, "y": y, "w": width, "h": height})
    _state["bounds"] = b
    _state["window"] = (b["w"], b["h"])
    y = b["y"]
    # Excel scrolls the tab strip to keep the active tab in view: start from the first visible
    # sheet so the strip is scrolled home before its tabs are measured.
    first = visible_sheets()[0]
    activate_sheet(first)
    time.sleep(0.3)
    cal = calibrate()
    if ribbon_expanded(cal.origin_y - y):
        kdrec.run(*kdrec.args_for_key("cmd+opt+r"))
        time.sleep(0.8)
        cal = calibrate()
        if ribbon_expanded(cal.origin_y - y):
            raise ExcelError(f"ribbon still looks expanded after cmd+opt+r "
                             f"(grid top {cal.origin_y - y:.0f} pt below window top)")
    sheets = visible_sheets()
    # R21: one frame, any sheet active: segment the tab strip and map blocks to sheets
    png, meta = _state["last_frame"]
    _state["tabs"] = tabs_from_frame(png, meta["window_frame"], float(meta["scale"]), sheets)
    for sheet in sheets:
        if sheet != first:
            activate_sheet(sheet)
            calibrate()
    activate_sheet(first)
    return dict(_state["cal"])


def close_no_save():
    """Close the temp copy without saving; delete its temp dir only once Excel confirms the
    workbook is gone (a failed close keeps the copy, and raises)."""
    if "name" not in _state:
        return
    name = _state["name"]
    osascript(script_close(name))
    if osascript(script_exists(name)) != "false":
        raise ExcelError(f"{name} is still open after close; temp copy kept")
    d = assert_temp(os.path.join(_state["dir"], name))
    shutil.rmtree(os.path.dirname(d), ignore_errors=True)
    _state.clear()

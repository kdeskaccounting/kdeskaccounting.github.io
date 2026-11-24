"""excel: guards, AppleScript builders, geometry and border detection are pure; anything that
drives Excel is live-only (KDESK_LIVE_MAC=1, after Stephen grants Automation/Accessibility).
"""
import os
import pathlib
import tempfile

import pytest

from walkthrough import excel

live = pytest.mark.skipif(os.environ.get("KDESK_LIVE_MAC") != "1",
                          reason="live Mac test: set KDESK_LIVE_MAC=1")

MAIN_CHECKOUT = pathlib.Path.home() / "kdeskaccounting.github.io"


# ---- md5 / temp guard ----------------------------------------------------------------------

def test_md5_mismatch_raises(tmp_path):
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"not the pinned workbook")
    with pytest.raises(excel.SourceMismatch, match="md5"):
        excel.check_md5(str(f), "1853a0181700af2338a61b3e67bae06f")


def test_md5_match_passes(tmp_path):
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"abc")
    assert excel.check_md5(str(f), "900150983CD24FB0D6963F7D28E17F72") is None


def test_open_copy_refuses_before_copying_on_mismatch(tmp_path, monkeypatch):
    f = tmp_path / "book.xlsx"
    f.write_bytes(b"abc")
    calls = []
    monkeypatch.setattr(excel, "osascript", lambda s: calls.append(s) or "")
    with pytest.raises(excel.SourceMismatch):
        excel.open_copy(str(f), "0" * 32)
    assert calls == []


@pytest.mark.parametrize("path", [
    "~/kdeskaccountingtemplates/templates/asc842/ASC_842_Lease_Accounting_Workbook_v2.1.xlsx",
    str(MAIN_CHECKOUT / "dist" / "templates" / "asc842.xlsx"),
    "/Users/someone/Desktop/book.xlsx",
    os.path.join(tempfile.gettempdir(), "book.xlsx"),            # temp, but not our run dir
])
def test_refuses_original_path(path):
    with pytest.raises(excel.NotATempCopy):
        excel.assert_temp(path)


def test_refuses_dotdot_escape_from_temp_copy():
    d = tempfile.mkdtemp(prefix=excel.TEMP_PREFIX)
    try:
        sneaky = os.path.join(d, "..", "..", "..", "Users", "x", "book.xlsx")
        with pytest.raises(excel.NotATempCopy):
            excel.assert_temp(sneaky)
    finally:
        os.rmdir(d)


def test_refuses_symlink_to_original(tmp_path):
    d = tempfile.mkdtemp(prefix=excel.TEMP_PREFIX)
    target = MAIN_CHECKOUT / "dist" / "templates" / "x.xlsx"
    link = os.path.join(d, "book.xlsx")
    try:
        os.symlink(str(target), link)
        with pytest.raises(excel.NotATempCopy):
            excel.assert_temp(link)
    finally:
        os.unlink(link)
        os.rmdir(d)


def test_accepts_file_in_run_temp_dir():
    d = tempfile.mkdtemp(prefix=excel.TEMP_PREFIX)
    try:
        p = os.path.join(d, "book.xlsx")
        assert excel.assert_temp(p) == os.path.realpath(p)
    finally:
        os.rmdir(d)


def test_open_copy_copies_into_temp_and_opens_only_the_copy(tmp_path, monkeypatch):
    src = tmp_path / "Book One.xlsx"
    src.write_bytes(b"abc")
    scripts = []
    monkeypatch.setattr(excel, "osascript", lambda s: scripts.append(s) or "")
    monkeypatch.setattr(excel, "_state", {})
    copy = excel.open_copy(str(src), "900150983cd24fb0d6963f7d28e17f72")
    try:
        assert copy != str(src)
        assert excel.assert_temp(copy) == copy
        assert pathlib.Path(copy).read_bytes() == b"abc"
        assert len(scripts) == 1
        assert copy in scripts[0] and str(tmp_path) not in scripts[0]
        assert excel._state["name"] == "Book One.xlsx"
    finally:
        os.unlink(copy)
        os.rmdir(os.path.dirname(copy))


# ---- refs / AppleScript builders ----------------------------------------------------------

@pytest.mark.parametrize("ref, want", [
    ("Setup!C11", ("Setup", "C11")),
    ("'Lease Schedule'!B5", ("Lease Schedule", "B5")),
    ("'Bob''s'!A1:B2", ("Bob's", "A1:B2")),
    ("c11", (None, "C11")),
    ("Setup!$C$11", ("Setup", "$C$11")),
])
def test_parse_ref(ref, want):
    assert excel.parse_ref(ref) == want


@pytest.mark.parametrize("ref", ["", "Setup!", "Setup!11C", "A1;B2", "Setup!A1 B2"])
def test_parse_ref_rejects(ref):
    with pytest.raises(ValueError):
        excel.parse_ref(ref)


def test_as_string_escapes():
    assert excel.as_string('a "b" \\c') == '"a \\"b\\" \\\\c"'


def test_script_open_uses_posix_file():
    s = excel.script_open('/private/var/x/kdesk-wt-1/My "Book".xlsx')
    assert 'tell application "Microsoft Excel"' in s
    assert 'open (POSIX file "/private/var/x/kdesk-wt-1/My \\"Book\\".xlsx")' in s


def test_script_value_targets_named_workbook_and_sheet():
    s = excel.script_value("Setup!C11", "Book.xlsx")
    assert 'get value of range "C11" of worksheet "Setup" of workbook "Book.xlsx"' in s


def test_script_value_without_sheet_uses_active_sheet():
    s = excel.script_value("C11", "Book.xlsx")
    assert 'range "C11" of active sheet of workbook "Book.xlsx"' in s


def test_script_geometry_reads_range_and_scroll_cell():
    s = excel.script_geometry("Setup!B5", "Book.xlsx")
    for bit in ("left position", "top", "width", "height", "scroll row of active window",
                "scroll column of active window", "get offset", 'range "B5" of worksheet "Setup"'):
        assert bit in s, bit


def test_script_pin_sets_bounds_zoom_every_sheet_and_formula_bar():
    s = excel.script_pin("Book.xlsx", 36, 60, 1440, 900, 125)
    assert "set bounds of active window to {36, 60, 1476, 960}" in s
    assert "set left position of active window to 36" in s       # fallback if bounds fails
    assert "repeat with ws in (worksheets of wb)" in s
    assert "set zoom of active window to 125" in s
    assert "set display formula bar to true" in s
    assert "activate object first_sheet" in s            # returns to the sheet it started on


def test_script_close_never_saves():
    s = excel.script_close("Book.xlsx")
    assert 'close workbook "Book.xlsx" saving no' in s
    assert "saving yes" not in s


def test_script_select_and_home():
    s = excel.script_select("Setup!A1", "Book.xlsx", home=True)
    assert 'activate object worksheet "Setup" of workbook "Book.xlsx"' in s
    assert "set scroll row of active window to 1" in s
    assert "set scroll column of active window to 1" in s
    assert 'select range "A1"' in s
    assert "scroll row" not in excel.script_select("Setup!B5", "Book.xlsx")


def test_script_geometry_refuses_inactive_sheet():
    s = excel.script_geometry("Setup!B5", "Book.xlsx")
    assert 'if name of active sheet is not "Setup" then error' in s


@pytest.mark.parametrize("out, want", [
    ("0.0525", 0.0525), ("42.0", 42.0), ("-1.5E-6", -1.5e-6), ('"Setup"', "Setup"),
    ('"say \\"hi\\""', 'say "hi"'), ("missing value", None), ("true", True), ('""', ""),
])
def test_parse_as_value(out, want):
    assert excel.parse_as_value(out) == want


def test_parse_numbers():
    assert excel.parse_numbers("{12.0, 34.5, 64, 20.25, 0.0, 0}") == [12.0, 34.5, 64.0, 20.25,
                                                                      0.0, 0.0]


def test_osascript_errors_raise(monkeypatch):
    class R:
        returncode = 1
        stdout = ""
        stderr = "execution error: Microsoft Excel got an error (-1728)"
    monkeypatch.setattr(excel.subprocess, "run", lambda *a, **k: R())
    with pytest.raises(excel.ExcelError, match="-1728"):
        excel.osascript("x")


# ---- appearance / dialogs ------------------------------------------------------------------

def test_appearance_dark_raises_and_asks_stephen(monkeypatch):
    monkeypatch.setattr(excel, "_read_interface_style", lambda: "Dark")
    with pytest.raises(excel.AppearanceError, match="Stephen"):
        excel.check_light_appearance()


def test_appearance_light_ok(monkeypatch):
    monkeypatch.setattr(excel, "_read_interface_style", lambda: None)
    excel.check_light_appearance()


def _front(windows, app="com.microsoft.Excel", visible=True):
    return {"app": app, "windows": windows, "titles_visible": visible}


def _w(title, layer=0, w=1440, h=900):
    return {"title": title, "layer": layer, "bounds": {"x": 0, "y": 0, "w": w, "h": h}}


def test_dialog_none_when_only_workbook():
    assert excel.dialog_from_front(_front([_w("Book.xlsx")]), "Book.xlsx") is None


def test_dialog_matches_workbook_title_without_extension():
    assert excel.dialog_from_front(_front([_w("Book")]), "Book.xlsx") is None


def test_dialog_names_other_window_any_layer():
    f = _front([_w("Microsoft Excel", layer=8, w=420, h=180), _w("Book.xlsx")])
    assert excel.dialog_from_front(f, "Book.xlsx") == "Microsoft Excel"


def test_dialog_names_untitled_window():
    f = _front([_w("Book.xlsx"), _w("", layer=3, w=500, h=300)])
    assert "untitled" in excel.dialog_from_front(f, "Book.xlsx")


def test_dialog_ignores_tiny_untitled_window():
    f = _front([_w("Book.xlsx"), _w("", layer=101, w=12, h=12)])
    assert excel.dialog_from_front(f, "Book.xlsx") is None


def test_dialog_reports_other_frontmost_app():
    f = _front([_w("Inbox")], app="com.apple.mail")
    assert "com.apple.mail" in excel.dialog_from_front(f, "Book.xlsx")


def test_dialog_needs_visible_titles():
    with pytest.raises(excel.ExcelError, match="Screen Recording"):
        excel.dialog_from_front(_front([_w("")], visible=False), "Book.xlsx")


# ---- geometry ------------------------------------------------------------------------------

def test_rect_from_geometry_scales_by_zoom_and_adds_origin():
    cal = excel.Calibration(origin_x=100.0, origin_y=200.0, zoom=125)
    # B5 at left 64, top 80, 64x20 pt; sheet not scrolled (scroll cell A1 at 0,0)
    assert excel.rect_from_geometry([64, 80, 64, 20, 0, 0], cal) == (180.0, 300.0, 80.0, 25.0)


def test_rect_from_geometry_subtracts_scroll_cell():
    cal = excel.Calibration(origin_x=100.0, origin_y=200.0, zoom=100)
    # scrolled so row 3 (top 40) is the first visible row
    assert excel.rect_from_geometry([64, 80, 64, 20, 0, 40], cal) == (164.0, 240.0, 64.0, 20.0)


def test_cell_rect_requires_calibration(monkeypatch):
    monkeypatch.setattr(excel, "_state", {"name": "Book.xlsx"})
    with pytest.raises(excel.ExcelError, match="calibrate"):
        excel.cell_rect("B5")


def test_px_to_points():
    frame = {"x": 36.0, "y": 60.0, "w": 1440.0, "h": 900.0}
    assert excel.px_to_points(200, 100, frame, 2.0) == (136.0, 110.0)


def test_origin_from_a1_uses_right_and_bottom_edges():
    # A1 64x20 pt at zoom 125 -> 80x25 pt -> 160x50 px at scale 2. The left/top edges are
    # polluted by the header highlight; only right/bottom should matter.
    edges = {"left": 98.5, "top": 39.0, "right": 260.0, "bottom": 90.0}
    frame = {"x": 36.0, "y": 60.0, "w": 1440.0, "h": 900.0}
    cal = excel.origin_from_a1(edges, [0, 0, 64, 20, 0, 0], 125, frame, 2.0)
    assert cal.origin_x == pytest.approx(36 + 260 / 2 - 80)
    assert cal.origin_y == pytest.approx(60 + 90 / 2 - 25)
    assert cal.zoom == 125


def test_origin_from_a1_rejects_scale_mismatch():
    edges = {"left": 100.0, "top": 40.0, "right": 300.0, "bottom": 90.0}   # 200 px wide
    frame = {"x": 0.0, "y": 0.0, "w": 1440.0, "h": 900.0}
    with pytest.raises(excel.CalibrationError, match="width"):
        excel.origin_from_a1(edges, [0, 0, 64, 20, 0, 0], 125, frame, 2.0)   # expects 160


def test_ribbon_expanded_heuristic():
    assert excel.ribbon_expanded(grid_top_from_window_top=260.0)
    assert not excel.ribbon_expanded(grid_top_from_window_top=150.0)


# ---- selection border detection (synthetic) ------------------------------------------------

GREEN = (33, 115, 70)


def _sheet(w=900, h=600):
    np = pytest.importorskip("numpy")
    img = np.full((h, w, 3), 255, dtype=np.uint8)
    img[:, ::160] = (218, 220, 224)                # vertical gridlines every 160 px
    img[::50, :] = (218, 220, 224)                 # horizontal gridlines every 50 px
    img[60:110, 400:560] = (16, 124, 65)           # a solid green fill (formatting, not a border)
    return img


def _border(img, left, top, right, bottom, t=5, handle=True):
    # Excel draws the border centred on the gridlines; t px thick
    a, b = t // 2, t - t // 2
    img[top - a:top + b, left - a:right + b] = GREEN
    img[bottom - a:bottom + b, left - a:right + b] = GREEN
    img[top - a:bottom + b, left - a:left + b] = GREEN
    img[top - a:bottom + b, right - a:right + b] = GREEN
    if handle:
        img[bottom - 6:bottom + 7, right - 6:right + 7] = GREEN
    return img


def test_find_selection_edges_on_synthetic_frame():
    img = _border(_sheet(), 320, 250, 480, 300)
    e = excel.find_selection_edges(img, expect_w_px=160, expect_h_px=50)
    assert abs(e["left"] - 320) <= 1 and abs(e["right"] - 480) <= 1
    assert abs(e["top"] - 250) <= 1 and abs(e["bottom"] - 300) <= 1


def test_find_selection_edges_ignores_attached_header_bars():
    img = _border(_sheet(), 160, 50, 320, 100)
    img[44:50, 160:320] = GREEN                    # column-header bar touching the top edge
    img[50:100, 154:160] = GREEN                   # row-header bar touching the left edge
    e = excel.find_selection_edges(img, expect_w_px=160, expect_h_px=50)
    assert abs(e["right"] - 320) <= 1 and abs(e["bottom"] - 100) <= 1


def test_find_selection_edges_accepts_pil_image():
    Image = pytest.importorskip("PIL.Image")
    img = Image.fromarray(_border(_sheet(), 320, 250, 480, 300))
    e = excel.find_selection_edges(img, expect_w_px=160, expect_h_px=50)
    assert abs(e["left"] - 320) <= 1


def test_find_selection_edges_raises_when_absent():
    with pytest.raises(excel.CalibrationError, match="selection border"):
        excel.find_selection_edges(_sheet(), expect_w_px=160, expect_h_px=50)


# ---- live (Stephen grants Automation + Accessibility first) --------------------------------

def _live_source():
    spec_src = os.path.expanduser(
        "~/kdeskaccountingtemplates/templates/asc842/ASC_842_Lease_Accounting_Workbook_v2.1.xlsx")
    return spec_src, "1853a0181700af2338a61b3e67bae06f"


@pytest.fixture
def live_book():
    from walkthrough import kdrec
    kdrec.build()
    src, md5 = _live_source()
    path = excel.open_copy(src, md5)
    try:
        excel.pin(1440, 900, 125)
        yield path
    finally:
        excel.close_no_save()


@live
def test_calibration_finds_a1_and_reports_origin(live_book):
    cal = excel.calibrate()
    assert cal.zoom == 125
    front = excel.kdrec.run("front")
    b = front["bounds"]
    assert b["x"] < cal.origin_x < b["x"] + 120          # row headers are narrow
    assert b["y"] < cal.origin_y < b["y"] + 260          # below title bar / tabs / formula bar
    print("calibration", cal)


@live
def test_cell_rect_matches_selection_border(live_book):
    excel.calibrate()
    excel.select("B5")
    rect = excel.cell_rect("B5")
    png, meta = excel.grab_frame()
    scale = meta["scale"]
    frame = meta["window_frame"]
    e = excel.find_selection_edges(png, expect_w_px=rect[2] * scale,
                                   expect_h_px=rect[3] * scale)
    want = {"left": (rect[0] - frame["x"]) * scale,
            "top": (rect[1] - frame["y"]) * scale,
            "right": (rect[0] + rect[2] - frame["x"]) * scale,
            "bottom": (rect[1] + rect[3] - frame["y"]) * scale}
    for k in want:
        assert abs(e[k] - want[k]) <= 2, (k, e, want)


@live
def test_value_reads_and_no_dialog(live_book):
    assert excel.dialog_present() is None
    excel.value("A1")                                   # does not raise

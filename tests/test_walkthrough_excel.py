import subprocess
"""excel: guards, AppleScript builders, geometry and border detection are pure; anything that
drives Excel is live-only (KDESK_LIVE_MAC=1, after Stephen grants Automation/Accessibility).
"""
import os
import pathlib
import re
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


class FakeExcel:
    """Stands in for osascript: answers exists / full name; records every script."""

    def __init__(self, open_names=(), full_name=None):
        self.open_names = set(open_names)
        self.full_name = full_name
        self.scripts = []

    def __call__(self, script):
        self.scripts.append(script)
        m = re.search(r'exists workbook "([^"]+)"', script)
        if m:
            return "true" if m.group(1) in self.open_names else "false"
        m = re.search(r'get full name of workbook "([^"]+)"', script)
        if m:
            return '"' + (self.full_name or "") + '"'
        m = re.search(r'close workbook "([^"]+)" saving no', script)
        if m:
            self.open_names.discard(m.group(1))
        return ""


def _xlsx(path, extra=()):
    import zipfile
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", "<workbook/>")
        for name in extra:
            z.writestr(name, "<x/>")
    return path


def _open(tmp_path, monkeypatch, fake=None, full_name=None, name=None):
    src = tmp_path / "Book One.xlsx"
    _xlsx(src)
    launched = []
    monkeypatch.setattr(excel, "_state", {})

    def launch(path):
        launched.append(path)
        name = os.path.basename(path)
        fake.open_names.add(name)
        fake.full_name = full_name(path) if full_name else path

    fake = fake or FakeExcel()
    monkeypatch.setattr(excel, "osascript", fake)
    copy = excel.open_copy(str(src), excel.md5_file(str(src)), launch=launch,
                           wait=lambda name, timeout: None, name=name)
    return src, copy, launched, fake


def test_open_copy_copies_into_unique_temp_dir_and_opens_only_the_copy(tmp_path, monkeypatch):
    src, copy, launched, fake = _open(tmp_path, monkeypatch)
    try:
        assert excel.assert_temp(copy) == copy
        name = os.path.basename(copy)
        assert name == src.name                    # R20: clean name, it is on camera
        assert os.path.basename(os.path.dirname(copy)).startswith(excel.TEMP_PREFIX)
        assert pathlib.Path(copy).read_bytes() == src.read_bytes()
        assert launched == [copy]
        assert not any(str(tmp_path) in s for s in fake.scripts)
        assert excel._state["name"] == name
    finally:
        os.unlink(copy)
        os.rmdir(os.path.dirname(copy))


def test_open_copy_uses_given_clean_name(tmp_path, monkeypatch):
    src, copy, launched, fake = _open(tmp_path, monkeypatch,
                                      name="ASC 842 Lease Accounting Workbook.xlsx")
    try:
        assert os.path.basename(copy) == "ASC 842 Lease Accounting Workbook.xlsx"
        assert excel._state["name"] == "ASC 842 Lease Accounting Workbook.xlsx"
        assert "kdesk-wt-" not in os.path.basename(copy)
        assert launched == [copy]
        assert any('exists workbook "ASC 842 Lease Accounting Workbook.xlsx"' in s
                   for s in fake.scripts)
    finally:
        os.unlink(copy)
        os.rmdir(os.path.dirname(copy))


def test_two_copies_same_name_get_distinct_dirs(tmp_path, monkeypatch):
    a = _open(tmp_path, monkeypatch, name="Book.xlsx")[1]
    b = _open(tmp_path, monkeypatch, name="Book.xlsx")[1]
    try:
        assert os.path.basename(a) == os.path.basename(b) and a != b
    finally:
        for c in (a, b):
            os.unlink(c)
            os.rmdir(os.path.dirname(c))


@pytest.mark.parametrize("name, want", [
    (None, "Src v2.1.xlsx"),
    ("ASC 842 Lease Accounting Workbook.xlsx", "ASC 842 Lease Accounting Workbook.xlsx"),
    ("ASC 842 Lease Accounting Workbook", "ASC 842 Lease Accounting Workbook.xlsx"),
    ("Book.XLSX", "Book.XLSX"),
])
def test_copy_name(name, want):
    assert excel.copy_name("/x/Src v2.1.xlsx", name) == want


@pytest.mark.parametrize("name", ["", "a/b.xlsx", "..\\b.xlsx", "Mac:b.xlsx", ".hidden.xlsx",
                                  "Book.xlsm"])
def test_copy_name_refuses(name):
    with pytest.raises(ValueError):
        excel.copy_name("/x/Src.xlsx", name)


def test_open_copy_refuses_clean_name_already_open_and_removes_temp_dir(tmp_path, monkeypatch):
    before = set(os.listdir(tempfile.gettempdir()))
    fake = FakeExcel(open_names={"ASC 842 Lease Accounting Workbook.xlsx"})
    with pytest.raises(excel.ExcelError, match="already open"):
        _open(tmp_path, monkeypatch, fake=fake, name="ASC 842 Lease Accounting Workbook.xlsx")
    assert not any("close" in s for s in fake.scripts)
    assert excel._state == {}
    new = {d for d in set(os.listdir(tempfile.gettempdir())) - before
           if d.startswith(excel.TEMP_PREFIX)}
    assert new == set()


def test_open_copy_refuses_if_name_already_open(tmp_path, monkeypatch):
    class AlwaysOpen(FakeExcel):
        def __call__(self, script):
            self.scripts.append(script)
            return "true" if "exists workbook" in script else ""
    fake = AlwaysOpen()
    with pytest.raises(excel.ExcelError, match="already open"):
        _open(tmp_path, monkeypatch, fake=fake)
    assert not any("close" in s for s in fake.scripts)


def test_open_copy_aborts_without_closing_when_workbook_is_not_the_copy(tmp_path, monkeypatch):
    fake = FakeExcel()
    with pytest.raises(excel.ExcelError, match="aborting without closing"):
        _open(tmp_path, monkeypatch, fake=fake,
              full_name=lambda p: "/Users/x/kdeskaccountingtemplates/Book One.xlsx")
    assert not any("close" in s for s in fake.scripts)
    assert excel._state == {}                      # close_no_save() now does nothing
    excel.close_no_save()
    assert not any("close" in s for s in fake.scripts)


def test_open_copy_accepts_hfs_full_name(tmp_path, monkeypatch):
    src, copy, launched, fake = _open(
        tmp_path, monkeypatch, full_name=lambda p: "Macintosh HD" + p.replace("/", ":"))
    try:
        assert excel._state["path"] == copy
    finally:
        os.unlink(copy)
        os.rmdir(os.path.dirname(copy))


def test_full_name_to_posix():
    assert excel.full_name_to_posix("/private/var/a.xlsx") == "/private/var/a.xlsx"
    assert excel.full_name_to_posix("Macintosh HD:private:var:a.xlsx") == "/private/var/a.xlsx"


def test_launch_uses_launchservices(monkeypatch):
    d = tempfile.mkdtemp(prefix=excel.TEMP_PREFIX)
    p = os.path.join(d, "b.xlsx")
    seen = []

    class R:
        returncode = 0
        stderr = ""
    monkeypatch.setattr(excel.subprocess, "run", lambda cmd, **k: seen.append(cmd) or R())
    try:
        excel.launch_in_excel(p)
    finally:
        os.rmdir(d)
    assert seen == [["open", "-a", "Microsoft Excel", os.path.realpath(p)]]


def test_launch_refuses_original(monkeypatch):
    monkeypatch.setattr(excel.subprocess, "run", lambda *a, **k: pytest.fail("ran"))
    with pytest.raises(excel.NotATempCopy):
        excel.launch_in_excel(os.path.expanduser("~/kdeskaccountingtemplates/x.xlsx"))


def test_close_no_save_deletes_copy_only_after_close(tmp_path, monkeypatch):
    src, copy, launched, fake = _open(tmp_path, monkeypatch)
    excel.close_no_save()
    assert any('saving no' in s for s in fake.scripts)
    assert not os.path.exists(os.path.dirname(copy))
    assert excel._state == {}


def test_close_no_save_keeps_copy_when_close_fails(tmp_path, monkeypatch):
    src, copy, launched, fake = _open(tmp_path, monkeypatch)

    def failing(script):
        if "close workbook" in script:
            raise excel.ExcelError("osascript failed (rc 1): user canceled")
        return fake(script)
    monkeypatch.setattr(excel, "osascript", failing)
    try:
        with pytest.raises(excel.ExcelError):
            excel.close_no_save()
        assert os.path.exists(copy)
    finally:
        os.unlink(copy)
        os.rmdir(os.path.dirname(copy))


def test_close_no_save_keeps_copy_when_still_open(tmp_path, monkeypatch):
    src, copy, launched, fake = _open(tmp_path, monkeypatch)

    def stuck(script):
        fake.scripts.append(script)
        return "true" if "exists workbook" in script else ""
    monkeypatch.setattr(excel, "osascript", stuck)
    try:
        with pytest.raises(excel.ExcelError, match="still open"):
            excel.close_no_save()
        assert os.path.exists(copy)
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


def test_script_value_targets_named_workbook_and_sheet():
    s = excel.script_value("Setup!C11", "Book.xlsx")
    assert 'get value of range "C11" of worksheet "Setup" of workbook "Book.xlsx"' in s


def test_script_value_without_sheet_uses_active_sheet():
    s = excel.script_value("C11", "Book.xlsx")
    assert 'range "C11" of active sheet of workbook "Book.xlsx"' in s


def test_script_geometry_reads_merge_area_freeze_and_scroll():
    s = excel.script_geometry("Setup!B5", "Book.xlsx")
    for bit in ('set r to merge area of range "B5" of worksheet "Setup"',
                "left position of r", "top of r", "width of r", "height of r",
                "freeze panes of w", "split row of w", "split column of w",
                "scroll row of w", "scroll column of w",
                "left position of column (scroll column of w) of sh",
                "top of row (scroll row of w) of sh",
                "left position of column (spc + 1) of sh", "top of row (spr + 1) of sh"):
        assert bit in s, bit
    # never offset from A1: a merged A1 banner makes Excel offset from its far edge (C5 -> V5)
    assert "get offset" not in s


def test_script_geometry_multi_cell_range_has_no_merge_area():
    s = excel.script_geometry("Setup!B5:C6", "Book.xlsx")
    assert "merge area" not in s and 'set r to range "B5:C6"' in s


def test_geometry_from_numbers():
    g = excel.geometry_from_numbers(excel.parse_numbers(
        "{64.0, 80.0, 64.0, 20.0, 1, 4, 2, 128.0, 300.0, 128.0, 60.0}"))
    assert g["frozen"] is True and g["split_row"] == 4 and g["frozen_h"] == 60.0
    with pytest.raises(excel.ExcelError):
        excel.geometry_from_numbers([1, 2, 3])


def test_script_visible_sheets_skips_hidden():
    s = excel.script_visible_sheets("Book.xlsx")
    assert "if visible of ws is sheet visible then" in s
    assert "repeat with i from 1 to n" in s and "set ws to worksheet i of wb" in s


@pytest.mark.parametrize("build", [
    lambda: excel.script_pin("Book.xlsx", 36, 60, 1440, 900, 125),
    lambda: excel.script_visible_sheets("Book.xlsx"),
])
def test_no_repeat_over_excel_collection(build):
    # Excel answers `repeat with x in (<collection>)` with Parameter error -50 (live run)
    assert not re.search(r"repeat with \w+ in", build())


def test_script_pin_sets_bounds_zoom_every_sheet_and_formula_bar():
    s = excel.script_pin("Book.xlsx", 36, 60, 1440, 900, 125)
    assert "set bounds of active window to {36, 60, 1476, 960}" in s
    assert "set left position of active window to 36" in s       # fallback if bounds fails
    assert "repeat with i from 1 to n" in s and "set ws to worksheet i of wb" in s
    # hidden sheets (e.g. _Lists) cannot be activated: the activate sits inside the check
    i_if = s.index("if visible of ws is sheet visible then")
    i_act = s.index("activate object ws")
    i_end = s.index("end if", i_if)
    assert i_if < i_act < i_end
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

def G(left, top, w=64.0, h=20.0, frozen=False, split_row=0, split_col=0, scroll_left=0.0,
      scroll_top=0.0, frozen_w=0.0, frozen_h=0.0):
    return dict(left=left, top=top, width=w, height=h, frozen=frozen, split_row=split_row,
                split_col=split_col, scroll_left=scroll_left, scroll_top=scroll_top,
                frozen_w=frozen_w, frozen_h=frozen_h)


CAL125 = excel.Calibration(origin_x=100.0, origin_y=200.0, zoom=125)
CAL100 = excel.Calibration(origin_x=100.0, origin_y=200.0, zoom=100)


def test_rect_from_geometry_no_freeze_scales_by_zoom_and_adds_origin():
    assert excel.rect_from_geometry(G(64, 80), CAL125) == (180.0, 300.0, 80.0, 25.0)


def test_rect_from_geometry_no_freeze_scrolled():
    # scrolled so row 3 (top 40) and column B (left 64) are the first visible
    assert excel.rect_from_geometry(G(128, 80, scroll_left=64, scroll_top=40), CAL100) == (
        164.0, 240.0, 64.0, 20.0)


def test_rows_frozen_unscrolled_is_plain_position():
    # rows 1-4 frozen (80 pt); scrolling pane starts at row 5, not scrolled
    g = G(64, 100, frozen=True, split_row=4, scroll_top=80, frozen_h=80)
    assert excel.rect_from_geometry(g, CAL100)[:2] == (164.0, 300.0)


def test_rows_frozen_scrolled_cell_adds_frozen_block_back():
    # rows 1-4 frozen; scrolling pane scrolled to row 21 (top 400); cell at top 420
    g = G(64, 420, frozen=True, split_row=4, scroll_top=400, frozen_h=80)
    assert excel.rect_from_geometry(g, CAL100)[:2] == (164.0, 200.0 + 80 + 20)


def test_frozen_cell_stays_put_while_pane_scrolls():
    # row 2 (top 20) is inside the frozen block: scrolling does not move it
    g = G(64, 20, frozen=True, split_row=4, scroll_top=400, frozen_h=80)
    assert excel.rect_from_geometry(g, CAL100)[:2] == (164.0, 220.0)


def test_rows_and_cols_frozen_mixed_cell():
    # rows 1-4 and cols A-B frozen (128 pt); scrolled to col F (left 320), row 21 (top 400)
    common = dict(frozen=True, split_row=4, split_col=2, scroll_left=320, scroll_top=400,
                  frozen_w=128, frozen_h=80)
    # A3: frozen both ways
    assert excel.rect_from_geometry(G(0, 40, **common), CAL100)[:2] == (100.0, 240.0)
    # H3: frozen row, scrolling column -> x = 128 + (448 - 320)
    assert excel.rect_from_geometry(G(448, 40, **common), CAL100)[:2] == (356.0, 240.0)
    # B30: frozen column, scrolling row -> y = 80 + (580 - 400)
    assert excel.rect_from_geometry(G(64, 580, **common), CAL100)[:2] == (164.0, 460.0)
    # H30 at zoom 125
    x, y, w, h = excel.rect_from_geometry(G(448, 580, **common), CAL125)
    assert (x, y, w, h) == (100 + 256 * 1.25, 200 + 260 * 1.25, 80.0, 25.0)


def test_split_without_freeze_refused():
    with pytest.raises(excel.ExcelError, match="split"):
        excel.view_offset(G(0, 0, split_row=3))


def test_cell_rect_requires_calibration(monkeypatch):
    monkeypatch.setattr(excel, "_state", {"name": "Book.xlsx"})
    with pytest.raises(excel.ExcelError, match="calibrate"):
        excel.cell_rect("B5")


def test_cell_rect_requires_that_sheet_calibrated(monkeypatch):
    monkeypatch.setattr(excel, "_state", {"name": "Book.xlsx", "cal": {"Setup": CAL100}})
    with pytest.raises(excel.ExcelError, match="Lease Schedule"):
        excel.cell_rect("'Lease Schedule'!B5")


def test_px_to_points():
    frame = {"x": 36.0, "y": 60.0, "w": 1440.0, "h": 900.0}
    assert excel.px_to_points(200, 100, frame, 2.0) == (136.0, 110.0)


def test_origin_from_cell_uses_right_and_bottom_edges():
    # A1 64x20 pt at zoom 125 -> 80x25 pt -> 160x50 px at scale 2. The left/top edges are
    # polluted by the header highlight; only right/bottom should matter.
    edges = {"left": 98.5, "top": 39.0, "right": 260.0, "bottom": 90.0}
    frame = {"x": 36.0, "y": 60.0, "w": 1440.0, "h": 900.0}
    cal = excel.origin_from_cell(edges, G(0, 0), 125, frame, 2.0)
    assert cal.origin_x == pytest.approx(36 + 260 / 2 - 80)
    assert cal.origin_y == pytest.approx(60 + 90 / 2 - 25)
    assert cal.zoom == 125


def test_origin_from_merged_a1():
    # A1:D1 merged: 4 x 64 = 256 pt wide, 30 pt tall; zoom 100, scale 2 -> 512 x 60 px
    edges = {"left": 100.0, "top": 50.0, "right": 612.0, "bottom": 110.0}
    frame = {"x": 0.0, "y": 0.0, "w": 1440.0, "h": 900.0}
    cal = excel.origin_from_cell(edges, G(0, 0, w=256, h=30), 100, frame, 2.0)
    assert (cal.origin_x, cal.origin_y) == (50.0, 25.0)


def test_origin_from_cell_in_scrolling_pane_with_frozen_rows():
    # C10 (left 128, top 180) with rows 1-4 frozen (80 pt), pane at row 5 (top 80)
    g = G(128, 180, frozen=True, split_row=4, scroll_top=80, frozen_h=80)
    edges = {"left": 356.0, "top": 460.0, "right": 484.0, "bottom": 500.0}
    frame = {"x": 0.0, "y": 0.0, "w": 1440.0, "h": 900.0}
    cal = excel.origin_from_cell(edges, g, 100, frame, 2.0)
    assert (cal.origin_x, cal.origin_y) == (242 - 192, 250 - 200)


def test_origin_from_cell_rejects_scale_mismatch():
    edges = {"left": 100.0, "top": 40.0, "right": 300.0, "bottom": 90.0}   # 200 px wide
    frame = {"x": 0.0, "y": 0.0, "w": 1440.0, "h": 900.0}
    with pytest.raises(excel.CalibrationError, match="width"):
        excel.origin_from_cell(edges, G(0, 0), 125, frame, 2.0)   # expects 160


def test_fits_for_calibration():
    assert excel.fits_for_calibration(G(128, 80), 125, 1440, 900)
    assert not excel.fits_for_calibration(G(0, 0, w=20 * 64), 125, 1440, 900)   # A1:T1 merged
    assert not excel.fits_for_calibration(G(0, 0, w=64, h=400), 125, 1440, 900)
    assert not excel.fits_for_calibration(G(1200, 80), 125, 1440, 900)          # off right


WANT = {"x": 36, "y": 33, "w": 1440, "h": 860}


def test_accept_bounds_takes_excels_top_and_height():
    # what Excel really did on the 1512x982 pt display (live, 2026-11-23)
    b = excel.accept_bounds({"x": 36, "y": 33, "w": 1440, "h": 888}, WANT)
    assert b == {"x": 36.0, "y": 33.0, "w": 1440.0, "h": 888.0}
    assert excel.accept_bounds({"x": 37, "y": 60, "w": 1441.5, "h": 800}, WANT)["y"] == 60.0


@pytest.mark.parametrize("actual, what", [
    ({"x": 40, "y": 33, "w": 1440, "h": 888}, "x differs"),
    ({"x": 36, "y": 33, "w": 1400, "h": 888}, "w differs"),
    ({"x": 36, "y": 33, "w": 1440, "h": 799}, "height under 800"),
    ({}, "unreadable"),
])
def test_accept_bounds_refuses(actual, what):
    with pytest.raises(excel.ExcelError, match=what) as e:
        excel.accept_bounds(actual, WANT)
    assert "window bounds are" in str(e.value)


def test_pin_defaults_follow_r17():
    import inspect
    d = {k: v.default for k, v in inspect.signature(excel.pin).parameters.items()}
    assert (d["width"], d["height"], d["zoom"], d["x"], d["y"]) == (1440, 860, 125, 36, 33)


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


def test_find_selection_edges_merged_selection():
    # A merged A1:C1-style selection: 3 columns wide, crossing two gridlines, header bars on
    img = _border(_sheet(), 160, 50, 640, 100)
    img[44:50, 160:640] = GREEN
    img[50:100, 154:160] = GREEN
    e = excel.find_selection_edges(img, expect_w_px=480, expect_h_px=50)
    assert abs(e["right"] - 640) <= 1 and abs(e["bottom"] - 100) <= 1
    # a single-column expectation must NOT match the merged border
    with pytest.raises(excel.CalibrationError):
        excel.find_selection_edges(img, expect_w_px=160, expect_h_px=50)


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
        excel.pin(1440, 860, 125)               # calibrates every visible sheet (R17)
        yield path
    finally:
        excel.close_no_save()


@live
def test_calibration_reports_origin_per_sheet(live_book):
    cals = excel._state["cal"]
    assert set(cals) == set(excel.visible_sheets())
    b = excel.front()["bounds"]
    for sheet, cal in cals.items():
        assert cal.zoom == 125
        assert b["x"] < cal.origin_x < b["x"] + 120, (sheet, cal)    # row headers are narrow
        assert b["y"] < cal.origin_y < b["y"] + 260, (sheet, cal)    # below the chrome
    print("calibration", cals)


def _border_matches(ref, e=None, want=None):
    """Ruling R18: Excel draws the selection border a few px outside the cell, and column
    widths round on screen, so the detected border and cell_rect agree only approximately.
    Pass: cell_rect's centre lies inside the detected border AND every edge is within 6 px
    (12 px past column J or row 30, where rounding drift accumulates), at 2x. With e/want
    given (frame-pixel edges) it only judges; otherwise it captures live."""
    if e is None:
        rect = excel.cell_rect(ref)
        png, meta = excel.grab_frame()
        scale, frame = meta["scale"], meta["window_frame"]
        e = excel.find_selection_edges(png, expect_w_px=rect[2] * scale,
                                       expect_h_px=rect[3] * scale)
        want = {"left": (rect[0] - frame["x"]) * scale,
                "top": (rect[1] - frame["y"]) * scale,
                "right": (rect[0] + rect[2] - frame["x"]) * scale,
                "bottom": (rect[1] + rect[3] - frame["y"]) * scale}
    cell = excel.parse_ref(ref)[1].split(":")[0].replace("$", "")
    col_letters = re.match(r"[A-Z]+", cell).group(0)
    col = 0
    for ch in col_letters:
        col = col * 26 + ord(ch) - 64
    row = int(cell[len(col_letters):])
    tol = 12 if col > 10 or row > 30 else 6
    cx, cy = (want["left"] + want["right"]) / 2, (want["top"] + want["bottom"]) / 2
    assert e["left"] < cx < e["right"] and e["top"] < cy < e["bottom"], (ref, e, want)
    for k in want:
        assert abs(e[k] - want[k]) <= tol, (ref, k, tol, e, want)


@pytest.mark.parametrize("ref, delta, ok", [
    ("'Lease Schedule'!B4", {"left": -5, "top": -2}, True),       # live run 3, near cell
    ("'Lease Schedule'!M40", {"left": 6, "right": 9, "bottom": 7}, True),   # far: 12 px
    ("Dashboard!B5", {"top": -7}, False),                          # near cell, past 6 px
    ("Setup!L5", {"right": 11}, True),                             # beyond column J
    ("Setup!C31", {"bottom": 13}, False),
])
def test_border_matches_tolerance_r18(ref, delta, ok):
    want = {"left": 200.0, "top": 300.0, "right": 360.0, "bottom": 350.0}
    e = {k: v + delta.get(k, 0) for k, v in want.items()}
    if ok:
        _border_matches(ref, e, want)
    else:
        with pytest.raises(AssertionError):
            _border_matches(ref, e, want)


def test_border_matches_requires_centre_inside():
    want = {"left": 200.0, "top": 300.0, "right": 210.0, "bottom": 310.0}   # tiny rect
    e = {"left": 211.0, "top": 300.0, "right": 214.0, "bottom": 310.0}      # edges within 12
    with pytest.raises(AssertionError):
        _border_matches("Setup!M40", e, want)


@live
def test_cell_rect_matches_selection_border(live_book):
    sheet = excel.active_sheet()
    excel.select("B5")
    import time
    time.sleep(0.3)
    _border_matches(f"'{sheet}'!B5")


@live
@pytest.mark.parametrize("sheet, cell", [
    ("Lease Schedule", "C12"),        # rows 1-9 frozen: scrolling-pane cell
    ("Lease Schedule", "B4"),         # inside the frozen rows
    ("Lease Schedule", "M40"),        # far cell, Excel scrolls to it: rounding drift
    ("Lease Data", "D8"),             # rows 1-4 + cols A-B frozen
    ("Payment Schedule", "L20"),      # rows 1-4 + cols A-J frozen
])
def test_cell_rect_matches_border_with_frozen_panes(live_book, sheet, cell):
    import time
    excel.activate_sheet(sheet)
    ref = f"'{sheet}'!{cell}"
    excel.select(ref)
    time.sleep(0.3)
    _border_matches(ref)


@live
def test_value_reads_and_no_dialog(live_book):
    assert excel.dialog_present() is None
    excel.value("A1")                                   # does not raise


# ---- R13: Protected View / update links prevented at the source -----------------------------

def test_open_copy_refuses_external_links_and_removes_temp_copy(tmp_path, monkeypatch):
    src = _xlsx(tmp_path / "Linked.xlsx", extra=("xl/externalLinks/externalLink1.xml",))
    monkeypatch.setattr(excel, "_state", {})
    calls = []
    monkeypatch.setattr(excel, "osascript", lambda s: calls.append(s) or "")
    before = set(os.listdir(tempfile.gettempdir()))
    with pytest.raises(excel.ExcelError, match="external links"):
        excel.open_copy(str(src), excel.md5_file(str(src)),
                        launch=lambda p: calls.append(p), wait=lambda n, t: None)
    assert calls == []                                   # Excel never asked to open anything
    new = set(os.listdir(tempfile.gettempdir())) - before
    assert not [n for n in new if n.startswith(excel.TEMP_PREFIX)]


def test_check_no_external_links_refuses_non_zip(tmp_path):
    f = tmp_path / "b.xlsx"
    f.write_bytes(b"abc")
    with pytest.raises(excel.ExcelError, match="zip"):
        excel.check_no_external_links(str(f))


def test_check_no_external_links_accepts_plain_workbook(tmp_path):
    assert excel.check_no_external_links(str(_xlsx(tmp_path / "ok.xlsx"))) is None


@pytest.mark.skipif(not os.path.exists("/usr/bin/xattr"), reason="macOS xattr only")
def test_strip_quarantine_removes_the_xattr(tmp_path):
    import subprocess
    f = tmp_path / "q.xlsx"
    f.write_bytes(b"x")
    subprocess.run(["xattr", "-w", excel.QUARANTINE, "0083;00000000;Safari;", str(f)],
                   check=True)
    excel.strip_quarantine(str(f))
    out = subprocess.run(["xattr", str(f)], capture_output=True, text=True).stdout
    assert excel.QUARANTINE not in out
    excel.strip_quarantine(str(f))                       # absent already: fine


def test_strip_quarantine_raises_if_it_survives():
    class R:
        def __init__(self, out):
            self.stdout = out

    with pytest.raises(excel.ExcelError, match="Protected View"):
        excel.strip_quarantine("/tmp/x", run=lambda cmd, **k: R(excel.QUARANTINE + "\n"))


def test_open_copy_strips_quarantine(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(excel, "strip_quarantine", lambda p: seen.append(p))
    src, copy, launched, fake = _open(tmp_path, monkeypatch)
    try:
        assert seen == [copy] and launched == [copy]
    finally:
        os.unlink(copy)
        os.rmdir(os.path.dirname(copy))


def test_plain_uncoloured_tabs_segment_by_divider_lines():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    import pathlib
    png = pathlib.Path(__file__).parent / "fixtures" / "excel-tab-strip-plain.png"
    sheets = ["README & Setup", "Close Calendar", "Reconciliations", "JE Tracker", "Sign-Off"]
    tabs = excel.tabs_from_frame(str(png), {"x": 36, "y": 33, "w": 1440, "h": 860}, 2.0, sheets)
    xs = [round(tabs[s][0] - 36) for s in sheets]        # left edges in window points
    widths = [round(tabs[s][2]) for s in sheets]
    # README 61-196, Close Calendar 196-318, Reconciliations 318-440, JE 440-533, Sign-Off 533-615
    assert xs == [60, 196, 318, 440, 533]
    assert all(w >= 40 for w in widths)


def test_remeasure_after_strip_scrolled_maps_tabs_ending_at_active(monkeypatch):
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    import pathlib
    png = str(pathlib.Path(__file__).parent / "fixtures" / "excel-tab-strip-scrolled.png")
    sheets = ["Instructions", "Dashboard", "Setup", "Financing Inputs", "Revenue Inputs",
              "Fixed Expenses", "Variable Expenses", "CapEx", "Scenario Assumptions",
              "Forecast Summary"]
    monkeypatch.setattr(excel, "visible_sheets", lambda: sheets)
    monkeypatch.setattr(excel, "grab_frame",
                        lambda *a, **k: (png, {"scale": 2.0, "window_frame":
                                               {"x": 36, "y": 33, "w": 1440, "h": 860}}))
    tabs = excel.remeasure_tabs("Forecast Summary")
    assert "Instructions" not in tabs                     # scrolled out of view
    assert round(tabs["Dashboard"][0]) == 105 and round(tabs["Setup"][0]) == 209
    assert round(tabs["Forecast Summary"][2]) > 140       # now shown in full


def test_grab_frame_during_take_uses_screencapture_not_kdrec(tmp_path, monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        open(cmd[-1], "wb").close()
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def no_kdrec(*a, **k):
        raise AssertionError("a second kdrec during a take kills the take")

    monkeypatch.setattr(excel.subprocess, "run", fake_run)
    monkeypatch.setattr(excel.kdrec, "Recording", no_kdrec)
    meta = {"window_frame": {"x": 36, "y": 33, "w": 1440, "h": 860}, "scale": 2}
    excel.set_live_capture(meta)
    try:
        png, got = excel.grab_frame(str(tmp_path))
    finally:
        excel.set_live_capture(None)
    assert got is meta and png.endswith("live.png")
    assert calls == [["screencapture", "-x", "-R", "36,33,1440,860", png]]

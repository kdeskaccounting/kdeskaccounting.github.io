"""Title card, end card and caption plates for the walkthrough, rendered through Playwright.

title_png(spec, out)          the brand monogram + wordmark and the product name
end_png(spec, price, out)     product name, the price and the product URL. The price is the
                              ARGUMENT, never anything in the spec: the caller reads it from
                              live Gumroad (prices are never spoken and never stored).
caption_png(text, out)        a full-frame TRANSPARENT 1920x1080 PNG with one key-point caption
                              on a dark plate, bottom-centre (compose crops it to its plate).

All three are 1920x1080. Type is IBM Plex Sans from Google Fonts (what the site loads); the
logo is static/images/brand/kdesk-logo-nav.svg recoloured for the navy ground. The *_html
builders are pure and stdlib-only; Playwright is imported inside _screenshot.
"""
import glob
import html
import os
import pathlib

W, H = 1920, 1080
ROOT = pathlib.Path(__file__).resolve().parents[3]
BRAND = ROOT / "static" / "images" / "brand"
INK = "#0F1E33"
PAPER = "#F3F5F1"
BAND_MUTED = "#A9B6C6"
BAND_ACCENT = "#8FBFEA"
BACKDROP_INNER, BACKDROP_OUTER = "#24406A", "#0E1B2E"
PLATE = "rgba(37, 48, 65, 0.94)"      # sampled from the approved still's caption plate
CAPTION_PX = 44
CAPTION_BOTTOM_PX = 72

FONTS = ('<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
         '<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600'
         '&display=block" rel="stylesheet">')
BASE_CSS = (f"html,body{{margin:0;width:{W}px;height:{H}px;overflow:hidden}}"
            "body{font-family:'IBM Plex Sans',system-ui,-apple-system,sans-serif;"
            "-webkit-font-smoothing:antialiased}")
GROUND = (f"background:radial-gradient(ellipse at 50% 46.9%,{BACKDROP_INNER} 0%,"
          f"{BACKDROP_OUTER} 75%);")


def _e(s):
    return html.escape(str(s), quote=True)


def logo_svg():
    """Monogram + wordmark, ink recoloured to paper so it reads on navy."""
    svg = (BRAND / "kdesk-logo-nav.svg").read_text(encoding="utf-8")
    return svg.replace(INK, PAPER).replace(INK.lower(), PAPER)


def _page(body, css, ground=True):
    bg = GROUND if ground else "background:transparent;"
    return (f"<!doctype html><html><head><meta charset='utf-8'>{FONTS}<style>{BASE_CSS}"
            f"body{{{bg}}}{css}</style></head><body>{body}</body></html>")


def title_html(spec):
    css = (".c{position:absolute;inset:0;display:flex;flex-direction:column;"
           "align-items:center;justify-content:center;gap:56px}"
           ".logo svg{height:150px;width:auto;display:block}"
           f".p{{color:{PAPER};font-size:68px;font-weight:600;letter-spacing:-0.5px;"
           "text-align:center;max-width:1500px;line-height:1.15}"
           f".s{{color:{BAND_MUTED};font-size:30px;font-weight:400;margin-top:-28px}}")
    body = (f"<div class='c'><div class='logo'>{logo_svg()}</div>"
            f"<div class='p'>{_e(spec['product'])}</div>"
            f"<div class='s'>A walkthrough in Excel</div></div>")
    return _page(body, css)


def end_html(spec, price):
    url = (spec.get("end_card") or {}).get("url", "kdeskaccounting.com")
    css = (".c{position:absolute;inset:0;display:flex;flex-direction:column;"
           "align-items:center;justify-content:center;gap:34px}"
           ".logo svg{height:84px;width:auto;display:block;opacity:.9}"
           f".p{{color:{PAPER};font-size:64px;font-weight:600;text-align:center;"
           "max-width:1500px;line-height:1.15;margin-top:24px}"
           f".price{{color:{BAND_ACCENT};font-size:96px;font-weight:600}}"
           f".u{{color:{PAPER};font-size:36px;font-weight:500;padding:14px 34px;"
           f"border:2px solid {BAND_ACCENT};border-radius:10px}}")
    body = (f"<div class='c'><div class='logo'>{logo_svg()}</div>"
            f"<div class='p'>{_e(spec['product'])}</div>"
            f"<div class='price'>{_e(price)}</div>"
            f"<div class='u'>{_e(url)}</div></div>")
    return _page(body, css)


def caption_html(text):
    css = (f".plate{{position:absolute;left:50%;bottom:{CAPTION_BOTTOM_PX}px;"
           f"transform:translateX(-50%);background:{PLATE};color:#FFFFFF;"
           f"font-size:{CAPTION_PX}px;font-weight:500;line-height:1.2;padding:26px 44px;"
           "border-radius:12px;white-space:nowrap;max-width:1500px;"
           "box-shadow:0 10px 30px rgba(0,0,0,.35)}")
    return _page(f"<div class='plate'>{_e(text)}</div>", css, ground=False)


def _executable():
    """A cached Playwright browser when the installed playwright wants a newer build."""
    cache = os.path.expanduser("~/Library/Caches/ms-playwright")
    for pattern in ("chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell",
                    "chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/"
                    "Google Chrome for Testing",
                    "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium"):
        hits = sorted(glob.glob(os.path.join(cache, pattern)))
        if hits:
            return hits[-1]
    return None


def _screenshot(doc, out, transparent=False):
    from playwright.sync_api import sync_playwright
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception:
            exe = _executable()
            if not exe:
                raise
            browser = p.chromium.launch(executable_path=exe)
        try:
            page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1)
            page.set_content(doc, wait_until="networkidle", timeout=30000)
            page.evaluate("document.fonts.ready.then(() => true)")
            page.screenshot(path=str(out), omit_background=transparent)
        finally:
            browser.close()
    return str(out)


def title_png(spec, out):
    return _screenshot(title_html(spec), out)


def end_png(spec, price, out):
    if not price:
        raise ValueError("end card needs the live price")
    return _screenshot(end_html(spec, price), out)


def caption_png(text, out):
    return _screenshot(caption_html(text), out, transparent=True)

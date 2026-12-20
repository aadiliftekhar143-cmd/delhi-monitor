"""E-papers, read with your own subscription. Two ways in, same processing after that:

  upload  someone uploads the day's PDF (or page images) in the panel. Always works.
  auto    a server browser opens the paper with a login you did yourself once
          (tools/epaper_login.py) and takes a picture of each page.

Auto mode needs a few per-paper settings in the source's config, see SOURCES.md. If the paper asks
for a login or a human check, it stops and says so; it never tries to get past one.
"""
import io
import re

from PIL import Image

from .. import config
from ..db import to_ist

Image.MAX_IMAGE_PIXELS = 120_000_000
PAGE_LONG_EDGE = 4200  # kept on disk, so that clippings stay readable


def page_numbers(spec: str, total: int) -> list[int]:
    """'1-6,9' -> [1,2,3,4,5,6,9]; empty means every page."""
    if not (spec or "").strip():
        return list(range(1, total + 1))
    want = set()
    for part in spec.split(","):
        m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not m:
            raise ValueError("पेज ऐसे लिखें: 1-6,9")
        a, b = int(m[1]), int(m[2] or m[1])
        want.update(range(a, min(b, total) + 1))
    return sorted(p for p in want if 1 <= p <= total)


def issue_dir(source_id, day):
    d = config.EPAPER_DIR / str(source_id) / day
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_page(folder, number, img: Image.Image):
    img = img.convert("RGB")
    img.thumbnail((PAGE_LONG_EDGE, PAGE_LONG_EDGE))
    img.save(folder / f"p{number:03d}.jpg", quality=88)


def clear(folder):
    for f in folder.glob("p*.jpg"):
        f.unlink()


def save_upload(source, day, files: list[tuple[str, bytes]]) -> int:
    """files: one PDF, or several page images in order."""
    import pypdfium2 as pdfium
    folder = issue_dir(source.id, day)
    spec = source.config.get("pages", "")
    clear(folder)
    if len(files) == 1 and files[0][1][:5] == b"%PDF-":
        pdf = pdfium.PdfDocument(files[0][1])
        try:
            nums = page_numbers(spec, len(pdf))
            for n in nums:
                page = pdf[n - 1]
                save_page(folder, n, page.render(scale=PAGE_LONG_EDGE / max(page.get_size())).to_pil())
        finally:
            pdf.close()
        return len(nums)
    nums = page_numbers(spec, len(files))
    for n in nums:
        save_page(folder, n, Image.open(io.BytesIO(files[n - 1][1])))
    return len(nums)


def session_file(source_id):
    return config.SESSION_DIR / f"{source_id}.json"


def capture(source, now) -> int:
    """Auto mode. Returns the number of pages saved; raises RuntimeError with a Hindi reason."""
    from playwright.sync_api import Error as PWError
    from playwright.sync_api import sync_playwright
    c, day = source.config, to_ist(now)
    if not c.get("start_url"):
        raise RuntimeError("ऑटो के लिए पेपर का पता (start_url) नहीं डला है")
    if not session_file(source.id).exists():
        raise RuntimeError("इस पेपर का लॉगिन सेशन अपलोड नहीं हुआ है")
    url = (c["start_url"].replace("{yyyy}", f"{day:%Y}").replace("{mm}", f"{day:%m}").replace("{dd}", f"{day:%d}"))
    limit = int(c.get("max_pages", 24))
    nums = page_numbers(c.get("pages", ""), limit)
    folder = issue_dir(source.id, f"{day:%Y-%m-%d}")
    clear(folder)
    saved = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = browser.new_context(storage_state=str(session_file(source.id)), device_scale_factor=2,
                                      viewport={"width": 1500, "height": 2300}, locale="hi-IN",
                                      timezone_id="Asia/Kolkata")
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(int(c.get("wait_ms", 5000)))
            for n in range(1, max(nums, default=0) + 1):
                if c.get("login_selector") and page.locator(c["login_selector"]).first.is_visible():
                    raise RuntimeError("लॉगिन खत्म हो गया है, दोबारा लॉगिन करके सेशन अपलोड करें")
                if n in nums:
                    shot = page.locator(c.get("page_selector") or "body").first.screenshot(timeout=20000)
                    save_page(folder, n, Image.open(io.BytesIO(shot)))
                    saved += 1
                if n == max(nums):
                    break
                nxt = page.locator(c["next_selector"]).first if c.get("next_selector") else None
                if nxt is None or not nxt.is_visible() or not nxt.is_enabled():
                    break
                nxt.click()
                page.wait_for_timeout(int(c.get("wait_ms", 5000)))
            ctx.storage_state(path=str(session_file(source.id)))
        except PWError as e:
            raise RuntimeError(f"पेपर नहीं खुला: {str(e).splitlines()[0][:150]}") from e
        finally:
            browser.close()
    if not saved:
        raise RuntimeError("एक भी पेज नहीं मिला")
    return saved

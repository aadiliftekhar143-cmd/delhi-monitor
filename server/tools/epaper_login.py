"""Run on your own computer, not on the server.

Opens a normal browser window. You log in to the e-paper yourself, then press Enter here. The login
session (not your password) is saved to a file, which you upload in the panel under ई-पेपर.

    pip install playwright && playwright install chromium
    python epaper_login.py https://epaper.example.com  hindustan-session.json
"""
import sys

from playwright.sync_api import sync_playwright

if len(sys.argv) != 3 or not sys.argv[1].startswith("https://"):
    sys.exit(__doc__)
with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    ctx = browser.new_context(locale="hi-IN", timezone_id="Asia/Kolkata")
    ctx.new_page().goto(sys.argv[1])
    input("ब्राउज़र में लॉगिन करें, आज का पेपर खुल जाए तब यहां Enter दबाएं... ")
    ctx.storage_state(path=sys.argv[2])
    browser.close()
print(f"सेशन सेव हुआ: {sys.argv[2]}. इसे पैनल में अपलोड करें, फिर यह फाइल डिलीट कर दें।")

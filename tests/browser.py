"""Run against a disposable instance. Set CHROMIUM for a system install."""

import os
from uuid import uuid4

from playwright.sync_api import sync_playwright

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM"))
    p = browser.new_page()
    p.set_default_timeout(15000)
    p.on("pageerror", lambda error: print(error))
    p.goto(os.getenv("BASE_URL", "http://127.0.0.1:3000"))
    p.wait_for_selector("#example")
    if os.getenv("SCREENSHOT"):
        p.screenshot(path="docs/recall.png")
    p.fill("[name=name]", uuid4().hex[:12])
    p.fill("[name=password]", uuid4().hex)
    p.click("form .primary")
    p.click("#sample")
    p.click("form .primary")
    p.click("[data-open]:enabled")
    p.click("[data-tab=Ask]")
    p.fill("[name=question]", "What is retrieval practice?")
    p.click("form .primary")
    p.wait_for_selector("blockquote")
    p.click("[data-tab=Flashcards]")
    p.click(".card")
    assert "Page" in p.inner_text(".card")
    p.click("[data-tab=Quiz]")
    for _ in range(5):
        p.locator(".option").first.click()
        p.click("#next")
    p.wait_for_selector("text=Quiz complete")
    p.click("a.brand")
    p.wait_for_selector("text=Best")
    p.on("dialog", lambda dialog: dialog.accept())
    p.click("[data-remove]")
    p.wait_for_selector(".empty")
    browser.close()

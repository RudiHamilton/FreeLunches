import json
import sys
import time
from pathlib import Path
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeoutError

OUT_DIR = Path("runs")
OUT_DIR.mkdir(exist_ok=True)

def ts():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d_%H-%M-%S_UTC")

def log(msg: str):
    print(msg, flush=True)

def screenshot(page, name: str):
    path = OUT_DIR / f"{ts()}_{name}.png"
    page.screenshot(path=str(path), full_page=True)
    log(f"[screenshot] {path}")

def find_question_container(page, question_text: str):
    """
    Find the block that contains the question text.
    Works for most Microsoft Forms layouts by walking up to a common ancestor.
    """
    # Find an element containing the question text
    qt = page.get_by_text(question_text, exact=False).first
    qt.wait_for(timeout=10_000)

    # Go up to a container that typically wraps the question and its inputs.
    # Adjust the number of ".." hops if your clone has different structure.
    container = qt.locator("xpath=ancestor::*[self::div or self::section][1]")
    return container

def fill_text(page, question_text: str, value: str):
    # 1) Most reliable: textbox with accessible name matching the question
    try:
        tb = page.get_by_role("textbox", name=question_text).first
        tb.wait_for(state="visible", timeout=30_000)
        tb.fill(value)
        return
    except Exception:
        pass

    # 2) Often works: label lookup
    try:
        lb = page.get_by_label(question_text).first
        lb.wait_for(state="visible", timeout=30_000)
        lb.fill(value)
        return
    except Exception:
        pass

    # 3) Fallback: locate question text, climb higher, then grab any input/textarea/contenteditable
    qt = page.get_by_text(question_text, exact=False).first
    qt.wait_for(state="visible", timeout=30_000)

    # Microsoft Forms nesting is deep; [3] or [4] usually lands on the question block
    container = qt.locator("xpath=ancestor::*[self::div or self::section][4]")

    inp = container.locator("textarea, input, [contenteditable='true']").first
    inp.wait_for(state="visible", timeout=30_000)
    inp.fill(value)

def fill_radio(container, option_text: str):
    # Prefer clicking label text
    opt = container.get_by_text(option_text, exact=False).first
    opt.wait_for(timeout=10_000)
    opt.click()

def fill_checkbox(container, option_texts):
    for opt_text in option_texts:
        opt = container.get_by_text(opt_text, exact=False).first
        opt.wait_for(timeout=10_000)
        opt.click()

def fill_dropdown(container, option_text: str):
    # Microsoft Forms dropdowns can be custom. Try common patterns:
    # 1) Click a combobox-ish button inside container
    combo = container.locator("[role='combobox'], button[aria-haspopup='listbox']").first
    combo.wait_for(timeout=10_000)
    combo.click()

    # 2) Click the option in the opened list
    opt = container.get_by_text(option_text, exact=False).first
    opt.wait_for(timeout=10_000)
    opt.click()

def click_submit(page):
    # Submit button text varies; try common labels
    for label in ["Submit", "Send", "Submit response", "Send response"]:
        btn = page.get_by_role("button", name=label)
        if btn.count() > 0:
            btn.first.click()
            return True
    # Sometimes it's not role=button; fallback text search
    btn = page.get_by_text("Submit", exact=False)
    if btn.count() > 0:
        btn.first.click()
        return True
    return False

def confirm_success(page) -> bool:
    # Success page often contains “Thank you” / “Your response was submitted”
    success_markers = [
        "Thank you",
        "Your response was submitted",
        "Response submitted",
        "Thanks for your response",
    ]
    for m in success_markers:
        if page.get_by_text(m, exact=False).count() > 0:
            return True
    return False

def main(cfg_path: str):
    cfg = json.loads(Path(cfg_path).read_text(encoding="utf-8"))
    url = cfg["url"]
    answers = cfg["answers"]

    run_id = ts()
    run_log = OUT_DIR / f"{run_id}_run.log"

    def write_runlog(line: str):
        run_log.write_text(run_log.read_text(encoding="utf-8") + line + "\n", encoding="utf-8") \
            if run_log.exists() else run_log.write_text(line + "\n", encoding="utf-8")

    log(f"[run] {run_id}")
    log(f"[url] {url}")
    write_runlog(f"{run_id} START {url}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()

        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30_000)

            # Wait for the form to render a bit
            page.wait_for_timeout(1500)

            for item in answers:
                q = item["q"]
                typ = item["type"]
                val = item["value"]

                container = find_question_container(page, q)

                log(f"[answer] {q} ({typ}) -> {val}")
                write_runlog(f"{run_id} ANSWER {q} {typ} {val}")

                if typ == "text":
                    fill_text(page, q, str(val))
                    continue
                elif typ == "radio": 
                    fill_radio(container, str(val))
                elif typ == "checkbox":
                    if not isinstance(val, list):
                        raise ValueError(f"checkbox value must be a list for '{q}'")
                    fill_checkbox(container, val)
                elif typ == "dropdown":
                    fill_dropdown(container, str(val))
                else:
                    raise ValueError(f"Unknown type '{typ}' for question '{q}'")

                # tiny pause helps with dynamic validation
                page.wait_for_timeout(200)

            screenshot(page, "before_submit")

            ok = click_submit(page)
            if not ok:
                screenshot(page, "submit_not_found")
                raise RuntimeError("Could not find a Submit/Send button")

            # Wait for navigation / success markers
            page.wait_for_timeout(2500)

            if confirm_success(page):
                screenshot(page, "success")
                log("[result] SUCCESS")
                write_runlog(f"{run_id} SUCCESS")
            else:
                screenshot(page, "no_success_marker")
                log("[result] UNKNOWN (no success marker found)")
                write_runlog(f"{run_id} UNKNOWN")

        except PWTimeoutError as e:
            screenshot(page, "timeout")
            log(f"[error] Timeout: {e}")
            write_runlog(f"{run_id} ERROR Timeout {e}")
            raise
        except Exception as e:
            screenshot(page, "error")
            log(f"[error] {e}")
            write_runlog(f"{run_id} ERROR {e}")
            raise
        finally:
            context.close()
            browser.close()

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python fill_form.py answers.json")
        sys.exit(1)
    main(sys.argv[1])

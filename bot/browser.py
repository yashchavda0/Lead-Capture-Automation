"""Open a real Chrome window with a saved login and reach the BuyLead page."""
from __future__ import annotations

import logging
import random
import re
import time
from urllib.parse import urlparse
from pathlib import Path

from playwright.sync_api import BrowserContext, Page, Playwright
from playwright.sync_api import TimeoutError as PWTimeout

from . import selectors as S

log = logging.getLogger("bot.browser")


def launch(pw: Playwright, settings: dict, root: Path) -> tuple[BrowserContext, Page]:
    b = settings.get("browser", {})
    profile = root / b.get("profile_dir", "chrome_profile")
    profile.mkdir(parents=True, exist_ok=True)
    args = ["--disable-blink-features=AutomationControlled"]
    # Window size: "maximized" (default) fills the screen on any monitor;
    # {width: .., height: ..} gives a fixed window. The page always uses the
    # real window size (no_viewport), so it never sits in a small box.
    window = b.get("window", "maximized")
    if isinstance(window, dict) and window.get("width") and window.get("height"):
        args.append(f"--window-size={int(window['width'])},{int(window['height'])}")
    else:
        args.append("--start-maximized")
    opts = dict(
        user_data_dir=str(profile),
        headless=False,  # headless is far easier for sites to flag
        no_viewport=True,
        locale="en-IN",
        timezone_id="Asia/Kolkata",
        args=args,
        ignore_default_args=["--enable-automation"],
    )
    try:
        ctx = pw.chromium.launch_persistent_context(channel=b.get("channel", "chrome"), **opts)
    except Exception as e:  # Chrome not installed on this PC
        log.warning("Installed Chrome not usable (%s); using Playwright Chromium", e)
        ctx = pw.chromium.launch_persistent_context(**opts)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(15000)
    return ctx, page


# Waits between load attempts (seconds). Tests make these short.
RETRY_WAIT = (20.0, 40.0)
LOAD_TRIES = 3


def goto_listing(page: Page, settings: dict) -> bool:
    """Load the BuyLead list. A slow or failed load is retried, never raised.

    Returns True when the list is on screen, False after the last try failed
    (the main loop then tries again on a later check).
    """
    import time
    url = listing_url(settings)
    timeout_ms = int(float((settings.get("browser") or {}).get("load_timeout_seconds", 45)) * 1000)
    for attempt in range(1, LOAD_TRIES + 1):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            wait_for_cards(page)
            return True
        except PWTimeout:
            # The page may be usable even though some ad or script is still loading.
            if on_listing(page, settings) and wait_for_cards(page, 10000):
                log.info("Page was slow to finish loading but the lead list is there.")
                return True
            why = f"no answer within {timeout_ms // 1000} s"
        except Exception as e:  # network error such as ERR_INTERNET_DISCONNECTED
            if is_closed_error(e):
                raise
            why = str(e).splitlines()[0][:120]
        if attempt < LOAD_TRIES:
            wait = random.uniform(*RETRY_WAIT)
            log.warning("Page load slow (try %d of %d): %s. Trying again in %.0f s.",
                        attempt, LOAD_TRIES, why, wait)
            time.sleep(wait)
        else:
            log.warning("Page load failed (try %d of %d): %s. Will try again later.",
                        attempt, LOAD_TRIES, why)
    return False


def is_closed_error(e: BaseException) -> bool:
    """True when the Chrome window or browser was closed, so there is nothing left to drive."""
    msg = str(e).lower()
    return "target closed" in msg or "has been closed" in msg or "browser has disconnected" in msg


def open_buyleads(page: Page, settings: dict) -> None:
    url = listing_url(settings)
    if url:
        goto_listing(page, settings)
        return
    page.goto(S.SELLER_HOME, wait_until="domcontentloaded")
    for text in S.BUYLEAD_MENU_TEXTS:
        link = page.get_by_text(text, exact=True).first
        try:
            if link.is_visible(timeout=3000):
                human_pause(0.4, 1.2)
                link.click()
                page.wait_for_load_state("domcontentloaded")
                log.info("Opened BuyLeads via menu (%s). URL: %s", text, page.url)
                return
        except PWTimeout:
            continue
    log.warning("BuyLeads menu not found. Open it by hand; the bot will continue from there.")


_LIST_READY_JS = """
([cardSel, btnPattern, soldPattern]) => {
  const re = new RegExp(btnPattern, 'i');
  const sold = new RegExp(soldPattern, 'i');
  const cards = [...document.querySelectorAll(cardSel)].filter(c => c.offsetParent !== null);
  if (!cards.length) return false;
  // every visible card has its buy button with IndiaMART's lead id, or says "Sold Out"
  const ready = cards.every(c => [...c.querySelectorAll('button')].some(
    b => re.test(b.innerText || '') && b.getAttribute('data-lead-id')) || sold.test(c.innerText || ''));
  const n = cards.length;
  if (!ready || window.__imbotLastCount !== n) { window.__imbotLastCount = n; return false; }
  return true;  // same count on two polls in a row: list finished drawing
}
"""


def wait_for_cards(page: Page, timeout_ms: int = 20000) -> bool:
    """The lead list is drawn by script after the page loads; wait until it is complete."""
    try:
        page.wait_for_function(_LIST_READY_JS, arg=[S.CARD_SELECTOR, S.CONTACT_BUTTON_RE, S.SOLD_OUT_CARD_RE],
                               polling=100, timeout=timeout_ms)
        return True
    except PWTimeout:
        log.warning("Lead list not ready after %d s. URL: %s", timeout_ms // 1000, page.url)
        return False


def listing_url(settings: dict) -> str:
    return (settings.get("buylead_url") or S.BUYLEAD_URL_DEFAULT).strip()


def on_listing(page: Page, settings: dict) -> bool:
    """True while the page is the BuyLead listing (not expired leads, a lead page, etc.)."""
    want = urlparse(listing_url(settings))
    now = urlparse(page.url)
    return now.netloc == want.netloc and now.path.rstrip("/") == want.path.rstrip("/")


def soft_refresh(page: Page) -> bool:
    """Click the "Recent" tab to reload the list without a full page load.
    Only that exact tab is clicked (seen: <li class="SLC_imgc active">Recent</li>)."""
    loc = page.locator(S.RECENT_TAB_SELECTOR).filter(
        has_text=re.compile(rf"^\s*{S.RECENT_TAB_TEXT}\s*$", re.I)).filter(visible=True).first
    try:
        if loc.count() and loc.is_visible(timeout=500):
            loc.click(timeout=3000)
            wait_for_cards(page, 10000)  # the tab loads data, not a new page
            return True
    except Exception:  # element detached while clicking; harmless
        pass
    return False


def hard_reload(page: Page, settings: dict) -> None:
    """Full load of the listing URL (also brings the page back if it wandered off)."""
    goto_listing(page, settings)


_LEAD_IDS_JS = """() => Array.from(document.querySelectorAll('button[data-lead-id]'),
                       b => b.getAttribute('data-lead-id')).filter(x => /^[0-9]+$/.test(x || ''))"""


def lead_ids_on_page(page: Page) -> set[str]:
    """IndiaMART lead ids of the cards on screen. Only reads the open page: no request, no click."""
    try:
        return set(page.evaluate(_LEAD_IDS_JS) or [])
    except Exception:
        return set()


def _nap(page: Page, seconds: float, wake=None) -> None:
    """Wait, letting Playwright deliver network events meanwhile (the sync API only
    delivers them inside its own calls; a plain sleep would hold them back). Ends
    early when `wake` is set. Local timer only: nothing is sent to the site."""
    end = time.time() + seconds
    while (left := end - time.time()) > 0:
        if wake is not None and wake.is_set():
            wake.clear()
            try:
                page.wait_for_timeout(150)  # let the page draw the new card
            except Exception:
                time.sleep(0.15)
            return
        try:
            page.wait_for_timeout(min(left, 0.1) * 1000)
        except Exception:
            time.sleep(min(left, 0.1))


def watch_for_new(page: Page, known_ids: set[str], seconds: float, on_read=None, wake=None) -> set[str]:
    """Wait up to `seconds`, reading the open list about once a second.

    IndiaMART adds new leads to the open list by itself. Returns the new lead ids
    as soon as one appears that is not in `known_ids` (then the bot checks it at
    once), or an empty set after the full wait. `on_read()` is called after each
    successful read. `wake` (a threading.Event, set when IndiaMART's data brings a new
    lead) cuts the wait short so the page is read at once. Never reloads, clicks or scrolls.
    """
    end = time.time() + max(0.0, seconds)
    while True:
        left = end - time.time()
        if left <= 0:
            return set()
        _nap(page, min(left, random.uniform(0.8, 1.2)), wake)
        ids = lead_ids_on_page(page)
        if ids and on_read:
            on_read()
        if known_ids and (new := ids - known_ids):
            return new


def human_pause(a: float, b: float) -> None:
    import time
    time.sleep(random.uniform(a, b))


def idle_motion(page: Page) -> None:
    """Small scroll / mouse move so the session does not look frozen."""
    try:
        vp = page.evaluate("() => ({width: window.innerWidth, height: window.innerHeight})")
    except Exception:
        vp = {"width": 1366, "height": 768}
    try:
        page.mouse.move(random.randint(100, vp["width"] - 100), random.randint(100, vp["height"] - 100), steps=random.randint(5, 15))
        if random.random() < 0.5:
            page.mouse.wheel(0, random.choice([-1, 1]) * random.randint(150, 500))
    except Exception:
        pass

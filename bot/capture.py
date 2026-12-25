"""Buy one lead: click its "Contact Buyer Now", confirm, check the result."""
from __future__ import annotations

import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from playwright.sync_api import Page

from . import selectors as S
from .browser import human_pause
from .parser import Lead

log = logging.getLogger("bot.capture")

# Where a screenshot goes when "Contact Buyer Now" cannot be clicked (tests change it).
SHOT_DIR = Path(__file__).resolve().parents[1] / "recon"

_PHONE_RE = re.compile(r"(?:\+91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}")


def _body(page: Page) -> str:
    try:
        return page.inner_text("body", timeout=5000)
    except Exception:
        return ""


Snap = Callable[[str, Page], None]


def _new_text(before: str, now: str, limit: int = 500) -> str:
    """Lines on the page now that were not there before the click (the popup's text)."""
    old = {ln.strip() for ln in before.splitlines()}
    fresh = [ln.strip() for ln in now.splitlines() if ln.strip() and ln.strip() not in old]
    return " | ".join(fresh)[:limit]


def _known_outcome(text: str, before: str) -> tuple[str, str] | None:
    """('sold_out' | 'no_credit', detail) when IndiaMART's popup says so (new text only)."""
    low, old = text.lower(), before.lower()
    if any(t in low for t in S.NO_CREDIT_TEXTS if t not in old):
        return "no_credit", "plan has no BuyLead credits left"
    if any(t in low for t in S.SOLD_OUT_TEXTS if t not in old):
        return "sold_out", "other sellers took it first (IndiaMART seller limit) or it expired; no credit used"
    return None


def _close_message(page: Page) -> None:
    """Close IndiaMART's message popup (its Ok button, else Escape)."""
    try:
        ok = page.get_by_role("button", name=re.compile(r"^\s*(ok|okay|close)\s*$", re.I)).filter(visible=True)
        if ok.count():
            ok.first.click(timeout=2000)
            return
    except Exception:
        pass
    try:
        page.keyboard.press("Escape")
    except Exception:
        pass


def _save_failed(page: Page) -> None:
    """Keep a picture and the HTML of an unclear buy result, so it can be checked."""
    try:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        base = SHOT_DIR / f"buy_failed_{datetime.now():%Y%m%d_%H%M%S}"
        page.screenshot(path=str(base.with_suffix(".png")))
        base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
        log.warning("Saved what the page looked like: %s.png", base)
    except Exception as e:
        log.warning("Could not save a screenshot: %s", _first_line(e))


def _first_line(e: BaseException) -> str:
    return (str(e).splitlines() or [type(e).__name__])[0][:160]


def _buy_button(page: Page, lead: Lead):
    """Locator for this lead's "Contact Buyer Now" button, by IndiaMART lead id."""
    if lead.lead_id and lead.lead_id.isdigit():
        return page.locator(f'button[data-lead-id="{lead.lead_id}"]').filter(
            has_text=re.compile(S.CONTACT_BUTTON_RE, re.I)).first
    return page.locator(f'[data-imbot-btn="{lead.idx}"]').first  # no id: scan mark (bot never buys these)


def _click_buy_button(page: Page, btn) -> str | None:
    """Click "Contact Buyer Now". If something covers it, press Escape (closes most
    IndiaMART popups) and try once more. Returns None when clicked, else the reason."""
    why = ""
    for attempt in (1, 2):
        try:
            btn.click(timeout=3000)  # scrolls it into view itself; a real mouse click
            return None
        except Exception as e:
            why = _first_line(e)
            log.warning("Click on Contact Buyer Now failed (try %d of 2): %s", attempt, why)
            if attempt == 1:
                try:
                    page.keyboard.press("Escape")
                except Exception:
                    pass
                time.sleep(1.0)
    try:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        path = SHOT_DIR / f"click_failed_{datetime.now():%Y%m%d_%H%M%S}.png"
        page.screenshot(path=str(path))
        log.warning("Saved what the page looked like: %s", path)
    except Exception as e:
        log.warning("Could not save a screenshot: %s", _first_line(e))
    return why or "click failed"


def capture(page: Page, lead: Lead, snap: Snap | None = None,
            timing: dict | None = None) -> tuple[str, str]:
    """Never raises. Returns (status, detail). status:
    captured | failed | sold_out | no_credit | not_clicked (no credit spent; may be retried).
    `timing` (optional) gets time.time() of: click_start, clicked, popup."""
    try:
        return _capture(page, lead, snap, timing if timing is not None else {})
    except Exception as e:
        if "target closed" in str(e).lower() or "has been closed" in str(e).lower():
            raise  # Chrome window closed: the main loop stops the bot
        log.warning("Error during the buy of %s: %s", lead.title, _first_line(e))
        return "failed", f"error during the buy: {_first_line(e)}; check Lead Manager by hand"


# One page call before the click: find the lead's button by IndiaMART's id, put it
# in view, and return the page text (to spot the popup afterwards).
_PRE_CLICK_JS = r"""([id, btnPattern]) => {
  const re = new RegExp(btnPattern, 'i');
  const b = [...document.querySelectorAll(`button[data-lead-id="${id}"]`)]
    .find(x => re.test(x.innerText || x.textContent || ''));
  if (!b) return null;
  b.scrollIntoView({block: 'center'});
  return document.body.innerText || '';
}"""


def _capture(page: Page, lead: Lead, snap: Snap | None, timing: dict) -> tuple[str, str]:
    """Returns (status, detail). status: captured | failed | sold_out | no_credit | not_clicked.

    `snap(step, page)` is called at each step (before, after_click, after_confirm,
    after_send_reply, result) to save what the page looked like; the normal bot
    passes None. A failing snap never stops the purchase.
    """
    def shot(step: str, pg: Page) -> None:
        if snap:
            try:
                snap(step, pg)
            except Exception as e:
                log.warning("Snapshot '%s' failed: %s", step, e)

    # Find the button by IndiaMART's own lead id. IndiaMART redraws the whole list
    # when a new lead arrives (exactly when the bot wants to buy it); a mark set by
    # the scan is lost then, but the lead id stays on the button. Playwright looks
    # the button up again on every action, so a redraw in between does not matter.
    # The id is IndiaMART's own, so no card-text check is needed (it cost up to 3 s).
    btn = _buy_button(page, lead)
    before = None
    end = time.time() + 4
    while time.time() < end:  # the list may be half-way through a redraw
        try:
            if lead.lead_id.isdigit():
                before = page.evaluate(_PRE_CLICK_JS, [lead.lead_id, S.CONTACT_BUTTON_RE])
            elif btn.count():
                before = _body(page)
        except Exception:
            before = None
        if before is not None:
            break
        time.sleep(0.2)
    if before is None:
        return "not_clicked", "lead no longer on the list (list was redrawn); nothing bought"
    phones_before = set(_PHONE_RE.findall(before))
    pages_before = len(page.context.pages)
    shot("before", page)
    if lead.age_minutes is None or lead.age_minutes >= 2:
        human_pause(0.3, 0.9)  # a brand-new lead is clicked at once: other sellers race for it
    timing["click_start"] = time.time()
    if why := _click_buy_button(page, btn):
        return "not_clicked", f"could not click Contact Buyer Now: {why}"
    clicked_at_click = timing["clicked"] = time.time()
    log.info("Clicked Contact Buyer Now: %s", lead.title)
    # Wait for the popup: the reply box or a known message (at most 3 s).
    newest = page.context.pages[-1]
    wait_end = time.time() + 3
    while time.time() < wait_end:
        newest = page.context.pages[-1]
        if _send_reply_visible(newest) or _known_outcome(_body(newest), before):
            break
        time.sleep(0.2)
    timing["popup"] = time.time()
    now_text = _body(newest)
    log.info("After click, new text on screen: %s", _new_text(before, now_text) or "(none)")
    shot("after_click", newest)
    if known := _known_outcome(now_text, before):
        # e.g. "already consumed by maximum permissible sellers": nothing was bought.
        shot("result", newest)
        _close_message(newest)
        _close_extra_tabs(page, pages_before)
        return known

    # Confirmation popup, if any. Seen on 2026-12-22: no confirm step, the reply
    # popup opens at once; then skip this wait (it cost 4 s per buy).
    deadline = time.time() + (0 if _send_reply_visible(newest) else 4)
    while time.time() < deadline:
        clicked = False
        if known := _known_outcome(_body(page.context.pages[-1]), before):
            shot("result", page.context.pages[-1])
            _close_message(page.context.pages[-1])  # a message's "Ok" is never a confirm
            _close_extra_tabs(page, pages_before)
            return known
        for text in S.CONFIRM_BUTTON_TEXTS:
            loc = page.get_by_role("button", name=re.compile(rf"^\s*{re.escape(text)}\s*$", re.I))
            try:
                if loc.count() and loc.first.is_visible():
                    human_pause(0.2, 0.6)
                    loc.first.click(timeout=3000)
                    log.info("Confirmed popup with button '%s'", text)
                    clicked = True
                    break
            except Exception:
                continue
        if clicked:
            time.sleep(1.0)
            shot("after_confirm", page.context.pages[-1])
            break
        time.sleep(0.4)
    else:
        if deadline > clicked_at_click + 1:
            log.info("No confirm button (%s) appeared", ", ".join(S.CONFIRM_BUTTON_TEXTS))

    # Read the outcome. After the click IndiaMART opens a popup with the
    # buyer's details and a "Send Reply" button; the bot presses it.
    clicked_at = time.time()
    replied = False
    success_seen_at = None
    success_detail = ""
    target = page

    def finish(status: str, detail: str) -> tuple[str, str]:
        log.info("Buy result %s; text on screen: %s", status, _new_text(before, _body(target)) or "(none)")
        shot("result", target)
        _close_extra_tabs(page, pages_before)
        return status, detail

    end = time.time() + 15
    while time.time() < end:
        if len(page.context.pages) > pages_before:  # opened lead in a new tab
            target = page.context.pages[-1]
        text = _body(target)
        low = text.lower()
        if known := _known_outcome(text, before):
            _close_message(target)
            return finish(*known)
        if not replied and _click_send_reply(target):
            replied = True
            time.sleep(1.5)
            shot("after_send_reply", target)
            continue
        new_phones = set(_PHONE_RE.findall(text)) - phones_before - _own_numbers(target)
        if new_phones or any(t in low for t in S.SUCCESS_TEXTS if t not in before.lower()):
            if new_phones:
                success_detail = "contact: " + ", ".join(sorted(new_phones))
            success_detail = success_detail or "success message seen"
            success_seen_at = success_seen_at or time.time()
            # Give the Send Reply button a few seconds to appear before finishing.
            if replied or time.time() - max(success_seen_at, clicked_at) > 6:
                note = "reply sent" if replied else "Send Reply button not found; reply by hand in Lead Manager"
                if not replied:
                    log.warning("Bought %s but no Send Reply button appeared", lead.title)
                return finish("captured", f"{success_detail}; {note}")
        time.sleep(0.5)

    if replied:
        return finish("captured", "reply sent; no contact details seen, check Lead Manager")
    _save_failed(target)
    return finish("failed", "no success message within 15 s; check Lead Manager by hand")


def _own_numbers(page: Page) -> set[str]:
    """Phone numbers typed in the popup's reply box: the seller's own number, not the buyer's."""
    try:
        boxes = page.eval_on_selector_all("textarea", "els => els.map(e => e.value || '').join(' ')")
    except Exception:
        return set()
    return set(_PHONE_RE.findall(boxes or ""))


def _send_reply_candidates(page: Page) -> list:
    return [
        page.locator(S.SEND_REPLY_SELECTOR),
        page.locator(S.SEND_REPLY_BUTTON_CLASS).filter(has_text=re.compile(S.SEND_REPLY_TEXT_RE, re.I)),
        page.get_by_role("button", name=re.compile(S.SEND_REPLY_TEXT_RE, re.I)),
        page.get_by_text(re.compile(S.SEND_REPLY_TEXT_RE, re.I)),
    ]


def _send_reply_visible(page: Page) -> bool:
    for loc in _send_reply_candidates(page):
        try:
            if loc.filter(visible=True).count():
                return True
        except Exception:
            continue
    return False


def _click_send_reply(page: Page) -> bool:
    """Press the visible "Send Reply" button, if the popup shows one."""
    for loc in _send_reply_candidates(page):
        try:
            vis = loc.filter(visible=True)
            if vis.count():
                human_pause(0.4, 1.0)
                vis.first.click(timeout=3000)
                log.info("Pressed Send Reply (matched %s)", loc)
                return True
        except Exception:
            continue
    return False


def _close_extra_tabs(page: Page, keep: int) -> None:
    for p in page.context.pages[keep:]:
        if p is not page:
            try:
                p.close()
            except Exception:
                pass
    try:
        page.keyboard.press("Escape")  # close any leftover popup
    except Exception:
        pass

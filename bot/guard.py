"""Timing and safety: when to check, when to rest, when to stop for a human."""
from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timedelta
from typing import Callable

from . import selectors as S

log = logging.getLogger("bot.guard")

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def in_active_hours(settings: dict, now: datetime | None = None) -> bool:
    now = now or datetime.now()
    ah = settings.get("active_hours") or {}
    if ah.get("days") and DAYS[now.weekday()] not in [d.lower()[:3] for d in ah["days"]]:
        return False
    start = datetime.strptime(ah.get("start", "00:00"), "%H:%M").time()
    end = datetime.strptime(ah.get("end", "23:59"), "%H:%M").time()
    return start <= now.time() <= end


def _rng(d: dict, default: tuple[float, float]) -> float:
    d = d or {}
    return random.uniform(d.get("min", default[0]), d.get("max", default[1]))


class Pacer:
    """Random wait between checks, micro-pauses, back-off and hard-reload timing."""

    def __init__(self, settings: dict):
        self.s = settings
        self.backoff_until: datetime | None = None
        self.break_until: float = 0.0  # end of the current short break (time.time())
        self.next_pause = self._schedule_pause()
        self.next_reload = self._schedule_reload()

    def _schedule_pause(self) -> datetime:
        mp = self.s.get("micro_pause") or {}
        return datetime.now() + timedelta(minutes=_rng(mp.get("every_minutes"), (10, 15)))

    def _schedule_reload(self) -> datetime:
        return datetime.now() + timedelta(minutes=_rng(self.s.get("hard_reload_minutes"), (3, 7)))

    def start_backoff(self, why: str) -> None:
        mins = (self.s.get("backoff") or {}).get("duration_minutes", 10)
        self.backoff_until = datetime.now() + timedelta(minutes=mins)
        log.warning("Slowing down for %s min: %s", mins, why)

    def in_backoff(self) -> bool:
        if self.backoff_until and datetime.now() < self.backoff_until:
            return True
        self.backoff_until = None
        return False

    def in_break(self) -> bool:
        """True during a short break: no refresh, no clicks, only watching the open page."""
        return time.time() < self.break_until

    def wait_between_checks(self, watch: Callable[[float], bool] | None = None) -> bool:
        """Wait before the next check. With `watch`, the wait reads the open page and
        stops early when a new lead shows up (returns True). A short break that is
        cut short this way goes on at the next wait."""
        if self.in_break():
            secs = self.break_until - time.time()  # rest of the break
        else:
            if self.in_backoff():
                secs = _rng((self.s.get("backoff") or {}).get("refresh_seconds"), (30, 60))
            else:
                secs = _rng(self.s.get("refresh_seconds"), (5, 15))
            if datetime.now() >= self.next_pause:
                extra = _rng((self.s.get("micro_pause") or {}).get("pause_seconds"), (30, 90))
                log.info("Short break: %.0f s (still watching the open page for new leads)", extra)
                self.break_until = time.time() + secs + extra
                secs += extra
                self.next_pause = self._schedule_pause()
        if watch is None:
            time.sleep(secs)
            return False
        return bool(watch(secs))

    def reload_due(self) -> bool:
        if datetime.now() >= self.next_reload:
            self.next_reload = self._schedule_reload()
            return True
        return False


def page_state(page) -> tuple[str, str]:
    """('blocked'|'warning'|'ok', reason)."""
    url = page.url.lower()
    if any(p in url for p in S.LOGIN_URL_PARTS):
        return "blocked", f"login page: {page.url}"
    try:
        body = page.inner_text("body", timeout=5000).lower()
    except Exception as e:
        return "warning", f"page not readable: {e}"
    for t in S.BLOCK_TEXTS:
        if t in body:
            return "blocked", f"page says '{t}'"
    for t in S.WARNING_TEXTS:
        if t in body:
            return "warning", f"page says '{t}'"
    return "ok", ""


def alert(msg: str) -> None:
    log.error("ATTENTION NEEDED: %s", msg)
    try:
        import winsound
        for _ in range(3):
            winsound.Beep(1200, 400)
            time.sleep(0.2)
    except Exception:
        print("\a", end="", flush=True)


def wait_for_human(page, reason: str, check_every: int = 20) -> None:
    """Stop all automation until the page is healthy again (user logs in / solves captcha)."""
    alert(f"{reason}. Fix it in the Chrome window (log in / OTP / captcha). Bot is waiting.")
    last_beep = time.time()
    while True:
        time.sleep(check_every)
        state, _ = page_state(page)
        if state == "ok":
            log.info("Page healthy again; resuming.")
            return
        if time.time() - last_beep > 300:
            alert(f"Still waiting: {reason}")
            last_beep = time.time()

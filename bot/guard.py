"""Timing and safety: when to check, when to rest, when to stop for a human."""
from __future__ import annotations

import logging
import random
import time
from datetime import datetime, timedelta
from typing import Callable

from . import alerts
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
        self.break_secs = 0.0  # break time since the last status line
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

    def wait_between_checks(self, watch: Callable[[float], set] | None = None):
        """Wait before the next check. With `watch`, the wait reads the open page and
        stops early when a new lead shows up (returns the watch's result: the new
        ids). A short break that is cut short this way goes on at the next wait."""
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
                self.break_secs += extra
                secs += extra
                self.next_pause = self._schedule_pause()
        if watch is None:
            time.sleep(secs)
            return False
        return watch(secs)

    def reload_due(self) -> bool:
        if datetime.now() >= self.next_reload:
            self.next_reload = self._schedule_reload()
            return True
        return False


class ReadClock:
    """When the bot last read the lead list. Proves it is awake: the status line
    shows the longest gap, and a gap over `warn_after` seconds is logged at once."""

    def __init__(self, warn_after: float = 30):
        self.warn_after = warn_after
        self.last: float | None = None
        self.max_gap = 0.0

    def read(self, now: float | None = None) -> float:
        now = time.time() if now is None else now
        gap = 0.0 if self.last is None else now - self.last
        self.last = now
        self.max_gap = max(self.max_gap, gap)
        if gap > self.warn_after:
            log.warning("Not reading the lead list for %.0f s (a new lead could be missed in that time)", gap)
        return gap

    def reset(self) -> None:
        """After a planned pause (outside working hours, waiting for a person)."""
        self.last = None

    def take_max_gap(self) -> float:
        gap, self.max_gap = self.max_gap, 0.0
        return gap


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


# What each kind of alert asks of the person, and how it sounds.
# "chrome": 3 short high beeps, look at the Chrome window.
# "restart"/"rules": 2 long low beeps, Chrome is fine; restart the bot or fix rules.yaml.
ALERT_KINDS = {
    "chrome": ("look at Chrome", 3, 1200, 400),
    "restart": ("restart the bot, Chrome is fine", 2, 600, 700),
    "rules": ("fix rules.yaml, Chrome is fine", 2, 600, 700),
}


# Where alerts are written for the settings app (main.py sets it). None: not written.
ALERTS_PATH = None


def alert(msg: str, kind: str = "chrome") -> None:
    if kind not in ALERT_KINDS:
        kind = "chrome"
    what, count, freq, ms = ALERT_KINDS[kind]
    log.error("ATTENTION NEEDED (%s): %s", what, msg)
    if ALERTS_PATH is not None:
        try:
            alerts.add(ALERTS_PATH, kind, msg)
        except Exception as e:  # never let the app's alert list stop the bot
            log.warning("Could not save alert for the settings app: %s", e)
    try:
        import winsound
        for _ in range(count):
            winsound.Beep(freq, ms)
            time.sleep(0.2)
    except Exception:
        print("\a", end="", flush=True)


def wait_for_human(page, reason: str, check_every: int = 20) -> None:
    """Stop all automation until the page is healthy again (user logs in / solves captcha)."""
    msg = f"{reason}. Fix it in the Chrome window (log in / OTP / captcha). Bot is waiting."
    alert(msg)
    last_beep = time.time()
    while True:
        time.sleep(check_every)
        state, _ = page_state(page)
        if state == "ok":
            log.info("Page healthy again; resuming.")
            _drop_alert_msg(msg)  # fixed, so the settings app need not show it any more
            return
        if time.time() - last_beep > 300:
            log.error("Still waiting: %s", reason)
            alert(msg)  # same message: the app shows it once with a repeat count
            last_beep = time.time()


def _drop_alert_msg(msg: str) -> None:
    if ALERTS_PATH is None:
        return
    try:
        alerts.remove(ALERTS_PATH, ids={a["id"] for a in alerts.load(ALERTS_PATH) if a.get("msg") == msg})
    except Exception as e:
        log.warning("Could not update the settings app's alert list: %s", e)

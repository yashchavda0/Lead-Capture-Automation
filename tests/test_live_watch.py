"""Pacer with live watch (plan of 2026-12-23): breaks keep watching the open page."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot import guard  # noqa: E402
from bot.parser import Lead  # noqa: E402
from main import buy_order  # noqa: E402

FAST = {"refresh_seconds": {"min": 0.1, "max": 0.1},
        "micro_pause": {"every_minutes": {"min": 0, "max": 0}, "pause_seconds": {"min": 5, "max": 5}}}


def test_break_is_watched_and_continues_after_a_new_lead():
    p = guard.Pacer(FAST)  # break due at once
    calls = []

    def watch(secs):
        calls.append(secs)
        return len(calls) == 1  # first wait: a new lead shows up

    assert p.wait_between_checks(watch=watch) is True
    assert calls[0] > 5 and p.in_break()  # the watch covered the whole break
    p.next_pause = p._schedule_pause()  # (would be minutes away in real use)
    assert p.wait_between_checks(watch=watch) is False
    assert 0 < calls[1] <= 5.1  # only the rest of the break


def test_no_watch_just_sleeps():
    p = guard.Pacer({"refresh_seconds": {"min": 0.05, "max": 0.05},
                     "micro_pause": {"every_minutes": {"min": 60, "max": 60}}})
    t0 = time.time()
    assert p.wait_between_checks() is False
    assert time.time() - t0 >= 0.04 and not p.in_break()


def test_fresh_lead_bought_before_stronger_older_one():
    old = Lead(lead_id="1", title="old", text="", age_minutes=40)
    new = Lead(lead_id="2", title="new", text="", age_minutes=0)
    weak_new = Lead(lead_id="3", title="new2", text="", age_minutes=1)
    order = sorted([(90, old, "match"), (60, weak_new, "match"), (70, new, "match")], key=buy_order)
    assert [x[1].lead_id for x in order] == ["2", "3", "1"]

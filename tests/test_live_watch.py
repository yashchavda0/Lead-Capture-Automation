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

    assert p.wait_between_checks(watch=watch) is True  # the watch result is passed on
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


def test_read_clock_warns_only_on_a_long_gap(caplog):
    clock = guard.ReadClock(warn_after=30)
    with caplog.at_level("WARNING", logger="bot.guard"):
        clock.read(1000.0)
        clock.read(1014.0)
        assert not caplog.records
        clock.read(1061.0)
        assert "Not reading the lead list for 47 s" in caplog.text
    assert clock.take_max_gap() == 47 and clock.take_max_gap() == 0
    caplog.clear()
    clock.reset()  # after a planned pause (outside hours) no warning
    with caplog.at_level("WARNING", logger="bot.guard"):
        clock.read(5000.0)
    assert not caplog.records


def test_sold_out_card_logged_once_and_saved_when_it_would_match(tmp_path, caplog):
    from bot import rules as R
    from bot.store import Store
    from main import note_sold_out_on_arrival
    rules = R.normalize({"product": {"accept_any": ["nitrile"]}})
    store = Store(tmp_path / "leads.db")
    good = Lead(lead_id="302", title="Nitrile Examination Gloves", text="Sold Out!", city="Bulandshahr",
                quantity=5000, unit="pair", order_value=50000, gst=True, sold_out_on_arrival=True)
    with caplog.at_level("INFO", logger="bot"):
        note_sold_out_on_arrival(store, good, rules)
        note_sold_out_on_arrival(store, good, rules)  # next check: nothing new
    lines = [r.message for r in caplog.records if "SOLD OUT before we saw it" in r.message]
    assert len(lines) == 1 and "would have been MATCH" in lines[0]
    row = store.db.execute("SELECT status, tier FROM captured_leads WHERE lead_id='302'").fetchone()
    assert row == ("sold_out_before_seen", "match")
    assert store.captures_today() == 0  # not a buy, not counted

    other = Lead(lead_id="h:abc", title="Latex Gloves", text="Sold Out!", sold_out_on_arrival=True)
    note_sold_out_on_arrival(store, other, rules)
    assert store.db.execute("SELECT 1 FROM captured_leads WHERE lead_id='h:abc'").fetchone() is None
    assert store.is_seen("h:abc")


def test_lead_seen_buyable_then_sold_out_is_not_logged_again(tmp_path, caplog):
    from bot import rules as R
    from bot.store import Store
    from main import note_sold_out_on_arrival
    store = Store(tmp_path / "leads.db")
    store.mark_seen(Lead(lead_id="401", title="Nitrile Gloves", text=""))
    later = Lead(lead_id="h:401x", title="Nitrile Gloves", text="Sold Out!", sold_out_on_arrival=True)
    with caplog.at_level("INFO", logger="bot"):
        note_sold_out_on_arrival(store, later, R.normalize({}))
    assert "SOLD OUT before we saw it" not in caplog.text


def test_save_batch_one_commit_and_wal(tmp_path):
    from bot import rules as R
    from bot.store import Store
    store = Store(tmp_path / "leads.db")
    assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    a = Lead(lead_id="1", title="A", text="")
    b = Lead(lead_id="2", title="B", text="")
    rules = R.normalize({})
    store.save_batch([(a, R.evaluate(a, rules)), (b, R.evaluate(b, rules))])
    assert store.is_seen("1") and store.is_seen("2")
    assert store.db.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 2


def test_timing_line():
    from main import timing_line
    line = timing_line("123", {"data": 100.0, "judged": 100.4, "click_start": 100.5, "clicked": 100.9,
                               "popup": 101.6, "on_page": None})
    assert line == ("Timing 123: data arrived +0.0 s → judged +0.4 s → click start +0.5 s → "
                    "clicked +0.9 s → popup +1.6 s")


def test_logging_goes_through_a_background_queue(tmp_path):
    import logging
    import logging.handlers
    import main
    root = logging.getLogger()
    saved = root.handlers[:]
    try:
        main.setup_logging({"paths": {"logs": str(tmp_path)}})
        assert any(isinstance(h, logging.handlers.QueueHandler) for h in root.handlers)
        t0 = time.time()
        logging.getLogger("bot").info("queued line for the test")
        assert time.time() - t0 < 0.05
        deadline = time.time() + 3
        text = ""
        while time.time() < deadline and "queued line for the test" not in text:
            time.sleep(0.05)
            text = "".join(f.read_text(encoding="utf-8") for f in tmp_path.glob("bot_*.log"))
        assert "queued line for the test" in text
    finally:
        root.handlers[:] = saved


def test_log_line_written_once_without_doubled_prefix(tmp_path):
    import logging
    import main
    root = logging.getLogger()
    saved = root.handlers[:]
    try:
        main.setup_logging({"paths": {"logs": str(tmp_path)}})
        logging.getLogger("bot").info("single prefix check")
        deadline = time.time() + 3
        text = ""
        while time.time() < deadline and "single prefix check" not in text:
            time.sleep(0.05)
            text = "".join(f.read_text(encoding="utf-8") for f in tmp_path.glob("bot_*.log"))
        line = next(ln for ln in text.splitlines() if "single prefix check" in ln)
        assert "INFO:bot:" not in line and line.endswith("INFO    bot: single prefix check")
    finally:
        root.handlers[:] = saved


def test_sold_out_lead_data_is_kept(tmp_path):
    import json
    from main import keep_sold_out_data
    keep_sold_out_data("156684412852", {"ETO_OFR_ID": 156684412852, "IS_NI_AVAIL": 1},
                       {"data": 1.0, "clicked": 2.5}, folder=tmp_path)
    saved = json.loads((tmp_path / "sold_out_156684412852.json").read_text(encoding="utf-8"))
    assert saved["data"]["IS_NI_AVAIL"] == 1 and "clicked +1.5 s" in saved["timing"]


# ---------------------------------------------------------------- two leads at once
class _Feed:
    json_by_id: dict = {}


def _two(tmp_path, monkeypatch, results):
    """Store, two matched leads (B is newer), and a fake capture giving `results` in order."""
    import main
    from bot.store import Store
    store = Store(tmp_path / "leads.db")
    a = Lead(lead_id="501", title="Nitrile A", text="", city="Surat", age_minutes=20)
    b = Lead(lead_id="502", title="Nitrile B", text="", city="Pune", age_minutes=0)
    calls = []

    def fake_capture(page, lead, timing=None):
        calls.append(lead.lead_id)
        return results[len(calls) - 1]
    monkeypatch.setattr(main, "capture", fake_capture)
    monkeypatch.setattr(main, "keep_sold_out_data", lambda *a, **k: None)
    monkeypatch.setattr(main.guard, "alert", lambda *a, **k: None)
    return main, store, [(1060, a, "match"), (1050, b, "match")], calls


def test_two_matches_are_both_bought_newest_first(tmp_path, monkeypatch):
    main, store, matches, calls = _two(tmp_path, monkeypatch, [("captured", "ok"), ("captured", "ok")])
    stop, _ = main.buy_matches(None, store, matches, 9, False, {}, {}, _Feed(), {})
    assert not stop and calls == ["502", "501"]
    assert store.captures_today() == 2


def test_second_is_bought_after_first_sold_out(tmp_path, monkeypatch):
    main, store, matches, calls = _two(tmp_path, monkeypatch, [("sold_out", "gone"), ("captured", "ok")])
    main.buy_matches(None, store, matches, 9, False, {}, {}, _Feed(), {})
    assert calls == ["502", "501"]
    assert store.db.execute("SELECT status FROM captured_leads WHERE lead_id='501'").fetchone()[0] == "captured"


def test_failed_click_stops_and_the_other_waits_for_next_check(tmp_path, monkeypatch):
    main, store, matches, calls = _two(tmp_path, monkeypatch, [("not_clicked", "covered"), ("captured", "ok")])
    retry, waiting = {}, {}
    main.buy_matches(None, store, matches, 9, False, retry, waiting, _Feed(), {})
    assert calls == ["502"] and retry == {"502": 1} and "501" in waiting
    # next check: 501 is "seen" now but still waiting, so it is offered again and bought
    main.drop_stale_waiting(waiting, {"501", "502"})
    main.buy_matches(None, store, [matches[0]], 9, False, retry, waiting, _Feed(), {})
    assert calls == ["502", "501"] and "501" not in waiting


def test_cap_one_buys_only_one(tmp_path, monkeypatch):
    main, store, matches, calls = _two(tmp_path, monkeypatch, [("captured", "ok"), ("captured", "ok")])
    main.buy_matches(None, store, matches, 1, False, {}, {}, _Feed(), {})
    assert calls == ["502"]
    assert store.db.execute("SELECT status FROM captured_leads WHERE lead_id='501'").fetchone()[0] == "skipped_cap"


def test_no_credit_stops_at_once(tmp_path, monkeypatch):
    main, store, matches, calls = _two(tmp_path, monkeypatch, [("no_credit", "none"), ("captured", "ok")])
    stop, _ = main.buy_matches(None, store, matches, 9, False, {}, {}, _Feed(), {})
    assert stop and calls == ["502"]


def test_waiting_lead_dropped_when_gone_or_old():
    import main
    waiting = {"1": 1000.0, "2": 1000.0, "3": 100.0}
    main.drop_stale_waiting(waiting, on_screen={"2", "3"}, now=1100.0)
    assert waiting == {"2": 1000.0}  # 1 left the screen, 3 waited over 10 min


def test_lead_taken_by_other_account_is_not_bought(tmp_path, monkeypatch):
    from bot.claims import Claims
    main, store, matches, calls = _two(tmp_path, monkeypatch, [("captured", "ok"), ("captured", "ok")])
    Claims(tmp_path / "claims", "acc2").claim(matches[1][1])  # acc2 already took 502
    main.buy_matches(None, store, matches, 9, False, {}, {}, _Feed(), {}, Claims(tmp_path / "claims", "main"))
    assert calls == ["501"]
    assert store.db.execute("SELECT status FROM captured_leads WHERE lead_id='502'").fetchone()[0] \
        == "skipped_other_account"


def test_given_up_lead_is_released_for_other_account(tmp_path, monkeypatch):
    from bot.claims import Claims
    main, store, matches, calls = _two(tmp_path, monkeypatch, [("not_clicked", "x")] * 3)
    mine = Claims(tmp_path / "claims", "main")
    retry = {}
    for _ in range(3):
        main.buy_matches(None, store, [matches[1]], 9, False, retry, {}, _Feed(), {}, mine)
    assert Claims(tmp_path / "claims", "acc2").claim(matches[1][1]) == (True, "")


def test_account_paths_and_reload_keep_them(tmp_path, monkeypatch):
    import main
    s = main.account_settings({"browser": {"profile_dir": "chrome_profile"}, "paths": {"db": "data/leads.db"}}, "acc2")
    assert s["browser"]["profile_dir"] == "accounts/acc2/chrome_profile"
    assert s["paths"]["db"] == "accounts/acc2/leads.db" and s["paths"]["logs"] == "accounts/acc2/logs"
    assert main.account_settings({"paths": {"db": "data/leads.db"}}, "main")["paths"]["db"] == "data/leads.db"
    monkeypatch.setattr(main, "ACCOUNT", "acc2")
    f = tmp_path / "settings.yaml"
    f.write_text("dry_run: true\npaths: {db: data/leads.db}\n", encoding="utf-8")
    live = {}
    sf = main.SettingsFile(f, live)
    sf.mtime = 0
    sf.reload_if_changed()
    assert live["paths"]["db"] == "accounts/acc2/leads.db"

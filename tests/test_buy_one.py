"""--buy-one input handling: only a listed number picks a lead, only BUY spends a credit."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from main import confirmed, lead_line, pick_lead  # noqa: E402
from bot.parser import Lead  # noqa: E402
from bot.rules import Decision  # noqa: E402

LEADS = [Lead(lead_id="1", title="A", text=""), Lead(lead_id="2", title="B", text="")]


def test_pick_lead_by_number():
    assert pick_lead(LEADS, "1").title == "A"
    assert pick_lead(LEADS, " 2 ").title == "B"


def test_pick_lead_rejects_anything_else():
    for answer in ["0", "3", "-1", "", "a", "1.5", "one"]:
        assert pick_lead(LEADS, answer) is None, answer


def test_only_exact_buy_confirms():
    assert confirmed("BUY") and confirmed(" BUY ")
    for answer in ["buy", "Buy", "y", "yes", "", "BUY NOW"]:
        assert not confirmed(answer), answer


def test_lead_line_shows_reason():
    ld = Lead(lead_id="9", title="Latex Gloves", text="", city="Pune", state="Maharashtra", quantity=5, unit="box")
    line = lead_line(3, ld, Decision(False, 0.0, ["reject word: latex"]))
    assert line.startswith(" 3  reject") and "reject word: latex" in line and "5 box" in line


def test_buy_one_end_to_end_on_mock_page(tmp_path, monkeypatch):
    """Whole --buy-one flow with a fake IndiaMART page: list, pick 1, BUY, snapshots, DB row."""
    import builtins

    from playwright.sync_api import sync_playwright

    import main as M
    from bot import browser as B
    from bot.store import Store
    from test_browser_mock import MOCK_REPLY

    pw = sync_playwright().start()
    br = pw.chromium.launch(headless=True)
    ctx = br.new_context()
    page = ctx.new_page()
    page.route("**/*", lambda r: r.fulfill(status=200, content_type="text/html", body=MOCK_REPLY))
    monkeypatch.setattr(B, "launch", lambda *a, **k: (ctx, page))
    import contextlib
    monkeypatch.setattr(M, "sync_playwright", lambda: contextlib.nullcontext(None))  # reuse ours
    answers = iter(["x", "9", "1", "no", "1", "BUY", ""])  # bad, out of range, cancel, then buy
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    settings = {"buylead_url": "https://seller.indiamart.com/bltxn/?pref=recent",
                "browser": {"load_timeout_seconds": 10},
                "paths": {"db": str(tmp_path / "leads.db"), "recon": str(tmp_path / "recon")}}
    try:
        M.buy_one(settings)
    finally:
        br.close()
        pw.stop()

    names = sorted(p.name for p in (tmp_path / "recon").glob("buy_*.png"))
    assert [n.split("_", 4)[-1] for n in names] == [
        "before.png", "after_click.png", "after_confirm.png", "after_send_reply.png", "result.png"]
    row = Store(tmp_path / "leads.db").db.execute(
        "SELECT lead_id, status, detail FROM captured_leads").fetchall()
    assert row == [("111", "captured", row[0][2])] and "reply sent" in row[0][2]


def test_next_retry_counts_and_gives_up():
    from main import next_retry
    retry = {}
    assert next_retry(retry, "7") == (1, False)
    assert next_retry(retry, "7") == (2, False)
    assert next_retry(retry, "7") == (3, True)
    assert next_retry(retry, "8") == (1, False)


def test_skip_rows_do_not_block_a_later_buy(tmp_path):
    from bot.store import Store
    store = Store(tmp_path / "leads.db")
    a = Lead(lead_id="31", title="Nitrile Gloves", text="", city="Agra")
    b = Lead(lead_id="32", title="Nitrile Gloves", text="", city="Agra")
    store.record_capture(a, "skipped_cap", "daily limit 2 reached", "match")
    assert not store.already_attempted("31")          # can still be bought, e.g. cap raised
    assert not store.similar_attempted(b)             # a skip is not a buy
    store.record_capture(a, "not_clicked", "could not click", "match")
    assert store.already_attempted("31")              # gave up after 3 tries
    assert not store.similar_attempted(b)
    store.record_capture(a, "captured", "ok", "match")
    assert store.similar_attempted(b)                 # same title + city really bought
    assert not store.similar_attempted(a)             # but not the very same lead

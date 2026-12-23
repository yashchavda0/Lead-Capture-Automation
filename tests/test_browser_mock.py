"""Card finding and the buy click, in a real browser with no IndiaMART access:
- the saved real BuyLead page (tests/fixtures/buylead_recent_20.html), network blocked
- a small fake page for the click + confirm flow
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bot.capture import capture  # noqa: E402
from bot.parser import LeadFeed, scan_cards  # noqa: E402

FIXTURE = ROOT / "tests" / "fixtures" / "buylead_recent_20.html"

MOCK = """
<html><body><div id="list">
  <div class="BuyLdC_cont" id="BLCard1"><span class="SLC_f18">Stainless Steel Pipes</span>
     <ul><li><span>Quantity</span><small>:</small><strong>500 Kg</strong></li></ul>
     <p>5 mins ago</p>
     <button data-lead-id="111"><strong>Contact Buyer Now</strong></button></div>
  <div class="BuyLdC_cont" id="BLCard2"><span class="SLC_f18">Copper Wire</span><p>2 hrs ago</p>
     <button data-lead-id="222">Contact Buyer Now</button></div>
</div>
<div id="pop" style="display:none"><button onclick="done()">Yes</button></div>
<script>
  document.querySelectorAll('button[data-lead-id]').forEach(b => b.onclick = () =>
    document.getElementById('pop').style.display = 'block');
  function done(){ document.getElementById('pop').style.display='none';
    document.body.insertAdjacentHTML('beforeend','<div>Lead added successfully. Mobile: +91 98765 43210</div>'); }
</script></body></html>
"""

# Popup like IndiaMART's: buyer details plus a green "Send Reply" button.
MOCK_REPLY = MOCK.replace(
    "Mobile: +91 98765 43210</div>",
    "Mobile: +91 98765 43210<textarea>Hi, we can supply.</textarea>"
    "<button class=sendreply onclick=replied()>Send Reply</button></div>",
).replace("</script>", "function replied(){ document.body.insertAdjacentHTML('beforeend','<p id=ok>Reply sent</p>'); }</script>")


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        try:
            b = pw.chromium.launch(channel="chrome", headless=True)
        except Exception:
            b = pw.chromium.launch(headless=True)
        yield b
        b.close()


@pytest.fixture()
def page(browser):
    p = browser.new_page()
    p.route("**/*", lambda route: route.abort())  # never touch the network
    yield p
    p.close()


def test_real_page_all_cards_parsed(page):
    page.set_content(FIXTURE.read_text(encoding="utf-8"), wait_until="domcontentloaded")
    leads = LeadFeed().scan(page)
    assert len(leads) == 20
    assert all(ld.lead_id.isdigit() for ld in leads)
    assert len({ld.lead_id for ld in leads}) == 20
    assert all(ld.from_json for ld in leads)  # every card matched IndiaMART's own data
    first = leads[0]
    assert first.lead_id == "156592602146"
    assert first.title == "Latex Examination Hand Gloves"
    assert (first.city, first.state, first.country) == ("Jaipur", "Rajasthan", "India")
    assert first.age_minutes == 6 and first.quantity == 5000 and first.unit == "box"
    assert first.order_value == 750000
    assert first.mobile_verified and first.email_verified and first.gst
    assert first.business_type == "Wholesaler"
    assert leads[1].retail_hint and not leads[1].gst
    assert leads[9].catalog_hint
    # Buyer's other purchases must not leak into requirement text.
    assert "Gauze" not in first.lead_text


# Rules of 2026-12-22 on the 2026-12-21 snapshot: nothing qualifies. Closest:
# "Gloveon Nitrile Powder Free Gloves" is in category "Powder Free Examination
# Gloves" (reject word everywhere), "Powder Free Nitrile Gloves" is in pairs.
EXPECTED_WITH_GST = set()
EXPECTED_WITHOUT_GST = set()


def test_user_rules_on_real_page(page):
    """User's rules (2026-12-21): GST verified, nitrile gloves, powder free, order value 1000+.
    Age ignored because the snapshot is old."""
    from bot.rules import evaluate, load
    rules, errors = load(ROOT / "tests" / "fixtures" / "rules_2026-12-22.yaml")
    assert not errors, errors
    rules["lead"]["max_age_minutes"] = None
    page.set_content(FIXTURE.read_text(encoding="utf-8"), wait_until="domcontentloaded")
    leads = LeadFeed().scan(page)
    picked = {ld.title for ld in leads if evaluate(ld, rules).match}
    for ld in leads:
        d = evaluate(ld, rules)
        print(("MATCH  " if d.match else "reject ") + f"{ld.title[:40]:40} gst={ld.gst} "
              f"qty={ld.quantity} {ld.unit} value={ld.order_value} | {'; '.join(d.reasons)}")
    assert picked == EXPECTED_WITH_GST
    rules["buyer"]["require_gst"] = False
    picked = {ld.title for ld in leads if evaluate(ld, rules).match}
    assert picked == EXPECTED_WITHOUT_GST
    reasons = {ld.title: evaluate(ld, rules).reasons[-1] for ld in leads}
    assert reasons["Gloveon Nitrile Powder Free Gloves"] == "reject word: examination"
    assert reasons["Powder Free Nitrile Gloves"].startswith("unit 'pair'")


def test_mock_scan(page):
    page.set_content(MOCK)
    leads = scan_cards(page)
    assert [(l.lead_id, l.title) for l in leads] == [("111", "Stainless Steel Pipes"), ("222", "Copper Wire")]
    assert leads[0].quantity == 500 and leads[1].age_minutes == 120


def test_mock_capture_clicks_confirms_and_reads_contact(page):
    page.set_content(MOCK)
    status, detail = capture(page, scan_cards(page)[0])
    assert status == "captured", detail
    assert "98765" in detail


def test_mock_capture_presses_send_reply(page):
    page.set_content(MOCK_REPLY)
    status, detail = capture(page, scan_cards(page)[0])
    assert status == "captured", detail
    assert "reply sent" in detail
    assert page.locator("#ok").count() == 1


def test_mock_capture_without_send_reply_says_so(page):
    page.set_content(MOCK)
    status, detail = capture(page, scan_cards(page)[0])
    assert status == "captured"
    assert "Send Reply button not found" in detail


LISTING = {"buylead_url": "https://seller.indiamart.com/bltxn/?pref=recent",
           "browser": {"load_timeout_seconds": 1}}


@pytest.fixture()
def fast_retries(monkeypatch):
    from bot import browser as B
    monkeypatch.setattr(B, "RETRY_WAIT", (0.0, 0.0))
    return B


def test_goto_listing_survives_a_page_that_never_answers(browser, fast_retries):
    p = browser.new_page()
    p.route("**/*", lambda route: None)  # request hangs forever, like a stuck server
    try:
        assert fast_retries.goto_listing(p, LISTING) is False  # no exception
    finally:
        p.unroute("**/*")
        p.close()


def test_goto_listing_survives_network_error(page, fast_retries):
    # the page fixture aborts every request, like the internet being off
    assert fast_retries.goto_listing(page, LISTING) is False


def test_goto_listing_loads_the_list(browser, fast_retries):
    p = browser.new_page()
    p.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=MOCK))
    try:
        assert fast_retries.goto_listing(p, LISTING) is True
        assert len(scan_cards(p)) == 2
    finally:
        p.close()


def test_closed_window_is_recognised(fast_retries):
    assert fast_retries.is_closed_error(Exception("Page.goto: Target page, context or browser has been closed"))
    assert not fast_retries.is_closed_error(Exception("Timeout 15000ms exceeded"))


def test_capture_saves_every_step(page):
    page.set_content(MOCK_REPLY)
    steps = []
    status, detail = capture(page, scan_cards(page)[0], snap=lambda step, pg: steps.append(step))
    assert status == "captured", detail
    assert steps == ["before", "after_click", "after_confirm", "after_send_reply", "result"]


def test_failing_snapshot_does_not_stop_the_buy(page):
    page.set_content(MOCK_REPLY)

    def broken(step, pg):
        raise OSError("disk full")
    status, detail = capture(page, scan_cards(page)[0], snap=broken)
    assert status == "captured", detail


# Like the real popup of 2026-12-22: no confirm step, reply box with the seller's
# own number, <div class="btn-latest">Send Reply</div>, then a quotation-sent message.
MOCK_REAL = """
<html><body><div id="list">
  <div class="BuyLdC_cont" id="BLCard1"><span class="SLC_f18">Kimtech Purple Powder Free Nitrile</span>
     <p>2 mins ago</p><button data-lead-id="156623422263">Contact Buyer Now</button></div>
</div>
<div id="pop" style="display:none">
  <div>NARENDRA Mehra</div><div>+91-9657108435</div>
  <textarea>Hi, greetings from us. Call us at 07949370210</textarea>
  <div class="sendreply"><div class="btn-latest" onclick="sent()">Send Reply</div></div>
</div>
<script>
  document.querySelector('button[data-lead-id]').onclick = () =>
    document.getElementById('pop').style.display = 'block';
  function sent(){ document.body.insertAdjacentHTML('beforeend',
    '<div>Your Quotation has been sent to NARENDRA Mehra successfully.</div>'); }
</script></body></html>
"""


def test_real_popup_flow_is_fast_and_keeps_only_buyer_number(page):
    import time as _t
    page.set_content(MOCK_REAL)
    t0 = _t.time()
    status, detail = capture(page, scan_cards(page)[0])
    took = _t.time() - t0
    assert status == "captured", detail
    assert "reply sent" in detail and "9657108435" in detail
    assert "7949370210" not in detail  # seller's own number from the reply box
    assert took < 6, f"buy took {took:.1f} s; the confirm wait should be skipped"


# A see-through layer over the list, like a leftover popup. Escape removes it (or not).
def _with_overlay(escape_removes: bool) -> str:
    js = ("document.addEventListener('keydown', e => { if (e.key === 'Escape') "
          "document.getElementById('veil').remove(); });") if escape_removes else ""
    return MOCK_REAL.replace(
        "<div id=\"list\">",
        '<div id="veil" style="position:fixed;inset:0;z-index:99;background:transparent"></div><div id="list">',
    ).replace("</script>", js + "</script>")


def test_click_blocked_then_escape_frees_it(page, tmp_path, monkeypatch):
    import bot.capture as C
    monkeypatch.setattr(C, "SHOT_DIR", tmp_path)
    page.set_content(_with_overlay(escape_removes=True))
    status, detail = capture(page, scan_cards(page)[0])
    assert status == "captured", detail
    assert not list(tmp_path.glob("click_failed_*.png"))


def test_click_blocked_for_good_is_not_clicked(page, tmp_path, monkeypatch):
    import bot.capture as C
    monkeypatch.setattr(C, "SHOT_DIR", tmp_path)
    page.set_content(_with_overlay(escape_removes=False))
    status, detail = capture(page, scan_cards(page)[0])  # must not raise
    assert status == "not_clicked" and "could not click" in detail
    assert len(list(tmp_path.glob("click_failed_*.png"))) == 1
    assert page.locator("#pop").is_hidden()  # nothing was bought


# IndiaMART redraws the whole list when a new lead arrives. Clicks are handled for
# the whole page, so redrawn buttons still work (like a real web app).
MOCK_REDRAW = MOCK_REAL.replace(
    "document.querySelector('button[data-lead-id]').onclick = () =>\n"
    "    document.getElementById('pop').style.display = 'block';",
    "document.addEventListener('click', e => { if (e.target.closest('button[data-lead-id]'))\n"
    "    document.getElementById('pop').style.display = 'block'; });\n"
    "  function redraw(){ const l = document.getElementById('list');\n"
    "    l.innerHTML = '<div class=\"BuyLdC_cont\" id=\"BLCard1\"><span class=\"SLC_f18\">Brand New Latex Gloves</span>'\n"
    "      + '<p>0 mins ago</p><button data-lead-id=\"999\">Contact Buyer Now</button></div>'\n"
    "      + l.innerHTML.replace(/ data-imbot-[a-z]+=\"[^\"]*\"/g, '').replace('id=\"BLCard1\"', 'id=\"BLCard2\"'); }",
)


def test_buy_survives_list_redraw_between_scan_and_click(page):
    page.set_content(MOCK_REDRAW)
    lead = scan_cards(page)[0]
    assert lead.lead_id == "156623422263"
    page.evaluate("redraw()")  # a new lead arrives: every card is a new element now
    assert page.locator("[data-imbot-btn]").count() == 0
    status, detail = capture(page, lead)
    assert status == "captured", detail
    assert "9657108435" in detail


def test_lead_gone_after_redraw_is_not_clicked(page):
    page.set_content(MOCK_REDRAW)
    lead = scan_cards(page)[0]
    page.evaluate("document.getElementById('list').innerHTML = ''")
    status, detail = capture(page, lead)
    assert status == "not_clicked" and "no longer on the list" in detail


# The real message of 2026-12-23 12:10: other sellers had used up the lead.
MOCK_SOLD_OUT = MOCK_REAL.replace(
    "document.getElementById('pop').style.display = 'block';",
    "document.body.insertAdjacentHTML('beforeend', '<div id=\"msg\"><p>Sorry, this Buylead expired just a minute ago.</p>'"
    " + '<p>This BuyLead is already consumed by maximum permissible sellers.</p>'"
    " + '<p>Explore other active Leads before they expire.</p>'"
    " + '<button onclick=\"window.okClicks=(window.okClicks||0)+1; this.parentNode.remove()\">Ok</button></div>');",
)


def test_sold_out_message_is_sold_out_and_quick(page, tmp_path, monkeypatch):
    import time as _t
    from bot import capture as C
    monkeypatch.setattr(C, "SHOT_DIR", tmp_path)
    page.set_content(MOCK_SOLD_OUT)
    t0 = _t.time()
    status, detail = capture(page, scan_cards(page)[0])
    assert status == "sold_out", detail
    assert "other sellers" in detail
    assert _t.time() - t0 < 5
    assert page.locator("#msg").count() == 0  # the message was closed
    assert not list(tmp_path.glob("buy_failed_*"))


MOCK_SILENT = MOCK_REAL.replace("document.getElementById('pop').style.display = 'block';", "void 0;")


def test_unclear_result_is_failed_with_screenshot(page, tmp_path, monkeypatch):
    from bot import capture as C
    monkeypatch.setattr(C, "SHOT_DIR", tmp_path)
    page.set_content(MOCK_SILENT)
    status, _ = capture(page, scan_cards(page)[0])
    assert status == "failed"
    assert list(tmp_path.glob("buy_failed_*.png")) and list(tmp_path.glob("buy_failed_*.html"))


def test_fresh_lead_skips_human_pause(page, monkeypatch):
    from bot import capture as C
    pauses = []
    monkeypatch.setattr(C, "human_pause", lambda a, b: pauses.append((a, b)))
    page.set_content(MOCK_REAL.replace("2 mins ago", "few seconds ago"))
    lead = scan_cards(page)[0]
    assert lead.age_minutes is not None and lead.age_minutes < 2
    status, detail = capture(page, lead)
    assert status == "captured", detail
    assert (0.3, 0.9) not in pauses


# Live watch: IndiaMART adds a card to the open list by itself.
MOCK_LIVE = """
<html><body><div id="list">
  <div class="BuyLdC_cont"><span class="SLC_f18">Old lead</span><button data-lead-id="111">Contact Buyer Now</button></div>
</div><script>
  window.reqs = 0;
  function addLead(){ document.getElementById('list').insertAdjacentHTML('afterbegin',
    '<div class="BuyLdC_cont"><span class="SLC_f18">New lead</span><button data-lead-id="222">Contact Buyer Now</button></div>'); }
</script></body></html>
"""


def test_watch_sees_new_lead_within_about_a_second(page):
    import time as _t
    from bot import browser as B
    page.set_content(MOCK_LIVE)
    known = B.lead_ids_on_page(page)
    assert known == {"111"}
    page.evaluate("setTimeout(addLead, 2000)")
    requests = []
    page.on("request", lambda r: requests.append(r.url))
    t0 = _t.time()
    assert B.watch_for_new(page, known, 10) is True
    took = _t.time() - t0
    assert 1.5 < took < 3.6, took
    assert requests == []  # only read the page: no loads


def test_watch_without_new_lead_waits_full_time(page):
    import time as _t
    from bot import browser as B
    page.set_content(MOCK_LIVE)
    t0 = _t.time()
    assert B.watch_for_new(page, B.lead_ids_on_page(page), 2.5) is False
    assert _t.time() - t0 >= 2.4

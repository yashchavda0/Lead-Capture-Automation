"""IndiaMART BuyLead auto-capture bot.

  python main.py --recon     open Chrome, log in by hand, save page snapshots
  python main.py --snapshot  open BuyLead page with saved login, save one snapshot, close
  python main.py --dry-run   watch and evaluate leads, never buy
  python main.py --recheck   re-run current rules.yaml on every lead seen today
  python main.py --buy-one   pick one lead on screen and really buy it (test the purchase flow)
  python main.py             run; buys only when "Test mode" is off in the settings page
                             (dry_run: false in config/settings.yaml)

  Add --account NAME to any of these to run a second IndiaMART account on the same PC
  (its own Chrome window, login, database and logs under accounts/NAME). Both copies
  use the same rules and never buy the same lead.
"""
from __future__ import annotations

import argparse
import atexit
import json
import logging
import logging.handlers
import queue
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml
from playwright.sync_api import sync_playwright

from bot import alerts, browser, guard
from bot import capture as capture_mod
from bot.capture import capture
from bot.claims import Claims
from bot.parser import LeadFeed, scan_cards
from bot import rules as rules_mod
from bot.store import Store

ROOT = Path(__file__).resolve().parent
log = logging.getLogger("bot")

# Which IndiaMART account this copy runs (--account). "main" keeps the original paths.
ACCOUNT = "main"
RECON_DIR = ROOT / "recon"


def account_settings(settings: dict, account: str) -> dict:
    """Point the Chrome profile, database, logs and snapshots at this account's own folders."""
    if account == "main":
        return settings
    base = f"accounts/{account}"
    settings.setdefault("browser", {})["profile_dir"] = f"{base}/chrome_profile"
    settings["paths"] = {**(settings.get("paths") or {}), "db": f"{base}/leads.db",
                         "logs": f"{base}/logs", "recon": f"{base}/recon"}
    return settings


def load_settings() -> dict:
    return account_settings(load_yaml("settings.yaml"), ACCOUNT)


def claims_for(dry_run: bool) -> Claims:
    """Claims shared by every account on this PC. Test mode has its own folder."""
    return Claims(ROOT / "data" / ("claims_test" if dry_run else "claims"), ACCOUNT)


def launch_browser(pw, settings: dict):
    try:
        return browser.launch(pw, settings, ROOT)
    except Exception as e:
        text = str(e)
        if "ProcessSingleton" in text or "in use" in text or "exitCode=21" in text:
            raise SystemExit(f"Account '{ACCOUNT}' is already open in another Chrome window "
                             "(another copy of the bot, or --recon). Close that one first.") from e
        raise


def load_yaml(name: str) -> dict:
    with open(ROOT / "config" / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def setup_logging(settings: dict) -> None:
    logs = ROOT / settings.get("paths", {}).get("logs", "logs")
    logs.mkdir(parents=True, exist_ok=True)
    who = "" if ACCOUNT == "main" else f"[{ACCOUNT}] "
    fmt = logging.Formatter(f"%(asctime)s %(levelname)-7s {who}%(name)s: %(message)s", "%H:%M:%S")
    fh = logging.FileHandler(logs / f"bot_{datetime.now():%Y%m%d}.log", encoding="utf-8")
    fh.setFormatter(fmt)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    # Log lines go to a queue; a background thread writes them to the file and
    # screen, so the buying never waits for the disk.
    q: queue.SimpleQueue = queue.SimpleQueue()
    listener = logging.handlers.QueueListener(q, fh, sh, respect_handler_level=True)
    listener.start()
    atexit.register(listener.stop)  # writes the last lines on exit
    qh = logging.handlers.QueueHandler(q)
    qh.setFormatter(logging.Formatter("%(message)s"))  # the file/screen handlers add time and level
    logging.basicConfig(level=logging.INFO, handlers=[qh], force=True)
    guard.ALERTS_PATH = logs / alerts.FILE_NAME
    # A fresh start runs the newest program and rules, so old restart alerts are done.
    alerts.remove(guard.ALERTS_PATH, kinds={"restart"})


def describe(ld) -> str:
    """One line with every parsed field, for snapshots and the log."""
    return (f"--- id={ld.lead_id} json={ld.from_json} | {ld.title} | {ld.category} | "
            f"{ld.city}, {ld.state}, {ld.country} | age={ld.age_minutes} min | "
            f"qty={ld.quantity} {ld.unit} | value={ld.order_value} | mob={ld.mobile_verified} "
            f"email={ld.email_verified} gst={ld.gst} wa={ld.whatsapp} | biz={ld.business_type} | "
            f"member={ld.member_since} | retail={ld.retail_hint} catalog={ld.catalog_hint}")


def save_snapshot(page, out: Path, tag: str) -> int:
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}_{tag}"
    # The page may still be loading or redirecting: wait and retry.
    html = None
    for _ in range(5):
        try:
            page.wait_for_load_state("domcontentloaded", timeout=15000)
            html = page.content()
            break
        except Exception as e:
            print(f"page still changing ({str(e).splitlines()[0][:80]}); retrying...")
            page.wait_for_timeout(2000)
    if html is None:
        print("could not read page; try again once it finishes loading")
        return 0
    (out / f"{stamp}.html").write_text(html, encoding="utf-8")
    page.screenshot(path=str(out / f"{stamp}.png"), full_page=True)
    leads = scan_cards(page)
    with open(out / f"{stamp}_cards.txt", "w", encoding="utf-8") as f:
        f.write(f"URL: {page.url}\nCards found: {len(leads)}\n\n")
        for ld in leads:
            f.write(describe(ld) + "\n")
            f.write(ld.text + "\n\n")
    print(f"saved {stamp}: {len(leads)} cards, URL {page.url}")
    return len(leads)


def recon(settings: dict) -> None:
    out = ROOT / settings.get("paths", {}).get("recon", "recon")
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        ctx, page = launch_browser(pw, settings)
        browser.open_buyleads(page, settings)
        print("\nLog in if asked, then open the BuyLead listing in the Chrome window.")
        print("Press Enter to save a snapshot (do it on the listing, and again with the")
        print("'Contact Buyer Now' popup open if you buy one by hand). Type q + Enter to quit.\n")
        n = 0
        while input("snapshot> ").strip().lower() != "q":
            n += 1
            save_snapshot(ctx.pages[-1], out, str(n))
        ctx.close()


def snapshot(settings: dict) -> None:
    """Hands-free: open the BuyLead URL with the saved login, save one snapshot, close."""
    out = ROOT / settings.get("paths", {}).get("recon", "recon")
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        ctx, page = launch_browser(pw, settings)
        browser.open_buyleads(page, settings)
        page.wait_for_timeout(8000)  # let the lead list render
        save_snapshot(page, out, "auto")
        ctx.close()


TIER_TAG = {"match": "MATCH ", "flex": "FLEX  ", "backup": "HOLD  ", "reject": "reject"}


def slow_day_active(now: datetime, bought_today: int, cap: int, last_buy: datetime | None,
                    work_start: datetime, hours: float) -> bool:
    """True when credits are left and nothing was bought for `hours`, counted from
    the later of the last buy and today's working-hours start."""
    if bought_today >= cap:
        return False
    since = max(last_buy, work_start) if last_buy else work_start
    return (now - since).total_seconds() >= hours * 3600


def work_start_today(settings: dict, now: datetime) -> datetime:
    start = (settings.get("active_hours") or {}).get("start", "00:00")
    hh, mm = (int(x) for x in str(start).split(":")[:2])
    return now.replace(hour=hh, minute=mm, second=0, microsecond=0)


def next_retry(retry: dict, lead_id: str, max_tries: int = 3) -> tuple[int, bool]:
    """Count one more failed click for a lead. Returns (tries so far, give up now)."""
    retry[lead_id] = retry.get(lead_id, 0) + 1
    return retry[lead_id], retry[lead_id] >= max_tries


def pick_backup(leads: list, held_ids: set, rules: dict):
    """Strongest held (BACKUP) lead that is on screen now and still qualifies
    under the current rules (its age is read again from the page). None if none."""
    best = None
    for ld in leads:
        if ld.lead_id not in held_ids:
            continue
        d = rules_mod.evaluate(ld, rules)
        if d.tier == "backup" and (best is None or d.strength > best[1].strength):
            best = (ld, d)
    return best


def code_stamp() -> float:
    """Latest change time of the bot's own program files (main.py, bot/*.py)."""
    files = [ROOT / "main.py", *(ROOT / "bot").glob("*.py")]
    return max((f.stat().st_mtime for f in files if f.exists()), default=0.0)


# Program files' change time when this bot started (set in run()). None = not running.
STARTED_CODE_STAMP: float | None = None


def code_updated_since_start() -> bool:
    return STARTED_CODE_STAMP is not None and code_stamp() > STARTED_CODE_STAMP


RESTART_HINT = "Restart the bot: press Ctrl+C, then run python main.py again."


class RulesFile:
    """config/rules.yaml, re-read whenever it is saved. Bad edits keep the old rules."""

    def __init__(self, path: Path):
        self.path = path
        self.mtime = path.stat().st_mtime
        rules, errors = rules_mod.load(path)
        if errors:
            raise SystemExit("config/rules.yaml has problems:\n  - " + "\n  - ".join(errors))
        self.rules = rules

    def reload_if_changed(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return  # file being saved right now
        if mtime == self.mtime:
            return
        self.mtime = mtime
        rules, errors = rules_mod.load(self.path)
        if errors:
            if code_updated_since_start():
                # Not a typing mistake: the file uses settings this older running bot does not know.
                log.error("rules.yaml uses settings this running bot does not know yet (it started before the "
                          "program was updated). The old rules stay active. %s", RESTART_HINT)
                guard.alert("restart the bot to use the updated program", kind="restart")
                return
            log.error("rules.yaml NOT reloaded, old rules stay active. Problems: %s", "; ".join(errors))
            guard.alert("rules.yaml has a mistake", kind="rules")
            return
        self.rules = rules
        log.info("Rules reloaded from rules.yaml.")


def recheck() -> None:
    """Re-run the current rules on every lead seen today and print the result."""
    from bot.parser import Lead
    rules, errors = rules_mod.load(ROOT / "config" / "rules.yaml")
    if errors:
        print("config/rules.yaml has problems:\n  - " + "\n  - ".join(errors))
        return
    settings = load_settings()
    store = Store(ROOT / settings.get("paths", {}).get("db", "data/leads.db"))
    rows = store.leads_seen_since(datetime.now().date().isoformat())
    if not rows:
        print("No leads saved today yet. Run the bot (python main.py --dry-run) first.")
        return
    fields = set(Lead.__dataclass_fields__)
    tiers = {"match": 0, "flex": 0, "backup": 0, "reject": 0}
    for row in rows:
        lead = Lead(**{k: v for k, v in row.items() if k in fields})
        d = rules_mod.evaluate(lead, rules)
        tiers[d.tier] += 1
        age = f"{lead.age_minutes:.0f}m" if lead.age_minutes is not None else "?"
        print(f"{row['first_seen'][11:16]} {TIER_TAG[d.tier]} {lead.title[:45]:45} | "
              f"{lead.city}, {lead.state} | age {age} when seen | strength {d.strength:g} | {'; '.join(d.reasons)}")
    print(f"\nOf {len(rows)} leads seen today: {tiers['match']} match, {tiers['flex']} flexible match, "
          f"{tiers['backup']} held for a slow day, {tiers['reject']} rejected (current rules).")


class SettingsFile:
    """config/settings.yaml, re-read when saved. Updates the same dict in place,
    so the pacer and browser helpers see new values at once."""

    def __init__(self, path: Path, settings: dict):
        self.path, self.settings = path, settings
        self.mtime = path.stat().st_mtime

    def reload_if_changed(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return
        if mtime == self.mtime:
            return
        self.mtime = mtime
        try:
            new = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
            assert isinstance(new, dict)
        except Exception as e:
            log.error("settings.yaml NOT reloaded, old settings stay active: %s", str(e).splitlines()[0])
            return
        self.settings.clear()
        self.settings.update(account_settings(new, ACCOUNT))
        log.info("Settings reloaded from settings.yaml (dry_run=%s).", new.get("dry_run", True))


def mode_message(dry_run: bool, forced: bool, cap: int) -> str:
    """Plain words for the current mode, for the start of the log and mode changes."""
    if forced:
        return "TEST MODE (--dry-run flag): leads are judged but never bought. Run without --dry-run to buy."
    if dry_run:
        return ('TEST MODE: leads are judged but never bought. To buy, turn off "Test mode" in the settings '
                "page (Bot settings) or set dry_run: false in config/settings.yaml.")
    return f"LIVE: buys up to {cap} leads a day."


def keep_sold_out_data(lead_id: str, data: dict | None, steps: dict, folder: Path | None = None) -> None:
    """Save IndiaMART's raw data of a lead that was gone when clicked, to compare later
    with bought leads (does any field show in advance that it is nearly used up?)."""
    try:
        folder = folder or RECON_DIR
        folder.mkdir(parents=True, exist_ok=True)
        out = {"lead_id": lead_id, "saved_at": datetime.now().isoformat(timespec="seconds"),
               "timing": timing_line(lead_id, steps), "data": data}
        (folder / f"sold_out_{lead_id}.json").write_text(
            json.dumps(out, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    except Exception as e:
        log.warning("Could not save sold-out data: %s", e)


def log_decision(lead, d) -> None:
    age = f"{lead.age_minutes:.0f}m" if lead.age_minutes is not None else "?"
    log.info("%s %-45.45s | %s, %s | %s | %s | strength %g | %s", TIER_TAG[d.tier],
             lead.title, lead.city, lead.state, age,
             "verified-data" if lead.from_json else "card-only", d.strength, "; ".join(d.reasons))


def timing_line(lead_id: str, steps: dict) -> str:
    """'Timing 123: data arrived +0.0 s → on page +0.3 → ...' (steps: name -> time.time())."""
    names = [("data", "data arrived"), ("on_page", "on page"), ("scanned", "read"), ("judged", "judged"),
             ("click_start", "click start"), ("clicked", "clicked"), ("popup", "popup")]
    have = [(label, steps[k]) for k, label in names if steps.get(k)]
    if not have:
        return f"Timing {lead_id}: no steps"
    t0 = min(v for _, v in have)
    return f"Timing {lead_id}: " + " → ".join(f"{label} +{v - t0:.1f} s" for label, v in have)


def note_sold_out_on_arrival(store: Store, lead, rules: dict) -> None:
    """A card that already said "Sold Out" when the bot first read it: other sellers
    took it before it reached this list. Logged and saved once, never clicked."""
    if store.is_seen(lead.lead_id) or store.seen_title_today(lead):
        return  # seen before (e.g. while still buyable): nothing new
    store.mark_seen(lead)
    d = rules_mod.evaluate(lead, rules)
    store.record_decision(lead, d)
    age = f"{lead.age_minutes:.0f}m" if lead.age_minutes is not None else "?"
    would = TIER_TAG[d.tier].strip() if d.tier != "reject" else "reject"
    log.info("SOLD OUT before we saw it: %-45.45s | %s, %s | %s old | value %s | qty %s | would have been %s "
             "(strength %g)", lead.title, lead.city, lead.state, age,
             f"{lead.order_value:,.0f}" if lead.order_value else "?",
             f"{lead.quantity:g} {lead.unit or ''}".strip() if lead.quantity is not None else "?",
             would, d.strength)
    if d.tier != "reject":
        store.record_capture(lead, "sold_out_before_seen",
                             f"already sold out when it reached the list ({age} old); would have been {would}",
                             d.tier)


def unread_lead(page, lead_id: str) -> None:
    """The live watch saw this id on the page, but the scan did not read it as a lead."""
    try:
        text = page.evaluate(
            r"""id => { const b = document.querySelector(`[data-lead-id="${id}"]`);
                       const c = b && (b.closest("[id^='BLCard'], .BuyLdC_cont") || b.parentElement);
                       return c ? (c.innerText || '').replace(/\s+/g, ' ').slice(0, 120) : '(gone)'; }""",
            lead_id)
    except Exception:
        text = "(page not readable)"
    log.warning("New lead %s on the page but not read: %s", lead_id, text)
    try:
        out = RECON_DIR / f"unread_{datetime.now():%Y%m%d_%H%M%S}_{lead_id}.html"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(page.content(), encoding="utf-8")
    except Exception:
        pass


WAITING_MAX_SECONDS = 600  # a matched lead not tried yet is dropped after 10 min


def drop_stale_waiting(waiting: dict, on_screen: set[str], now: float | None = None) -> None:
    """Forget waiting leads that left the screen or waited too long."""
    now = time.time() if now is None else now
    for lid in [k for k, since in waiting.items() if k not in on_screen or now - since > WAITING_MAX_SECONDS]:
        waiting.pop(lid, None)


def buy_matches(page, store: Store, matches: list, cap: int, dry_run: bool, retry: dict, waiting: dict,
                feed, steps_by_id: dict, claims: Claims | None = None) -> tuple[bool, float]:
    """Buy every matched lead of this check, one right after the other (brand-new first,
    then strongest). Stops early only when credits run out (returns stop_bot=True) or a
    click fails (the page may be odd); leads not tried then wait for the next check.
    Returns (stop_bot, seconds spent buying)."""
    spent = 0.0
    queue_: list = []
    seen_ids: set[str] = set()
    for item in sorted(matches, key=buy_order):
        if item[1].lead_id not in seen_ids:  # the same lead can come from retry and waiting
            seen_ids.add(item[1].lead_id)
            queue_.append(item)
    for n, (_, lead, tier) in enumerate(queue_):
        waiting.pop(lead.lead_id, None)
        if store.already_attempted(lead.lead_id):
            continue
        if store.similar_attempted(lead):
            log.info("Skip '%s' (%s): same title and city already tried in last 24 h", lead.title, lead.city)
            store.record_capture(lead, "skipped_duplicate", "same title+city tried recently")
            continue
        if store.captures_today() >= cap:
            log.info("Daily cap %d reached; not buying '%s'", cap, lead.title)
            store.record_capture(lead, "skipped_cap", f"daily limit {cap} reached", tier)
            continue
        if claims is not None:
            mine, other = claims.claim(lead)
            if not mine:
                log.info("Skip '%s': account %s took it", lead.title, other)
                store.record_capture(lead, "skipped_other_account", f"bought by account {other}", tier)
                continue
        if dry_run:
            store.record_capture(lead, "dry_run", "would buy", tier)
            log.info("DRY-RUN would buy (%s): %s", tier, lead.title)
            continue
        t_buy = time.time()
        steps = steps_by_id.setdefault(lead.lead_id, {})
        status, detail = capture(page, lead, timing=steps)
        spent += time.time() - t_buy
        log.info(timing_line(lead.lead_id, steps))
        if status == "not_clicked":
            tries, give_up = next_retry(retry, lead.lead_id)
            if give_up:
                retry.pop(lead.lead_id, None)
                store.record_capture(lead, "not_clicked", f"{detail} ({tries} tries)", tier)
                log.warning('Gave up on "%s" after %d tries: %s. No credit was spent.', lead.title, tries, detail)
                if claims is not None:
                    claims.release(lead)  # the other account may still get it
                guard.alert("could not click Contact Buyer Now; see recon/click_failed_*.png")
            else:
                log.warning('Could not click "Contact Buyer Now" for %s (%s); will try again '
                            "(try %d of 3). No credit was spent.", lead.title, detail, tries)
            # The page may be in an odd state: rescan first. The other matched
            # leads wait for the next check instead of being lost.
            now = time.time()
            for _, rest, _tier in queue_[n + 1:]:
                waiting.setdefault(rest.lead_id, now)
            return False, spent
        retry.pop(lead.lead_id, None)
        store.record_capture(lead, status, detail, tier)
        if claims is not None:
            if status == "no_credit":
                claims.release(lead)  # nothing was bought: the other account may buy it
            else:
                claims.done(lead, status)
        if status == "sold_out":
            keep_sold_out_data(lead.lead_id, feed.json_by_id.get(lead.lead_id), steps)
        log.info("Capture result %s: %s (%s)", status.upper(), lead.title, detail)
        if status == "no_credit":
            guard.alert("No BuyLead credits left. Stopping.")
            return True, spent
        # Go on with the next matched lead: its button is found again by its own id.
    return False, spent


def buy_order(item: tuple) -> tuple:
    """Order to buy matched leads in: brand-new ones (5 min or less) first, as other
    sellers race for them; then the higher score."""
    score, lead = item[0], item[1]
    fresh = lead.age_minutes is not None and lead.age_minutes <= 5
    return (0 if fresh else 1, -score)


def run(settings: dict, rules_file: RulesFile, force_dry_run: bool, minutes: float | None = None,
        any_time: bool = False) -> None:
    global STARTED_CODE_STAMP
    STARTED_CODE_STAMP = code_stamp()
    told_code_update = False
    retry: dict[str, int] = {}  # lead id -> failed clicks (no credit spent)
    waiting: dict[str, float] = {}  # matched lead id -> since when, not tried yet
    store = Store(ROOT / settings.get("paths", {}).get("db", "data/leads.db"))
    pacer = guard.Pacer(settings)
    clock = guard.ReadClock()  # when the list was last read: proves the bot is awake
    pending_live: set[str] = set()  # ids the live watch saw; checked against the next scan
    live_seen_at = 0.0  # when the live watch saw them
    settings_file = SettingsFile(ROOT / "config" / "settings.yaml", settings)
    cap = int(rules_file.rules["lead"]["daily_capture_cap"] or 0)
    stop_at = time.time() + minutes * 60 if minutes else None
    log.info("Starting. dry_run=%s daily_cap=%s%s", force_dry_run or settings.get("dry_run", True), cap,
             f" for {minutes} min" if minutes else "")
    mode_now = force_dry_run or bool(settings.get("dry_run", True))
    log.info(mode_message(mode_now, force_dry_run, cap))

    with sync_playwright() as pw:
        ctx, page = launch_browser(pw, settings)
        feed = LeadFeed(page)  # collects IndiaMART's lead JSON from every page load
        first_pass = True
        checks = new_total = soft = hard = zero_streak = error_streak = 0
        next_status = time.time() + 300
        dry_run = mode_now
        slow_secs = (settings.get("backoff") or {}).get("slow_page_seconds", 8)
        try:
            # A False result is fine: the loop re-opens the list when it is not on it.
            browser.open_buyleads(page, settings)
            while True:
                try:
                    if stop_at and time.time() >= stop_at:
                        log.info("Time limit reached. checks=%d new leads=%d soft refresh=%d hard reload=%d",
                                 checks, new_total, soft, hard)
                        return

                    if not any_time and not guard.in_active_hours(settings):
                        log.info("Outside active hours; sleeping 5 min.")
                        time.sleep(300)
                        clock.reset()
                        continue

                    t0 = time.time()
                    if not browser.on_listing(page, settings):
                        # e.g. someone clicked "Expired leads" or a lead link in the window
                        log.warning("Not on the BuyLead list (URL %s); going back.", page.url)
                        pacer.wait_between_checks()  # never loop fast if IndiaMART keeps redirecting
                        browser.open_buyleads(page, settings)
                        continue

                    try:
                        feed.new_data.clear()
                        scanned_at = time.time()
                        leads = feed.scan(page)
                    except Exception as e:
                        log.warning("Scan failed: %s", e)
                        state, why = guard.page_state(page)  # e.g. logged out: stop for a person
                        if state == "blocked":
                            guard.wait_for_human(page, why)
                            clock.reset()
                            browser.open_buyleads(page, settings)
                            continue
                        pacer.start_backoff("scan failed")
                        pacer.wait_between_checks()
                        browser.hard_reload(page, settings)
                        continue

                    error_streak = 0
                    clock.read()
                    pending_seen = set(pending_live)
                    if pending_live:
                        read_ids = {ld.lead_id for ld in leads}
                        for lid in sorted(pending_live - read_ids):
                            unread_lead(page, lid)
                        pending_live = set()
                    known_ids = {ld.lead_id for ld in leads} | browser.lead_ids_on_page(page)
                    buy_secs = 0.0  # time spent buying is not "slow page"
                    if leads and first_pass:
                        log.info("Found %d lead cards (%d with IndiaMART buyer data).",
                                 len(leads), sum(ld.from_json for ld in leads))
                        first_pass = False
                    no_id = sum(not ld.lead_id.isdigit() for ld in leads)
                    if leads and no_id == len(leads) and checks % 20 == 0:
                        log.warning("Cards have no IndiaMART lead id; nothing will be bought. "
                                    "Run --snapshot and check bot/selectors.py.")
                    if not leads:
                        zero_streak += 1
                        if zero_streak in (3, 10) or zero_streak % 30 == 0:
                            log.warning("No lead cards for %d checks. URL: %s. Reloading.", zero_streak, page.url)
                            browser.hard_reload(page, settings)
                            hard += 1
                    else:
                        zero_streak = 0

                    checks += 1
                    matches = []
                    # Judge new leads in memory and buy first; saving them and the
                    # "reject" log lines wait until after the buy (see finally below).
                    judged: list = []      # (lead, decision) to save
                    sold_cards: list = []  # cards already "Sold Out" when read
                    steps_by_id: dict[str, dict] = {}
                    for lead in leads:
                        if lead.sold_out_on_arrival:
                            sold_cards.append(lead)
                            continue
                        if not lead.lead_id.isdigit():
                            # No IndiaMART id (list half-drawn or layout changed). Never act on
                            # it: the same lead would come back later with its real id.
                            continue
                        if store.is_seen(lead.lead_id):
                            continue
                        new_total += 1
                        d = rules_mod.evaluate(lead, rules_file.rules)
                        judged.append((lead, d))
                        if d.match:
                            log_decision(lead, d)  # matched: logged at once
                            matches.append((d.score, lead, d.tier))
                            steps_by_id[lead.lead_id] = {
                                "data": feed.arrived_at.get(lead.lead_id),
                                "on_page": live_seen_at if lead.lead_id in pending_seen else None,
                                "scanned": scanned_at, "judged": time.time()}

                    # Leads whose "Contact Buyer Now" could not be clicked: try again while
                    # they are on screen and still qualify (no credit was spent).
                    # Also matched leads from an earlier check that were not tried yet
                    # (e.g. the buy loop stopped after a failed click).
                    buyable = [ld for ld in leads if not ld.sold_out_on_arrival]
                    drop_stale_waiting(waiting, {ld.lead_id for ld in buyable})
                    for lead in buyable:
                        if (lead.lead_id in retry or lead.lead_id in waiting) and store.is_seen(lead.lead_id):
                            d = rules_mod.evaluate(lead, rules_file.rules)
                            if d.match:
                                matches.append((d.score, lead, d.tier))

                    # Slow day: credits left and nothing bought for a while. Buy the
                    # strongest held lead still on screen (only if nothing better came now).
                    fx = rules_file.rules.get("flexible") or {}
                    if fx.get("enabled") and not matches:
                        now = datetime.now()
                        if slow_day_active(now, store.captures_today(), cap,
                                           store.last_capture_at(include_dry_run=dry_run),
                                           work_start_today(settings, now), fx.get("slow_day_no_buy_hours", 3)):
                            held = store.held_leads_today()
                            if held and (pick := pick_backup(buyable, held, rules_file.rules)):
                                lead, d = pick
                                log.info("SLOW DAY: buying backup lead %s (strength %g)", lead.title, d.strength)
                                matches.append((d.score, lead, "backup"))

                    try:
                        stop_bot, spent = buy_matches(page, store, matches, cap, dry_run, retry, waiting,
                                                      feed, steps_by_id, claims_for(dry_run))
                        buy_secs += spent
                        if stop_bot:
                            return
                    finally:
                        # Now the bookkeeping: one commit for the whole check.
                        store.save_batch(judged)
                        for lead, d in judged:
                            if not d.match:
                                log_decision(lead, d)
                        for lead in sold_cards:
                            note_sold_out_on_arrival(store, lead, rules_file.rules)

                    check_secs = time.time() - t0 - buy_secs
                    if check_secs > slow_secs:
                        pacer.start_backoff(f"slow check ({check_secs:.1f}s)")

                    # Housekeeping after reading and buying, so a new lead is read at once
                    # after a refresh. A login/captcha page has no buy buttons, so nothing
                    # can be bought before this check stops the bot for a person.
                    if time.time() >= next_status:
                        log.info("Status: checks=%d new leads=%d soft=%d hard=%d bought today=%d | "
                                 "longest gap between list reads %.0f s, breaks %.0f s (watched)",
                                 checks, new_total, soft, hard, store.captures_today(),
                                 clock.take_max_gap(), pacer.break_secs)
                        pacer.break_secs = 0.0
                        next_status = time.time() + 300
                        if not told_code_update and code_updated_since_start():
                            told_code_update = True
                            log.warning("The bot program was updated at %s, after this bot started. "
                                        "To use the update: %s",
                                        datetime.fromtimestamp(code_stamp()).strftime("%H:%M"), RESTART_HINT)
                            guard.alert("bot program updated; restart to use it", kind="restart")
                    settings_file.reload_if_changed()
                    rules_file.reload_if_changed()
                    cap = int(rules_file.rules["lead"]["daily_capture_cap"] or 0)
                    dry_run = force_dry_run or bool(settings.get("dry_run", True))
                    if dry_run != mode_now:
                        mode_now = dry_run
                        log.info("Now " + mode_message(dry_run, force_dry_run, cap))
                    slow_secs = (settings.get("backoff") or {}).get("slow_page_seconds", 8)
                    state, why = guard.page_state(page)
                    if state == "blocked":
                        guard.wait_for_human(page, why)
                        clock.reset()
                        browser.open_buyleads(page, settings)
                        pacer.start_backoff("recovered from block")
                        continue
                    if state == "warning":
                        pacer.start_backoff(why)
                    if random.random() < 0.15:
                        browser.idle_motion(page)

                    # Wait, but keep reading the open list: IndiaMART adds new leads to it
                    # by itself, so a new lead is seen within about 1 s, also during a break.
                    new_ids = pacer.wait_between_checks(
                        watch=lambda s: browser.watch_for_new(page, known_ids, s, on_read=clock.read,
                                                             wake=feed.new_data))
                    if new_ids:
                        pending_live = set(new_ids)
                        live_seen_at = time.time()
                        log.info("New lead seen live (%s): %s",
                                 "during break" if pacer.in_break() else "between checks", ", ".join(sorted(new_ids)))
                        continue  # check it now; the list is already new, no refresh needed
                    if pacer.reload_due():
                        browser.hard_reload(page, settings)
                        hard += 1
                    elif browser.soft_refresh(page):
                        soft += 1
                    # else: no refresh control; the page's own live updates are used.
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    if browser.is_closed_error(e):
                        log.info("Chrome window closed; stopping.")
                        return
                    error_streak += 1
                    log.warning("Check failed (%d in a row): %s", error_streak,
                                (str(e).splitlines() or [type(e).__name__])[0][:200])
                    pacer.start_backoff("page error")
                    if error_streak % 5 == 0:
                        guard.alert(f"{error_streak} checks failed in a row. Look at the Chrome window.")
                        time.sleep(random.uniform(120, 300))
                    else:
                        pacer.wait_between_checks()
        except KeyboardInterrupt:
            log.info("Stopped by user.")
        except Exception as e:
            if not browser.is_closed_error(e):
                raise
            log.info("Chrome window closed; stopping.")
        finally:
            try:
                ctx.close()
            except Exception:
                pass  # already closed by hand


# ---------------------------------------------------------------- --buy-one
def lead_line(n: int, ld, decision) -> str:
    """One numbered console line for the --buy-one list."""
    age = f"{ld.age_minutes:.0f}m" if ld.age_minutes is not None else "?"
    qty = f"{ld.quantity:g} {ld.unit or ''}".strip() if ld.quantity is not None else "-"
    value = f"Rs {ld.order_value:,.0f}" if ld.order_value is not None else "-"
    verdict = TIER_TAG.get(decision.tier, "reject")
    why = "" if decision.tier == "match" else " | " + "; ".join(decision.reasons)
    return (f"{n:>2}  {verdict}  {ld.title[:40]:40} | {ld.city}, {ld.state} | {age} | {qty} | {value}"
            f" | {'GST' if ld.gst else 'no GST'}{why}")


def pick_lead(leads: list, answer: str):
    """The lead for a typed list number ("3"), or None for anything else."""
    answer = answer.strip()
    if not answer.isdigit():
        return None
    n = int(answer)
    return leads[n - 1] if 1 <= n <= len(leads) else None


def confirmed(answer: str) -> bool:
    """Only the exact word BUY (capitals) spends a credit."""
    return answer.strip() == "BUY"


def save_step(page, out: Path, stamp: str, counter: list, step: str) -> None:
    """Save HTML and a screenshot of one purchase step."""
    counter[0] += 1
    name = f"buy_{stamp}_{counter[0]}_{step}"
    try:
        (out / f"{name}.html").write_text(page.content(), encoding="utf-8")
    except Exception as e:
        print(f"  (could not save HTML for {step}: {str(e).splitlines()[0][:80]})")
    try:
        page.screenshot(path=str(out / f"{name}.png"), full_page=True)
    except Exception as e:
        print(f"  (could not save screenshot for {step}: {str(e).splitlines()[0][:80]})")
    print(f"  saved {name}")


def buy_one(settings: dict) -> None:
    """Show the leads on screen, let the user pick one and confirm, then really buy it
    with the bot's own purchase code, saving the page at every step."""
    rules_file = RulesFile(ROOT / "config" / "rules.yaml")
    store = Store(ROOT / settings.get("paths", {}).get("db", "data/leads.db"))
    out = ROOT / settings.get("paths", {}).get("recon", "recon")
    out.mkdir(parents=True, exist_ok=True)
    cap = int(rules_file.rules["lead"]["daily_capture_cap"] or 0)

    with sync_playwright() as pw:
        try:
            ctx, page = launch_browser(pw, settings)
        except Exception as e:
            print("\nCould not open Chrome with the bot's profile. If the bot is running, stop it first "
                  "(only one program can use the profile).\n" + str(e).splitlines()[0])
            return
        try:
            feed = LeadFeed(page)
            browser.open_buyleads(page, settings)
            while True:
                leads = [ld for ld in feed.scan(page) if ld.lead_id.isdigit()]
                decisions = [rules_mod.evaluate(ld, rules_file.rules) for ld in leads]
                print(f"\nLeads on screen ({len(leads)}), judged by the current rules:\n")
                for n, (ld, d) in enumerate(zip(leads, decisions), 1):
                    print(lead_line(n, ld, d))
                answer = input("\nNumber of the lead to BUY, r = refresh list, q = quit: ").strip().lower()
                if answer == "q":
                    print("Quit. Nothing bought.")
                    return
                if answer == "r" or not answer:
                    browser.hard_reload(page, settings)
                    continue
                lead = pick_lead(leads, answer)
                if lead is None:
                    print("Not a number from the list.")
                    continue
                d = decisions[leads.index(lead)]
                print("\n" + describe(lead))
                print(f"Current rules: {TIER_TAG[d.tier].strip()} (strength {d.strength:g}) | " + "; ".join(d.reasons))
                if store.already_attempted(lead.lead_id):
                    print("Note: the bot already tried this lead before.")
                used = store.captures_today()
                if used >= cap:
                    print(f"Note: today's limit is reached ({used} of {cap}). This buy goes over it.")
                if not confirmed(input("This spends 1 BuyLead credit. Type BUY (capitals) to buy, "
                                       "anything else to cancel: ")):
                    print("Cancelled. Nothing bought.")
                    continue
                # The list may have changed while you were typing: find the card again by its id.
                fresh = {ld.lead_id: ld for ld in feed.scan(page)}
                if lead.lead_id not in fresh:
                    print("That lead is no longer on screen. Nothing bought; pick again.")
                    continue
                lead = fresh[lead.lead_id]
                break

            if not store.is_seen(lead.lead_id):
                store.mark_seen(lead)
            store.record_decision(lead, d)
            stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
            counter = [0]
            log.info("BUY-ONE: buying %s (id %s) by hand choice", lead.title, lead.lead_id)
            status, detail = capture(page, lead,
                                     snap=lambda step, pg: save_step(pg, out, stamp, counter, step))
            store.record_capture(lead, status, detail, "by hand")
            log.info("BUY-ONE result %s: %s (%s)", status.upper(), lead.title, detail)
            print(f"\nResult: {status.upper()}  {detail}")
            print(f"Snapshots: {out}\\buy_{stamp}_*")
            print("Check IndiaMART Lead Manager in the Chrome window.")
            input("Press Enter to close Chrome... ")
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            try:
                ctx.close()
            except Exception:
                pass


def set_console_title(title: str) -> None:
    try:
        import ctypes
        ctypes.windll.kernel32.SetConsoleTitleW(title)
    except Exception:
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--recon", action="store_true", help="save page snapshots to map selectors")
    ap.add_argument("--snapshot", action="store_true", help="open BuyLead page, save one snapshot, close")
    ap.add_argument("--dry-run", action="store_true", help="never buy, only log decisions")
    ap.add_argument("--minutes", type=float, help="stop after this many minutes (testing)")
    ap.add_argument("--recheck", action="store_true", help="re-run current rules on leads seen today")
    ap.add_argument("--any-time", action="store_true", help="ignore active_hours (testing)")
    ap.add_argument("--buy-one", action="store_true",
                    help="list leads on screen, pick one, type BUY to really buy it (saves every step)")
    ap.add_argument("--account", default="main",
                    help="run another IndiaMART account on this PC (own Chrome login, e.g. acc2)")
    args = ap.parse_args()

    if not re.fullmatch(r"[A-Za-z0-9_-]{1,30}", args.account):
        ap.error("--account: use letters, digits, - or _ only (for example acc2)")
    global ACCOUNT, RECON_DIR
    ACCOUNT = args.account
    settings = load_settings()
    RECON_DIR = ROOT / settings.get("paths", {}).get("recon", "recon")
    capture_mod.SHOT_DIR = RECON_DIR
    set_console_title(f"IndiaMART bot: {ACCOUNT}")
    setup_logging(settings)
    if ACCOUNT != "main":
        log.info("Account %s: Chrome profile %s, database %s", ACCOUNT,
                 settings["browser"]["profile_dir"], settings["paths"]["db"])
    claims_for(False).clean_old()
    if args.recon:
        recon(settings)
        return
    if args.snapshot:
        snapshot(settings)
        return
    if args.recheck:
        recheck()
        return
    if args.buy_one:
        buy_one(settings)
        return
    run(settings, RulesFile(ROOT / "config" / "rules.yaml"), force_dry_run=args.dry_run,
        minutes=args.minutes, any_time=args.any_time)


if __name__ == "__main__":
    main()

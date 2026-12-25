"""Settings page for the IndiaMART lead bot.

    streamlit run settings_app.py

Edits config/rules.yaml (which leads to buy) and config/settings.yaml (how the
bot runs). A running bot re-reads both files within one check (~15 s).
"""
from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, time, timedelta
from pathlib import Path

import streamlit as st

from bot import alerts, config_io
from bot import rules as R
from bot.parser import Lead

ROOT = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get("IMBOT_CONFIG_DIR", ROOT / "config"))  # tests point this at a copy
RULES_PATH = CONFIG / "rules.yaml"
SETTINGS_PATH = CONFIG / "settings.yaml"

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WORD_SUGGESTIONS = ["nitrile", "powder free", "glove", "latex", "examination", "powdered",
                    "vinyl", "surgical", "sterile", "industrial", "sample"]
OTHER_PRODUCT_SUGGESTIONS = ["coated", "cut resistant", "mask", "apron", "sanitizer", "shoe cover",
                             "safety", "industrial", "household"]
UNIT_SUGGESTIONS = ["box", "pack", "pair", "piece", "carton", "kg"]
BUSINESS_TYPES = ["Manufacturer", "Wholesaler", "Retailer", "Distributor / Channel Partner",
                  "Exporter", "Service Provider"]
STATES = ["Andhra Pradesh", "Assam", "Bihar", "Chhattisgarh", "Delhi", "Goa", "Gujarat", "Haryana",
          "Himachal Pradesh", "Jammu & Kashmir", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh",
          "Maharashtra", "Odisha", "Punjab", "Rajasthan", "Tamil Nadu", "Telangana", "Uttar Pradesh",
          "Uttarakhand", "West Bengal"]
IF_MISSING_LABELS = {"reject": "Skip the lead", "allow": "Accept it",
                     "allow_if_quantity": "Accept if quantity is big enough"}
BEND_MODE_LABELS = {"strict": "Strict", "anytime": "Any time", "slow_day": "Slow day only"}
WHERE_LABELS = {"title": "Lead title", "category": "IndiaMART category", "details": "Requirement rows"}

st.set_page_config(page_title="IndiaMART lead bot settings", page_icon=":material/tune:", layout="wide")


def options_with(current: list, suggestions: list) -> list:
    """Suggestions plus whatever is already saved, without duplicates."""
    seen, out = set(), []
    for x in list(current) + list(suggestions):
        if str(x).lower() not in seen:
            seen.add(str(x).lower())
            out.append(x)
    return out


def clean(words) -> list[str]:
    return [w.strip() for w in words if str(w).strip()]


def as_float(x):
    """number_input needs value and min_value of the same type."""
    return None if x is None else float(x)


def as_int(x):
    return None if x is None else int(x)


def none_if_blank(x):
    return None if x is None else (int(x) if float(x).is_integer() else float(x))


# Extra IndiaMART accounts run with `python main.py --account NAME` keep their data here.
ACCOUNTS_DIR = Path(os.environ.get("IMBOT_ACCOUNTS_DIR", ROOT / "accounts"))  # tests point this elsewhere


def account_names() -> list[str]:
    """'main' (the original folders) plus every account under accounts/."""
    extra = sorted(d.name for d in ACCOUNTS_DIR.iterdir() if d.is_dir()) if ACCOUNTS_DIR.is_dir() else []
    return ["main", *extra]


def account_path(kind: str, account: str | None = None) -> Path:
    """kind 'db' or 'logs' for an account (default: the one picked on the page)."""
    account = account or st.session_state.get("account") or "main"
    if account != "main":
        return ACCOUNTS_DIR / account / ("leads.db" if kind == "db" else "logs")
    s = config_io.load_yaml(SETTINGS_PATH)
    return ROOT / s.get("paths", {}).get(kind, "data/leads.db" if kind == "db" else "logs")


def db_path() -> Path:
    return account_path("db")


OUTCOME_LABELS = {
    "captured": "Bought",
    "dry_run": "Would buy (test mode)",
    "failed": "Buy failed",
    "sold_out": "Sold out",
    "no_credit": "No credits left",
    "not_clicked": "Not bought: could not click",
    "skipped_cap": "Not bought: daily limit reached",
    "skipped_duplicate": "Not bought: same lead tried earlier",
    "skipped_other_account": "Not bought: other account took it",
    "sold_out_before_seen": "Sold out before the bot saw it",
}


READ_AT: dict[str, datetime] = {}  # day -> when load_day last read the database


@st.cache_data(ttl="20s")  # shorter than the 30 s auto-refresh, so each refresh reads new leads
def load_day(db: str, day: str) -> list[dict]:
    """Leads first seen on `day` (YYYY-MM-DD), newest first, read-only.

    Each row: the saved lead fields, plus `first_seen`, the bot's own decision
    at the time (`bot_match`, `bot_reasons`) and the buy result
    (`buy_status`, `buy_detail`, `buy_at`) if it tried to buy.
    """
    import json
    READ_AT[day] = datetime.now()
    if not Path(db).exists():
        return []
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(seen_leads)")}
        if "lead_json" not in cols:
            return []
        nxt = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        rows = [{"first_seen": at, **json.loads(js)} for at, js in con.execute(
            "SELECT first_seen, lead_json FROM seen_leads WHERE first_seen >= ? AND first_seen < ? "
            "AND lead_json IS NOT NULL ORDER BY first_seen DESC", (day, nxt))]
        ids = [r["lead_id"] for r in rows]
        decisions, buys = {}, {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            dec_tier = "tier" if "tier" in {c[1] for c in con.execute("PRAGMA table_info(decisions)")} else "''"
            buy_tier = "tier" if "tier" in {c[1] for c in con.execute("PRAGMA table_info(captured_leads)")} else "''"
            for lid, match, reasons, tier in con.execute(
                    f"SELECT lead_id, match, reasons, {dec_tier} FROM decisions WHERE lead_id IN ({marks}) "
                    "ORDER BY at", chunk):
                decisions[lid] = (bool(match), json.loads(reasons or "[]"), tier or ("match" if match else "reject"))
            for lid, status, detail, at, tier in con.execute(
                    f"SELECT lead_id, status, detail, at, {buy_tier} FROM captured_leads WHERE lead_id IN ({marks})",
                    chunk):
                buys[lid] = (status, detail or "", at, tier or "")
        for r in rows:
            match, reasons, tier = decisions.get(r["lead_id"], (None, [], None))
            status, detail, at, btier = buys.get(r["lead_id"], (None, "", None, ""))
            r.update(bot_match=match, bot_reasons=reasons, bot_tier=tier, buy_status=status, buy_detail=detail,
                     buy_at=at, buy_tier=btier)
        return rows
    finally:
        con.close()


def load_today(db: str) -> tuple[list[dict], int]:
    """Leads seen today and number bought today."""
    rows = load_day(db, date.today().isoformat())
    return rows, sum(r["buy_status"] == "captured" for r in rows)


rules, rule_errors = R.load(RULES_PATH)
settings = config_io.load_yaml(SETTINGS_PATH)
if rule_errors:
    st.error("\n".join(f"- {e}" for e in rule_errors), title="config/rules.yaml has problems")
    rules = R.normalize({})

st.title("IndiaMART lead bot")
st.caption("Changes are saved to the config folder. A running bot picks them up within about 15 seconds.")


def alerts_path(account: str = "main") -> Path:
    return account_path("logs", account) / alerts.FILE_NAME


# What each beep asks of you. Chrome problems: 3 high beeps. Others: 2 low beeps.
ALERT_TITLES = {
    "chrome": ("Look at the Chrome window", st.error),
    "restart": ("Restart the bot (Chrome is fine)", st.warning),
    "rules": ("Fix config/rules.yaml (Chrome is fine)", st.warning),
}


def _dismiss(items) -> None:
    """items: (account, alert id) pairs."""
    for account in {acc for acc, _ in items}:
        alerts.remove(alerts_path(account), ids={i for acc, i in items if acc == account})


@st.fragment(run_every="10s")
def alert_list() -> None:
    """Why the bot beeped. Dismiss an alert once it is dealt with; the details stay in the log."""
    names = account_names()
    items = [(acc, a) for acc in names for a in alerts.load(alerts_path(acc))]
    if not items:
        return
    for acc, a in items:
        title, show = ALERT_TITLES.get(a.get("kind"), ALERT_TITLES["chrome"])
        if len(names) > 1:
            title = f"Account {acc}: {title}"
        when = str(a.get("last", ""))[11:16]
        times = f", {a['count']} times" if int(a.get("count", 1)) > 1 else ""
        with st.container(horizontal=True, vertical_alignment="center"):
            show(f"{a.get('msg', '')}  \nLast beep {when}{times}. Details in the bot log.",
                 title=title, width="stretch")
            st.button("Dismiss", key=f"dismiss_{acc}_{a['id']}", icon=":material/close:",
                      on_click=_dismiss, args=([(acc, a["id"])],))
    if len(items) > 1:
        st.button("Dismiss all", key="dismiss_all", icon=":material/clear_all:",
                  on_click=_dismiss, args=([(acc, a["id"]) for acc, a in items],))


alert_list()

if len(account_names()) > 1:
    st.segmented_control("Account", account_names(), key="account", default="main", required=True,
                         help="Whose leads to show. Rules and bot settings are shared by all accounts.")


@st.fragment(run_every="30s")
def status_row() -> None:
    rows, bought = load_today(str(db_path()))
    current_rules, _ = R.load(RULES_PATH)
    current_rules = current_rules or R.normalize({})
    fields = set(Lead.__dataclass_fields__)
    tiers = [R.evaluate(Lead(**{k: v for k, v in r.items() if k in fields}), current_rules).tier for r in rows]
    matched = sum(x in ("match", "flex") for x in tiers)
    held = sum(x == "backup" for x in tiers)
    mode = "Test mode" if config_io.load_yaml(SETTINGS_PATH).get("dry_run", True) else "Live: buys leads"
    with st.container(horizontal=True):
        st.metric("Leads seen today", len(rows), border=True, height="stretch")
        st.metric("Match current rules", matched, border=True, height="stretch",
                  help="Full matches plus flexible matches")
        st.metric("Held for slow day", held, border=True, height="stretch",
                  help="Strong leads that miss quantity or order value; bought only on a slow day")
        st.metric("Bought today", f"{bought} of {current_rules['lead']['daily_capture_cap']}",
                  border=True, height="stretch")
        st.metric("Bot mode", mode, border=True, height="stretch")


status_row()

def _points_from_file() -> None:
    saved, _ = R.load(RULES_PATH)
    score = (saved or R.normalize({}))["flexible"]["score"]
    for key in R.SCORE_LABELS:
        st.session_state[f"w_{key}"] = int(score.get(key, 0))


def _scale_points_to_100() -> None:
    """Keep the proportions, make the total exactly 100 (whole points)."""
    vals = {k: st.session_state[f"w_{k}"] for k in R.SCORE_LABELS}
    total = sum(vals.values())
    if total <= 0:
        vals, total = {k: 1 for k in vals}, len(vals)
    exact = {k: v * 100 / total for k, v in vals.items()}
    new = {k: int(x) for k, x in exact.items()}
    # Hand out the points lost to rounding down, largest fraction first.
    for k in sorted(exact, key=lambda k: exact[k] - new[k], reverse=True)[:100 - sum(new.values())]:
        new[k] += 1
    for k, v in new.items():
        st.session_state[f"w_{k}"] = v


def strength_points(rules: dict) -> None:
    """Sliders for what each signal adds to a lead's strength, with a live total and preview."""
    fx = rules["flexible"]
    if any(f"w_{k}" not in st.session_state for k in R.SCORE_LABELS):
        _points_from_file()
    with st.container(border=True):
        st.subheader("Strength points", divider="gray")
        st.caption(f"How much each signal adds to a lead's strength. The total is 100, so strength reads like "
                   f"a percentage. A lead that misses 1 check needs {fx['min_score_one_miss']} or more, "
                   f"2 checks {fx['min_score_two_misses']} or more (set under Flexible leads).")
        left, right = st.columns([3, 2], gap="large")
        with left:
            for key, label in R.SCORE_LABELS.items():
                st.slider(label, 0, 50, step=1, key=f"w_{key}", help=R.SCORE_HELP[key])
        weights = {k: int(st.session_state[f"w_{k}"]) for k in R.SCORE_LABELS}
        total = sum(weights.values())
        with right:
            st.metric("Total", f"{total} / 100", border=True)
            st.progress(min(total, 100) / 100)
            if total != 100:
                st.warning(f"The total is {total}, {'over' if total > 100 else 'under'} 100 by "
                           f"{abs(total - 100)}. Move a slider, or press Scale to 100 to keep the same "
                           "proportions.", icon=":material/balance:")
            with st.container(horizontal=True):
                st.button("Scale to 100", on_click=_scale_points_to_100, disabled=total == 100,
                          icon=":material/balance:")
                st.button("Undo changes", on_click=_points_from_file, icon=":material/undo:")

            rows, _ = load_today(str(db_path()))
            trial = {**rules, "flexible": {**fx, "score": weights}}
            fields = set(Lead.__dataclass_fields__)
            judged = []
            for r in rows:
                ld = Lead(**{k: v for k, v in r.items() if k in fields})
                judged.append((ld, R.evaluate(ld, trial)))
            st.markdown(f"**With these points, today's {len(rows)} leads:**")
            counts = {name: sum(d.tier == tier for _, d in judged)
                      for tier, name in (("match", "Match"), ("flex", "Flexible match"),
                                         ("backup", "Held for slow day"), ("reject", "Reject"))}
            st.markdown("  \n".join(f"{name}: **{n}**" for name, n in counts.items()))
            picked = sorted(((d.strength, ld.title) for ld, d in judged if d.tier in ("flex", "backup")),
                            reverse=True)[:5]
            if picked:
                st.caption("Flexible and held: " + "; ".join(f"{title} ({s:g})" for s, title in picked))

            if st.button("Save points", type="primary", icon=":material/save:", disabled=total != 100,
                         help="Saving needs a total of exactly 100."):
                current, errors = R.load(RULES_PATH)
                if errors:
                    st.error("\n".join(f"- {e}" for e in errors), title="rules.yaml has problems; not saved")
                else:
                    current["flexible"]["score"] = weights
                    config_io.write_atomic(RULES_PATH, config_io.render_rules(current))
                    load_day.clear()
                    st.success("Saved. The running bot uses the new points within about 15 seconds.",
                               title="Points saved", icon=":material/check_circle:")


rules_tab, bot_tab, leads_tab = st.tabs(["Lead rules", "Bot settings", "Leads"])

# ---------------------------------------------------------------- lead rules
with rules_tab:
    L, P, Q, O, LOC, B = (rules[k] for k in ("lead", "product", "quantity", "order_value", "location", "buyer"))
    # No st.form here: a unit added to "Allowed quantity units" must get its own
    # minimum box at once, which a form only shows after saving.
    with st.container():
        with st.container(border=True):
            st.subheader("Limits", divider="gray")
            c1, c2 = st.columns(2)
            cap = c1.number_input("Leads to buy per day", min_value=0, max_value=500,
                                  value=int(L["daily_capture_cap"] or 0), step=1,
                                  help="Each bought lead uses 1 BuyLead credit.")
            max_age = c2.number_input("Skip leads older than (minutes)", min_value=1, max_value=10080,
                                      value=as_int(L["max_age_minutes"]), step=5, placeholder="No limit",
                                      help="Old leads are often already sold out. Leave empty for no limit.")

        with st.container(border=True):
            st.subheader("Product words", divider="gray")
            st.caption("Type a new word and press Enter to add it. Capitals, plurals and "
                       "'Powder-free' / 'Powderfree' all match.")
            accept_any = st.multiselect("At least one of these must appear", options_with(P["accept_any"], WORD_SUGGESTIONS),
                                        default=P["accept_any"], accept_new_options=True)
            must_all = st.multiselect("All of these must appear", options_with(P["must_have_all"], WORD_SUGGESTIONS),
                                      default=P["must_have_all"], accept_new_options=True)
            reject_any = st.multiselect("Reject the lead if any of these appear",
                                        options_with(P["reject_if_any"], WORD_SUGGESTIONS),
                                        default=P["reject_if_any"], accept_new_options=True)
            reject_except = st.multiselect(
                "Not a reject word when part of", options_with(P.get("reject_unless_part_of", []), ["latex free"]),
                default=P.get("reject_unless_part_of", []), accept_new_options=True, placeholder="None",
                help='Example: "latex free" keeps "Latex Free Nitrile Gloves" although "latex" is a reject word.')
            other_products = st.multiselect(
                "Other products (counts as one missed check)",
                options_with(P.get("other_products", []), OTHER_PRODUCT_SUGGESTIONS),
                default=P.get("other_products", []), accept_new_options=True, placeholder="None",
                help='Words of a different product, e.g. "coated" in "Nitrile Coated Safety Gloves". '
                     "A lead with one counts as missing a check: a strong lead may still be bought "
                     "(see Flexible leads).")
            check_in = st.pills("Search these parts of the lead", list(WHERE_LABELS), selection_mode="multi",
                                default=P["check_in"], format_func=WHERE_LABELS.get,
                                help="The buyer's own 'Buys' and 'Sells' lists are never searched.")
            cat_on = st.checkbox("Check IndiaMART category", value=bool(P.get("category_check")),
                                 help='Words checked in the category only, e.g. "Disposable Gloves > Powder '
                                      'Free Nitrile Gloves". Strict: a lead that fails is rejected.')
            cat_inc, cat_exc = P.get("category_include", []), P.get("category_exclude", [])
            if cat_on:
                c1, c2 = st.columns(2)
                cat_inc = c1.multiselect("Category must have one of", options_with(cat_inc, WORD_SUGGESTIONS),
                                         default=cat_inc, accept_new_options=True, placeholder="Any category",
                                         key="cat_include")
                cat_exc = c2.multiselect("Category must not have", options_with(cat_exc, WORD_SUGGESTIONS),
                                         default=cat_exc, accept_new_options=True, placeholder="None",
                                         key="cat_exclude")

        with st.container(border=True):
            st.subheader("Quantity and order value", divider="gray")
            units = st.multiselect("Allowed quantity units", options_with(Q["units"], UNIT_SUGGESTIONS),
                                   default=Q["units"], accept_new_options=True,
                                   help="Checked only when the lead shows a quantity. 'box' also matches Boxes; "
                                        "'pack' matches Packs and Packet. Empty = any unit.")
            c1, c2, c3 = st.columns(3, vertical_alignment="bottom")
            q_min = c1.number_input("Minimum quantity", min_value=0.0, value=as_float(Q["min"]), placeholder="No limit",
                                    help="Used when the lead shows no unit, or when any unit is allowed.")
            q_max = c2.number_input("Maximum quantity", min_value=0.0, value=as_float(Q["max"]), placeholder="No limit")
            q_req = c3.toggle("Reject leads with no quantity", value=bool(Q["require"]))
            per_unit = Q.get("min_per_unit") or {}
            unit_rows = clean(units)  # every allowed unit, also one just added
            unit_mins = {}
            if unit_rows:
                st.markdown("**Minimum quantity for each allowed unit**")
                st.caption("Each unit has its own minimum, e.g. 10 box but 500 pair. "
                           "A unit you add above gets its box here at once. "
                           "Blank = use 'Minimum quantity'.")
                cols = st.columns(min(len(unit_rows), 4))
                for i, u in enumerate(unit_rows):
                    unit_mins[u] = cols[i % len(cols)].number_input(
                        f"Minimum {u}", min_value=0.0, value=as_float(per_unit.get(u, Q["min"])),
                        placeholder="Same as minimum quantity", key=f"unit_min_{u}")
            c1, c2 = st.columns(2)
            v_min = c1.number_input("Minimum order value (₹)", min_value=0, value=as_int(O["min"]), step=500,
                                    placeholder="No limit",
                                    help="IndiaMART shows a range; the lower end is used. "
                                         "'Rs. 1,000 to 3,000' counts as 1,000.")
            if_missing = c2.segmented_control("When no order value is shown", list(IF_MISSING_LABELS),
                                              default=O["if_missing"], format_func=IF_MISSING_LABELS.get,
                                              required=True)
            q_if_missing = st.number_input("Quantity needed when no order value is shown", min_value=0.0,
                                           value=as_float(O["min_quantity_if_missing"]), placeholder="Not set",
                                           help="Used only by 'Accept if quantity is big enough'.")

        with st.container(border=True):
            st.subheader("Location", divider="gray")
            c1, c2 = st.columns(2)
            countries = c1.multiselect("Only these countries", options_with(LOC["countries"], ["India"]),
                                       default=LOC["countries"], accept_new_options=True, placeholder="Anywhere")
            states = c2.multiselect("Only these states", options_with(LOC["states"], STATES),
                                    default=LOC["states"], accept_new_options=True, placeholder="Anywhere")
            cities = c1.multiselect("Only these cities", LOC["cities"], default=LOC["cities"],
                                    accept_new_options=True, placeholder="Anywhere")
            exclude = c2.multiselect("Never these cities, states or countries", options_with(LOC["exclude"], STATES),
                                     default=LOC["exclude"], accept_new_options=True, placeholder="None")

        with st.container(border=True):
            st.subheader("Buyer", divider="gray")
            c1, c2 = st.columns(2)
            gst = c1.toggle("GST verified", value=bool(B["require_gst"]))
            mob = c1.toggle("Mobile verified", value=bool(B["require_mobile_verified"]))
            email = c1.toggle("Email verified", value=bool(B["require_email_verified"]))
            retail = c2.toggle("Skip leads marked 'might be a retail lead'", value=bool(B["skip_retail_leads"]))
            catalog = c2.toggle("Skip leads marked 'might just be a catalog view'",
                                value=bool(B["skip_catalog_views"]))
            c1, c2 = st.columns(2)
            member = c1.number_input("Buyer on IndiaMART at least (months)", min_value=0,
                                     value=as_int(B["min_member_months"]), placeholder="Any")
            biz = c2.multiselect("Only these business types", options_with(B["business_types"], BUSINESS_TYPES),
                                 default=B["business_types"], accept_new_options=True, placeholder="Any")

        FX = rules["flexible"]
        with st.container(border=True):
            st.subheader("Flexible leads", divider="gray")
            st.caption("Buy a strong lead even if it misses one or two of these checks. Reject words, product "
                       "words and the other buyer checks are never bent. An excluded place is bent only "
                       "for a really big order (set below).")
            fx_on = st.toggle("Buy strong leads that miss some checks", value=bool(FX["enabled"]))
            st.markdown("**Which checks may be missed**")
            bend_new = {}
            for key in R.BENDABLE:
                bend_new[key] = st.segmented_control(
                    R.BEND_LABELS[key].capitalize(), list(R.BEND_MODES), default=FX["bend"].get(key, "strict"),
                    format_func=BEND_MODE_LABELS.get, required=True, key=f"bend_{key}")
            st.caption("Slow day only: the lead is held, and bought only when credits are left and nothing "
                       "was bought for the hours set below.")
            c1, c2, c3 = st.columns(3)
            fx_max = c1.segmented_control("Most checks a lead may miss", [1, 2], default=int(FX["max_misses"]),
                                          required=True)
            fx_one = c2.number_input("Strength needed with 1 miss", min_value=0, max_value=200,
                                     value=int(FX["min_score_one_miss"]), step=5)
            fx_two = c3.number_input("Strength needed with 2 misses", min_value=0, max_value=200,
                                     value=int(FX["min_score_two_misses"]), step=5)
            c1, c2 = st.columns(2)
            fx_ceiling = c1.number_input("Never buy leads older than (minutes)", min_value=0,
                                         value=int(FX["age_never_above_minutes"]), step=30,
                                         help="Even a strong lead is skipped past this age.")
            fx_hours = c2.number_input("Slow day: nothing bought for (hours)", min_value=0.0, max_value=24.0,
                                       value=float(FX["slow_day_no_buy_hours"]), step=0.5)
            fx_place = st.number_input("Excluded place only when order value is at least (₹)", min_value=0,
                                       value=as_int(FX.get("location_min_order_value")), step=10000,
                                       placeholder="Never",
                                       help="A lead from an excluded city, state or country counts as one missed "
                                            "check only from this order value; below it, it is rejected. "
                                            "Blank = never bent.")
            st.markdown("**Engagement levels** (Requirements | Calls | Replies on the card)")
            st.caption("More is better: full points from the first number, half from the second. A buyer "
                       "without the number gets 0 points for it, never a reject. Points are set under "
                       "**Strength points** below.")
            eng = {}
            for name, label in (("requirements", "Requirements"), ("calls", "Calls"), ("replies", "Replies")):
                c1, c2 = st.columns(2)
                eng[f"{name}_full"] = c1.number_input(f"{label}: full points from", min_value=0, step=1,
                                                      value=as_int(FX.get(f"{name}_full")), placeholder="Off")
                eng[f"{name}_half"] = c2.number_input(f"{label}: half points from", min_value=0, step=1,
                                                      value=as_int(FX.get(f"{name}_half")), placeholder="Off")
            st.caption("What makes a lead strong is set under **Strength points** below.")

        saved = st.button("Save rules", type="primary", icon=":material/save:")

    if saved:
        new_rules = {
            "lead": {"daily_capture_cap": int(cap), "max_age_minutes": none_if_blank(max_age)},
            "product": {"accept_any": clean(accept_any), "must_have_all": clean(must_all),
                        "reject_if_any": clean(reject_any), "reject_unless_part_of": clean(reject_except),
                        "other_products": clean(other_products),
                        "category_check": bool(cat_on), "category_include": clean(cat_inc),
                        "category_exclude": clean(cat_exc),
                        "check_in": list(check_in)},
            "quantity": {"units": clean(units), "min": none_if_blank(q_min),
                         "min_per_unit": {u: none_if_blank(v) for u, v in unit_mins.items() if v is not None},
                         "max": none_if_blank(q_max), "require": bool(q_req)},
            "order_value": {"min": none_if_blank(v_min), "if_missing": if_missing,
                            "min_quantity_if_missing": none_if_blank(q_if_missing)},
            "location": {"countries": clean(countries), "states": clean(states), "cities": clean(cities),
                         "exclude": clean(exclude)},
            "buyer": {"require_gst": gst, "require_mobile_verified": mob, "require_email_verified": email,
                      "skip_retail_leads": retail, "skip_catalog_views": catalog,
                      "min_member_months": none_if_blank(member), "business_types": clean(biz)},
            "flexible": {"enabled": bool(fx_on), "bend": dict(bend_new), "max_misses": int(fx_max),
                         "min_score_one_miss": int(fx_one), "min_score_two_misses": int(fx_two),
                         "age_never_above_minutes": int(fx_ceiling),
                         "slow_day_no_buy_hours": none_if_blank(fx_hours),
                         "location_min_order_value": none_if_blank(fx_place),
                         **{k: none_if_blank(v) for k, v in eng.items()},
                         "score": dict(FX["score"])},
        }
        errors = R.validate(new_rules)
        if not check_in:
            errors.append("Pick at least one part of the lead to search (title, category or requirement rows).")
        if errors:
            st.error("\n".join(f"- {e}" for e in errors), title="Not saved")
        else:
            config_io.write_atomic(RULES_PATH, config_io.render_rules(new_rules))
            load_day.clear()
            # Draw the page again from the saved file, so a newly added unit gets its own minimum box.
            st.session_state["rules_saved_note"] = (f"Saved to {RULES_PATH.name}. "
                                                    "The running bot uses it within about 15 seconds.")
            st.rerun()
    if note := st.session_state.pop("rules_saved_note", None):
        st.success(note, title="Rules saved", icon=":material/check_circle:")

    strength_points(rules)

# ---------------------------------------------------------------- bot settings
with bot_tab:
    ah = settings.get("active_hours", {})
    win = settings.get("browser", {}).get("window", "maximized")
    with st.form("settings_form", border=False):
        with st.container(border=True):
            st.subheader("Mode", divider="gray")
            test_mode = st.toggle("Test mode: never buy, only log decisions", value=bool(settings.get("dry_run", True)))
            st.caption("Turn test mode off only when you are happy with the decisions in 'Today's leads'.")

        with st.container(border=True):
            st.subheader("Working hours", divider="gray")
            c1, c2 = st.columns(2)
            start = c1.time_input("Start", value=time.fromisoformat(ah.get("start", "09:00")), step=1800)
            end = c2.time_input("End", value=time.fromisoformat(ah.get("end", "20:00")), step=1800)
            days = st.pills("Days", DAYS, selection_mode="multi", default=ah.get("days", DAYS[:6]),
                            format_func=str.capitalize)

        with st.container(border=True):
            st.subheader("Speed", divider="gray")
            rs = settings.get("refresh_seconds", {"min": 5, "max": 15})
            refresh = st.slider("Wait between two checks of the lead list (seconds, random in this range)",
                                min_value=3, max_value=120, value=(int(rs["min"]), int(rs["max"])))
            st.caption("Faster checks catch leads sooner but look less like a person. "
                       "IndiaMART may log you out if this is too fast.")
            load_timeout = st.number_input(
                "Page load timeout (seconds)", min_value=15, max_value=120, step=5,
                value=int(settings.get("browser", {}).get("load_timeout_seconds", 45)),
                help="How long to wait for the lead page. A slow load is tried again 3 times, "
                     "20-40 s apart; the bot keeps running.")

        with st.container(border=True):
            st.subheader("Chrome window", divider="gray")
            fixed = st.toggle("Fixed window size instead of full screen", value=isinstance(win, dict))
            c1, c2 = st.columns(2)
            w = c1.number_input("Width", min_value=800, max_value=4000,
                                value=int(win["width"]) if isinstance(win, dict) else 1600, step=50)
            h = c2.number_input("Height", min_value=600, max_value=3000,
                                value=int(win["height"]) if isinstance(win, dict) else 900, step=50)
            st.caption("Window changes apply the next time the bot starts.")

        saved_settings = st.form_submit_button("Save bot settings", type="primary", icon=":material/save:")

    if saved_settings:
        if not days:
            st.error("Pick at least one working day.", title="Not saved")
        elif start >= end:
            st.error("End time must be after start time.", title="Not saved")
        else:
            new = dict(settings)
            new["dry_run"] = bool(test_mode)
            new["active_hours"] = {"start": start.strftime("%H:%M"), "end": end.strftime("%H:%M"),
                                   "days": [d for d in DAYS if d in days]}
            new["refresh_seconds"] = {"min": refresh[0], "max": refresh[1]}
            new.setdefault("browser", {})["window"] = {"width": int(w), "height": int(h)} if fixed else "maximized"
            new["browser"]["load_timeout_seconds"] = int(load_timeout)
            config_io.write_atomic(SETTINGS_PATH, config_io.render_settings(new))
            st.success("Saved. The running bot uses the new mode, hours and speed within about 15 seconds.",
                       title="Bot settings saved", icon=":material/check_circle:")

# ---------------------------------------------------------------- leads
def md_cell(x) -> str:
    return str(x).replace("|", "/").replace("\n", " ")


def md_table(head: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(md_cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


TIER_NAMES = {"match": "Match", "flex": "Flexible match", "backup": "Held for slow day", "reject": "Reject"}
BUY_WHY = {"flex": "flexible", "backup": "slow day", "by hand": "by hand"}
NOT_BOUGHT = {"match": "Matched, not bought", "flex": "Flexible match, not bought",
              "backup": "Held for slow day", "reject": "Rejected"}


def outcome(r: dict, now) -> str:
    """What happened to the lead: buy result first, else the bot's decision."""
    if r["buy_status"]:
        label = OUTCOME_LABELS.get(r["buy_status"], r["buy_status"])
        why = BUY_WHY.get(r.get("buy_tier") or "")
        if why and r["buy_status"] == "dry_run":
            return f"Would buy ({why}, test mode)"
        return f"{label} ({why})" if why and r["buy_status"] == "captured" else label
    if r.get("sold_out_on_arrival"):
        return "Sold out before the bot saw it"
    return NOT_BOUGHT.get(r.get("bot_tier") or now.tier, "Rejected")


def yes_no(x) -> str:
    return "Yes" if x else "No"


@st.dialog("Lead details", width="large")
def show_lead(r: dict, lead: Lead, now) -> None:
    lead_details(r, lead, now)


def lead_details(r: dict, lead: Lead, now) -> None:
    """Everything the bot knew about one lead and what it did with it."""
    with st.container(border=True):
        st.subheader(lead.title or "(no title)")
        res = outcome(r, now)
        color = ("green" if res.startswith("Bought") else "blue" if res.startswith(("Would buy", "Matched", "Flexible"))
                 else "violet" if res.startswith("Held") else "gray" if res == "Rejected" else "orange")
        with st.container(horizontal=True):
            st.badge(res, color=color)
            st.badge(f"Current rules: {TIER_NAMES[now.tier]}",
                     color={"match": "green", "flex": "blue", "backup": "violet"}.get(now.tier, "gray"))
            st.badge(f"Strength {now.strength:g}", color="gray")
            st.caption(f"IndiaMART lead id {lead.lead_id} · seen at "
                       f"{datetime.fromisoformat(r['first_seen']).strftime('%d %b %H:%M')}")

        left, mid, right = st.columns(3)
        with left:
            st.markdown("**Requirement**")
            qty = f"{lead.quantity:g} {lead.unit or ''}".strip() if lead.quantity is not None else "not shown"
            items = [("Category", lead.category or "not shown"),
                     ("Quantity", qty),
                     ("Order value (lower end)", f"₹{lead.order_value:,.0f}" if lead.order_value is not None
                      else "not shown"),
                     ("Age when seen", f"{lead.age_minutes:.0f} min" if lead.age_minutes is not None
                      else "not shown")]
            items += [(k, v) for k, v in (lead.fields or {}).items()]
            st.markdown(md_table(["Field", "Value"], items))
        with mid:
            st.markdown("**Buyer**")
            place = ", ".join(x for x in (lead.city, lead.state, lead.country) if x) or "not shown"
            items = [("Location", place),
                     ("Business type", lead.business_type or "not shown"),
                     ("Member since", lead.member_since or "not shown"),
                     ("GST verified", yes_no(lead.gst)),
                     ("Mobile verified", yes_no(lead.mobile_verified)),
                     ("Email verified", yes_no(lead.email_verified)),
                     ("WhatsApp", yes_no(lead.whatsapp)),
                     ("Retail lead note", yes_no(lead.retail_hint)),
                     ("Catalog view note", yes_no(lead.catalog_hint))]
            items += [(k, v) for k, v in (lead.buyer_fields or {}).items()]
            st.markdown(md_table(["Field", "Value"], items))
        with right:
            st.markdown("**Decision**")
            if r["bot_match"] is None:
                st.caption("The bot did not record a decision for this lead.")
            else:
                st.markdown(f"Bot decision when seen: **{TIER_NAMES.get(r['bot_tier'], 'Reject').lower()}**")
                for reason in r["bot_reasons"]:
                    st.markdown(f"- {reason}")
            st.markdown(f"With the rules saved now: **{TIER_NAMES[now.tier].lower()}**")
            for reason in now.reasons:
                st.markdown(f"- {reason}")
            if now.misses:
                st.markdown("**Checks missed (bent)**")
                for m in now.misses:
                    st.markdown(f"- {m}")
            st.markdown(f"**Strength {now.strength:g}**")
            st.markdown(md_table(["Signal", "Points"], [(lbl, f"+{pts:g}") for lbl, pts in now.strength_parts])
                        if now.strength_parts else "No strength points.")
            if r["buy_status"]:
                st.markdown("**Buy attempt**")
                when = datetime.fromisoformat(r["buy_at"]).strftime("%H:%M:%S") if r["buy_at"] else ""
                st.markdown(f"{OUTCOME_LABELS.get(r['buy_status'], r['buy_status'])} at {when}")
                if r["buy_detail"]:
                    st.caption(r["buy_detail"])
        with st.expander("Full text the bot read from the card"):
            st.text(lead.text or "")


with leads_tab:
    st.caption("Every lead the bot saw on a day: what it did, why, and every detail it read. "
               "The current-rules column lets you test a rule change before going live.")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        day = st.date_input("Day", value=date.today(), max_value=date.today(), format="DD/MM/YYYY")
        show = st.segmented_control("Show", ["All", "Bought or tried", "Matched", "Held", "Rejected"],
                                    default="All", required=True)
        # Runs before the page is drawn again, so the status row on top is fresh too.
        st.button("Refresh", icon=":material/refresh:", on_click=load_day.clear,
                  help="Read the newest leads now. Today's list also updates by itself every 30 s.")
    # Today's list reads the newest leads by itself every 30 s; your filter and page stay as they are.
    @st.fragment(run_every="30s" if day == date.today() else None)
    def lead_list() -> None:
        rows = load_day(str(db_path()), day.isoformat())
        if read_at := READ_AT.get(day.isoformat()):
            st.caption(f"Leads as of {read_at:%H:%M:%S}")
        current, _ = R.load(RULES_PATH)
        current = current or R.normalize({})
        fields = set(Lead.__dataclass_fields__)
        shown = []
        for r in rows:
            lead = Lead(**{k: v for k, v in r.items() if k in fields})
            now = R.evaluate(lead, current)
            res = outcome(r, now)
            # A sold-out card counts as matched only if it would have been bought (it then has a buy row).
            sold_reject = bool(r.get("sold_out_on_arrival")) and not r["buy_status"]
            keep = (show == "All"
                    or (show == "Bought or tried" and r["buy_status"])
                    or (show == "Matched" and res not in ("Rejected", "Held for slow day") and not sold_reject)
                    or (show == "Held" and res == "Held for slow day")
                    or (show == "Rejected" and (res == "Rejected" or sold_reject)))
            if keep:
                shown.append((r, lead, now, res))

        if not shown:
            st.info("No leads to show for this day and filter.", icon=":material/info:")
        else:
            counts = {}
            for *_, res in shown:
                counts[res] = counts.get(res, 0) + 1
            st.caption(" · ".join(f"{k}: {v}" for k, v in counts.items()))

            PAGE_SIZE = 50
            pages = (len(shown) - 1) // PAGE_SIZE + 1
            page_no = 1
            if pages > 1:
                page_no = st.number_input(f"Page (of {pages}, {PAGE_SIZE} leads each)", 1, pages, 1, step=1)

            widths = [0.6, 1.4, 0.9, 3, 1.6, 1, 0.9, 0.6, 3, 0.8]
            with st.container(border=True):
                head = st.columns(widths, vertical_alignment="center")
                for col, name in zip(head, ["Seen", "What happened", "Current rules", "Lead", "Place",
                                            "Order value", "Quantity", "GST", "Reason / buy result", ""]):
                    col.markdown(f"**{name}**")
                for r, lead, now, res in shown[(page_no - 1) * PAGE_SIZE: page_no * PAGE_SIZE]:
                    reason = r["buy_detail"] if r["buy_status"] else "; ".join(r["bot_reasons"] or now.reasons)
                    cells = st.columns(widths, vertical_alignment="center")
                    cells[0].text(datetime.fromisoformat(r["first_seen"]).strftime("%H:%M"))
                    cells[1].markdown(f"**{res}**" if res != "Rejected" else res)
                    cells[2].text(f"{TIER_NAMES[now.tier]} ({now.strength:g})")
                    cells[3].text(lead.title or "")
                    cells[4].text(", ".join(x for x in (lead.city, lead.state) if x))
                    cells[5].text(f"₹{lead.order_value:,.0f}" if lead.order_value is not None else "")
                    cells[6].text(f"{lead.quantity:g} {lead.unit or ''}".strip() if lead.quantity is not None else "")
                    cells[7].text(yes_no(lead.gst))
                    cells[8].text(reason)
                    if cells[9].button("View", key=f"view_{lead.lead_id}", icon=":material/visibility:",
                                       help="Show everything the bot read and decided for this lead"):
                        show_lead(r, lead, now)

    lead_list()

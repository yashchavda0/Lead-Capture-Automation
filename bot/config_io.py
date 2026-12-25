"""Write config/rules.yaml and config/settings.yaml from Python values, keeping
the explanatory comments (used by the settings UI). Reading stays plain YAML."""
from __future__ import annotations

from pathlib import Path

import yaml


def _v(value) -> str:
    """One YAML value on one line: lists as [a, b], strings quoted only if needed."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, width=10_000).strip()
    return text.removesuffix("...").strip()


def render_rules(r: dict) -> str:
    L, P, Q, O, LOC, B = r["lead"], r["product"], r["quantity"], r["order_value"], r["location"], r["buyer"]
    from .rules import DEFAULTS  # a file without a flexible section gets the defaults (off)
    F = {**DEFAULTS["flexible"], **(r.get("flexible") or {})}
    bend = {**DEFAULTS["flexible"]["bend"], **(F.get("bend") or {})}
    score = {**DEFAULTS["flexible"]["score"], **(F.get("score") or {})}
    return f"""# ===================================================================
#  LEAD RULES  - edit here or in the settings page (python -m streamlit run settings_app.py).
#  The running bot picks changes up within one check (about 15 s) and
#  logs "Rules reloaded". If you make a mistake, the log says what is
#  wrong and the old rules stay active.
#
#  Lists are written like [word one, word two]. Empty list [] = no check.
#  null = no check. Words match any case, plurals, and
#  "powder free" also matches "Powder-free" / "Powderfree".
#
#  Order of checks:
#   1 reject words  2 age  3 product words  4 quantity  5 order value
#   6 location      7 buyer
#  A failed check rejects the lead, except the ones the "flexible:"
#  section at the bottom lets a strong lead miss.
# ===================================================================

lead:
  daily_capture_cap: {_v(L['daily_capture_cap'])}        # most leads to buy per day (each costs 1 credit)
  max_age_minutes: {_v(L['max_age_minutes'])}         # skip leads older than this; old leads are often sold out

product:
  # At least ONE of these words must appear. Example: [nitrile, powder free]
  accept_any: {_v(P['accept_any'])}
  # ALL of these words must appear. Example: [glove]
  must_have_all: {_v(P['must_have_all'])}
  # Reject the lead if ANY of these words appear. Example: [latex, examination]
  reject_if_any: {_v(P['reject_if_any'])}
  # ...but not when the word is part of one of these phrases.
  # Example: [latex free] keeps "Latex Free Nitrile Gloves".
  reject_unless_part_of: {_v(P.get('reject_unless_part_of', []))}
  # Words of a DIFFERENT product (e.g. coated, mask). Found = one missed
  # check (see flexible.bend.other_product); a strong lead may still pass.
  other_products: {_v(P.get('other_products', []))}
  # Where the words above are searched:
  #   title    = lead title ("Blue Nitrile Gloves")
  #   category = IndiaMART category ("Disposable Gloves > Examination Gloves")
  #   details  = requirement rows (Material, Powder Type, Colour, Buyer Filled Details...)
  # The buyer's own "Buys" / "Sells" lists are never searched.
  check_in: {_v(P['check_in'])}
  # IndiaMART category check (only the category, e.g. "Disposable Gloves >
  # Powder Free Nitrile Gloves"). Off unless category_check is true. Strict:
  # no include word in the category, or any exclude word in it = rejected.
  category_check: {_v(P.get('category_check', False))}
  category_include: {_v(P.get('category_include', []))}    # e.g. [nitrile]   [] = any category
  category_exclude: {_v(P.get('category_exclude', []))}    # e.g. [latex, surgical]

quantity:
  # Allowed units when a quantity is shown. "box" also matches Boxes,
  # "pack" also matches Packs / Packet. Example: [box, pack]. [] = any unit.
  units: {_v(Q['units'])}
  min: {_v(Q['min'])}                   # smallest quantity, e.g. 5   (null = no limit)
  # Own minimum for a unit, used instead of "min" above (also when no order
  # value is shown). Example: {{pair: 500}} = 10 box is fine but pairs need 500.
  min_per_unit: {_v(Q.get('min_per_unit') or {})}
  max: {_v(Q['max'])}                   # largest quantity            (null = no limit)
  require: {_v(Q['require'])}              # true = reject leads that show no quantity

order_value:
  # Lowest order value in rupees. IndiaMART shows a range; the LOWER end
  # is used: "Rs. 1,000 to 3,000" = 1000, "Rs. 7.5 - 9 Lakh" = 750000.
  min: {_v(O['min'])}
  # When a lead shows NO order value:
  #   reject            = skip it
  #   allow             = accept it (other checks still apply)
  #   allow_if_quantity = accept only if quantity >= min_quantity_if_missing
  if_missing: {_v(O['if_missing'])}
  min_quantity_if_missing: {_v(O['min_quantity_if_missing'])}   # in the units above

location:
  countries: {_v(LOC['countries'])}               # e.g. [India]        [] = anywhere
  states: {_v(LOC['states'])}                  # e.g. [Gujarat, Maharashtra]
  cities: {_v(LOC['cities'])}                  # e.g. [Ahmedabad]
  exclude: {_v(LOC['exclude'])}                 # never buy from these cities / states / countries

buyer:
  require_gst: {_v(B['require_gst'])}                 # buyer's GST must be verified by IndiaMART
  require_mobile_verified: {_v(B['require_mobile_verified'])}    # buyer's mobile verified by IndiaMART
  require_email_verified: {_v(B['require_email_verified'])}     # buyer's email verified by IndiaMART
  skip_retail_leads: {_v(B['skip_retail_leads'])}          # skip leads IndiaMART marks "This might be a retail lead"
  skip_catalog_views: {_v(B['skip_catalog_views'])}         # skip leads IndiaMART marks "This might just be a catalog view"
  min_member_months: {_v(B['min_member_months'])}           # buyer on IndiaMART at least this long, e.g. 12
  business_types: {_v(B['business_types'])}                # e.g. [Wholesaler, Manufacturer, Retailer]  [] = any

flexible:
  # Buy a STRONG lead even if it misses one or two of the checks below.
  # Reject words, product words and the other buyer checks are never bent.
  # An excluded place is bent only from location_min_order_value.
  enabled: {_v(F.get('enabled', False))}
  # For each check:  strict   = never bent
  #                  anytime  = a strong lead is bought at once
  #                  slow_day = a strong lead is held, and bought only when
  #                             credits are left and nothing was bought for
  #                             slow_day_no_buy_hours
  bend:
    gst: {_v(bend.get('gst'))}              # buyer GST verified
    unit: {_v(bend.get('unit'))}             # quantity unit (box, pack, ...)
    age: {_v(bend.get('age'))}              # max_age_minutes (never past age_never_above_minutes)
    quantity: {_v(bend.get('quantity'))}        # quantity min
    order_value: {_v(bend.get('order_value'))}     # order value min, or value not shown
    other_product: {_v(bend.get('other_product'))}   # a word from product.other_products
    location: {_v(bend.get('location'))}        # excluded / not-allowed place (only for a big order, below)
  max_misses: {_v(F.get('max_misses'))}                  # 1 or 2 checks may be missed
  min_score_one_miss: {_v(F.get('min_score_one_miss'))}          # strength needed when 1 check is missed
  min_score_two_misses: {_v(F.get('min_score_two_misses'))}        # strength needed when 2 checks are missed
  age_never_above_minutes: {_v(F.get('age_never_above_minutes'))}    # even a strong lead older than this is skipped
  slow_day_no_buy_hours: {_v(F.get('slow_day_no_buy_hours'))}        # "slow day" = nothing bought for this many hours
  location_min_order_value: {_v(F.get('location_min_order_value'))}   # excluded place bent only from this order value (Rs)
  # Engagement levels ("Requirements: N | Calls: N | Replies: N" on the card):
  # full points from *_full, half from *_half. More is better. A buyer
  # without the number gets 0 points for it, never a reject.
  requirements_full: {_v(F.get('requirements_full'))}
  requirements_half: {_v(F.get('requirements_half'))}
  calls_full: {_v(F.get('calls_full'))}
  calls_half: {_v(F.get('calls_half'))}
  replies_full: {_v(F.get('replies_full'))}
  replies_half: {_v(F.get('replies_half'))}
  # Strength points: what each signal is worth. Keep the total at 100, so
  # strength reads like a percentage (the settings page shows the total).
  score:
    gst: {_v(score.get('gst'))}                  # GST verified
    mobile: {_v(score.get('mobile'))}               # mobile verified
    email: {_v(score.get('email'))}                 # email verified
    whatsapp: {_v(score.get('whatsapp'))}              # WhatsApp active
    fresh: {_v(score.get('fresh'))}                # full if 5 min old or less, 2/3 if 30 min, 1/3 if 2 h
    value: {_v(score.get('value'))}                # full Rs 50,000+, 3/4 20,000+, 1/2 10,000+, 1/4 5,000+, 1/10 1,000+
    qty: {_v(score.get('qty'))}                  # half at the unit's minimum, full at 5 times it
    both_product_words: {_v(score.get('both_product_words'))}   # every product word appears (nitrile AND powder free)
    not_retail: {_v(score.get('not_retail'))}            # not marked retail lead or catalog view
    member: {_v(score.get('member'))}               # buyer on IndiaMART: full 3 years+, half 1 year+
    active_buyer: {_v(score.get('active_buyer'))}          # engagement "Requirements" (levels above)
    buyer_calls: {_v(score.get('buyer_calls'))}           # engagement "Calls" (levels above)
    buyer_replies: {_v(score.get('buyer_replies'))}         # engagement "Replies" (levels above)
"""


def render_settings(s: dict) -> str:
    ah, b, bo, mp, p = s["active_hours"], s["browser"], s["backoff"], s["micro_pause"], s["paths"]
    return f"""# Runtime settings. Paths are relative to the project folder, so this file
# works unchanged on the test PC and the production PC.
# The running bot re-reads this file when it is saved.

# Never click "Contact Buyer Now" when true: only evaluate and log.
dry_run: {_v(s['dry_run'])}

# The BuyLead listing page the bot watches.
buylead_url: {_v(s['buylead_url'])}

# Business hours (24h, local PC time). Bot idles outside this window.
active_hours:
  start: {_v(ah['start'])}
  end: {_v(ah['end'])}
  days: {_v(ah['days'])}

# Random wait between two checks of the listing (seconds).
refresh_seconds: {_v(s['refresh_seconds'])}

# Full page reload only now and then; other checks are soft refreshes.
hard_reload_minutes: {_v(s['hard_reload_minutes'])}

# Short human-like pause every N minutes.
micro_pause:
  every_minutes: {_v(mp['every_minutes'])}
  pause_seconds: {_v(mp['pause_seconds'])}

# When the page looks unhealthy (slow, error banner), slow down for a while.
backoff:
  refresh_seconds: {_v(bo['refresh_seconds'])}
  duration_minutes: {_v(bo['duration_minutes'])}
  slow_page_seconds: {_v(bo['slow_page_seconds'])}   # a check slower than this counts as a warning sign

browser:
  profile_dir: {_v(b['profile_dir'])}   # login session is kept here; do not share it
  channel: {_v(b['channel'])}               # installed Google Chrome; falls back to Playwright Chromium
  # "maximized" fills the screen. For a fixed size use: {{width: 1600, height: 900}}
  window: {_v(b.get('window', 'maximized'))}
  load_timeout_seconds: {_v(b.get('load_timeout_seconds', 45))}   # wait this long for the lead page; a slow load is retried 3 times, never a crash

paths:
  db: {_v(p['db'])}
  logs: {_v(p['logs'])}
  recon: {_v(p['recon'])}
"""


def load_yaml(path: Path) -> dict:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def write_atomic(path: Path, text: str) -> None:
    """Write via a temp file so the running bot never reads a half-written file."""
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)

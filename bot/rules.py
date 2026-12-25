"""Decide whether a lead matches the user's requirements (config/rules.yaml).

Checks run in a fixed order:
  1 reject words   2 age   3 product words   4 quantity   5 order value
  6 location       7 buyer

Strict checks reject the lead at once. With `flexible.enabled`, a few checks
(GST, unit, age, quantity, order value, other product, excluded place) may be
missed by a strong lead:
the bot counts the misses and scores the lead's strength from IndiaMART's
own data, then gives one of four results:
  match   all checks passed                         -> buy
  flex    missed only "anytime" checks, strong      -> buy
  backup  missed a "slow_day" check, strong         -> buy only on a slow day
  reject
"""
from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .parser import Lead

IF_MISSING = ("reject", "allow", "allow_if_quantity")
BEND_MODES = ("strict", "anytime", "slow_day")
BENDABLE = ("gst", "unit", "age", "quantity", "order_value", "other_product", "location")
BEND_LABELS = {"gst": "buyer GST verified", "unit": "quantity unit", "age": "lead age",
               "quantity": "quantity", "order_value": "order value",
               "other_product": "other product in the lead", "location": "excluded place"}
# Strength signals: points for each are set in flexible.score and should add up to 100.
# Some signals give part of their points for a weaker value (shown as the share).
SCORE_LABELS = {
    "gst": "GST verified",
    "mobile": "Mobile verified",
    "email": "Email verified",
    "whatsapp": "WhatsApp active",
    "fresh": "Fresh lead",
    "value": "Big order value",
    "qty": "Big quantity",
    "both_product_words": "All product words",
    "not_retail": "Not retail / catalog view",
    "member": "Buyer years on IndiaMART",
    "active_buyer": "Requirements posted",
    "buyer_calls": "Calls (engagement)",
    "buyer_replies": "Replies (engagement)",
}
SCORE_HELP = {
    "gst": "IndiaMART has verified the buyer's GST number.",
    "mobile": "IndiaMART has verified the buyer's mobile number.",
    "email": "IndiaMART has verified the buyer's email.",
    "whatsapp": "The buyer is active on WhatsApp.",
    "fresh": "Full points if 5 min old or less, 2/3 if 30 min or less, 1/3 if 2 hours or less.",
    "value": "Full points for Rs 50,000 or more, 3/4 for Rs 20,000+, half for Rs 10,000+, "
             "a quarter for Rs 5,000+, 1/10 for Rs 1,000+.",
    "qty": "Half points when the quantity reaches the minimum for its unit, full points at 5 times that (box minimum 10: half at 10, full at 50; pair minimum 500: half at 500, full at 2,500).",
    "both_product_words": "Every product word appears, e.g. nitrile AND powder free.",
    "not_retail": "IndiaMART does not mark it 'might be a retail lead' or 'just a catalog view'.",
    "member": "Full points if the buyer has been on IndiaMART 3 years or more, half for 1 year or more.",
    "active_buyer": "Engagement 'Requirements': how many requirements the buyer has posted on IndiaMART "
                    "(full / half points at the levels under Engagement levels). Shows a real, active buyer.",
    "buyer_calls": "Engagement 'Calls': more is better. Full / half points at the levels under Engagement levels. "
                   "A buyer without this number gets 0 points, never a reject.",
    "buyer_replies": "Engagement 'Replies': more is better. Full / half points at the levels under Engagement "
                     "levels. A buyer without this number gets 0 points, never a reject.",
}
# Steps inside a signal: (limit, share of the signal's points).
FRESH_STEPS = ((5, 1.0), (30, 2 / 3), (120, 1 / 3))      # minutes, newest first
VALUE_STEPS = ((50000, 1.0), (20000, 0.75), (10000, 0.5), (5000, 0.25), (1000, 0.1))  # rupees
MEMBER_STEPS = ((36, 1.0), (12, 0.5))                     # months on IndiaMART
# Engagement (Requirements | Calls | Replies): full and half points from these levels
# (flexible.<name>_full / <name>_half). A lead without the number gets 0 points.
ENGAGEMENT = (("requirements", "buyer_requirements", "active_buyer"),
              ("calls", "buyer_calls", "buyer_calls"),
              ("replies", "buyer_replies", "buyer_replies"))
QTY_STEPS = ((50, 1.0), (10, 0.5))
# Older files had one entry per step; they map to the full-points entry.
_OLD_SCORE_KEYS = {"fresh_5min": "fresh", "value_10k": "value", "qty_50": "qty", "member_1y": "member"}
_DROPPED_SCORE_KEYS = ("fresh_30min", "fresh_2h", "value_5k", "value_1k", "qty_10")
TIER_BONUS = {"match": 1000, "flex": 500, "backup": 0, "reject": 0}
CHECK_IN = ("title", "category", "details")

DEFAULTS = {
    "lead": {"daily_capture_cap": 2, "max_age_minutes": 30},
    "product": {"accept_any": [], "must_have_all": [], "reject_if_any": [],
                "reject_unless_part_of": [], "other_products": [], "check_in": list(CHECK_IN),
                # Words checked in IndiaMART's category only, when category_check is on (strict).
                "category_check": False, "category_include": [], "category_exclude": []},
    "quantity": {"units": [], "min": None, "min_per_unit": {}, "max": None, "require": False},
    "order_value": {"min": None, "if_missing": "allow", "min_quantity_if_missing": None},
    "location": {"countries": [], "states": [], "cities": [], "exclude": []},
    "buyer": {"require_gst": False, "require_mobile_verified": False, "require_email_verified": False,
              "skip_retail_leads": False, "skip_catalog_views": False,
              "min_member_months": None, "business_types": []},
    "flexible": {
        "enabled": False,
        "bend": {"gst": "anytime", "unit": "anytime", "age": "anytime",
                 "quantity": "slow_day", "order_value": "slow_day",
                 "other_product": "anytime", "location": "anytime"},
        "max_misses": 2,
        "min_score_one_miss": 55,
        "min_score_two_misses": 70,
        "age_never_above_minutes": 720,
        "slow_day_no_buy_hours": 3,
        "location_min_order_value": 100000,  # an excluded place is bent only from this order value
        # Engagement levels: full points from *_full, half from *_half.
        "requirements_full": 10, "requirements_half": 3,
        "calls_full": 20, "calls_half": 5,
        "replies_full": 20, "replies_half": 5,
        # Adds up to 100 (user's choice 2026-12-23: value, quantity and a real buyer count most).
        "score": {"gst": 10, "mobile": 0, "email": 0, "whatsapp": 0, "fresh": 10, "value": 25,
                  "qty": 20, "both_product_words": 10, "not_retail": 10, "member": 10, "active_buyer": 5,
                  "buyer_calls": 0, "buyer_replies": 0},
    },
}

# Old flat layout (before 2026-12-22) -> new layout, so an old file still works.
_LEGACY = {
    "daily_capture_cap": ("lead", "daily_capture_cap"),
    "max_lead_age_minutes": ("lead", "max_age_minutes"),
    "min_order_value": ("order_value", "min"),
}
_LEGACY_KEYWORDS = {"include_any": "accept_any", "require_all": "must_have_all", "exclude": "reject_if_any"}


@dataclass
class Decision:
    match: bool                       # True for tier match and flex: buy now
    score: float = 0.0                # ranking: tier first, then strength
    reasons: list[str] = field(default_factory=list)
    tier: str = ""                    # match | flex | backup | reject
    misses: list[str] = field(default_factory=list)       # bent checks, plain words
    strength: float = 0.0
    strength_parts: list[tuple[str, float]] = field(default_factory=list)

    def __post_init__(self):
        if not self.tier:
            self.tier = "match" if self.match else "reject"


def normalize(raw: dict | None) -> dict:
    """Fill defaults and translate the old layout. Never fails; see validate()."""
    raw = copy.deepcopy(raw or {})
    out = copy.deepcopy(DEFAULTS)
    for old, (sec, key) in _LEGACY.items():
        if old in raw:
            out[sec][key] = raw.pop(old)
    if isinstance(raw.get("keywords"), dict):
        for old, new in _LEGACY_KEYWORDS.items():
            if old in raw["keywords"]:
                out["product"][new] = raw["keywords"][old]
        raw.pop("keywords")
    sc = (raw.get("flexible") or {}).get("score") if isinstance(raw.get("flexible"), dict) else None
    if isinstance(sc, dict):
        for old, new in _OLD_SCORE_KEYS.items():
            if old in sc:
                sc[new] = sc.pop(old)
        for old in _DROPPED_SCORE_KEYS:
            sc.pop(old, None)
    if "require_order_value" in raw:
        out["order_value"]["if_missing"] = "reject" if raw.pop("require_order_value") else "allow"
    for sec, values in raw.items():
        if sec in out and isinstance(values, dict):
            for key, val in values.items():
                if isinstance(out[sec].get(key), dict) and isinstance(val, dict):
                    out[sec][key].update(val)  # e.g. flexible.score: change only some points
                else:
                    out[sec][key] = val
        else:
            out[sec] = values  # unknown: kept so validate() can report it
    return out


def validate(rules: dict) -> list[str]:
    """Plain-English problems in a normalized rules dict. Empty list = OK."""
    errors = []
    for sec, values in rules.items():
        if sec not in DEFAULTS:
            errors.append(f"unknown section '{sec}' (allowed: {', '.join(DEFAULTS)})")
            continue
        if not isinstance(values, dict):
            errors.append(f"'{sec}' must be a group of settings")
            continue
        for key, val in values.items():
            if key not in DEFAULTS[sec]:
                errors.append(f"unknown setting '{sec}.{key}' (allowed: {', '.join(DEFAULTS[sec])})")
                continue
            default = DEFAULTS[sec][key]
            where = f"'{sec}.{key}'"
            if isinstance(default, list):
                if not isinstance(val, list):
                    errors.append(f"{where} must be a list like [a, b] (got {val!r})")
            elif isinstance(default, bool):
                if not isinstance(val, bool):
                    errors.append(f"{where} must be true or false (got {val!r})")
            elif isinstance(default, dict):
                if not isinstance(val, dict):
                    errors.append(f"{where} must be a group of settings (got {val!r})")
                    continue
                for k, v in val.items():
                    if key == "min_per_unit":
                        if not isinstance(k, str) or not k.strip():
                            errors.append(f"'{sec}.{key}' keys must be unit words like pair (got {k!r})")
                        elif v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
                            errors.append(f"'{sec}.{key}.{k}' must be a number 0 or more, or null (got {v!r})")
                    elif k not in default:
                        errors.append(f"unknown setting '{sec}.{key}.{k}' (allowed: {', '.join(default)})")
                    elif key == "bend":
                        if v not in BEND_MODES:
                            errors.append(f"'{sec}.{key}.{k}' must be one of {', '.join(BEND_MODES)} (got {v!r})")
                    elif isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                        errors.append(f"'{sec}.{key}.{k}' must be a number 0 or more (got {v!r})")
            elif key == "if_missing":
                if val not in IF_MISSING:
                    errors.append(f"{where} must be one of {', '.join(IF_MISSING)} (got {val!r})")
            elif val is not None and (isinstance(val, bool) or not isinstance(val, (int, float))):
                errors.append(f"{where} must be a number or null (got {val!r})")
    bad = [x for x in rules.get("product", {}).get("check_in", []) if x not in CHECK_IN]
    if bad:
        errors.append(f"'product.check_in' can only contain {', '.join(CHECK_IN)} (got {bad})")
    ov = rules.get("order_value", {})
    if ov.get("if_missing") == "allow_if_quantity" and ov.get("min_quantity_if_missing") is None:
        errors.append("'order_value.min_quantity_if_missing' must be set when if_missing is allow_if_quantity")
    fx = rules.get("flexible", {})
    if isinstance(fx, dict):
        for key in ("max_misses", "min_score_one_miss", "min_score_two_misses",
                    "age_never_above_minutes", "slow_day_no_buy_hours"):
            if fx.get(key) is None and key in fx:
                errors.append(f"'flexible.{key}' must be a number")
        for name in ("requirements", "calls", "replies"):
            full, half = fx.get(f"{name}_full"), fx.get(f"{name}_half")
            if isinstance(full, (int, float)) and isinstance(half, (int, float)) and half > full:
                errors.append(f"'flexible.{name}_half' must not be more than '{name}_full'")
        if fx.get("max_misses") not in (None, 1, 2):
            errors.append(f"'flexible.max_misses' must be 1 or 2 (got {fx.get('max_misses')!r})")
        one, two = fx.get("min_score_one_miss"), fx.get("min_score_two_misses")
        if isinstance(one, (int, float)) and isinstance(two, (int, float)) and two < one:
            errors.append("'flexible.min_score_two_misses' must be at least 'min_score_one_miss'")
    return errors


def load(path: str | Path) -> tuple[dict, list[str]]:
    """Read, normalize and validate a rules file. Returns (rules, errors)."""
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        return {}, [f"file cannot be read as settings: {str(e).splitlines()[0]}"]
    if not isinstance(raw, dict):
        return {}, ["file must contain settings like 'lead:', 'product:'"]
    rules = normalize(raw)
    return rules, validate(rules)


def _word_re(word: str) -> str | None:
    # Whole word, plural allowed: "steel pipe" matches "Steel Pipes".
    # Space, hyphen or nothing between words: "powder free" matches
    # "Powder Free", "Powder-free" and "Powderfree".
    parts = [re.escape(p) for p in re.split(r"[\s-]+", str(word).strip()) if p]
    if not parts:
        return None
    pattern = r"[\s-]*".join(parts)
    return rf"(?<!\w){pattern}(?:e?s)?(?!\w)"


def _has(word: str, text: str) -> bool:
    pattern = _word_re(word)
    return pattern is not None and re.search(pattern, text, re.I) is not None


def _without(phrases, text: str) -> str:
    """Text with these phrases blanked out ("latex free" so "latex" alone is not found in it)."""
    for ph in phrases or []:
        pattern = _word_re(ph)
        if pattern:
            text = re.sub(pattern, " ", text, flags=re.I)
    return text


def _found(words, text):
    return [w for w in (words or []) if w and _has(w, text)]


def _same(a: str, b: str) -> bool:
    return str(a).strip().lower() == str(b).strip().lower()


def _search_text(lead: Lead, check_in) -> str:
    parts = []
    if "title" in check_in:
        parts.append(lead.title)
    if "category" in check_in:
        parts.append(lead.category)
    if "details" in check_in:
        parts += [f"{k}: {v}" for k, v in (lead.fields or {}).items()]
    return " | ".join(p for p in parts if p)


def _unit_ok(unit: str | None, units) -> bool:
    return not units or (unit is not None and any(unit.lower().startswith(u.lower()) for u in units))


def _unit_minimum(unit: str | None, q: dict) -> tuple[float | None, bool]:
    """(minimum quantity for this unit, True when the unit has its own minimum).

    A unit listed in quantity.min_per_unit uses its own number ("pair" also
    matches Pairs); any other unit, or no unit, uses quantity.min."""
    if unit:
        for name, value in (q.get("min_per_unit") or {}).items():
            if value is not None and unit.lower().startswith(str(name).lower()):
                return value, True
    return q.get("min"), False


def score_total(score: dict) -> float:
    """Most points a lead can get: the sum of all signal points (should be 100)."""
    return float(sum(v for v in score.values() if isinstance(v, (int, float))))


def strength(lead: Lead, rules: dict) -> tuple[float, list[tuple[str, float]]]:
    """How good the lead looks from IndiaMART's own data. Returns (points, [(label, points)])."""
    r = rules if "flexible" in rules else normalize(rules)
    w = r["flexible"]["score"]
    parts: list[tuple[str, float]] = []

    def add(key: str, share: float = 1.0, note: str = "") -> None:
        pts = round((w.get(key) or 0) * share, 1)
        if pts:
            parts.append((SCORE_LABELS[key] + (f" ({note})" if note else ""), pts))

    def step(value, steps, bigger_is_better: bool):
        for limit, share in steps:
            if (value >= limit) if bigger_is_better else (value <= limit):
                return limit, share
        return None

    if lead.gst:
        add("gst")
    if lead.mobile_verified:
        add("mobile")
    if lead.email_verified:
        add("email")
    if lead.whatsapp:
        add("whatsapp")
    if lead.age_minutes is not None and (s := step(lead.age_minutes, FRESH_STEPS, False)):
        add("fresh", s[1], f"{s[0]} min or less")
    if lead.order_value and (s := step(lead.order_value, VALUE_STEPS, True)):
        add("value", s[1], f"Rs {s[0]:,}+")
    if lead.quantity is not None and _unit_ok(lead.unit, r["quantity"].get("units")):
        unit_min, _ = _unit_minimum(lead.unit, r["quantity"])
        steps = ((5 * unit_min, 1.0), (unit_min, 0.5)) if unit_min else QTY_STEPS
        if s := step(lead.quantity, steps, True):
            add("qty", s[1], f"{s[0]:g}+ {lead.unit or ''}".strip())
    words = r["product"].get("accept_any") or []
    if len(words) >= 2 and len(_found(words, _search_text(lead, r["product"].get("check_in") or CHECK_IN))) == len(words):
        add("both_product_words")
    if not lead.retail_hint and not lead.catalog_hint:
        add("not_retail")
    if lead.member_months is not None and (s := step(lead.member_months, MEMBER_STEPS, True)):
        add("member", s[1], f"{s[0] // 12:g}+ year{'s' if s[0] > 12 else ''}")
    fx = r["flexible"]
    for name, attr, key in ENGAGEMENT:
        value = getattr(lead, attr, None)
        full, half = fx.get(f"{name}_full"), fx.get(f"{name}_half")
        steps = tuple((lim, share) for lim, share in ((full, 1.0), (half, 0.5)) if lim is not None)
        if value is not None and steps and (s := step(value, steps, True)):
            add(key, s[1], f"{s[0]:g}+ {name}")
    return round(sum(p for _, p in parts), 1), parts


def evaluate(lead: Lead, rules: dict) -> Decision:
    r = rules if "product" in rules and "lead" in rules else normalize(rules)
    fx = r.get("flexible") or DEFAULTS["flexible"]
    flex_on = bool(fx.get("enabled"))
    bend = fx.get("bend") or {}
    reasons: list[str] = []
    missed: list[tuple[str, str]] = []  # (check key, reason) of bent checks
    power, parts = strength(lead, r)

    def decision(match: bool, tier: str, why: list[str]) -> Decision:
        return Decision(match, TIER_BONUS[tier] + power if match or tier == "backup" else 0.0, why, tier,
                        [m for _, m in missed], power, parts)

    def fail(why: str) -> Decision:
        return decision(False, "reject", reasons + [m for _, m in missed] + [why])

    def miss(key: str, why: str) -> Decision | None:
        """A bendable check failed: note it, or reject if it may not be bent."""
        if flex_on and bend.get(key, "strict") != "strict":
            missed.append((key, why))
            return None
        return fail(why)

    p, q, ov, loc, b = r["product"], r["quantity"], r["order_value"], r["location"], r["buyer"]
    text = _search_text(lead, p.get("check_in") or CHECK_IN)

    # 1 reject words (strict); "latex free" does not count as "latex"
    if bad := _found(p.get("reject_if_any"), _without(p.get("reject_unless_part_of"), text)):
        return fail(f"reject word: {bad[0]}")

    # 2 age (bendable up to a hard ceiling)
    max_age = r["lead"].get("max_age_minutes")
    if max_age is not None and lead.age_minutes is not None and lead.age_minutes > max_age:
        ceiling = fx.get("age_never_above_minutes")
        if flex_on and ceiling is not None and lead.age_minutes > ceiling:
            return fail(f"too old: {lead.age_minutes:.0f} min > {ceiling} (never bent)")
        if d := miss("age", f"too old: {lead.age_minutes:.0f} min > {max_age}"):
            return d

    # 3 product words (strict)
    hits = _found(p.get("accept_any"), text)
    if p.get("accept_any") and not hits:
        return fail("none of the product words: " + ", ".join(p["accept_any"]))
    if hits:
        reasons.append("product: " + ", ".join(hits))
    missing = [w for w in (p.get("must_have_all") or []) if not _has(w, text)]
    if missing:
        return fail("missing word: " + ", ".join(missing))
    # IndiaMART category words (strict; only when the user turned the check on)
    if p.get("category_check"):
        cat = lead.category or ""
        if bad := _found(p.get("category_exclude"), cat):
            return fail(f"category word: {bad[0]}")
        inc = p.get("category_include") or []
        if inc and not _found(inc, cat):
            return fail("category has none of: " + ", ".join(inc) + (f" ({cat})" if cat else " (no category shown)"))
        if inc:
            reasons.append("category ok")
    # words of a different product ("coated", "mask"): one bendable miss
    if other := _found(p.get("other_products"), text):
        if d := miss("other_product", "other product: " + ", ".join(other)):
            return d

    # 4 quantity (unit and minimum bendable, maximum strict)
    if lead.quantity is None:
        if q.get("require") and (d := miss("quantity", "quantity not shown")):
            return d
    else:
        if not _unit_ok(lead.unit, q.get("units")):
            if d := miss("unit", f"unit '{lead.unit}' not in {', '.join(q['units'])}"):
                return d
        q_min, _ = _unit_minimum(lead.unit, q)
        if q_min is not None and lead.quantity < q_min:
            u = f" {lead.unit}" if lead.unit else ""
            if d := miss("quantity", f"quantity {lead.quantity:g}{u} < {q_min:g}{u}"):
                return d
        if q.get("max") is not None and lead.quantity > q["max"]:
            return fail(f"quantity {lead.quantity:g} > {q['max']}")

    # 5 order value (bendable)
    if lead.order_value is None:
        mode = ov.get("if_missing", "allow")
        if mode == "reject":
            if d := miss("order_value", "order value not shown"):
                return d
        elif mode == "allow_if_quantity":
            need = ov.get("min_quantity_if_missing") or 0
            unit_min, own = _unit_minimum(lead.unit, q)
            if own:
                need = unit_min  # e.g. pair: 500, not the general number
            if lead.quantity is None:
                if d := miss("order_value", "order value and quantity not shown"):
                    return d
            elif lead.quantity < need:
                if d := miss("order_value", f"no order value and quantity {lead.quantity:g} {lead.unit or ''} < {need}"):
                    return d
            else:
                reasons.append(f"no order value; quantity {lead.quantity:g} {lead.unit or ''} ok")
    elif ov.get("min") is not None:
        if lead.order_value < ov["min"]:
            if d := miss("order_value", f"order value {lead.order_value:,.0f} < {ov['min']:,}"):
                return d
        else:
            reasons.append(f"order value {lead.order_value:,.0f}")

    # 6 location: bent only for a really big order (flexible.location_min_order_value)
    big_order = fx.get("location_min_order_value")
    big_enough = big_order is not None and (lead.order_value or 0) >= big_order

    def place_miss(why: str) -> Decision | None:
        if big_enough:
            return miss("location", f"{why}; order value {lead.order_value:,.0f}")
        return fail(why)

    where = " ".join(x for x in (lead.city, lead.state, lead.country) if x)
    if bad := [x for x in (loc.get("exclude") or []) if x and _has(x, where)]:
        if d := place_miss(f"excluded location: {bad[0]}"):
            return d
    else:
        for key, value in (("countries", lead.country), ("states", lead.state), ("cities", lead.city)):
            allowed = loc.get(key) or []
            if allowed:
                if not value:
                    return fail(f"location ({key}) not shown")
                if not any(_same(a, value) for a in allowed):
                    if d := place_miss(f"location {value} not in allowed {key}"):
                        return d
                    break

    # 7 buyer (GST bendable, the rest strict)
    if b.get("require_gst"):
        if not lead.gst:
            if d := miss("gst", "buyer GST not verified"):
                return d
    if b.get("require_mobile_verified") and not lead.mobile_verified:
        return fail("buyer mobile not verified")
    if b.get("require_email_verified") and not lead.email_verified:
        return fail("buyer email not verified")
    if b.get("skip_retail_leads") and lead.retail_hint:
        return fail("IndiaMART marks it as a retail lead")
    if b.get("skip_catalog_views") and lead.catalog_hint:
        return fail("IndiaMART marks it as a catalog view only")
    min_months = b.get("min_member_months")
    if min_months is not None and lead.member_months is not None and lead.member_months < min_months:
        return fail(f"buyer member only {lead.member_since}")
    if b.get("business_types"):
        if not lead.business_type or not any(_same(t, lead.business_type) for t in b["business_types"]):
            return fail(f"business type '{lead.business_type or 'not shown'}' not allowed")
    if b.get("require_gst") and lead.gst:
        reasons.append("GST verified")

    if not missed:
        return decision(True, "match", reasons or ["all filters passed"])

    # Some bendable checks missed: a strong enough lead is still taken.
    n = len(missed)
    if n > (fx.get("max_misses") or 0):
        return fail(f"missed {n} checks (most allowed {fx.get('max_misses')})")
    bar = fx["min_score_one_miss"] if n == 1 else fx["min_score_two_misses"]
    if power < bar:
        return fail(f"strength {power:g} < {bar} needed with {n} missed check{'s' if n > 1 else ''}")
    note = f"strength {power:g} >= {bar} with {n} missed"
    if any(bend.get(k) == "slow_day" for k, _ in missed):
        return decision(False, "backup", reasons + [m for _, m in missed] + [note + "; backup for a slow day"])
    return decision(True, "flex", reasons + [m for _, m in missed] + [note])

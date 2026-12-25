"""Turn BuyLead cards on the page into Lead objects.

Two sources, merged by IndiaMART's own lead id (ETO_OFR_ID):
1. The visible cards (SCAN_JS): title, location, age, spec rows, badges, and
   the "Contact Buyer Now" button the bot clicks.
2. The lead data IndiaMART ships with the page (window.__BL_DATA__) or loads
   by XHR (any JSON with "DisplayList"): buyer mobile/email/GST *verified*
   flags, city/state/country, category, business type.

`parse_card` and `apply_json` are pure Python so they can be tested on saved
snapshots without a browser.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field

from . import selectors as S

log = logging.getLogger("bot.parser")

# Runs in the page. Marks each card/button with data-imbot-* so capture.py can
# click the right one, and returns structured fields per card.
SCAN_JS = r"""
([cardSel, btnPattern, soldPattern, titleSel, locSel]) => {
  const re = new RegExp(btnPattern, 'i');
  const soldRe = new RegExp(soldPattern, 'i');
  const txt = el => (el ? (el.innerText || el.textContent || '').trim() : '');
  const buttons = [...document.querySelectorAll('button, a, div[role=button]')]
    .filter(el => re.test(txt(el)) && el.offsetParent !== null);
  const out = [];
  buttons.forEach((btn, idx) => {
    let card = btn.closest(cardSel);
    if (!card) {  // unknown layout: climb while the parent holds only this button
      card = btn;
      while (card.parentElement && card.parentElement !== document.body &&
             buttons.filter(b => card.parentElement.contains(b)).length === 1) card = card.parentElement;
    }
    card.setAttribute('data-imbot-idx', String(idx));
    btn.setAttribute('data-imbot-btn', String(idx));
    out.push(read(card, idx, btn.getAttribute('data-lead-id') || card.getAttribute('data-lead-id') || '', false));
  });
  // Cards without a "Contact Buyer Now" button that say "Sold Out": other sellers
  // took the lead before this list showed it. Read them too (never clicked).
  [...document.querySelectorAll(cardSel)].forEach(card => {
    if (card.hasAttribute('data-imbot-idx')) return;
    if (card.parentElement && card.parentElement.closest(cardSel)) return;  // inner part of a card
    if ([...card.querySelectorAll('[data-imbot-idx]')].length) return;
    if (!soldRe.test(txt(card))) return;
    const idEl = card.querySelector('[data-lead-id]');
    out.push(read(card, null, (idEl && idEl.getAttribute('data-lead-id')) || card.getAttribute('data-lead-id') || '', true));
  });
  return out;

  function read(card, idx, leadId, soldOut) {
    const rows = [];
    card.querySelectorAll('li').forEach(li => {
      const label = li.querySelector('span');
      const sep = li.querySelector('small');
      if (!label || !sep || txt(sep) !== ':') return;
      const value = txt(li).slice(txt(label).length).replace(/^\s*:\s*/, '');
      rows.push([txt(label), value, li.className || '']);
    });
    const tips = [...card.querySelectorAll('.tooltip_vfr')].map(txt).filter(Boolean);
    const loc = [...card.querySelectorAll(locSel)]
      .map(s => (s.firstChild && s.firstChild.textContent || '').trim()).filter(Boolean);
    const crumbs = [...card.querySelectorAll('#breadcrum_pmcat_div span[title]')].map(s => s.getAttribute('title'));
    const title = card.querySelector(titleSel);
    return {
      idx,
      lead_id: leadId,
      sold_out: soldOut,
      card_id: card.id || '',
      title: txt(title),
      location: loc,
      category: crumbs,
      rows,
      tips,
      text: txt(card),
    };
  }
}
"""

READ_JSON_JS = r"""
() => { try { const d = window.__BL_DATA__; return d && d.response && d.response.DisplayList || []; }
        catch (e) { return []; } }
"""

_AGE_RE = re.compile(
    r"(\d+)\s*(sec|secs|second|seconds|min|mins|minute|minutes|hr|hrs|hour|hours|day|days|week|weeks)\s*ago",
    re.I,
)
_NUM = r"([\d,]+(?:\.\d+)?)"
_MULT = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "crore": 1e7, "cr": 1e7, "thousand": 1e3, "k": 1e3}
_UNIT_RE = r"(lakhs?|lac|crore|cr|thousand|k)?"

# Rows that describe the buyer, not the requirement. Kept out of keyword matching.
BUYER_ROWS = {"buys", "engagement", "sells", "business type", "available"}


@dataclass
class Lead:
    lead_id: str
    title: str
    text: str                      # whole card text (for logs)
    lead_text: str = ""            # title + category + requirement rows: used for keywords
    category: str = ""
    city: str = ""
    state: str = ""
    country: str = ""
    age_minutes: float | None = None
    quantity: float | None = None
    unit: str | None = None
    order_value: float | None = None   # lower bound, rupees
    fields: dict = field(default_factory=dict)        # requirement rows (Quantity, Material, ...)
    buyer_fields: dict = field(default_factory=dict)  # Buys, Engagement, Sells, Business type
    mobile_verified: bool = False
    email_verified: bool = False
    gst: bool = False
    whatsapp: bool = False
    business_type: str = ""
    member_since: str = ""
    member_months: float | None = None
    buyer_requirements: int | None = None  # Engagement "Requirements": requirements the buyer posted
    buyer_calls: int | None = None         # Engagement "Calls"
    buyer_replies: int | None = None       # Engagement "Replies"
    sold_out_on_arrival: bool = False  # card already said "Sold Out" (no Contact button) when read
    retail_hint: bool = False      # "This might be a retail lead"
    catalog_hint: bool = False     # "This might just be a catalog view"
    idx: int | None = None         # position on the current page, for clicking
    from_json: bool = False


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def parse_age_minutes(text: str) -> float | None:
    if re.search(r"just\s*now|few\s*seconds", text, re.I):
        return 0.0
    m = _AGE_RE.search(text)
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).lower()
    if unit.startswith("s"):
        return n / 60
    if unit.startswith("m"):
        return float(n)
    if unit.startswith("h"):
        return n * 60.0
    if unit.startswith("w"):
        return n * 10080.0
    return n * 1440.0


def parse_money(s: str) -> float | None:
    """Lower bound in rupees. 'Rs. 7.5 - 9 Lakh' -> 750000, 'Rs. 1,000 to 3,000' -> 1000,
    'Above 5 Lakh' -> 500000, 'Upto 1,000' -> 0."""
    if not s:
        return None
    s = s.replace("₹", "Rs ").strip()
    if re.match(r"\s*up\s*to", s, re.I):
        return 0.0
    m = re.search(rf"{_NUM}\s*{_UNIT_RE}\s*(?:-|to)\s*{_NUM}\s*{_UNIT_RE}", s, re.I)
    if m:
        unit = (m.group(2) or m.group(4) or "").lower()  # '7.5 - 9 Lakh': unit applies to both
        return _num(m.group(1)) * _MULT.get(unit, 1)
    m = re.search(rf"{_NUM}\s*{_UNIT_RE}", s, re.I)
    if m:
        return _num(m.group(1)) * _MULT.get((m.group(2) or "").lower(), 1)
    return None


def parse_quantity(s: str) -> tuple[float | None, str | None]:
    m = re.match(rf"\s*{_NUM}\s*([A-Za-z][A-Za-z ./]*)?", s or "")
    if not m:
        return None, None
    unit = (m.group(2) or "").strip().lower() or None
    return _num(m.group(1)), unit


def parse_member_months(s: str) -> float | None:
    m = re.search(r"(\d+)\+?\s*(year|month|day)", s or "", re.I)
    if not m:
        return None
    n, u = int(m.group(1)), m.group(2).lower()
    return n * 12.0 if u == "year" else (float(n) if u == "month" else n / 30)


# Card lines that are never the lead title (used only when no title element is found).
_NOT_TITLE_RE = re.compile(
    r"^(?:\d+\s*\w+\s*ago|[·•|,>]|view similar|shortlist|hide|not relevant)$", re.I)


def parse_card(raw: dict) -> Lead:
    """raw = one item from SCAN_JS."""
    text = raw.get("text", "")
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    title = raw.get("title") or next((ln for ln in lines if not _NOT_TITLE_RE.search(ln)), "")

    fields, buyer = {}, {}
    for label, value, _cls in raw.get("rows", []):
        key = label.strip()
        (buyer if key.lower() in BUYER_ROWS else fields)[key] = re.sub(r"^\s*:\s*", "", value).strip()

    qty, unit = parse_quantity(fields.get("Quantity", ""))
    value = parse_money(fields.get("Order Value") or fields.get("Probable Order Value") or "")

    loc = [x.strip(" ,") for x in raw.get("location", [])]
    category = " > ".join(raw.get("category", []))
    member = re.search(r"member (?:since|for)\s*([^\n]+)", text, re.I)
    tips = " ".join(raw.get("tips", [])).lower()

    lead = Lead(
        lead_id=_make_id(raw, title, text),
        title=title,
        text=text,
        category=category,
        city=loc[0] if loc else "",
        state=loc[1] if len(loc) > 1 else "",
        age_minutes=parse_age_minutes(text),
        quantity=qty,
        unit=unit,
        order_value=value,
        fields=fields,
        buyer_fields=buyer,
        gst=bool(re.search(r"gst\s*verified", text, re.I)),
        whatsapp="whatsapp" in tips,
        business_type=buyer.get("Business type", ""),
        member_since=member.group(1).strip() if member else "",
        retail_hint=bool(re.search(r"might be a retail lead", text, re.I)),
        catalog_hint=bool(re.search(r"catalog view", text, re.I)),
        idx=raw.get("idx"),
        sold_out_on_arrival=bool(raw.get("sold_out")),
    )
    lead.member_months = parse_member_months(lead.member_since)
    lead.buyer_requirements = parse_requirements(buyer.get("Engagement", ""))
    lead.buyer_calls = parse_engagement(buyer.get("Engagement", ""), "Calls")
    lead.buyer_replies = parse_engagement(buyer.get("Engagement", ""), "Replies")
    lead.lead_text = " | ".join([title, category] + [f"{k}: {v}" for k, v in fields.items()])
    return lead


def parse_engagement(engagement: str, name: str) -> int | None:
    """'Requirements: 348|Calls: 6050|Replies: 24925', 'Calls' -> 6050. None when not shown."""
    m = re.search(rf"{name}\s*:\s*([\d,]+)", engagement or "", re.I)
    return int(m.group(1).replace(",", "")) if m else None


def parse_requirements(engagement: str) -> int | None:
    """'Requirements: 348|Calls: 6050|Replies: 24925' -> 348."""
    return parse_engagement(engagement, "Requirements")


def apply_json(lead: Lead, j: dict) -> None:
    """Fill fields from IndiaMART's own lead data (more reliable than the card)."""
    lead.from_json = True
    lead.mobile_verified = str(j.get("ETO_OFR_BUYER_IS_MOB_VERF", "")) == "1"
    lead.email_verified = str(j.get("ETO_OFR_EMAIL_VERIFIED", "")) == "1"
    lead.gst = str(j.get("ETO_OFR_BUYER_IS_GST_VERF", "")) == "1" or lead.gst
    lead.city = j.get("GLUSR_CITY") or lead.city
    lead.state = j.get("GLUSR_STATE") or lead.state
    lead.country = j.get("GLUSR_COUNTRY") or lead.country
    lead.business_type = j.get("GL_BIZ_TYPE") or lead.business_type
    if j.get("GLUSR_USR_MEMBERSINCE"):
        lead.member_since = j["GLUSR_USR_MEMBERSINCE"]
        lead.member_months = parse_member_months(lead.member_since)
    for key, attr in (("eto_ofr_buyer_tot_requirement", "buyer_requirements"),
                      ("eto_ofr_buyer_tot_unq_calls_cnt", "buyer_calls"),
                      ("eto_ofr_buyer_reply_cnt", "buyer_replies")):
        try:
            if j.get(key) not in (None, "") and getattr(lead, attr) is None:
                setattr(lead, attr, int(str(j[key]).replace(",", "")))
        except ValueError:
            pass
    if lead.order_value is None and j.get("ETO_OFR_APPROX_ORDER_VALUE"):
        lead.order_value = parse_money(j["ETO_OFR_APPROX_ORDER_VALUE"])
    extra = j.get("ETO_OFR_ADDITIONAL_DETAILS")
    if isinstance(extra, list) and extra and isinstance(extra[0], dict):
        lead.whatsapp = lead.whatsapp or extra[0].get("is_whatsapp_active") == 1


def _make_id(raw: dict, title: str, text: str) -> str:
    lid = (raw.get("lead_id") or "").strip()
    if lid:
        return lid
    # No id on the page (layout changed): hash of stable text without the age.
    stable = re.sub(r"\s+", " ", _AGE_RE.sub("", text)).strip()[:400]
    return "h:" + hashlib.sha1(f"{title}|{stable}".encode()).hexdigest()[:16]


class LeadFeed:
    """Keeps IndiaMART's lead JSON (by id) from the page and from XHR responses."""

    def __init__(self, page=None):
        self.json_by_id: dict[str, dict] = {}
        self._warned: set[str] = set()
        # Set when the page loads data with a lead id not known yet: wakes the watch at once.
        self.new_data = threading.Event()
        self.arrived_at: dict[str, float] = {}  # lead id -> when its data first arrived
        if page is not None:
            page.on("response", self._on_response)

    def _on_response(self, resp) -> None:
        try:
            if resp.request.resource_type not in ("xhr", "fetch", "document"):
                return
            if "indiamart" not in resp.url:
                return
            body = resp.text()
            if "DisplayList" not in body:
                return
            self.add_from_text(body)
        except Exception:
            pass  # response body not available (redirect, closed page): ignore

    def add(self, items) -> None:
        for j in items or []:
            if isinstance(j, dict) and j.get("ETO_OFR_ID"):
                lid = str(j["ETO_OFR_ID"])
                if lid not in self.json_by_id:
                    self.arrived_at[lid] = time.time()
                    self.new_data.set()
                self.json_by_id[lid] = j

    def add_from_text(self, body: str) -> None:
        i = body.find('"DisplayList":')
        while i >= 0:
            try:
                items, _ = json.JSONDecoder().raw_decode(body[i + len('"DisplayList":'):].lstrip())
                self.add(items)
            except ValueError:
                pass
            i = body.find('"DisplayList":', i + 1)

    def scan(self, page) -> list[Lead]:
        try:
            self.add(page.evaluate(READ_JSON_JS))
        except Exception:
            pass
        raw = page.evaluate(SCAN_JS, [S.CARD_SELECTOR, S.CONTACT_BUTTON_RE, S.SOLD_OUT_CARD_RE,
                                      S.TITLE_SELECTOR, S.LOCATION_SELECTOR])
        if any(r.get("lead_id") and r["lead_id"] not in self.json_by_id for r in raw):
            # Data not caught yet (page reached by an in-page jump, or the page dropped
            # window.__BL_DATA__): read it from the page's HTML once.
            try:
                self.add_from_text(page.content())
            except Exception:
                pass
        leads = []
        for r in raw:
            lead = parse_card(r)
            if lead.sold_out_on_arrival and not lead.lead_id.isdigit():
                # No id on a sold-out card: take it from IndiaMART's data by title.
                same = [i for i, j in self.json_by_id.items()
                        if (j.get("ETO_OFR_TITLE") or "").strip().lower() == lead.title.strip().lower()]
                if len(same) == 1:
                    lead.lead_id = same[0]
            if lead.lead_id in self.json_by_id:
                apply_json(lead, self.json_by_id[lead.lead_id])
            elif lead.lead_id not in self._warned:
                self._warned.add(lead.lead_id)
                log.info("No IndiaMART buyer data for lead %s; using card text only "
                         "(mobile/email verified unknown).", lead.lead_id)
            leads.append(lead)
        return leads


def scan_cards(page) -> list[Lead]:
    """One-off scan (recon / tests)."""
    return LeadFeed().scan(page)

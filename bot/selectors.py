"""Every page-specific string and selector lives here.

IndiaMART changes its markup from time to time. When the bot stops finding
leads or buttons, run `python main.py --recon`, look at the saved HTML and fix
this file only.

Cards are found by text, not by class names: every lead card has exactly one
"Contact Buyer Now" button, so the card is the largest element around that
button that holds no other such button. That survives most redesigns.
"""

SELLER_HOME = "https://seller.indiamart.com/"

# Menu items that open the BuyLead listing from the dashboard.
BUYLEAD_MENU_TEXTS = ["BuyLeads", "Buy Leads", "BuyLead"]

# Real BuyLead listing (seen in recon, 2026-12-21). pref=recent = newest first.
BUYLEAD_URL_DEFAULT = "https://seller.indiamart.com/bltxn/?pref=recent"

# One lead card. Seen: <div class="BuyLdC_cont ..." id="BLCard1" position="1">.
# The button inside carries data-lead-id = IndiaMART offer id (ETO_OFR_ID).
CARD_SELECTOR = "[id^='BLCard'], .BuyLdC_cont"

# Parts of a card. Old design (main account, 2026-12-21) and new "BLbp" design
# (seen on a second account 2026-12-25: title on its own line, buyer panel on the right).
# Old title: <span class="SLC_f18 SLC_fwb ...">; new: <span class="BLbp_title">.
# Not "strong.SLC_f18": that is the Contact Buyer Now label.
TITLE_SELECTOR = "span.BLbp_title, span.SLC_f18"
# City and state links. Old: inside .BuyLdC_time_loc; new: inside the .BLbp_hdrLeft header.
LOCATION_SELECTOR = ".BuyLdC_time_loc strong.BuyLdC_tltpw, .BLbp_hdrLeft strong.BuyLdC_tltpw"

# Button on each card that purchases the lead (regex, case-insensitive).
CONTACT_BUTTON_RE = r"contact\s*buyer\s*now"
# A card that already says this when the bot reads it was bought by other sellers first.
SOLD_OUT_CARD_RE = r"sold\s*out|already\s*consumed"

# Tab that reloads the recent-leads list without a full page load.
# Seen: <li class="SLC_imgc active">Recent</li> in the tab bar
# (Relevant | Recent | Export | Catalog Views | Related | More Leads | ...).
RECENT_TAB_SELECTOR = "li.SLC_imgc"
RECENT_TAB_TEXT = "Recent"

# Buttons in the confirmation popup shown after "Contact Buyer Now".
CONFIRM_BUTTON_TEXTS = ["Yes", "Confirm", "Continue", "Proceed", "OK", "Contact Now"]

# "Send Reply" button in the popup that opens after "Contact Buyer Now".
# The bot must press it to finish. Classes seen in the page CSS (2026-12-21):
# .sendreply (green button), .send_reply_quot, .bl_quot_reply.
SEND_REPLY_SELECTOR = ".sendreply, .send_reply_quot, .bl_quot_reply"
# Real purchase 2026-12-22: no confirm popup; the reply popup opened at once
# with the seller's message pre-filled and <div class="btn-latest">Send Reply</div>
# (inside .sendreply). After pressing it IndiaMART showed
# "Your Quotation has been sent to <buyer> successfully."
SEND_REPLY_BUTTON_CLASS = ".btn-latest"
SEND_REPLY_TEXT_RE = r"^\s*send\s*reply\s*$"

# Text that proves a purchase worked.
SUCCESS_TEXTS = [
    "quotation has been sent",
    "reply sent",
    "message sent",
    "sent successfully",
    "successfully",
    "lead has been added",
    "added to your lead manager",
    "contact details",
    "view in lead manager",
]

# Text that means the plan has no credits left.
NO_CREDIT_TEXTS = [
    "insufficient",
    "no buylead left",
    "no buyleads left",
    "credits exhausted",
    "quota exhausted",
    "upgrade your plan",
    "recharge",
]

# Text that means someone else bought it first / no longer available.
SOLD_OUT_TEXTS = ["already been purchased", "no longer available", "sold out", "limit reached",
                  # Seen 2026-12-23 12:10: "Sorry, this Buylead expired just a minute ago.
                  # This BuyLead is already consumed by maximum permissible sellers. [Ok]"
                  "already consumed", "maximum permissible sellers", "buylead expired",
                  "lead expired", "expired just", "explore other active leads"]

# Signs the session ended or IndiaMART suspects a bot. Bot stops and waits for a human.
LOGIN_URL_PARTS = ["login", "signin", "my.indiamart.com/?", "succ_url="]
BLOCK_TEXTS = [
    "enter otp",
    "verify your mobile",
    "captcha",
    "i'm not a robot",
    "unusual activity",
    "suspicious activity",
    "access denied",
    "temporarily blocked",
    "session expired",
    "please login",
    "sign in to continue",
]

# Soft warning signs: slow down (back-off) but keep going.
WARNING_TEXTS = ["something went wrong", "try again later", "too many requests", "server error"]

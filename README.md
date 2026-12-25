# IndiaMART BuyLead Auto-Capture Bot

Watches the IndiaMART BuyLead listing in a real Chrome window, checks each new
lead against your requirements in `config/rules.yaml`, and clicks
**Contact Buyer Now** on matching leads, up to a daily limit. Bought leads
appear in IndiaMART Lead Manager as usual.

## Setup (once per PC)

```powershell
cd "path\to\IndiaMark Automation"
.\setup.ps1
conda activate mybot_nlu
```

## Daily use: one double-click

Double-click **Start IndiaMART bot** on the desktop (made by `setup.ps1`; the
same file is `Start IndiaMART bot.bat` in this folder). It starts the whole
system, the same as these commands in three windows:

```powershell
conda activate mybot_nlu
streamlit run settings_app.py          # UI: settings page
python main.py                         # worker 1: account "main"
python main.py --account acc2          # worker 2: account "acc2"
```

- The bots (workers) are listed in `config\workers.txt`, one account per line
  (`main`, `acc2`). Add a line for another account, or put `#` in front of a
  line to stop starting it.
- One window opens for each bot (**IndiaMART bot main**, **IndiaMART bot acc2**,
  each with its own Chrome) and one for the **IndiaMART settings page**.
  Leave them open.
- The settings page opens in the browser at http://localhost:8501.
- Test or live mode comes from the settings page (Bot settings), as before.
- Double-clicking again is safe: anything that already runs is not started
  a second time.
- **To stop a bot:** click its window and press **Ctrl+C**, then `Y` if asked
  "Terminate batch job". Closing the settings window stops only the settings page.

## Move to another PC (one time setup)

Works with plain Python (no conda, no venv) or with conda.

1. Copy this folder to the other PC. `.\tools\make_package.ps1` makes a zip on
   the desktop without Chrome logins, logs, snapshots and the lead database,
   and set to test mode. Copying the whole folder also works.
2. On that PC, double-click **`Setup (one time).bat`** in the folder. It:
   - finds Python (the first one that has the bot's packages; installs
     `requirements.txt` only if they are missing) and saves it in
     `config\python_path.txt`
   - checks Google Chrome
   - puts the **Start IndiaMART bot** shortcut on the desktop
   - for each bot in `config\workers.txt`: skips it if its Chrome profile
     already exists on that PC (already logged in); otherwise asks to log in
     once (Chrome opens: OTP, wait for the BuyLead list, press Enter, then `q`).
3. From then on the user only double-clicks **Start IndiaMART bot**.

Running setup again is safe. (`setup.ps1` is the older conda-only setup.)

## First run: log in and check the page (recon)

```powershell
python main.py --recon
```

1. Chrome opens. Log in with your mobile number and OTP. The login is saved in
   `chrome_profile\`, so you only do this once per PC.
2. Wait until the BuyLead list has fully loaded, then press Enter in the
   terminal to save a snapshot. Type `q` and Enter to close.
3. Look at `recon\*_cards.txt`. The first line of each lead shows every field
   the bot read (id, city, age, quantity, order value, verified flags...).

Once logged in, `python main.py --snapshot` does the same with no typing:
it opens the BuyLead page, saves one snapshot and closes.

The BuyLead page is `https://seller.indiamart.com/bltxn/?pref=recent`
(`buylead_url` in `config\settings.yaml`).

## What the bot reads from each lead

From the card: title, category, city/state, age ("6 mins ago"), requirement
rows (Quantity, Material, Size, Buyer Filled Details, Order Value...), the
"Member since" and "GST Verified" badges, and IndiaMART's notes "This might be
a retail lead" / "This might just be a catalog view".

From IndiaMART's own lead data shipped with the page: the lead id, and whether
the buyer's mobile, email and GST are verified, country, business type.

Words are matched only against the requirement (title, category, rows),
not against the buyer's "Buys" / "Sells" lists.

## Settings page (no file editing needed)

```
conda activate mybot_nlu
cd "C:\Users\STTL\Projects\IndiaMark Automation"
streamlit run settings_app.py
```

A browser tab opens at http://localhost:8501. It has three tabs:

- **Lead rules**: daily cap, max lead age, product words, reject words,
  units, quantity, order value, location and buyer checks.
- **Bot settings**: test mode on/off, working hours and days, refresh speed,
  Chrome window size.
- **Leads**: every lead the bot saw on a chosen day and what happened to it:
  Bought, Would buy (test mode), Buy failed, Sold out, No credits left,
  Matched not bought, or Rejected. Press **View** on a row to open a window
  with everything the bot read
  (requirement rows, buyer location, GST/mobile/email, member since, buys and
  sells), why it was taken or rejected, the buy result, and how the rules
  saved now would judge it. Use it to try a rule change before going live.

Press **Save** on a tab. The page checks the values first, then writes
`config\rules.yaml` or `config\settings.yaml`. A running bot picks the change
up within about 15 seconds. The page and the bot can run at the same time.
Saving from the page rewrites the file, so comments you added by hand are
replaced by the standard ones.

## Settings: which lead to buy (`config\rules.yaml`)

This is the only file you need to change. Open it in Notepad, edit, save.
A running bot re-reads it within one check (about 15 s) and logs
`Rules reloaded`. If the file has a mistake, the log says exactly what is
wrong, the bot beeps, and the previous rules stay active. At start-up, a
mistake stops the bot with the same message.

| Setting | What it does | Current |
|---|---|---|
| `lead.daily_capture_cap` | Most leads bought per day (1 credit each) | 2 |
| `lead.max_age_minutes` | Skip leads older than this | 30 |
| `product.accept_any` | At least one of these words must appear | nitrile, powder free |
| `product.must_have_all` | All of these words must appear | glove |
| `product.reject_if_any` | Reject if any of these words appear | latex, examination, powdered |
| `product.check_in` | Where words are searched: `title`, `category` (IndiaMART's), `details` (requirement rows) | all three |
| `product.category_check` | Also check IndiaMART's category on its own (settings: tick "Check IndiaMART category") | off |
| `product.category_include` | Category must have one of these words (empty = any) | none |
| `product.category_exclude` | Category must not have any of these words | none |
| `quantity.units` | Allowed units when a quantity is shown (`box` also matches Boxes; `pack` matches Packs, Packet) | box, pack |
| `quantity.min` / `max` | Quantity limits | none |
| `quantity.min_per_unit` | Own minimum for a unit, used instead of `min` (also when no order value is shown). Example `{pair: 500}` | none |
| `quantity.require` | Reject leads with no quantity | false |
| `order_value.min` | Lowest order value in rupees (lower end of IndiaMART's range) | 1000 |
| `order_value.if_missing` | No value shown: `reject`, `allow`, or `allow_if_quantity` | allow_if_quantity |
| `order_value.min_quantity_if_missing` | Quantity needed when no value is shown | 10 |
| `location.countries` / `states` / `cities` | Only these places (empty = anywhere) | any |
| `location.exclude` | Never these places | none |
| `buyer.require_gst` | Buyer's GST verified by IndiaMART | true |
| `buyer.require_mobile_verified` / `require_email_verified` | Buyer's mobile / email verified | false |
| `buyer.skip_retail_leads` | Skip "This might be a retail lead" | false |
| `buyer.skip_catalog_views` | Skip "This might just be a catalog view" | false |
| `buyer.min_member_months` | Buyer on IndiaMART at least this long | none |
| `buyer.business_types` | Only these buyer types, e.g. Wholesaler | any |

Colour, size and other rows are not checked unless one of their words is in a
word list above.

### How a lead is judged

Each new lead (by IndiaMART's lead id, so each is judged once) goes through
these checks in order:

1. **Reject words** in title / category / details (now `latex`, `powdered`).
2. **Age** above `max_age_minutes`.
3. **Product words**: at least one of `accept_any`, all of `must_have_all`.
   Matching ignores case, allows plurals, and treats "powder free",
   "Powder-free" and "Powderfree" as the same.
   **Category words** (only when `category_check` is on): checked in the
   category alone. A word from `category_exclude`, or none of
   `category_include`, rejects the lead.
4. **Quantity**: if shown, the unit must be in `units` and within min/max. A unit listed in `min_per_unit` uses its own minimum (10 box is fine, pairs need 500). "Big quantity" strength points: half at the unit's minimum, full at 5 times it.
5. **Order value**: IndiaMART shows a range. The lower end is used:
   "Rs. 1,000 to 3,000" = 1,000; "Rs. 7.5 - 9 Lakh" = 7,50,000;
   "Above 1,000" = 1,000; "Upto 1,000" = 0. It must be at least `min`.
   If no value is shown, `if_missing` decides.
6. **Location**, then 7. **Buyer** checks.

**Strict checks** reject the lead at once: reject words, product words,
quantity maximum and the buyer checks other than GST.

**Flexible checks** (section `flexible:`, or "Flexible leads" in the settings
page) may be missed by a strong lead: buyer GST, unit, age and other products
(any time), quantity minimum and order value (slow day only, by default).
- **Other products**: a word from `product.other_products` (e.g. coated, mask)
  counts as one missed check.
- **Excluded place** (excluded or not-allowed city/state/country) counts as one
  missed check only when the order value is at least
  `flexible.location_min_order_value` (Rs 1,00,000); below that it is rejected.

Every lead gets a **strength** score from IndiaMART's own data. The points
add up to 100, so strength reads like a percentage. Change them with the
sliders under **Strength points** in the settings page (it shows the total,
can scale your changes back to 100, and previews today's leads):

| Signal | Points | Part points |
|---|---|---|
| Big order value | 25 | full Rs 50,000+, 3/4 20,000+, 1/2 10,000+, 1/4 5,000+, 1/10 1,000+ |
| Big quantity | 20 | half at the unit's minimum, full at 5 times it (box: 10 / 50; pair: 500 / 2,500) |
| GST verified | 10 | |
| Fresh lead | 10 | full within 5 min, 2/3 within 30 min, 1/3 within 2 h |
| All product words (nitrile and powder free) | 10 | |
| Not marked retail lead or catalog view | 10 | |
| Buyer years on IndiaMART | 10 | full 3 years+, half 1 year+ |
| Requirements posted (engagement) | 5 | full 10+, half 3+ |
| Calls (engagement) | 0 | full 20+, half 5+ |
| Replies (engagement) | 0 | full 20+, half 5+ |
| Mobile / Email verified, WhatsApp active | 0 | |

Engagement (Requirements / Calls / Replies) is shown only for some buyers. A
buyer without it gets no points for it and is not rejected. The full / half
levels are under "Engagement levels" in Flexible leads
(`flexible.requirements_full`, `calls_half`, ...).

Result:

| Result | When | What the bot does |
|---|---|---|
| MATCH | all checks passed | buys |
| FLEX | missed 1 check with strength 55+, or 2 checks with 70+, all "any time" checks | buys |
| HOLD | the same, but a missed check is "slow day only" | keeps it; buys it only on a slow day |
| reject | a strict check failed, more than 2 missed, or too weak | nothing |

A lead older than `age_never_above_minutes` (720) is never bought.

**Slow day**: credits are left and nothing was bought for
`slow_day_no_buy_hours` (3 h), counted from the start of working hours. Then
the bot buys the strongest HOLD lead that is still on screen.

When several leads qualify at once, MATCH goes first, then FLEX, then HOLD;
within each, the strongest. A lead is bought only if: under the daily cap
(all kinds share it), never tried before, no lead with the same title and
city tried in 24 h, and `dry_run: false`.

### Try rule changes on real leads

```powershell
python main.py --recheck
```

Re-runs the current `rules.yaml` on every lead the bot saw today and prints
MATCH / FLEX / HOLD / reject with strength and reason, without opening Chrome.

## Test without buying

```powershell
python main.py --dry-run
```

Each new lead is logged as `MATCH` or `reject` with the reason. Compare with
your own judgement for a day or two and adjust the rules.

For a quick test outside working hours: `python main.py --dry-run --any-time --minutes 5`.

## Test one purchase (spends 1 credit)

Do this once before going live, to check the buy steps on the real site.
Stop the bot first: only one program can use the Chrome profile.

```
conda activate mybot_nlu
python main.py --buy-one
```

1. Chrome opens BuyLeads. The console lists the leads on screen, numbered,
   with MATCH or the reason they fail your rules.
2. Type a number (or `r` to refresh the list, `q` to quit).
3. Check the details, then type `BUY` in capitals. Anything else cancels and
   spends nothing.
4. The bot clicks Contact Buyer Now, confirms, presses Send Reply, and saves
   the page and a screenshot at every step as `recon\buy_<time>_<step>`.
5. It prints the result. Look at Chrome and Lead Manager, then press Enter
   to close.

The buy is saved like any other: it shows in the Leads tab and counts toward
today's limit.

## Go live

Turn off **Test mode** in the settings page (Bot settings tab), or set
`dry_run: false` in `config\settings.yaml`. Keep `daily_capture_cap` low
(1–2) at first, then run `python main.py`. Stop it any time with Ctrl+C.

The first log line says which mode is on: `TEST MODE: ...` (judges leads,
never buys) or `LIVE: buys up to N leads a day.` Switching Test mode while the
bot runs takes effect within about 15 s and the log says `Now LIVE` or
`Now TEST MODE`. `--dry-run` only forces test mode on; it never turns it off.

## How it behaves

- Runs only in `active_hours`.
- Checks the list every 5–15 s at random. Mostly it clicks the page's own
  "Recent" tab instead of reloading. A full reload happens every 3–7 min.
- Takes a 30–90 s break every 10–15 min. During breaks and between checks it
  keeps reading the open list (IndiaMART adds new leads to it by itself), so a
  new lead is seen within about 1 s and a matching one is bought at once. The
  log says "New lead seen live". Reading the open page sends nothing to IndiaMART.
- Brand-new leads (5 min or less) are bought first and clicked without a pause:
  IndiaMART sells each lead to a limited number of sellers.
- Slows to 30–60 s for 10 min if the page is slow or shows an error.
- Stops and beeps if it sees a login page, OTP, captcha or "unusual activity".
  Fix it in the Chrome window and the bot resumes by itself.
- Stops if your BuyLead credits run out.
- Two kinds of beep: 3 short high beeps mean look at the Chrome window
  (login, captcha, no credits, page errors). 2 long low beeps mean Chrome is
  fine: restart the bot (program or settings were updated) or fix `rules.yaml`.
  The log line after `ATTENTION NEEDED` says which. The settings page also
  shows each beep at the top with what to do; press Dismiss once it is dealt
  with. Restarting the bot clears restart alerts, and a login/captcha alert
  goes away by itself once the page works again.
- If IndiaMART or the internet is slow, it waits up to `load_timeout_seconds`
  (45 s) for the page, tries 3 times 20–40 s apart, then keeps going and tries
  again on the next check. After 5 failed checks in a row it beeps and waits
  2–5 min. It never stops for a slow page; it stops only on Ctrl+C, no
  credits, or when you close the Chrome window.
- Never buys the same lead twice (by IndiaMART lead id), and also skips a
  lead with the same title and city as one tried in the last 24 h.
- Never acts on a card without IndiaMART's lead id.
- After the program is updated, restart the bot (Ctrl+C, then `python main.py`).
  A running bot keeps using the program it started with; if you forget, the
  log says "The bot program was updated ... Restart the bot" within 5 min.
- A purchase with an unclear result still counts toward the daily limit, and
  `recon\buy_failed_<time>.png` shows the screen. When IndiaMART says the lead
  is "already consumed by maximum permissible sellers" or expired, the bot
  records "Sold out" within about 2 s; that does not count toward the limit.
- If "Contact Buyer Now" cannot be clicked (something covers it), the bot
  presses Escape and tries again, saves `recon\click_failed_<time>.png`, and
  retries the lead on the next checks (3 tries) while it is still on screen.
  No credit is spent when the click fails. The Leads tab then says
  "Not bought: could not click". A matched lead skipped because the daily
  limit was reached says "Not bought: daily limit reached".
- To buy, it clicks **Contact Buyer Now**, confirms the popup if one asks,
  then presses the green **Send Reply** button in the buyer popup. If no Send
  Reply button shows within about 6 s, the lead still counts as bought and the
  Leads tab says "Send Reply button not found; reply by hand in Lead Manager".

## Files

| Path | Purpose |
|---|---|
| `config/settings.yaml` | hours, timing, dry run, browser window (`window: maximized` or `{width: 1600, height: 900}`) |
| `config/rules.yaml` | lead requirements, daily limit |
| `bot/selectors.py` | page texts and buttons; fix here if IndiaMART changes |
| `data/leads.db` | SQLite: seen leads, decisions with reasons, purchases |
| `logs/bot_YYYYMMDD.log` | daily log |

## Two IndiaMART accounts on one PC

Both accounts use the same `config\rules.yaml` and `config\settings.yaml`, and
never buy the same lead. Each account runs in its own copy of the bot with its
own Chrome window and login (one Chrome profile can hold only one IndiaMART login).

1. Log the second account in once (pick any short name, e.g. `acc2`):
   `python main.py --account acc2 --recon`
2. Start both, each in its own PowerShell window (`conda activate mybot_nlu` first):
   - `python main.py`                 (the first account, as before)
   - `python main.py --account acc2`
3. When a lead matches, the first copy to claim it buys it. The other logs
   `Skip '<title>': account main took it` and moves on. The same buyer under a
   new lead id (same title and city) is also left to the account that took it.
   If a copy cannot click a lead, or has no credits left, it gives the lead back
   and the other account may buy it.

The second account's login, database, logs and snapshots are in
`accounts\acc2\`. The daily limit counts per account. Claims are files in
`data\claims\` (test mode: `data\claims_test\`), kept 7 days. In the settings
page, pick the account above the numbers to see its leads; beeps from every
account are shown at the top with the account name.

## Moving to the production PC

Copy the folder **without** `chrome_profile\`, `accounts\`, `data\`, `logs\` and `recon\`,
run `.\setup.ps1`, then `python main.py --recon` once to log in there
(and `python main.py --account acc2 --recon` for the second account).

## Risk

IndiaMART's terms discourage automation. Use one PC and the same internet
connection every day, never run the same account twice, and watch the log for
logouts or captchas. If they appear, widen `refresh_seconds`.

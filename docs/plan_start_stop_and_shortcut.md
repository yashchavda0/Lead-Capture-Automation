# Plan (parked): Start / Stop the bot from the settings page, plus a one-click desktop shortcut

Status: agreed in principle on 2026-12-22. To be built just before the production PC setup.

Update 2026-12-25: a simpler desktop shortcut is built (`Start IndiaMART bot.bat`, `tools/`,
shortcut made by `setup.ps1`). It opens the bot and the settings page in two windows and
skips any that already run. The Start / Stop buttons in the settings page are still parked.

## Context
Today the user needs two PowerShell windows:
- `conda activate mybot_nlu` then `python main.py` for the bot
- `streamlit run settings_app.py` for the settings page

The user (and later whoever runs the production PC) wants one place to work from.

Outcome:
- Double-click a desktop icon and the settings page opens.
- From the page, start and stop the bot, see whether it is running, and see its latest log lines.
- The bot still runs in its own console window with its own Chrome window, so an OTP or captcha can be handled by hand.

## How it will work for the user (day to day)
1. Double-click **Start IndiaMART bot** on the desktop. A small black window starts the settings page, and the browser opens at http://localhost:8501. Leave that black window open.
2. The top of the page shows a **Bot** card:
   - "Stopped", with a green **Start bot** button
   - next to it, the mode it will run in: "Test mode (never buys)" or "Live: buys up to N leads a day", from the Test mode toggle
3. Click **Start bot**:
   - a second console window opens with the bot's log
   - Chrome opens maximized on the BuyLeads page
   - the card changes to "Running since 13:05 · Test mode", with a **Stop bot** button
4. Use the Leads tab as usual. Rule and setting changes still reach the running bot within about 15 s.
5. Click **Stop bot**. The bot finishes its current check, closes Chrome and exits within about 15 s. The card shows "Stopped at 18:00".
   - If the bot does not respond within 60 s, a **Force stop** button appears. It ends the bot and its Chrome window at once.
6. Closing the browser tab or the settings page does not stop the bot. Closing the bot's own console window does stop it.
7. Second-bot safety:
   - **Start bot** is disabled while a bot is running.
   - Starting `python main.py` by hand while one runs also refuses with "A bot is already running (pid N)".
   - Two bots on one Chrome profile would clash.

## Changes

### `bot/runner.py` (new): one place that knows if the bot runs
- `PID_FILE = data/bot.pid` holds JSON `{pid, started, mode}`. `STOP_FILE = data/bot.stop`.
- `status() -> dict | None`:
  - read the pid file
  - check with `psutil` that the process is alive and its command line contains `main.py`, so a reused pid is not mistaken for the bot
  - return None if it is not running; a stale pid file is removed
- `start(root) -> int`:
  - refuse if `status()` is not None
  - otherwise `subprocess.Popen([sys.executable, "main.py"], cwd=root, creationflags=CREATE_NEW_CONSOLE)`
  - `sys.executable` is the mybot_nlu Python that runs Streamlit, so no conda activation is needed
- `request_stop()` writes `STOP_FILE`.
- `force_stop()` ends the process tree with `psutil` (the bot plus its Chrome).
- `tail_log(n=30)` returns the last lines of today's `logs/bot_YYYYMMDD.log`.

### `main.py`
- `run()` start:
  - if `runner.status()` shows another bot, log the refusal and exit with code 1
  - otherwise write the pid file and delete any old stop file
- On exit (`finally`): remove the pid file.
- Each loop, and during waits: if `STOP_FILE` exists, log "Stop requested from settings page", delete it, and leave the loop cleanly (same path as Ctrl+C).
  - `guard.Pacer.wait_between_checks` sleeps up to about 15 s, and micro breaks last 30–90 s. Make the wait sleep in 1 s steps that check the stop file (`runner.stop_requested()`), so Stop works within a second or two even during a break.
- Only `run()` writes the pid file. `--recon`, `--snapshot`, `--buy-one` and `--recheck` don't, but the commands that open Chrome also refuse while a bot runs, because they share the Chrome profile.

### `settings_app.py`
- New **Bot** card at the top, above the status metrics, in an `st.fragment(run_every="5s")` so it updates by itself:
  - **When stopped:**
    - status badge
    - Start button (primary, `:material/play_arrow:`)
    - mode line
    - a warning when Live mode is on: "Live: will spend credits, up to N a day"
  - **When running:**
    - "Running since HH:MM · mode · pid"
    - Stop button (`:material/stop:`)
    - Force stop, shown only 60 s after a Stop request
  - **Latest log:** an expander showing `runner.tail_log()` in `st.code`.

### Desktop shortcut
- `Start IndiaMART bot.bat` in the project folder:
  - `cd /d "%~dp0"`, then `call conda activate mybot_nlu`, falling back to `%USERPROFILE%\miniconda3\Scripts\activate.bat`
  - `streamlit run settings_app.py`
  - the console title says "IndiaMART bot settings: keep this window open"
- `setup.ps1`: create a Desktop shortcut (.lnk) to that .bat with WScript.Shell, so the production PC gets it from setup.
- `requirements.txt`: add `psutil` (already installed in mybot_nlu, version 7.2.2).
- `README.md`:
  - "Daily use" section: double-click, Start, Stop
  - the manual commands stay documented

## Tests
- `tests/test_runner.py`:
  - `status()` with no pid file → None
  - stale pid file (dead pid) → None, and the file is removed
  - pid of the current pytest process with a non-`main.py` command line → None
  - `request_stop` creates the stop file; `stop_requested()` reads it
  - `tail_log` returns the last N lines of a temporary log
- `tests/test_settings_app.py`: the page shows the "Start bot" button when no bot runs. AppTest; no real process is started.

## Verification
- `pytest` all green.
- Real run in test mode:
  - double-click the desktop shortcut and the page opens
  - Start bot: a console and Chrome open, and the card shows Running
  - Stop bot: within about 15 s Chrome closes, the log ends "Stop requested from settings page", and the card shows Stopped
- While running, `python main.py` by hand refuses with "already running".

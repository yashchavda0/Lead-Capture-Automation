@echo off
rem One time setup of the IndiaMART bot on a PC with plain Python (no conda, no venv).
rem Double-click it once. Afterwards the user only double-clicks "Start IndiaMART bot".
setlocal
title IndiaMART bot - one time setup
cd /d "%~dp0"
set "NEED=import playwright, yaml, streamlit"
echo.
echo   IndiaMART bot - one time setup
echo   ==============================
echo.

echo [1/5] Finding Python...
set "PY="
set "FIRST="
call :find python
call :find py -3
if not defined PY set "PY=%FIRST%"
if not defined PY goto :no_python
echo       Using %PY%

echo [2/5] Checking Python packages...
"%PY%" -c "%NEED%" >nul 2>&1
if not errorlevel 1 goto :packages_ok
echo       Some packages are missing. Installing from requirements.txt...
"%PY%" -m pip install -r requirements.txt
"%PY%" -c "%NEED%" >nul 2>&1
if errorlevel 1 goto :packages_failed
:packages_ok
echo       Packages OK.

echo [3/5] Checking Google Chrome...
set "CHROME="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME=1"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME=1"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME=1"
if defined CHROME goto :chrome_ok
echo       Google Chrome not found. Installing a Chromium browser for the bot instead...
"%PY%" -m playwright install chromium
goto :chrome_done
:chrome_ok
echo       Chrome OK.
:chrome_done

echo [4/5] Saving the setup and making the desktop shortcut...
>"config\python_path.txt" echo %PY%
if not exist data mkdir data
if not exist logs mkdir logs
if not exist recon mkdir recon
if not exist config\workers.txt (
    >"config\workers.txt" echo main
)
set "IM_ROOT=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$r=$env:IM_ROOT.TrimEnd('\'); $d=[Environment]::GetFolderPath('Desktop'); $l=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Start IndiaMART bot.lnk')); $l.TargetPath=(Join-Path $r 'Start IndiaMART bot.bat'); $l.WorkingDirectory=$r; $l.IconLocation=$env:SystemRoot+'\System32\shell32.dll,137'; $l.Description='Start the IndiaMART bot'; $l.Save()"
if errorlevel 1 (
    echo       Could not make the desktop shortcut. Use "Start IndiaMART bot.bat" in this folder.
) else (
    echo       Shortcut "Start IndiaMART bot" is on the desktop.
)

echo [5/5] IndiaMART login for each bot in config\workers.txt
for /f "usebackq eol=# tokens=1" %%A in ("config\workers.txt") do call :login %%A

echo.
echo   Setup is done.
echo   Daily use: double-click "Start IndiaMART bot" on the desktop.
echo   Test or live mode: switch it in the settings page (Bot settings).
echo.
pause
exit /b 0

:find
rem Notes the first Python found, and takes the first one that has the packages.
set "CAND="
for /f "delims=" %%P in ('%* -c "import sys; print(sys.executable)" 2^>nul') do set "CAND=%%P"
if not defined CAND exit /b 0
if not defined FIRST set "FIRST=%CAND%"
if defined PY exit /b 0
"%CAND%" -c "%NEED%" >nul 2>&1
if not errorlevel 1 set "PY=%CAND%"
exit /b 0

:login
rem A bot whose Chrome profile already exists on this PC has been logged in before: skip it.
set "PROFILE=chrome_profile"
if /i not "%1"=="main" set "PROFILE=accounts\%1\chrome_profile"
if exist "%PROFILE%\Default\" (
    echo       Bot "%1": already set up on this PC, no login needed.
    exit /b 0
)
echo.
echo   ---- Bot "%1": first login on this PC ----
choice /c YN /m "  Log in now"
if errorlevel 2 exit /b 0
echo   Chrome opens. Log in with the mobile number and OTP and wait for the BuyLead list.
echo   Then come back to THIS window, press Enter, then type q and press Enter.
set "ARGS=--recon"
if /i not "%1"=="main" set "ARGS=--account %1 --recon"
"%PY%" main.py %ARGS%
exit /b 0

:no_python
echo.
echo   Python was not found. Install Python 3.11 from python.org
echo   (tick "Add python.exe to PATH"), then run this setup again.
echo.
pause
exit /b 1

:packages_failed
echo.
echo   Installing the Python packages failed. Check the internet connection,
echo   then run this setup again.
echo.
pause
exit /b 1

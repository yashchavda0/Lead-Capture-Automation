@echo off
rem One click start for the whole system:
rem   - the settings page (UI):  streamlit run settings_app.py
rem   - one bot (worker) per line of config\workers.txt:
rem       main  ->  python main.py
rem       acc2  ->  python main.py --account acc2
rem Anything already running is not started twice.
title Starting IndiaMART bot...
cd /d "%~dp0"

rem 1. Settings page
call :settings_up
if errorlevel 1 (
    echo Starting the settings page...
    start "IndiaMART settings" "%~dp0tools\run_settings.bat"
) else (
    echo The settings page is already running.
)

rem 2. Bots, a few seconds apart so the Chrome windows do not open at the same moment
set "WORKERS=0"
if exist "%~dp0config\workers.txt" (
    for /f "usebackq eol=# tokens=1" %%A in ("%~dp0config\workers.txt") do call :start_bot %%A
) else (
    call :start_bot main
)
if "%WORKERS%"=="0" echo No bot listed in config\workers.txt.

rem 3. Open the settings page in the browser when it is ready (up to 60 s)
echo Waiting for the settings page...
for /l %%i in (1,1,60) do (
    call :settings_up
    if not errorlevel 1 goto :open
    call :wait 1
)
echo The settings page did not start. Look at the "IndiaMART settings page" window.
pause
exit /b 1

:open
start "" http://localhost:8501
echo Done. This window closes by itself.
call :wait 5
exit /b 0

:start_bot
set /a WORKERS+=1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\bot_running.ps1" -Account %1
if errorlevel 1 (
    echo Bot %1 is already running. Not starting it again.
    exit /b 0
)
echo Starting bot %1...
start "IndiaMART bot %1" "%~dp0tools\run_bot.bat" %1
call :wait 5
exit /b 0

:settings_up
netstat -ano | findstr /r /c:":8501 .*LISTENING" >nul
exit /b %errorlevel%

:wait
rem Waits %1 seconds (ping works in every window, timeout does not)
set /a WAIT_N=%1+1
ping -n %WAIT_N% 127.0.0.1 >nul
exit /b 0

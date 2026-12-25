@echo off
title IndiaMART settings page - keep this window open
cd /d "%~dp0.."
call "%~dp0env.bat"
if errorlevel 1 goto :end
"%PY%" -m streamlit run settings_app.py --server.headless true --browser.gatherUsageStats false
echo.
echo The settings page has stopped. You can close this window.
:end
pause

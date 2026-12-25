@echo off
rem Runs one bot (worker). Argument: account name, "main" if left out.
set "ACCOUNT=%~1"
if "%ACCOUNT%"=="" set "ACCOUNT=main"
title IndiaMART bot %ACCOUNT% - keep this window open. Ctrl+C here stops this bot.
cd /d "%~dp0.."
call "%~dp0env.bat"
if errorlevel 1 goto :end
set "ARGS="
if /i not "%ACCOUNT%"=="main" set "ARGS=--account %ACCOUNT%"
"%PY%" main.py %ARGS%
echo.
echo Bot %ACCOUNT% has stopped. You can close this window.
:end
pause

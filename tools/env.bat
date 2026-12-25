@echo off
rem Finds the Python that runs the bot and sets PY. Exit code 1 if none.
rem Used by run_bot.bat and run_settings.bat.
set "PY="

rem 1. The Python chosen by "Setup (one time).bat" (config\python_path.txt)
set "PYFILE=%~dp0..\config\python_path.txt"
if exist "%PYFILE%" set /p PY=<"%PYFILE%"
if defined PY if exist "%PY%" exit /b 0
set "PY="

rem 2. Conda env "mybot_nlu", if this PC uses conda
set "ACT="
for %%D in ("%USERPROFILE%\miniconda3" "%USERPROFILE%\anaconda3" "%LOCALAPPDATA%\miniconda3" "%ProgramData%\miniconda3" "%ProgramData%\anaconda3") do (
    if not defined ACT if exist "%%~D\envs\mybot_nlu\python.exe" set "ACT=%%~D\Scripts\activate.bat"
)
if defined ACT call "%ACT%" mybot_nlu
if /i "%CONDA_DEFAULT_ENV%"=="mybot_nlu" (
    set "PY=python"
    exit /b 0
)

rem 3. Python on PATH that has the bot's packages
python -c "import playwright, yaml, streamlit" >nul 2>&1
if not errorlevel 1 (
    set "PY=python"
    exit /b 0
)
echo Python for the bot was not found.
echo Run "Setup (one time).bat" in the bot folder first.
exit /b 1

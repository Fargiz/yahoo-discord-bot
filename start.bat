@echo off
cd /d "%~dp0"
rem Installs what Yahoo needs: the first time, and again when an update needs something else
fc /b requirements.txt .venv\ready >nul 2>&1
if errorlevel 1 (
  if not exist .venv\Scripts\python.exe (python -m venv .venv || goto fail)
  .venv\Scripts\python -m pip install -q -r requirements.txt || goto fail
  copy /y requirements.txt .venv\ready >nul
)
.venv\Scripts\python main.py
pause
exit /b
:fail
echo Setup failed. Read the error above.
pause

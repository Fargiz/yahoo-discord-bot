@echo off
cd /d "%~dp0"
if not exist .venv\ready (
  python -m venv .venv || goto fail
  .venv\Scripts\python -m pip install -q -r requirements.txt || goto fail
  echo ok> .venv\ready
)
.venv\Scripts\python main.py
pause
exit /b
:fail
echo Setup failed. Read the error above.
pause

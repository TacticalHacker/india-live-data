@echo off
rem Run the India Live Data pipeline with this folder's .venv, for example:
rem   run check
rem   run probe
rem   run probe air-quality
rem   run find udyam
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo No .venv in this folder yet. See README.md, "Setup on Windows".
  exit /b 1
)
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m pipeline %*
exit /b %ERRORLEVEL%

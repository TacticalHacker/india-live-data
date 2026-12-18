@echo off
rem Run the India Live Data pipeline with this folder's .venv, for example:
rem   run check
rem   run probe
rem   run probe air-quality
rem   run find udyam
setlocal
if "%~1"=="" goto usage
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo No .venv in this folder yet. See README.md, "Setup on Windows".
  exit /b 1
)
set PYTHONUTF8=1
".venv\Scripts\python.exe" -m pipeline %*
exit /b %ERRORLEVEL%

:usage
echo Usage: run ^<command^> [options]
echo.
echo Commands:
echo   check              see whether api.data.gov.in answers (no key needed)
echo   probe [feed]       measure every feed, or one: run probe air-quality
echo   find ^<words^>       search the data.gov.in catalogue: run find udyam
echo   export             save each feed's newest sample as CSV for Excel
echo.
echo Add -h after a command for its options, for example: run probe -h
echo Reports go to probe-output\^<run time^>\report.md
exit /b 0

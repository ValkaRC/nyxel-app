@echo off
cd /d "%~dp0"
echo Opening the program window. Nothing is downloaded, and no model is needed.
echo.
nyxel.exe ui
if errorlevel 1 (
  echo.
  echo Something went wrong. Copy the lines above and send them back.
  pause
)

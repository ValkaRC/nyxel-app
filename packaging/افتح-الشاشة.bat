@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo.
echo بتفتح شاشة البرنامج. مش بينزّل أي حاجة، ومش محتاج موديل.
echo.
nyxel.exe ui
if errorlevel 1 (
  echo.
  echo حصل خطأ. اكتب اللي فوق وبعتهولي.
  pause
)

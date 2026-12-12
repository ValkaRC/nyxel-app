@echo off
cd /d "%~dp0"
rem Nothing is downloaded here. The big model is an optional step in install.bat,
rem and it asks for the size before downloading a single megabyte.
if not exist models\*.gguf (
  echo The big model is not installed. The program works without it, with direct commands.
  echo To get it: run install.bat, and it asks with the size first.
  echo.
)
set /p TASK=Type your order then press Enter: 
nyxel.exe run "%TASK%"
echo.
pause

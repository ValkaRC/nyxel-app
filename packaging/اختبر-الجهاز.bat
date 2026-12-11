@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Checking this machine, about one minute...
nyxel.exe selftest
echo.
echo Send the zip file that was just created.
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Checking this machine. This takes a second.
nyxel.exe doctor
echo.
echo Copy what is above and send it back.
pause

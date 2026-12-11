@echo off
chcp 65001 >nul
title فحص aphone
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0probe.ps1"
echo.
echo لو ظهر ملف zip على سطح المكتب ابعتة.
pause

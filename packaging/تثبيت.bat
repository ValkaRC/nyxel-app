@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ده تنزيل اختياري: الموديل الكبير اللي بيفهم الكلام العادي.
echo البرنامج شغال من غيره. هيسألك بالحجم قبل ما ينزّل أي حاجة.
echo.
nyxel.exe install
echo.
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem لا بينزّل حاجة لوحده. الموديل الكبير خطوة اختيارية في تثبيت.bat،
rem وهناك بيسأل بالحجم قبل ما ينزّل أي ميجا.
if not exist models\*.gguf (
  echo الموديل الكبير مش موجود. البرنامج شغال من غيره بالأوامر المباشرة.
  echo لو عايز الموديل: شغّل تثبيت.bat، وهيسألك بالحجم الأول.
  echo.
)
set /p TASK=Type your order in Arabic then press Enter: 
nyxel.exe run "%TASK%"
echo.
pause

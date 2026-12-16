@echo off
cd /d "%~dp0"
title streamdropminer
echo streamdropminer baslatiliyor...
python main.py %*
if errorlevel 1 (
    echo.
    echo Program bir hata ile kapandi. Python ve paketlerin yuklu oldugundan emin olun:
    echo   pip install -r requirements.txt
    pause
)

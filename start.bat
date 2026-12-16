@echo off
cd /d "%~dp0"
title StreamDropMiner
echo StreamDropMiner baslatiliyor...
python main.py %*
if errorlevel 1 (
    echo.
    echo Program bir hata ile kapandi. Python ve paketlerin yuklu oldugundan emin olun:
    echo   pip install -r requirements.txt
    pause
)

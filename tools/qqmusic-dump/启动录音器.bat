@echo off
chcp 65001 >nul
title QQ Music Recorder

set "HERE=%~dp0"
set "PY=D:\Python\pythonw.exe"

if not exist "%PY%" (
    echo [ERROR] pythonw.exe not found at D:\Python\pythonw.exe
    echo   Install Python 3.13 to D:\Python, or edit PY path in this bat.
    pause
    exit /b 1
)

start "" "%PY%" "%HERE%qqmusic-recorder.py"
exit /b 0

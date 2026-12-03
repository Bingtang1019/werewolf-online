@echo off
chcp 65001 >nul
title QQ音乐录音器（Python 直跑模式）
cd /d "%~dp0"

rem ============================================================
rem  启动器：用 D:\Python 的 pythonw 直接运行 GUI（无控制台）
rem  为什么用这个而不是 exe：PyInstaller 打包的 exe 里 frida
rem  无法创建临时注入目录（Permission denied）——python 直跑正常
rem ============================================================

set PY=D:\Python\pythonw.exe
if not exist "%PY%" set PY=pythonw

if not exist "%PY%" (
    echo [错误] 找不到 pythonw.exe（D:\Python\pythonw.exe）
    echo 请安装 Python 3.13 到 D:\Python，或修改本 bat 里的 PY 路径
    pause
    exit /b 1
)

start "" "%PY%" "%~dp0qqmusic-recorder.py"
exit /b 0

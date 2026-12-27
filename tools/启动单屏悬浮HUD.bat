@echo off
setlocal
cd /d "%~dp0"

:: Request Administrator privileges automatically so global hotkeys work while Petit Planet (HoYoPlay) is focused
net session >nul 2>&1
if %errorLevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

chcp 65001 >nul
title 星布谷地 · 单屏施工悬浮 HUD 启动器

where pythonw >nul 2>&1
if %errorLevel% equ 0 (
    start "" pythonw "%~dp0hexia_overlay_hud.py"
    exit /b
)

where python >nul 2>&1
if %errorLevel% equ 0 (
    python "%~dp0hexia_overlay_hud.py"
    exit /b
)

where py >nul 2>&1
if %errorLevel% equ 0 (
    py "%~dp0hexia_overlay_hud.py"
    exit /b
)

echo [提示] 未检测到本地 Python 环境。
echo 您可以直接双击打开上级目录的 hud.html 使用零安装「浏览器置顶画中画 HUD + 媒体键盲操」，
echo 或从 https://www.python.org/downloads/ 安装 Python (勾选 Add Python to PATH) 后重试。
pause

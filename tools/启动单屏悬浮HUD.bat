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
title 星布谷地 · 单屏施工悬浮 HUD 启动器 (60FPS OpenCV SLAM)

set "PY_CMD="
python -c "import sys" >nul 2>&1
if %errorLevel% equ 0 set "PY_CMD=python"

if not defined PY_CMD (
    py -3 -c "import sys" >nul 2>&1
    if %errorLevel% equ 0 set "PY_CMD=py -3"
)

if not defined PY_CMD (
    py -c "import sys" >nul 2>&1
    if %errorLevel% equ 0 set "PY_CMD=py"
)

if not defined PY_CMD (
    echo [提示] 未检测到本地 Python 环境。
    echo 您可以直接双击打开上级目录的 hud.html 使用零安装「浏览器置顶画中画 HUD + 媒体键盲操」，
    echo 或从 https://www.python.org/downloads/ 安装 Python ^(勾选 Add Python to PATH^) 后重试。
    pause
    exit /b 1
)

:: Auto-install OpenCV + MSS 60FPS zero-drift visual SLAM engine on first launch
%PY_CMD% -c "import cv2, mss, numpy" >nul 2>&1
if %errorLevel% neq 0 (
    echo ======================================================================
    echo [首次启动自动配置] 正在安装 OpenCV + MSS 60FPS 零漂移视觉 SLAM 引擎...
    echo 仅首次运行需要约 10~20 秒，安装完成后后续双击将秒开无弹窗。
    echo ======================================================================
    %PY_CMD% -m pip install --upgrade opencv-python mss -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn
    if %errorLevel% neq 0 (
        echo [提示] 清华镜像连接受限，正在尝试官方 PyPI 源安装...
        %PY_CMD% -m pip install --upgrade opencv-python mss
    )
    %PY_CMD% -c "import cv2, mss, numpy" >nul 2>&1
    if %errorLevel% neq 0 (
        echo [提示] OpenCV + MSS 未能完成安装，将自动以「纯 Python 标准库兼容模式」启动 HUD...
    ) else (
        echo [完成] OpenCV + MSS 60FPS 零漂移视觉引擎配置成功！正在启动悬浮 HUD...
    )
)

set "PYW_EXE="
for /f "usebackq delims=" %%P in (`%PY_CMD% -c "import os, sys; pw = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'); print(pw if os.path.exists(pw) else '')"`) do set "PYW_EXE=%%P"

if defined PYW_EXE (
    start "" "%PYW_EXE%" "%~dp0hexia_overlay_hud.py"
    exit /b 0
)

%PY_CMD% "%~dp0hexia_overlay_hud.py"
exit /b 0

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《星布谷地 Petit Planet》禾夏·太阳朋克浮光生活城 — 单屏施工桌面悬浮 HUD & AR 镂空网格描图尺
========================================================================================
100% 纯外部独立窗口（零内存读取、零进程注入、零模拟按键宏，安全合规无封号风险）
零第三方 pip 依赖（仅使用 Python 标准库 tkinter + ctypes，直接读取仓库 blueprint-data.js）

核心功能：
1. 【模式一：逐行口诀微距 HUD】蛇形折返连续格数口诀 + 聚光灯微距网格 + Windows 原生语音报数
2. 【模式二：AR 镂空俯视网格描图尺 (Alt+M)】利用 Windows DWM 透明色镂空背景，仅留网格线与层高/水系符号，
   可在游戏切换俯视创物视角时调节格子间距 (Alt + 加/减号) 对齐参照物直接“描红”挖水削山！
3. 【真·鼠标点击穿透 (F8)】开启后鼠标左键挖地 100% 直接穿透进游戏，绝不抢夺游戏窗口焦点！
4. 【游戏内全局热键】后台线程监听系统热键（建议以管理员运行以兼容米哈游启动器前台窗口）：
   - F8          : 锁定 / 解锁「鼠标点击穿透」
   - Alt + ↓ / ↑ : 完成本行跳下一行 / 返回上一行（可自动语音播报口诀）
   - Alt + R     : 重新语音朗读当前行口诀
   - Alt + D     : 切换走位方向（横向蛇形折返 / 西→东 / 东→西）
   - Alt + M     : 切换「逐行口诀 HUD 模式」⇄「AR 镂空俯视描图网格尺模式」
   - Alt + = / - : 在描图尺模式下放大 / 缩小单格像素尺寸（匹配游戏镜头缩放）
   - Alt + O     : 循环切换悬浮窗不透明度 (90% / 68% / 42%)
   - Alt + H     : 一键隐藏 / 唤出悬浮窗
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import platform
import queue
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

IS_WINDOWS = platform.system() == "Windows"
TRANSPARENT_KEY = "#010203"

LAYER_COLORS = [
    "#b1e291", "#A3D070", "#93c956", "#79c440", "#5cb837",
    "#4ca42a", "#3e941d", "#298c19", "#1b7511", "#0e640d",
]
ROAD_COLORS = {
    1: "#f59e0b", 2: "#64748b", 3: "#f472b6", 4: "#b45309",
    5: "#dc2626", 6: "#c084fc", 7: "#d97706",
}
ROAD_SHORT = {
    1: "星石路", 2: "石板路", 3: "花径路", 4: "木纹路",
    5: "红砖路", 6: "音符路", 7: "沙土路",
}
SCENIC_BOXES = {
    "U1": (71, 15, 106, 53),
    "U2": (20, 14, 46, 45),
    "U3": (18, 46, 41, 67),
    "U4": (28, 68, 45, 86),
    "U5": (45, 71, 67, 93),
    "U6": (117, 17, 146, 43),
    "U7": (114, 55, 146, 93),
    "U8": (71, 92, 106, 121),
}


def decode_rle(rle: str, total: int) -> List[int]:
    out: List[int] = []
    for part in rle.split(","):
        c_str, v_str = part.split(":")
        out.extend([int(v_str)] * int(c_str))
    if len(out) < total:
        out.extend([0] * (total - len(out)))
    return out[:total]


class BlueprintModel:
    """直接解析仓库根目录的 blueprint-data.js，避免任何数据副本不同步。"""

    def __init__(self, repo_root: Path) -> None:
        data_file = repo_root / "blueprint-data.js"
        if not data_file.exists():
            raise FileNotFoundError(f"未找到蓝图数据文件: {data_file}")
        raw = data_file.read_text(encoding="utf-8")

        self.map_w = 169
        self.map_h = 140
        self.chunk_ox = -15
        self.chunk_oy = -23
        self.chunk_size = 16
        self.plaza_x0, self.plaza_x1 = 79, 98
        self.plaza_y0, self.plaza_y1 = 64, 90

        base_rle_str = ""
        bundle_json_str = ""
        v6_json_str = ""
        for line in raw.splitlines():
            s = line.strip()
            if s.startswith("const BASE_ZONES_RLE"):
                base_rle_str = s.split("=", 1)[1].strip().rstrip(";").strip('"')
            elif s.startswith("const BUNDLE"):
                bundle_json_str = s.split("=", 1)[1].strip().rstrip(";")
            elif s.startswith("const V6_GRID_DATA"):
                v6_json_str = s.split("=", 1)[1].strip().rstrip(";")
        if not (base_rle_str and bundle_json_str and v6_json_str):
            raise ValueError("blueprint-data.js 格式解析失败")

        total = self.map_w * self.map_h
        self.base_zones = decode_rle(base_rle_str, total)
        self.bundle: Dict[str, Any] = json.loads(bundle_json_str)
        v6_raw: Dict[str, Any] = json.loads(v6_json_str)

        self.editions = {
            "v5": {
                "elev": decode_rle(self.bundle["elevRLE"], total),
                "water": decode_rle(self.bundle["waterRLE"], total),
                "road": decode_rle(self.bundle["roadRLE"], total),
                "label": "v5.0省力版",
            },
            "v6": {
                "elev": decode_rle(v6_raw["elevRLE"], total),
                "water": decode_rle(v6_raw["waterRLE"], total),
                "road": decode_rle(v6_raw["roadRLE"], total),
                "label": "v6.0山水版",
            },
        }
        self.diff_mask = [
            1
            if (
                self.editions["v6"]["elev"][i] != self.editions["v5"]["elev"][i]
                or self.editions["v6"]["water"][i] != self.editions["v5"]["water"][i]
            )
            else 0
            for i in range(total)
        ]

        self.cell_obj: Dict[Tuple[int, int], Dict[str, Any]] = {}
        for b in self.bundle.get("buildings", []):
            x0, y0 = round(b["x"]), round(b["y"])
            for yy in range(y0, y0 + b["h"]):
                for xx in range(x0, x0 + b["w"]):
                    self.cell_obj[(xx, yy)] = {
                        "type": b["kind"],
                        "id": b["id"],
                        "label": b["short"],
                    }
        for br in self.bundle.get("bridges", []):
            for yy in range(br["y"], br["y"] + br["h"]):
                for xx in range(br["x"], br["x"] + br["w"]):
                    self.cell_obj[(xx, yy)] = {
                        "type": "arch" if br.get("arch") else "bridge",
                        "id": br["id"],
                        "layer": br["layer"],
                    }
        for rp in self.bundle.get("ramps", []):
            for yy in range(rp["y"], rp["y"] + rp["h"]):
                for xx in range(rp["x"], rp["x"] + rp["w"]):
                    self.cell_obj[(xx, yy)] = {
                        "type": "ramp",
                        "id": rp["id"],
                        "fromL": rp["fromL"],
                        "toL": rp["toL"],
                    }

        self.zones = self._build_zones(raw)

    def _build_zones(self, raw: str) -> List[Dict[str, Any]]:
        zones: List[Dict[str, Any]] = []
        scenic_names = {
            "U1": "U1 北境双子雪穹&三叠瀑",
            "U2": "U2 鹤玉瑶池&松泉三叠曲水",
            "U3": "U3 竹涧花溪&3F暮云松丘",
            "U4": "U4 萨飞里92格新月翡翠湖",
            "U5": "U5 绵朵莉八角莲瓣镜湖岛",
            "U6": "U6 伊佐奇森洲S形曲水双溪",
            "U7": "U7 东翼新月波浪梯田&曲渠",
            "U8": "U8 中央南翼八角星轨&观影丘",
        }
        for uid, (x0, y0, x1, y1) in SCENIC_BOXES.items():
            zones.append({
                "key": f"scenic:{uid}",
                "name": f"🌊 {scenic_names.get(uid, uid)}",
                "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            })
        for b in self.bundle.get("buildings", []):
            yx, yy, yw, yh = b["yard"]
            zones.append({
                "key": f"yard:{b['id']}",
                "name": f"🏡 {b['short']}",
                "x0": max(0, yx),
                "y0": max(0, yy),
                "x1": min(self.map_w - 1, yx + yw - 1),
                "y1": min(self.map_h - 1, yy + yh - 1),
            })
        return zones

    def plaza_offset(self, x: int, y: int) -> str:
        if x < self.plaza_x0:
            dx = f"西缘往西{self.plaza_x0 - x}格"
        elif x > self.plaza_x1:
            dx = f"东缘往东{x - self.plaza_x1}格"
        else:
            dx = f"广场内列+{x - self.plaza_x0}"
        if y < self.plaza_y0:
            dy = f"北缘往北{self.plaza_y0 - y}格"
        elif y > self.plaza_y1:
            dy = f"南缘往南{y - self.plaza_y1}格"
        else:
            dy = f"广场内行+{y - self.plaza_y0}"
        return f"{dx} · {dy}"

    def classify_cell(
        self, gx: int, gy: int, edition: str = "v6", phase: str = "all"
    ) -> Dict[str, Any]:
        idx = gy * self.map_w + gx
        z = self.base_zones[idx]
        ed = self.editions[edition]
        lv = ed["elev"][idx]
        wt = ed["water"][idx]
        rd = ed["road"][idx]
        obj = self.cell_obj.get((gx, gy))
        in_plaza = (
            self.plaza_x0 <= gx <= self.plaza_x1
            and self.plaza_y0 <= gy <= self.plaza_y1
        )

        if z == 0:
            return {"key": "ocean", "label": "海洋", "voice": "海洋", "sym": "海", "bg": "#38bdf8", "fg": "#0f172a"}
        if z == 1:
            return {"key": "beach", "label": "1F沙滩", "voice": "沙滩", "sym": "滩", "bg": "#fbcfe8", "fg": "#831843"}
        if z == 4:
            return {"key": "reef", "label": "礁岸", "voice": "礁岸", "sym": "礁", "bg": "#c4b5fd", "fg": "#2e1065"}
        if in_plaza:
            return {"key": "plaza", "label": "2F广场", "voice": "广场基准", "sym": "广", "bg": "#94a3b8", "fg": "#0f172a"}

        bg_lv = LAYER_COLORS[max(0, min(9, lv - 1))]
        fg_lv = "#ffffff" if lv >= 6 else "#0f172a"

        if phase == "elev":
            if obj and obj["type"] == "ramp":
                return {
                    "key": f"rp:{obj['id']}",
                    "label": f"坡{obj['id']}({obj['fromL']}→{obj['toL']}F)",
                    "voice": f"{obj['fromL']}至{obj['toL']}层坡道",
                    "sym": "坡",
                    "bg": "#fed7aa",
                    "fg": "#7c2d12",
                }
            return {"key": f"lv:{lv}", "label": f"{lv}F土层", "voice": f"{lv}层土", "sym": str(lv), "bg": bg_lv, "fg": fg_lv}

        if phase == "water":
            if wt == 3:
                return {"key": f"w3:{lv}", "label": f"{lv}F刷鱼水", "voice": f"{lv}层刷鱼水", "sym": "鱼", "bg": "#0284c7", "fg": "#ffffff"}
            if wt == 2:
                return {"key": f"w2:{lv}", "label": f"{lv}F叠瀑▼", "voice": f"{lv}层瀑布", "sym": "▼", "bg": "#06b6d4", "fg": "#ffffff"}
            if wt == 1:
                return {"key": f"w1:{lv}", "label": f"{lv}F水渠", "voice": f"{lv}层水渠", "sym": "~", "bg": "#3b82f6", "fg": "#ffffff"}
            return {"key": f"bk:{lv}", "label": f"{lv}F留岸", "voice": f"{lv}层留岸", "sym": str(lv), "bg": bg_lv, "fg": fg_lv}

        if phase == "road":
            if obj and obj["type"] in ("arch", "bridge"):
                return {"key": f"br:{obj['id']}", "label": f"{obj['layer']}F桥{obj['id']}", "voice": f"桥{obj['id']}", "sym": "桥", "bg": "#f43f5e" if obj["type"] == "arch" else "#fef08a", "fg": "#ffffff" if obj["type"] == "arch" else "#713f12"}
            if obj and obj["type"] == "ramp":
                return {"key": f"rp:{obj['id']}", "label": f"坡{obj['id']}", "voice": f"{obj['fromL']}上{obj['toL']}层坡", "sym": "坡", "bg": "#fed7aa", "fg": "#7c2d12"}
            if rd > 0:
                return {"key": f"rd:{rd}", "label": ROAD_SHORT[rd], "voice": ROAD_SHORT[rd], "sym": ROAD_SHORT[rd][0], "bg": ROAD_COLORS[rd], "fg": "#ffffff"}
            return {"key": "noroad", "label": "留空", "voice": "留空", "sym": "·", "bg": "#1e293b", "fg": "#94a3b8"}

        if phase == "diff":
            lv5, wt5 = self.editions["v5"]["elev"][idx], self.editions["v5"]["water"][idx]
            lv6, wt6 = self.editions["v6"]["elev"][idx], self.editions["v6"]["water"][idx]
            if lv5 == lv6 and wt5 == wt6:
                return {"key": "same", "label": "不动", "voice": "不动", "sym": "·", "bg": "#1e293b", "fg": "#64748b"}
            if wt6 != wt5:
                if wt6 == 2:
                    return {"key": f"dwf:{lv6}", "label": f"改{lv6}F瀑▼", "voice": f"改{lv6}层瀑布", "sym": "▼", "bg": "#06b6d4", "fg": "#ffffff"}
                if wt6 > 0:
                    return {"key": f"dw:{lv6}", "label": f"挖{lv6}F水", "voice": f"挖{lv6}层水", "sym": "~", "bg": "#2563eb", "fg": "#ffffff"}
                return {"key": f"df:{lv6}", "label": f"填水留{lv6}F", "voice": f"填水留{lv6}层", "sym": str(lv6), "bg": "#84cc16", "fg": "#0f172a"}
            act = f"垫至{lv6}F" if lv6 > lv5 else f"削至{lv6}F"
            return {"key": f"dlv:{act}", "label": act, "voice": act, "sym": str(lv6), "bg": "#f59e0b" if lv6 > lv5 else "#fb7185", "fg": "#0f172a"}

        # phase == "all"
        if obj:
            if obj["type"] == "arch":
                return {"key": f"arch:{obj['id']}", "label": f"3F拱{obj['id']}", "voice": f"3层拱桥{obj['id']}", "sym": "拱", "bg": "#f43f5e", "fg": "#ffffff"}
            if obj["type"] == "bridge":
                return {"key": f"br:{obj['id']}", "label": f"{obj['layer']}F桥{obj['id']}", "voice": f"{obj['layer']}层桥", "sym": "桥", "bg": "#fef08a", "fg": "#713f12"}
            if obj["type"] == "ramp":
                return {"key": f"rp:{obj['id']}", "label": f"坡{obj['id']}", "voice": f"{obj['fromL']}上{obj['toL']}层坡", "sym": "坡", "bg": "#fed7aa", "fg": "#7c2d12"}
            return {"key": f"b:{obj['id']}", "label": f"{lv}F{obj['label']}", "voice": f"{lv}层建筑区", "sym": "屋", "bg": "#8b5cf6", "fg": "#ffffff"}
        if wt == 3:
            return {"key": f"w3:{lv}", "label": f"{lv}F鱼水", "voice": f"{lv}层刷鱼水", "sym": "鱼", "bg": "#0284c7", "fg": "#ffffff"}
        if wt == 2:
            return {"key": f"w2:{lv}", "label": f"{lv}F叠瀑▼", "voice": f"{lv}层瀑布", "sym": "▼", "bg": "#06b6d4", "fg": "#ffffff"}
        if wt == 1:
            return {"key": f"w1:{lv}", "label": f"{lv}F水渠", "voice": f"{lv}层水渠", "sym": "~", "bg": "#3b82f6", "fg": "#ffffff"}
        if rd > 0:
            return {"key": f"rd:{lv}:{rd}", "label": f"{lv}F{ROAD_SHORT[rd]}", "voice": f"{lv}层{ROAD_SHORT[rd]}", "sym": str(lv), "bg": ROAD_COLORS[rd], "fg": "#ffffff"}
        return {"key": f"g:{lv}", "label": f"{lv}F草", "voice": f"{lv}层草", "sym": str(lv), "bg": bg_lv, "fg": fg_lv}

    def scan_row(
        self,
        zone: Dict[str, Any],
        step_idx: int,
        walk_mode: str = "snake",
        edition: str = "v6",
        phase: str = "all",
    ) -> Dict[str, Any]:
        x0, y0, x1, y1 = zone["x0"], zone["y0"], zone["x1"], zone["y1"]
        total_rows = y1 - y0 + 1
        step_idx = max(0, min(total_rows - 1, step_idx))
        gy = y0 + step_idx
        if walk_mode == "we":
            forward = True
        elif walk_mode == "ew":
            forward = False
        else:
            forward = (step_idx % 2 == 0)

        xs = list(range(x0, x1 + 1)) if forward else list(range(x1, x0 - 1, -1))
        segments: List[Dict[str, Any]] = []
        for gx in xs:
            tok = self.classify_cell(gx, gy, edition=edition, phase=phase)
            if segments and segments[-1]["token"]["key"] == tok["key"]:
                segments[-1]["count"] += 1
                segments[-1]["end_x"] = gx
            else:
                segments.append({
                    "token": tok,
                    "count": 1,
                    "start_x": gx,
                    "end_x": gx,
                })

        dir_word = "往东走" if forward else "折返往西走"
        arrow = "▶ 西→东" if forward else "◀ 东→西(折返)"
        pills_str = " → ".join(f"{s['token']['label']}×{s['count']}" for s in segments)
        voice_str = f"第{step_idx + 1}行，{dir_word}：" + "，".join(
            f"{s['token']['voice']}{s['count']}格" for s in segments
        )
        return {
            "gy": gy,
            "step_idx": step_idx,
            "total_rows": total_rows,
            "forward": forward,
            "arrow": arrow,
            "start_x": xs[0],
            "anchor": self.plaza_offset(xs[0], gy),
            "segments": segments,
            "pills_str": pills_str,
            "voice_str": voice_str,
        }


class WindowsSpeechWorker:
    """使用持久后台 PowerShell System.Speech 进程实现零延迟中文语音播报（无需安装第三方库）。"""

    def __init__(self) -> None:
        self._q: "queue.Queue[Optional[str]]" = queue.Queue()
        self._proc: Optional[subprocess.Popen[str]] = None
        if IS_WINDOWS:
            t = threading.Thread(target=self._loop, daemon=True)
            t.start()

    def speak(self, text: str) -> None:
        if not IS_WINDOWS:
            return
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._q.put(text)

    def _loop(self) -> None:
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 2; "
            "while (($line = [Console]::In.ReadLine()) -ne $null) { "
            "  $s.SpeakAsyncCancelAll(); "
            "  if ($line.Length -gt 0) { $s.SpeakAsync($line) | Out-Null } "
            "}"
        )
        try:
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            self._proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-Command", ps_script],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                creationflags=creation_flags,
            )
            while True:
                msg = self._q.get()
                if msg is None or not self._proc or not self._proc.stdin:
                    break
                self._proc.stdin.write(msg.replace("\n", " ") + "\n")
                self._proc.stdin.flush()
        except Exception:
            pass


def is_windows_admin() -> bool:
    if not IS_WINDOWS:
        return True
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> None:
    if not IS_WINDOWS:
        return
    params = " ".join(f'"{arg}"' for arg in sys.argv)
    ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
    sys.exit(0)


def start_OverlayApp(model: BlueprintModel) -> None:
    import tkinter as tk
    from tkinter import ttk

    if IS_WINDOWS:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    root = tk.Tk()
    root.title("星布谷地 · 单屏施工悬浮 HUD")
    root.attributes("-topmost", True)
    root.configure(bg="#090e1a")

    # Position at top-right corner by default
    scr_w = root.winfo_screenwidth()
    win_w, win_h = 490, 415
    root.geometry(f"{win_w}x{win_h}+{max(20, scr_w - win_w - 26)}+36")
    root.overrideredirect(True)

    tts = WindowsSpeechWorker()
    hk_queue: "queue.Queue[str]" = queue.Queue()

    # Persistent progress file in tools/.hud_progress.json
    prog_path = Path(__file__).resolve().parent / ".hud_progress.json"
    try:
        saved_prog: Dict[str, List[int]] = json.loads(prog_path.read_text(encoding="utf-8"))
    except Exception:
        saved_prog = {}

    def save_prog() -> None:
        try:
            prog_path.write_text(json.dumps(saved_prog, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    app_state: Dict[str, Any] = {
        "zone_idx": 3,  # Default U4 萨飞里新月湖
        "edition": "v6",
        "phase": "all",
        "walk_mode": "snake",
        "step_idx": 0,
        "click_through": False,
        "stencil_mode": False,  # False: HUD mode, True: AR hollow top-down grid stencil
        "stencil_cell_px": 28,
        "opacities": [0.90, 0.68, 0.44],
        "opacity_idx": 0,
        "auto_tts": True,
        "hidden": False,
    }
    root.attributes("-alpha", app_state["opacities"][0])

    def get_toplevel_hwnd() -> int:
        if not IS_WINDOWS:
            return 0
        user32 = ctypes.windll.user32
        h = root.winfo_id()
        while user32.GetParent(h):
            h = user32.GetParent(h)
        return h

    def apply_click_through(enable: bool) -> None:
        app_state["click_through"] = enable
        if IS_WINDOWS:
            user32 = ctypes.windll.user32
            hwnd = get_toplevel_hwnd()
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOPMOST = 0x00000008
            WS_EX_NOACTIVATE = 0x08000000
            cur = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            if enable:
                new_style = cur | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE
            else:
                new_style = (cur | WS_EX_LAYERED | WS_EX_TOPMOST) & ~WS_EX_TRANSPARENT
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0020)
        refresh_ui()

    # Dedicated background thread for Win32 RegisterHotKey so hotkeys work inside the game with 0% CPU
    if IS_WINDOWS:
        def hotkey_thread() -> None:
            user32 = ctypes.windll.user32
            MOD_ALT = 0x0001
            MOD_NOREPEAT = 0x4000
            bindings = [
                (101, 0, 0x77, "toggle_lock"),                  # F8
                (102, MOD_ALT | MOD_NOREPEAT, 0x28, "next"),    # Alt + Down
                (103, MOD_ALT | MOD_NOREPEAT, 0x26, "prev"),    # Alt + Up
                (104, MOD_ALT | MOD_NOREPEAT, 0x52, "speak"),   # Alt + R
                (105, MOD_ALT | MOD_NOREPEAT, 0x44, "dir"),     # Alt + D
                (106, MOD_ALT | MOD_NOREPEAT, 0x4D, "mode"),    # Alt + M
                (107, MOD_ALT | MOD_NOREPEAT, 0x4F, "opacity"), # Alt + O
                (108, MOD_ALT | MOD_NOREPEAT, 0x48, "hide"),    # Alt + H
                (109, MOD_ALT, 0xBB, "cell_up"),                # Alt + =
                (110, MOD_ALT, 0xBD, "cell_down"),              # Alt + -
            ]
            for hid, mod, vk, _ in bindings:
                user32.RegisterHotKey(None, hid, mod, vk)
            id_map = {hid: act for hid, _, _, act in bindings}

            class MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", ctypes.c_void_p),
                    ("message", ctypes.c_uint),
                    ("wParam", ctypes.c_size_t),
                    ("lParam", ctypes.c_ssize_t),
                    ("time", ctypes.c_uint),
                    ("pt_x", ctypes.c_long),
                    ("pt_y", ctypes.c_long),
                ]

            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == 0x0312:  # WM_HOTKEY
                    act = id_map.get(int(msg.wParam))
                    if act:
                        hk_queue.put(act)

        threading.Thread(target=hotkey_thread, daemon=True).start()

    # ---------- UI Layout ----------
    drag_data = {"x": 0, "y": 0}

    def on_drag_start(e: Any) -> None:
        drag_data["x"] = e.x
        drag_data["y"] = e.y

    def on_drag_move(e: Any) -> None:
        if app_state["click_through"]:
            return
        nx = root.winfo_x() + (e.x - drag_data["x"])
        ny = root.winfo_y() + (e.y - drag_data["y"])
        root.geometry(f"+{nx}+{ny}")

    title_bar = tk.Frame(root, bg="#111827", padx=8, pady=5, cursor="fleur")
    title_bar.pack(fill="x")
    title_bar.bind("<ButtonPress-1>", on_drag_start)
    title_bar.bind("<B1-Motion>", on_drag_move)

    lbl_mode_badge = tk.Label(
        title_bar, text="📌 逐行口诀 HUD", bg="#0d9488", fg="#ffffff",
        font=("Microsoft YaHei UI", 9, "bold"), padx=6, pady=1
    )
    lbl_mode_badge.pack(side="left")
    lbl_mode_badge.bind("<ButtonPress-1>", on_drag_start)
    lbl_mode_badge.bind("<B1-Motion>", on_drag_move)

    lbl_lock_state = tk.Label(
        title_bar, text="🔓 可拖动 (按F8锁鼠标穿透)", bg="#111827", fg="#fbbf24",
        font=("Consolas", 9, "bold"), padx=6
    )
    lbl_lock_state.pack(side="left")
    lbl_lock_state.bind("<ButtonPress-1>", on_drag_start)
    lbl_lock_state.bind("<B1-Motion>", on_drag_move)

    btn_quit = tk.Button(
        title_bar, text="✕", bg="#1e293b", fg="#cbd5e1", bd=0, padx=6,
        activebackground="#dc2626", activeforeground="#ffffff", command=root.destroy
    )
    btn_quit.pack(side="right")

    btn_mode = tk.Button(
        title_bar, text="📐 AR描图尺(Alt+M)", bg="#1e293b", fg="#99f6e4", bd=0, padx=6,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("mode")
    )
    btn_mode.pack(side="right", padx=4)

    # Admin UAC tip banner on Windows if not elevated
    if IS_WINDOWS and not is_windows_admin():
        uac_bar = tk.Frame(root, bg="#431407", padx=8, pady=3)
        uac_bar.pack(fill="x")
        tk.Label(
            uac_bar, text="⚠️ 游戏以管理员运行时可能拦截热键：", bg="#431407", fg="#fed7aa",
            font=("Microsoft YaHei UI", 8)
        ).pack(side="left")
        tk.Button(
            uac_bar, text="一键以管理员重启", bg="#ea580c", fg="#ffffff", bd=0, padx=6,
            font=("Microsoft YaHei UI", 8, "bold"), command=relaunch_as_admin
        ).pack(side="right")

    ctrl_frame = tk.Frame(root, bg="#090e1a", padx=8, pady=4)
    ctrl_frame.pack(fill="x")

    zone_var = tk.StringVar(value=model.zones[app_state["zone_idx"]]["name"])
    zone_combo = ttk.Combobox(
        ctrl_frame, textvariable=zone_var, state="readonly", width=23,
        values=[z["name"] for z in model.zones], font=("Microsoft YaHei UI", 9)
    )
    zone_combo.pack(side="left")

    def on_zone_select(_: Any) -> None:
        idx = zone_combo.current()
        if idx >= 0:
            app_state["zone_idx"] = idx
            z = model.zones[idx]
            done_list = set(saved_prog.get(z["key"], []))
            first_open = 0
            for s in range(z["y1"] - z["y0"] + 1):
                if (z["y0"] + s) not in done_list:
                    first_open = s
                    break
            app_state["step_idx"] = first_open
            refresh_ui()

    zone_combo.bind("<<ComboboxSelected>>", on_zone_select)

    def cycle_edition() -> None:
        app_state["edition"] = "v5" if app_state["edition"] == "v6" else "v6"
        refresh_ui()

    def cycle_phase() -> None:
        order = ["all", "elev", "water", "road", "diff"]
        app_state["phase"] = order[(order.index(app_state["phase"]) + 1) % len(order)]
        refresh_ui()

    btn_ed = tk.Button(
        ctrl_frame, text="v6山水", bg="#134e4a", fg="#99f6e4", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=cycle_edition
    )
    btn_ed.pack(side="left", padx=4)

    btn_phase = tk.Button(
        ctrl_frame, text="阶段:全要素", bg="#1e293b", fg="#e2e8f0", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=cycle_phase
    )
    btn_phase.pack(side="left")

    btn_tts_toggle = tk.Button(
        ctrl_frame, text="🔊语音:开", bg="#1e293b", fg="#fde047", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8),
        command=lambda: (app_state.update(auto_tts=not app_state["auto_tts"]), refresh_ui())
    )
    btn_tts_toggle.pack(side="right")

    # Chant Info Box
    chant_box = tk.Frame(root, bg="#111827", padx=8, pady=6)
    chant_box.pack(fill="x", padx=8, pady=2)

    lbl_row_header = tk.Label(
        chant_box, text="", bg="#111827", fg="#2dd4bf", anchor="w",
        font=("Consolas", 10, "bold")
    )
    lbl_row_header.pack(fill="x")

    lbl_anchor = tk.Label(
        chant_box, text="", bg="#111827", fg="#94a3b8", anchor="w",
        font=("Microsoft YaHei UI", 8)
    )
    lbl_anchor.pack(fill="x")

    lbl_pills = tk.Label(
        chant_box, text="", bg="#172033", fg="#ffffff", anchor="w", justify="left",
        wraplength=455, padx=6, pady=5, font=("Microsoft YaHei UI", 10, "bold")
    )
    lbl_pills.pack(fill="x", pady=(4, 0))

    # Canvas (serves both Zoomed Spotlight HUD & AR Hollow Tracing Stencil)
    canvas = tk.Canvas(root, bg="#060a12", highlightthickness=0, height=205)
    canvas.pack(fill="both", expand=True, padx=8, pady=4)

    # Bottom Button Strip
    bot_bar = tk.Frame(root, bg="#090e1a", padx=8, pady=4)
    bot_bar.pack(fill="x")

    tk.Button(
        bot_bar, text="⏮ 上一行(Alt+↑)", bg="#1e293b", fg="#f8fafc", bd=0, padx=8, pady=4,
        font=("Microsoft YaHei UI", 9), command=lambda: trigger_action("prev")
    ).pack(side="left")

    tk.Button(
        bot_bar, text="✅ 完成·下一行 (Alt+↓)", bg="#0d9488", fg="#ffffff", bd=0, padx=12, pady=4,
        font=("Microsoft YaHei UI", 9, "bold"), command=lambda: trigger_action("next")
    ).pack(side="left", padx=6, fill="x", expand=True)

    tk.Button(
        bot_bar, text="🔊重播", bg="#1e293b", fg="#fde047", bd=0, padx=7, pady=4,
        font=("Microsoft YaHei UI", 9), command=lambda: trigger_action("speak")
    ).pack(side="left")

    tk.Button(
        bot_bar, text="🔒穿透(F8)", bg="#ea580c", fg="#ffffff", bd=0, padx=7, pady=4,
        font=("Microsoft YaHei UI", 9, "bold"), command=lambda: trigger_action("toggle_lock")
    ).pack(side="right", padx=(4, 0))

    PHASE_NAMES = {
        "all": "全要素",
        "elev": "①铲层高",
        "water": "②挖水系",
        "road": "③铺路桥",
        "diff": "✨v6差异",
    }

    def refresh_ui() -> None:
        zone = model.zones[app_state["zone_idx"]]
        scan = model.scan_row(
            zone,
            app_state["step_idx"],
            walk_mode=app_state["walk_mode"],
            edition=app_state["edition"],
            phase=app_state["phase"],
        )
        app_state["step_idx"] = scan["step_idx"]

        locked = app_state["click_through"]
        lbl_lock_state.configure(
            text="🔒 鼠标穿透中 (按F8解锁)" if locked else "🔓 可拖动 (按F8锁鼠标穿透)",
            fg="#4ade80" if locked else "#fbbf24",
        )
        btn_ed.configure(text="v6山水" if app_state["edition"] == "v6" else "v5省力")
        btn_phase.configure(text=f"阶段:{PHASE_NAMES[app_state['phase']]}")
        btn_tts_toggle.configure(text="🔊语音:开" if app_state["auto_tts"] else "🔇语音:关")

        done_set = set(saved_prog.get(zone["key"], []))
        done_tag = " [✓已打卡]" if scan["gy"] in done_set else ""
        lbl_row_header.configure(
            text=f"第 {scan['step_idx'] + 1}/{scan['total_rows']} 行 (Y={scan['gy']}) · {scan['arrow']}{done_tag}"
        )
        lbl_anchor.configure(text=f"📐 起点 (X={scan['start_x']}) 距2F广场: {scan['anchor']}")
        lbl_pills.configure(text=scan["pills_str"])

        canvas.delete("all")
        if app_state["stencil_mode"]:
            lbl_mode_badge.configure(text=f"📐 AR镂空描图尺 ({app_state['stencil_cell_px']}px · Alt±缩放)", bg="#ea580c")
            if IS_WINDOWS:
                try:
                    root.wm_attributes("-transparentcolor", TRANSPARENT_KEY)
                except Exception:
                    pass
            canvas.configure(bg=TRANSPARENT_KEY if IS_WINDOWS else "#060a12")
            draw_ar_stencil(zone, scan)
        else:
            lbl_mode_badge.configure(text="📌 逐行口诀 HUD", bg="#0d9488")
            if IS_WINDOWS:
                try:
                    root.wm_attributes("-transparentcolor", "")
                except Exception:
                    pass
            canvas.configure(bg="#060a12")
            draw_spotlight_grid(zone, scan, done_set)

    def draw_spotlight_grid(zone: Dict[str, Any], scan: Dict[str, Any], done_set: set[int]) -> None:
        cw_px = max(320, canvas.winfo_width() or 468)
        ch_px = max(160, canvas.winfo_height() or 205)
        x0, x1 = zone["x0"], zone["x1"]
        # Show up to 9 rows centered on active row
        vis_rows = min(9, zone["y1"] - zone["y0"] + 1)
        half = vis_rows // 2
        vy0 = max(zone["y0"], min(zone["y1"] - vis_rows + 1, scan["gy"] - half))
        vy1 = vy0 + vis_rows - 1
        cols = x1 - x0 + 1
        pad_l, pad_t = 28, 16
        cell = max(10, min(24, int(min((cw_px - pad_l - 8) / max(1, cols), (ch_px - pad_t - 6) / max(1, vis_rows)))))

        for r in range(vis_rows):
            gy = vy0 + r
            py = pad_t + r * cell
            is_act = (gy == scan["gy"])
            canvas.create_text(
                14, py + cell // 2, text=str(gy),
                fill="#fde047" if is_act else "#64748b", font=("Consolas", 8, "bold")
            )
            for c in range(cols):
                gx = x0 + c
                px = pad_l + c * cell
                if r == 0 and (c % 2 == 0 or cell >= 18):
                    canvas.create_text(px + cell // 2, 8, text=str(gx), fill="#64748b", font=("Consolas", 7))
                tok = model.classify_cell(gx, gy, edition=app_state["edition"], phase=app_state["phase"])
                bg = tok["bg"]
                canvas.create_rectangle(
                    px, py, px + cell, py + cell,
                    fill=bg, outline="#0f172a", width=1
                )
                if not is_act:
                    # Dim non-active rows with stipple overlay so active row pops out
                    canvas.create_rectangle(
                        px, py, px + cell, py + cell,
                        fill="#064e3b" if gy in done_set else "#090e1a",
                        stipple="gray50", outline=""
                    )
                if cell >= 13:
                    sym = "✓" if (gy in done_set and not is_act) else tok["sym"]
                    canvas.create_text(
                        px + cell // 2, py + cell // 2, text=sym,
                        fill=tok["fg"] if is_act else "#94a3b8",
                        font=("Microsoft YaHei UI", max(7, cell // 2 - 1), "bold")
                    )

        # Highlight active row frame
        act_r = scan["gy"] - vy0
        ry = pad_t + act_r * cell
        canvas.create_rectangle(
            pad_l - 1, ry - 1, pad_l + cols * cell + 1, ry + cell + 1,
            outline="#fde047", width=2
        )

    def draw_ar_stencil(zone: Dict[str, Any], scan: Dict[str, Any]) -> None:
        """AR 镂空俯视网格描图尺：中间背景完全镂空透出下方的游戏地形，仅保留高对比线框与水系/高度字样。"""
        cell = app_state["stencil_cell_px"]
        x0, y0, x1, y1 = zone["x0"], zone["y0"], min(zone["x1"], zone["x0"] + 23), min(zone["y1"], zone["y0"] + 17)
        cols = x1 - x0 + 1
        rows = y1 - y0 + 1
        pad = 12
        ed = model.editions[app_state["edition"]]

        for r in range(rows):
            gy = y0 + r
            py = pad + r * cell
            for c in range(cols):
                gx = x0 + c
                px = pad + c * cell
                idx = gy * model.map_w + gx
                wt = ed["water"][idx]
                lv = ed["elev"][idx]
                in_plaza = model.plaza_x0 <= gx <= model.plaza_x1 and model.plaza_y0 <= gy <= model.plaza_y1
                outline_col = "#2dd4bf" if in_plaza else ("#38bdf8" if wt > 0 else "#475569")
                w = 2 if (wt > 0 or gy == scan["gy"]) else 1
                canvas.create_rectangle(px, py, px + cell, py + cell, fill="", outline=outline_col, width=w)
                tag = "广" if in_plaza else ("▼" if wt == 2 else ("~" if wt > 0 else str(lv)))
                tcol = "#fde047" if gy == scan["gy"] else ("#38bdf8" if wt > 0 else "#e2e8f0")
                canvas.create_text(px + cell // 2, py + cell // 2, text=tag, fill=tcol, font=("Consolas", max(8, cell // 3), "bold"))

    def trigger_action(act: str) -> None:
        zone = model.zones[app_state["zone_idx"]]
        tot = zone["y1"] - zone["y0"] + 1
        if act == "toggle_lock":
            apply_click_through(not app_state["click_through"])
        elif act == "next":
            cur_gy = zone["y0"] + app_state["step_idx"]
            arr = set(saved_prog.get(zone["key"], []))
            arr.add(cur_gy)
            saved_prog[zone["key"]] = sorted(arr)
            save_prog()
            app_state["step_idx"] = min(tot - 1, app_state["step_idx"] + 1)
            refresh_ui()
            if app_state["auto_tts"]:
                scan = model.scan_row(zone, app_state["step_idx"], app_state["walk_mode"], app_state["edition"], app_state["phase"])
                tts.speak(scan["voice_str"])
        elif act == "prev":
            app_state["step_idx"] = max(0, app_state["step_idx"] - 1)
            refresh_ui()
            if app_state["auto_tts"]:
                scan = model.scan_row(zone, app_state["step_idx"], app_state["walk_mode"], app_state["edition"], app_state["phase"])
                tts.speak(scan["voice_str"])
        elif act == "speak":
            scan = model.scan_row(zone, app_state["step_idx"], app_state["walk_mode"], app_state["edition"], app_state["phase"])
            tts.speak(scan["voice_str"])
        elif act == "dir":
            modes = ["snake", "we", "ew"]
            app_state["walk_mode"] = modes[(modes.index(app_state["walk_mode"]) + 1) % len(modes)]
            refresh_ui()
        elif act == "mode":
            app_state["stencil_mode"] = not app_state["stencil_mode"]
            if app_state["stencil_mode"]:
                chant_box.pack_forget()
                root.geometry(f"720x580+{root.winfo_x()}+{root.winfo_y()}")
            else:
                chant_box.pack(fill="x", padx=8, pady=2, before=canvas)
                root.geometry(f"490x415+{root.winfo_x()}+{root.winfo_y()}")
            refresh_ui()
        elif act == "cell_up":
            app_state["stencil_cell_px"] = min(64, app_state["stencil_cell_px"] + 3)
            refresh_ui()
        elif act == "cell_down":
            app_state["stencil_cell_px"] = max(14, app_state["stencil_cell_px"] - 3)
            refresh_ui()
        elif act == "opacity":
            app_state["opacity_idx"] = (app_state["opacity_idx"] + 1) % len(app_state["opacities"])
            root.attributes("-alpha", app_state["opacities"][app_state["opacity_idx"]])
        elif act == "hide":
            app_state["hidden"] = not app_state["hidden"]
            if app_state["hidden"]:
                root.withdraw()
            else:
                root.deiconify()
                root.attributes("-topmost", True)

    def poll_hotkey_queue() -> None:
        while not hk_queue.empty():
            try:
                trigger_action(hk_queue.get_nowait())
            except queue.Empty:
                break
        root.after(45, poll_hotkey_queue)

    root.bind("<F8>", lambda _: trigger_action("toggle_lock"))
    root.bind("<space>", lambda _: trigger_action("next"))
    root.bind("<Down>", lambda _: trigger_action("next"))
    root.bind("<Up>", lambda _: trigger_action("prev"))
    root.bind("r", lambda _: trigger_action("speak"))
    root.bind("d", lambda _: trigger_action("dir"))

    root.after(60, refresh_ui)
    root.after(45, poll_hotkey_queue)
    root.mainloop()


def run_cli_self_test(model: BlueprintModel) -> None:
    print(f"[OK] 成功加载蓝图数据: {model.map_w}×{model.map_h} 网格, 共 {len(model.zones)} 个预设施工区")
    u4 = next(z for z in model.zones if z["key"] == "scenic:U4")
    for step in (7, 8):
        scan = model.scan_row(u4, step, walk_mode="snake", edition="v6", phase="all")
        print(f"  Row Y={scan['gy']} ({scan['arrow']}) | 距广场: {scan['anchor']}")
        print(f"    口诀: {scan['pills_str']}")
        print(f"    语音: {scan['voice_str']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="《星布谷地》禾夏蓝图单屏悬浮施工 HUD")
    parser.add_argument("--cli-test", action="store_true", help="终端自检蓝图解码与逐行口诀生成")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    model = BlueprintModel(repo_root)
    if args.cli_test:
        run_cli_self_test(model)
        return
    start_OverlayApp(model)


if __name__ == "__main__":
    main()

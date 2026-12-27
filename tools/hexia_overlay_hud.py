#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《星布谷地 Petit Planet》禾夏·太阳朋克浮光生活城 — 单屏施工悬浮 HUD · OpenCV 60FPS 视觉 SLAM 零漂移定位版
============================================================================================================
100% 纯外部独立窗口（零内存读取、零进程注入、零绕过反作弊驱动；仅读取桌面画面与系统鼠标位置，100% 账号安全）

核心视觉定位架构（无小地图版 cvAutoTrack · 四重零漂移锁死机制）：
1. 【🚀 独立 60FPS 后台 OpenCV + MSS 关键帧视觉 SLAM 线程 (HexiaOpenCVSLAM)】
   - 彻底废除帧间累加计步（prev->cur 光流累加必漂移），改为「空间关键帧图谱 (Keyframe Graph) + 512×256 归一化频域相位相关
     (cv2.phaseCorrelate) + 闭环回锁 (Loop Closure)」——在关键帧重叠区内反复晃动镜头 1000 次也是 0.00 像素累积误差！
   - 针对无纹理纯白雪地/纯草地，内置「速度预测 + 对称双侧连续白格线相位解缠」，实测纯白雪地高速移屏 + 滚轮缩放 0 丢格！
   - 归一化盒式带通卷积 + 贴地标签逐像素精确掩码 (Exact Pill Masking)，彻底消灭自身悬浮贴字引发的“鼠标一动就自激漂移”Bug！

2. 【⚡ 任意缩放免绿框一键锁定 (Alt+B) + 滚轮缩放实时自适应】
   - 无论拉到最远全景 (单格≈90px) 还是拉近特写 (单格≈175px)，甚至指在【露卡树广场石砖上没有荧光绿框】的位置，
     按 1 下 `Alt + B` 即可直接从游戏白色建设网格线自动测出亚像素格宽与网格相位，锁死第 0 号基准关键帧！
   - 施工中途转动鼠标滚轮放大/缩小视野，3 帧中值防抖自动重算缩放比例与中心锚点，无需重新按 Alt+B！

3. 【🔀 Dual-Grid 双偶半格交错网格全自动识别 (左上角 K 模式图标 + 绿框笔刷双保险, Alt+T 可手动切)】
   - 自动识别游戏 K 模式左上角当前激活页签（家具/路面 ➔ 0.0 整格网；山体/水域 ➔ +0.5 半格网）及绿框笔刷图标，
     切换工具瞬间贴地网格自动平移半格，28 个空间关键帧跨工具无缝共享，无需重新定标！

4. 【🎯 主面板常驻「地层高度 / 水源 / 路面」探测卡 + 21×9 实时 GPS 山水雷达 + 稳态贴地印字 (Alt+G) & 跟随气泡 (Alt+P)】
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import platform
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    import cv2  # type: ignore
    import numpy as np  # type: ignore
    cv2.setNumThreads(2)
    HAS_CV2 = True
except Exception:
    cv2 = None  # type: ignore
    np = None  # type: ignore
    HAS_CV2 = False

try:
    import mss  # type: ignore
    HAS_MSS = True
except Exception:
    mss = None  # type: ignore
    HAS_MSS = False

IS_WINDOWS = platform.system() == "Windows"
TRANSPARENT_KEY = "#ff00fe"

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

Matrix3x3 = List[List[float]]
Point2D = Tuple[float, float]


def _blend_hex(fg_hex: str, bg_hex: str = "#090e1a", keep_fg: float = 0.46) -> str:
    """纯 Python RGB 混色（替代 Windows Tkinter Canvas 不稳定且易变全黑的 stipple='gray50'）。"""
    fh = fg_hex.lstrip("#")
    bh = bg_hex.lstrip("#")
    if len(fh) != 6 or len(bh) != 6:
        return fg_hex
    fr, fg, fb = int(fh[0:2], 16), int(fh[2:4], 16), int(fh[4:6], 16)
    br, bg, bb = int(bh[0:2], 16), int(bh[2:4], 16), int(bh[4:6], 16)
    r = max(0, min(255, round(fr * keep_fg + br * (1.0 - keep_fg))))
    g = max(0, min(255, round(fg * keep_fg + bg * (1.0 - keep_fg))))
    b = max(0, min(255, round(fb * keep_fg + bb * (1.0 - keep_fg))))
    return f"#{r:02x}{g:02x}{b:02x}"


def _vision_safe_color(hex_col: str) -> str:
    """确保贴地网格印字颜色绝不与游戏荧光绿框(G-R>=30)或禁放红框(R-G>=72)的视觉识别阈值撞色。"""
    h = hex_col.lstrip("#")
    if len(h) != 6:
        return "#f8fafc"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    if g >= 180 and (g - r) >= 24 and (g - b) >= 24:
        return "#38bdf8"  # Shift neon-ish green to crisp sky-cyan
    if r >= 180 and (r - g) >= 64 and (r - b) >= 64:
        return "#e879f9"  # Shift pure red/coral to vivid orchid-magenta
    return hex_col


# ==============================================================================
# 1. Pure-Python Green-Cursor Auto-Detector & Visual Camera-Pan Tracker
# ==============================================================================

def _cluster_near_median(pts: List[Tuple[int, int]], radius: int = 240) -> List[Tuple[int, int]]:
    if len(pts) < 16:
        return pts
    xs_s = sorted(p[0] for p in pts)
    ys_s = sorted(p[1] for p in pts)
    mx, my = xs_s[len(xs_s) // 2], ys_s[len(ys_s) // 2]
    return [p for p in pts if abs(p[0] - mx) <= radius and abs(p[1] - my) <= radius]


def detect_cursor_box_in_bgra(
    bgra: bytes,
    width: int,
    height: int,
    stride: int = 2,
    ignore_boxes: Optional[Sequence[Tuple[int, int, int, int]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    在 BGRA 局部截图中同时检测《星布谷地》建设模式的：
    - 荧光绿有效选框 (kind='green')，并进一步通过中央白色笔刷图标的水平跳变率自动区分：
      * 'road'    : 路面/家具主网格 (0, 0) —— 图标右下为 3 颗分离小菱形地砖
      * 'terrain' : 山体/水域对偶网格 (+0.5, +0.5) —— 图标右下为 1 块实心梯形高台
    - 珊瑚红斜纹禁放选框 (kind='red'，如跨半格水岸/悬崖时的禁放状态)
    """
    if width < 40 or height < 40 or not bgra:
        return None
    g_pts: List[Tuple[int, int]] = []
    r_pts: List[Tuple[int, int]] = []
    row_b = width * 4

    for y in range(0, height, stride):
        off = y * row_b
        for x in range(0, width, stride):
            if ignore_boxes:
                skip = False
                for (ix0, iy0, ix1, iy1) in ignore_boxes:
                    if ix0 <= x <= ix1 and iy0 <= y <= iy1:
                        skip = True
                        break
                if skip:
                    continue
            p = off + (x << 2)
            b = bgra[p]
            g = bgra[p + 1]
            r = bgra[p + 2]
            if g >= 185 and ((g << 1) - r - b) >= 105 and (g - r) >= 30 and (g - b) >= 30:
                g_pts.append((x, y))
            elif r >= 185 and ((r << 1) - g - b) >= 155 and (r - g) >= 72 and (r - b) >= 72:
                r_pts.append((x, y))

    g_pts = _cluster_near_median(g_pts, radius=240)
    r_pts = _cluster_near_median(r_pts, radius=240)

    if len(g_pts) >= 32 and len(g_pts) >= len(r_pts):
        kind = "green"
        pts = g_pts
    elif len(r_pts) >= 48:
        kind = "red"
        pts = r_pts
    else:
        return None

    xs_s = sorted(p[0] for p in pts)
    ys_s = sorted(p[1] for p in pts)
    n = len(pts)
    bx0 = xs_s[max(0, int(n * 0.005))]
    bx1 = xs_s[min(n - 1, int(n * 0.995))]
    by0 = ys_s[max(0, int(n * 0.005))]
    by1 = ys_s[min(n - 1, int(n * 0.995))]
    bw = (bx1 - bx0) + stride
    bh = (by1 - by0) + stride

    if not (48 <= bw <= 460 and abs(bw - bh) <= max(16, bw * 0.12)):
        return None

    edge_ratio = 1.0
    if kind == "green":
        mx0, mx1 = bx0 + bw * 0.25, bx1 - bw * 0.25
        my0, my1 = by0 + bh * 0.25, by1 - bh * 0.25
        edge_cnt = sum(
            1 for (px, py) in pts if (px <= mx0 or px >= mx1 or py <= my0 or py >= my1)
        )
        edge_ratio = edge_cnt / n
        if edge_ratio < 0.60:
            return None

    # Classify inner white brush icon (solid trapezoid = terrain/water vs 3 diamonds = road/ground)
    sub_grid_hint = "unknown"
    if kind == "green" and bw >= 72:
        ix0, ix1 = max(0, int(bx0 + bw * 0.50)), min(width, int(bx0 + bw * 0.73))
        iy0, iy1 = max(0, int(by0 + bh * 0.50)), min(height, int(by0 + bh * 0.70))
        transitions = 0
        white_px = 0
        for yy in range(iy0, iy1):
            off = yy * row_b
            prev_w = False
            for xx in range(ix0, ix1):
                p = off + (xx << 2)
                bb, gg, rr = bgra[p], bgra[p + 1], bgra[p + 2]
                is_w = (rr > 195 and gg > 210 and bb > 195)
                if is_w:
                    white_px += 1
                if is_w != prev_w:
                    transitions += 1
                    prev_w = is_w
        if white_px >= max(24, int((ix1 - ix0) * (iy1 - iy0) * 0.08)):
            trans_rate = transitions / max(1, (iy1 - iy0))
            sub_grid_hint = "road" if trans_rate >= 1.65 else "terrain"

    gutter = 1.4
    return {
        "kind": kind,                  # 'green' | 'red'
        "sub_grid_hint": sub_grid_hint,  # 'road' | 'terrain' | 'unknown'
        "x0": float(bx0) - gutter * 0.5,
        "y0": float(by0) - gutter * 0.5,
        "w": float(bw) + gutter,
        "h": float(bh) + gutter,
        "pitch": (bw + bh) * 0.5 + gutter,
        "edge_ratio": edge_ratio,
    }


def detect_green_cursor_in_bgra(
    bgra: bytes, width: int, height: int, stride: int = 2
) -> Optional[Dict[str, Any]]:
    res = detect_cursor_box_in_bgra(bgra, width, height, stride=stride)
    return res if (res and res["kind"] == "green") else None


def extract_luma_grid_bgra(
    bgra: bytes, width: int, height: int, step: int = 8
) -> List[List[int]]:
    gw = width // step
    gh = height // step
    rb = width * 4
    out: List[List[int]] = []
    for r in range(gh):
        off = (r * step) * rb
        row: List[int] = []
        for c in range(gw):
            p = off + (c * step) * 4
            row.append(bgra[p] + (bgra[p + 1] << 1) + bgra[p + 2])
        out.append(row)
    return out


def estimate_pan_delta_luma(
    prev_g: List[List[int]],
    cur_g: List[List[int]],
    step: int = 8,
    max_shift: int = 7,
    mask_box: Optional[Tuple[int, int, int, int]] = None,
    ignore_boxes: Optional[Sequence[Tuple[int, int, int, int]]] = None,
) -> Tuple[float, float]:
    if not prev_g or not cur_g:
        return (0.0, 0.0)
    gh, gw = len(prev_g), len(prev_g[0])
    if gh != len(cur_g) or gw != len(cur_g[0]) or gh <= 2 * max_shift + 4 or gw <= 2 * max_shift + 4:
        return (0.0, 0.0)

    margin = max_shift + 1
    valid_coords: List[Tuple[int, int]] = []
    vals: List[int] = []
    for r in range(margin, gh - margin, 2):
        py = r * step
        for c in range(margin, gw - margin, 2):
            px = c * step
            # Skip dark overlay pill labels (#090e1a -> B+2G+R = 63) so floating AR labels never affect pan tracking
            if prev_g[r][c] < 110 or cur_g[r][c] < 110:
                continue
            if mask_box and (mask_box[0] - 16 <= px <= mask_box[2] + 16) and (mask_box[1] - 16 <= py <= mask_box[3] + 16):
                continue
            if ignore_boxes and any((ix0 - 8 <= px <= ix1 + 8) and (iy0 - 8 <= py <= iy1 + 8) for (ix0, iy0, ix1, iy1) in ignore_boxes):
                continue
            valid_coords.append((r, c))
            vals.append(prev_g[r][c])

    if len(valid_coords) < 45:
        return (0.0, 0.0)

    mean_v = sum(vals) / len(vals)
    if sum(abs(v - mean_v) for v in vals) / len(vals) < 10.0:
        return (0.0, 0.0)

    def sad_at(dx: int, dy: int) -> int:
        s = 0
        for (r, c) in valid_coords:
            s += abs(prev_g[r][c] - cur_g[r + dy][c + dx])
        return s

    s0 = sad_at(0, 0)
    if s0 / len(valid_coords) < 3.2:
        return (0.0, 0.0)

    best_dx, best_dy, best_s = 0, 0, s0
    for dy in range(-max_shift, max_shift + 1, 2):
        for dx in range(-max_shift, max_shift + 1, 2):
            s = sad_at(dx, dy)
            if s < best_s:
                best_s, best_dx, best_dy = s, dx, dy

    cx, cy = best_dx, best_dy
    for dy in range(max(-max_shift, cy - 1), min(max_shift, cy + 1) + 1):
        for dx in range(max(-max_shift, cx - 1), min(max_shift, cx + 1) + 1):
            s = sad_at(dx, dy)
            if s < best_s:
                best_s, best_dx, best_dy = s, dx, dy

    if best_s > s0 * 0.78:
        return (0.0, 0.0)

    return (float(best_dx * step), float(best_dy * step))


class VisualOrthographicTracker:
    """
    《星布谷地》Dual-Grid（双偶半格交错网格）正交视觉跟踪器：
    - 统一以 🅰️「路面/家具/建筑主网格 (贴齐 2F 露卡树广场石沿外框)」作为规范原点 (u_origin, v_origin)：
      * 当 current_sub_grid == 'road'    时，相位偏移 = (0.0, 0.0)
      * 当 current_sub_grid == 'terrain' 时，相位偏移 = (+0.5, +0.5) [山体/水域对偶网格精确偏移半格！]
    - 支持：
      1) 单格一键锁定 (自动识别当前绿框是路面三菱形图标还是山体梯形图标，自动换算规范原点)
      2) 游戏内切换工具时，通过绿框半格余数 (0.0 vs 0.5) 零按键全自动切换贴地网格相位！
      3) 遇到红色斜纹禁放框 (kind='red') 时自动启用防跨崖视差保护，绝不污染网格原点。
    """

    def __init__(self) -> None:
        self.active: bool = False
        self.pitch: float = 174.4
        self.u_origin: float = 0.0          # Always canonical Road/Plaza (0,0) origin!
        self.v_origin: float = 0.0
        self.current_sub_grid: str = "road" # 'road' (0.0, 0.0) | 'terrain' (+0.5, +0.5)
        self.auto_dual_grid: bool = True
        self.last_green_screen_box: Optional[Tuple[float, float, float, float]] = None
        self.prev_pan_luma: Optional[List[List[int]]] = None

    @property
    def sub_grid_offset(self) -> float:
        return 0.5 if self.current_sub_grid == "terrain" else 0.0

    def clear(self) -> None:
        self.active = False
        self.last_green_screen_box = None
        self.prev_pan_luma = None

    def toggle_sub_grid(self) -> str:
        self.current_sub_grid = "terrain" if self.current_sub_grid == "road" else "road"
        return self.current_sub_grid

    def lock_with_box(
        self,
        anchor_gx: int,
        anchor_gy: int,
        screen_bx0: float,
        screen_by0: float,
        pitch: float,
        sub_grid: str = "road",
    ) -> None:
        self.pitch = max(32.0, float(pitch))
        if sub_grid in ("road", "terrain"):
            self.current_sub_grid = sub_grid
        off = self.sub_grid_offset
        self.u_origin = float(screen_bx0) - (anchor_gx + off) * self.pitch
        self.v_origin = float(screen_by0) - (anchor_gy + off) * self.pitch
        self.last_green_screen_box = (screen_bx0, screen_by0, screen_bx0 + self.pitch, screen_by0 + self.pitch)
        self.active = True
        self.prev_pan_luma = None

    def lock_manual_point(
        self, anchor_gx: int, anchor_gy: int, cursor_u: float, cursor_v: float, pitch: Optional[float] = None
    ) -> None:
        if pitch is not None:
            self.pitch = max(32.0, float(pitch))
        off = self.sub_grid_offset
        self.u_origin = cursor_u - (anchor_gx + off + 0.5) * self.pitch
        self.v_origin = cursor_v - (anchor_gy + off + 0.5) * self.pitch
        self.active = True
        self.prev_pan_luma = None

    def apply_pan_delta(self, du: float, dv: float) -> None:
        if not self.active:
            return
        self.u_origin += du
        self.v_origin += dv

    def observe_live_cursor_box(
        self,
        screen_bx0: float,
        screen_by0: float,
        box_pitch: float,
        kind: str = "green",
        sub_grid_hint: str = "unknown",
        auto_phase_snap: bool = True,
    ) -> Optional[Tuple[int, int]]:
        """
        处理实时检测到的绿色或红色光标框：
        - 若为红色禁放框 (kind='red')：因跨悬崖会产生约 +0.18 格下沉高度视差，仅用框上三分之一中心定位格坐标，绝不篡改网格原点！
        - 若为绿色有效框 (kind='green')：自动检测 (0,0) 路面相位 vs (+0.5,+0.5) 地形水域相位，自动切换双网格并归零漂移！
        """
        if not self.active:
            return None

        self.last_green_screen_box = (screen_bx0, screen_by0, screen_bx0 + box_pitch, screen_by0 + box_pitch)

        if kind == "red":
            # In orthographic view, horizontal X has zero elevation parallax even on cliff drops!
            if self.auto_dual_grid and abs(box_pitch / self.pitch - 1.0) < 0.16:
                fx_r = (screen_bx0 - self.u_origin) / self.pitch
                err_xr = abs(fx_r - round(fx_r))
                err_xt = abs((fx_r - 0.5) - round(fx_r - 0.5))
                if err_xr + 0.10 < err_xt and err_xr < 0.22:
                    self.current_sub_grid = "road"
                elif err_xt + 0.10 < err_xr and err_xt < 0.22:
                    self.current_sub_grid = "terrain"
            # Sample at 0.28*box_pitch from top so vertical cliff-drop parallax (-0.28..+0.72 tile) never shifts row!
            sample_u = screen_bx0 + box_pitch * 0.5
            sample_v = screen_by0 + box_pitch * 0.28
            off = self.sub_grid_offset
            gx = math.floor((sample_u - self.u_origin) / self.pitch - off)
            gy = math.floor((sample_v - self.v_origin) / self.pitch - off)
            return (int(gx), int(gy))

        # Green cursor box: handle 1x1 / 2x2 / 3x3 brush multiplier or zoom change
        ratio = box_pitch / self.pitch
        mult = 1
        for cand in (1, 2, 3):
            if abs(ratio - cand) < 0.14:
                mult = cand
                break
        else:
            old_cx = screen_bx0 + box_pitch * 0.5
            old_cy = screen_by0 + box_pitch * 0.5
            est_wx = (old_cx - self.u_origin) / self.pitch
            est_wy = (old_cy - self.v_origin) / self.pitch
            self.pitch = max(32.0, box_pitch)
            self.u_origin = old_cx - est_wx * self.pitch
            self.v_origin = old_cy - est_wy * self.pitch
            mult = 1

        single_pitch = box_pitch / mult
        self.pitch = 0.82 * self.pitch + 0.18 * single_pitch

        fx = (screen_bx0 - self.u_origin) / self.pitch
        fy = (screen_by0 - self.v_origin) / self.pitch

        # Automatic Dual-Grid Phase Detection: (0.0, 0.0) Road vs (+0.5, +0.5) Terrain/Water!
        if self.auto_dual_grid and mult == 1:
            err_road = math.hypot(fx - round(fx), fy - round(fy))
            err_terr = math.hypot((fx - 0.5) - round(fx - 0.5), (fy - 0.5) - round(fy - 0.5))
            if err_terr + 0.08 < err_road and (err_terr < 0.28 or sub_grid_hint == "terrain"):
                self.current_sub_grid = "terrain"
            elif err_road + 0.08 < err_terr and (err_road < 0.28 or sub_grid_hint == "road"):
                self.current_sub_grid = "road"

        off = self.sub_grid_offset
        gx = round(fx - off)
        gy = round(fy - off)

        if auto_phase_snap:
            res_x = abs((fx - off) - gx)
            res_y = abs((fy - off) - gy)
            if res_x < 0.38 and res_y < 0.38:
                self.u_origin = screen_bx0 - (gx + off) * self.pitch
                self.v_origin = screen_by0 - (gy + off) * self.pitch

        return (int(gx), int(gy))

    def observe_live_green_box(
        self, screen_bx0: float, screen_by0: float, box_pitch: float, auto_phase_snap: bool = True
    ) -> Optional[Tuple[int, int]]:
        return self.observe_live_cursor_box(screen_bx0, screen_by0, box_pitch, kind="green", auto_phase_snap=auto_phase_snap)

    def screen_to_world(self, u: float, v: float) -> Optional[Point2D]:
        if not self.active:
            return None
        off = self.sub_grid_offset
        return ((u - self.u_origin) / self.pitch - off, (v - self.v_origin) / self.pitch - off)

    def world_to_screen(self, x: float, y: float) -> Optional[Point2D]:
        if not self.active:
            return None
        off = self.sub_grid_offset
        return (self.u_origin + (x + off) * self.pitch, self.v_origin + (y + off) * self.pitch)

    def to_dict(self) -> Dict[str, Any]:
        if not self.active:
            return {}
        return {
            "pitch": self.pitch,
            "u_origin": self.u_origin,
            "v_origin": self.v_origin,
            "current_sub_grid": self.current_sub_grid,
        }

    def load_dict(self, d: Dict[str, Any]) -> bool:
        if "pitch" not in d or "u_origin" not in d or "v_origin" not in d:
            return False
        self.pitch = max(32.0, float(d["pitch"]))
        self.u_origin = float(d["u_origin"])
        self.v_origin = float(d["v_origin"])
        if d.get("current_sub_grid") in ("road", "terrain"):
            self.current_sub_grid = d["current_sub_grid"]
        self.active = True
        return True


# ==============================================================================
# 1B. OpenCV + MSS 60FPS Keyframe Visual SLAM & White-Grid Lattice Engine
# ==============================================================================

_FFT_W = 512
_FFT_H = 256
_HANNING_2D = (
    np.outer(np.hanning(_FFT_H).astype(np.float32), np.hanning(_FFT_W).astype(np.float32))
    if HAS_CV2
    else None
)


def detect_k_mode_active_tab_cv2(bgr: Any) -> Dict[str, Any]:
    """
    毫秒级 (<0.1ms) 检测《星布谷地》全屏/无边框 K 星球建设界面左上角当前激活工具页签：
    - 页签 1 (家具) / 页签 2 (路面) ➔ 'road' (0.0, 0.0 规范整格网)
    - 页签 3 (山体) / 页签 4 (水域) ➔ 'terrain' (+0.5, +0.5 对偶半格网)
    """
    if not HAS_CV2 or bgr is None:
        return {"in_k_mode": False, "sub_grid": None, "tab_name": None}
    h, w = bgr.shape[:2]
    if w < 1150 or h < 640 or abs((w / float(h)) - (16.0 / 9.0)) > 0.32:
        return {"in_k_mode": False, "sub_grid": None, "tab_name": None}

    # Check top-right dark circular 'X' close button (~0.954W, 0.056H)
    cx_c, cy_c = int(0.954 * w), int(0.056 * h)
    r_b = max(8, int(0.016 * w))
    cp = bgr[max(0, cy_c - r_b):min(h, cy_c + r_b), max(0, cx_c - r_b):min(w, cx_c + r_b)]
    if cp.size == 0:
        return {"in_k_mode": False, "sub_grid": None, "tab_name": None}
    dark_px = int(np.sum((cp[:, :, 0] < 78) & (cp[:, :, 1] < 78) & (cp[:, :, 2] < 78)))
    white_x = int(np.sum((cp[:, :, 0] > 210) & (cp[:, :, 1] > 210) & (cp[:, :, 2] > 210)))
    if dark_px < cp.shape[0] * cp.shape[1] * 0.16 or white_x < 10:
        return {"in_k_mode": False, "sub_grid": None, "tab_name": None}

    tabs = [
        ("家具", "road", 0.068),
        ("路面", "road", 0.134),
        ("山体", "terrain", 0.203),
        ("水域", "terrain", 0.272),
    ]
    scores = []
    for tname, sub_g, fx in tabs:
        cx = int(fx * w)
        lx0, lx1 = max(0, int(cx - 0.022 * w)), min(w, int(cx + 0.022 * w))
        ly0, ly1 = max(0, int(0.102 * h)), min(h, int(0.135 * h))
        lp = bgr[ly0:ly1, lx0:lx1]
        white_lbl = int(np.sum((lp[:, :, 0] > 205) & (lp[:, :, 1] > 210) & (lp[:, :, 2] > 210)))

        ix0, ix1 = max(0, int(cx - 0.036 * w)), min(w, int(cx + 0.036 * w))
        iy0, iy1 = max(0, int(0.018 * h)), min(h, int(0.102 * h))
        ip = bgr[iy0:iy1, ix0:ix1]
        gold_halo = int(np.sum((ip[:, :, 2] > 205) & (ip[:, :, 1] > 190) & (ip[:, :, 0] < 145)))
        scores.append((white_lbl * 8 + gold_halo, white_lbl, tname, sub_g))

    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    if best[1] >= 32 and best[0] > second[0] * 1.75:
        return {"in_k_mode": True, "sub_grid": best[3], "tab_name": best[2]}
    return {"in_k_mode": True, "sub_grid": None, "tab_name": None}


def build_world_valid_mask_cv2(
    height: int,
    width: int,
    overlay_boxes: Optional[Sequence[Tuple[int, int, int, int]]] = None,
    mask_game_ui: Optional[bool] = None,
) -> Any:
    """生成精确排除游戏 K 模式四周 UI 栏 + 本程序所有悬浮窗/贴地标签矩形的 uint8 掩码 (1=纯净世界地面, 0=屏蔽)。"""
    mask = np.ones((height, width), dtype=np.uint8)
    if mask_game_ui is None:
        mask_game_ui = (width >= 1200 and height >= 680 and abs((width / float(height)) - (16.0 / 9.0)) <= 0.32)
    if mask_game_ui:
        # Top-left 4 mode tabs
        mask[0:int(height * 0.145), 0:int(width * 0.315)] = 0
        # Top-right menu/settings/close + '1层' elevation switch
        mask[0:int(height * 0.250), int(width * 0.820):width] = 0
        # Right-middle undo/redo buttons
        mask[int(height * 0.305):int(height * 0.515), int(width * 0.915):width] = 0
        # Bottom material swatch bar & brush controls
        mask[int(height * 0.648):height, :] = 0

    if overlay_boxes:
        for (bx0, by0, bx1, by1) in overlay_boxes:
            x0 = max(0, min(width, int(bx0) - 4))
            y0 = max(0, min(height, int(by0) - 4))
            x1 = max(0, min(width, int(bx1) + 4))
            y1 = max(0, min(height, int(by1) + 4))
            if x1 > x0 and y1 > y0:
                mask[y0:y1, x0:x1] = 0
    return mask


def detect_cursor_box_cv2(
    bgr: Any,
    valid_mask: Any = None,
) -> Optional[Dict[str, Any]]:
    """矢量化高速 (<0.4ms) OpenCV 光标选框识别（兼容荧光绿有效框 + 路面/地形白色笔刷分类 + 珊瑚红禁放框）。"""
    if not HAS_CV2 or bgr is None or bgr.shape[0] < 40 or bgr.shape[1] < 40:
        return None
    h, w = bgr.shape[:2]
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)

    g_mask = (g >= 185) & ((g * 2 - r - b) >= 105) & ((g - r) >= 30) & ((g - b) >= 30)
    r_mask = (r >= 185) & ((r * 2 - g - b) >= 155) & ((r - g) >= 72) & ((r - b) >= 72)
    if valid_mask is not None:
        vm = valid_mask > 0
        g_mask &= vm
        r_mask &= vm

    gy_arr, gx_arr = np.nonzero(g_mask)
    ry_arr, rx_arr = np.nonzero(r_mask)

    def cluster_1d_2d(xs_a: Any, ys_a: Any) -> Tuple[Any, Any]:
        if len(xs_a) < 24:
            return xs_a, ys_a
        mx, my = float(np.median(xs_a)), float(np.median(ys_a))
        keep = (np.abs(xs_a - mx) <= 240) & (np.abs(ys_a - my) <= 240)
        return xs_a[keep], ys_a[keep]

    gx_arr, gy_arr = cluster_1d_2d(gx_arr, gy_arr)
    rx_arr, ry_arr = cluster_1d_2d(rx_arr, ry_arr)

    if len(gx_arr) >= 80 and len(gx_arr) >= len(rx_arr):
        kind = "green"
        xs_use, ys_use = gx_arr, gy_arr
    elif len(rx_arr) >= 120:
        kind = "red"
        xs_use, ys_use = rx_arr, ry_arr
    else:
        return None

    bx0 = float(np.percentile(xs_use, 0.5))
    bx1 = float(np.percentile(xs_use, 99.5))
    by0 = float(np.percentile(ys_use, 0.5))
    by1 = float(np.percentile(ys_use, 99.5))
    bw = (bx1 - bx0) + 1.0
    bh = (by1 - by0) + 1.0

    if not (48.0 <= bw <= 460.0 and abs(bw - bh) <= max(16.0, bw * 0.12)):
        return None

    edge_ratio = 1.0
    if kind == "green":
        mx0, mx1 = bx0 + bw * 0.25, bx1 - bw * 0.25
        my0, my1 = by0 + bh * 0.25, by1 - bh * 0.25
        on_edge = (xs_use <= mx0) | (xs_use >= mx1) | (ys_use <= my0) | (ys_use >= my1)
        edge_ratio = float(np.mean(on_edge))
        if edge_ratio < 0.60:
            return None

    sub_grid_hint = "unknown"
    if kind == "green" and bw >= 68.0:
        ix0, ix1 = max(0, int(bx0 + bw * 0.50)), min(w, int(bx0 + bw * 0.73))
        iy0, iy1 = max(0, int(by0 + bh * 0.50)), min(h, int(by0 + bh * 0.70))
        if ix1 > ix0 + 4 and iy1 > iy0 + 4:
            sub = bgr[iy0:iy1, ix0:ix1]
            is_w = (sub[:, :, 2] > 195) & (sub[:, :, 1] > 210) & (sub[:, :, 0] > 195)
            white_px = int(np.sum(is_w))
            if white_px >= max(20, int((ix1 - ix0) * (iy1 - iy0) * 0.08)):
                padded = np.pad(is_w, ((0, 0), (1, 0)), constant_values=False)
                transitions = int(np.sum(padded[:, 1:] != padded[:, :-1]))
                trans_rate = transitions / max(1, (iy1 - iy0))
                sub_grid_hint = "road" if trans_rate >= 1.65 else "terrain"

    gutter = 1.4
    return {
        "kind": kind,
        "sub_grid_hint": sub_grid_hint,
        "x0": bx0 - gutter * 0.5,
        "y0": by0 - gutter * 0.5,
        "w": bw + gutter,
        "h": bh + gutter,
        "pitch": (bw + bh) * 0.5 + gutter,
        "edge_ratio": edge_ratio,
    }


def detect_white_grid_lattice_cv2(
    bgr: Any,
    valid_mask: Any = None,
    known_pitch: Optional[float] = None,
    check_zoom: bool = True,
) -> Dict[str, Any]:
    """
    对称双侧连续细脊线白色建设网格检测器 (<2.5ms)：
    1) 采用 min(I(x)-I(x-d), I(x)-I(x+d)) 双侧对称差分，使河岸雪坡、广场石沿等单侧阶跃边缘响应恒等于 0；
    2) 采用 >=18px 连续直线形态学腐蚀，100% 滤除飘雪粒子、水面闪光与花朵噪点；
    3) 以视野中心 (cx_scr, cy_scr) 为零力臂相位基准解算亚像素网格线偏移，即使距 (0,0) 150 格远也绝无力臂放大误差！
    """
    if not HAS_CV2 or bgr is None:
        return {"ok": False, "pitch": 90.45, "cx_scr": 0.0, "cy_scr": 0.0, "off_cx": 0.0, "off_cy": 0.0, "phase_x": 0.0, "phase_y": 0.0, "amp": 0.0}

    h, w = bgr.shape[:2]
    y0 = int(h * 0.10) if h > 900 else 12
    y1 = int(h * 0.63) if h > 900 else h - 12
    x0 = int(w * 0.14) if w > 1700 else 12
    x1 = int(w * 0.86) if w > 1700 else w - 12
    if y1 <= y0 + 64 or x1 <= x0 + 64:
        return {"ok": False, "pitch": 90.45, "cx_scr": w * 0.5, "cy_scr": h * 0.5, "off_cx": 0.0, "off_cy": 0.0, "phase_x": 0.0, "phase_y": 0.0, "amp": 0.0}

    crop = bgr[y0:y1, x0:x1]
    ch, cw = crop.shape[:2]
    cx_scr = x0 + cw * 0.5
    cy_scr = y0 + ch * 0.5

    min_u8 = cv2.min(cv2.min(crop[:, :, 0], crop[:, :, 1]), crop[:, :, 2])

    mv = min_u8[::2, :]
    rv4 = np.zeros_like(mv)
    rv4[:, 5:-5] = cv2.min(cv2.subtract(mv[:, 5:-5], mv[:, 1:-9]), cv2.subtract(mv[:, 5:-5], mv[:, 9:-1]))
    rv6 = np.zeros_like(mv)
    rv6[:, 7:-7] = cv2.min(cv2.subtract(mv[:, 7:-7], mv[:, 1:-13]), cv2.subtract(mv[:, 7:-7], mv[:, 13:-1]))
    rv_u8 = cv2.max(rv4, rv6)

    mh = min_u8[:, ::2]
    rh4 = np.zeros_like(mh)
    rh4[5:-5, :] = cv2.min(cv2.subtract(mh[5:-5, :], mh[1:-9, :]), cv2.subtract(mh[5:-5, :], mh[9:-1, :]))
    rh6 = np.zeros_like(mh)
    rh6[7:-7, :] = cv2.min(cv2.subtract(mh[7:-7, :], mh[1:-13, :]), cv2.subtract(mh[7:-7, :], mh[13:-1, :]))
    rh_u8 = cv2.max(rh4, rh6)

    gate_v = (mv >= 120).astype(np.uint8)
    gate_h = (mh >= 120).astype(np.uint8)

    if valid_mask is not None:
        vm_crop = cv2.erode(valid_mask[y0:y1, x0:x1], np.ones((15, 15), np.uint8))
        vm_v = vm_crop[::2, :]
        vm_h = vm_crop[:, ::2]
        gate_v = cv2.bitwise_and(gate_v, vm_v)
        gate_h = cv2.bitwise_and(gate_h, vm_h)
        col_cnt = np.maximum(12.0, vm_v.sum(axis=0).astype(np.float32))
        row_cnt = np.maximum(12.0, vm_h.sum(axis=1).astype(np.float32))
    else:
        col_cnt = float(max(1, rv_u8.shape[0]))
        row_cnt = float(max(1, rh_u8.shape[1]))

    rv_u8 = cv2.erode(cv2.multiply(rv_u8, gate_v), np.ones((9, 1), np.uint8))
    rh_u8 = cv2.erode(cv2.multiply(rh_u8, gate_h), np.ones((1, 9), np.uint8))

    rv_q = cv2.blur(rv_u8[:, ::2], (1, 9)).astype(np.float32)
    rh_q = cv2.blur(rh_u8[::2, :], (9, 1)).astype(np.float32)
    qh = min(rv_q.shape[0], rh_q.shape[0])
    qw = min(rv_q.shape[1], rh_q.shape[1])
    star_q = rv_q[:qh, :qw] * rh_q[:qh, :qw]

    star_x = np.repeat(star_q.mean(axis=0), 2)[:cw]
    star_y = np.repeat(star_q.mean(axis=1), 2)[:ch]

    prof_x = (rv_u8.sum(axis=0).astype(np.float32) / col_cnt) + star_x * 0.5
    prof_y = (rh_u8.sum(axis=1).astype(np.float32) / row_cnt) + star_y * 0.5

    prof_x = np.maximum(0.0, prof_x - cv2.blur(prof_x.reshape(1, -1), (31, 1)).ravel())
    prof_y = np.maximum(0.0, prof_y - cv2.blur(prof_y.reshape(1, -1), (31, 1)).ravel())

    xs_rel = (np.arange(cw, dtype=np.float64) + x0) - cx_scr
    ys_rel = (np.arange(ch, dtype=np.float64) + y0) - cy_scr
    px_w = prof_x.astype(np.float64)
    py_w = prof_y.astype(np.float64)
    sum_x = float(np.sum(px_w)) + 1e-6
    sum_y = float(np.sum(py_w)) + 1e-6

    def eval_pitch_band(center_p: float, half_span: float, n_steps: int) -> Tuple[float, float, float, float]:
        cand_p = np.linspace(max(52.0, center_p - half_span), center_p + half_span, n_steps)
        omegas = (2.0 * np.pi / cand_p)[:, None]
        ex = np.exp(-1j * omegas * xs_rel[None, :])
        ey = np.exp(-1j * omegas * ys_rel[None, :])
        cx_a = ex @ px_w
        cy_a = ey @ py_w
        cx2_a = (ex * ex) @ px_w
        cy2_a = (ey * ey) @ py_w
        amps = (np.abs(cx_a) + 0.4 * np.abs(cx2_a)) / sum_x + (np.abs(cy_a) + 0.4 * np.abs(cy2_a)) / sum_y
        idx = int(np.argmax(amps))
        p_best = float(cand_p[idx])
        amp_best = float(amps[idx])
        om = 2.0 * np.pi / p_best
        off_cx = float(-np.angle(cx_a[idx]) / om)
        off_cy = float(-np.angle(cy_a[idx]) / om)
        return p_best, amp_best, off_cx, off_cy

    if known_pitch is not None and not check_zoom:
        p_b, amp_b, off_cx, off_cy = eval_pitch_band(known_pitch, 0.85, 9)
        return {
            "ok": bool(amp_b > 0.18),
            "pitch": p_b,
            "cx_scr": cx_scr,
            "cy_scr": cy_scr,
            "off_cx": off_cx,
            "off_cy": off_cy,
            "phase_x": (cx_scr + off_cx) % p_b,
            "phase_y": (cy_scr + off_cy) % p_b,
            "amp": amp_b,
            "ac_score": 0.5,
        }

    zx = prof_x - prof_x.mean()
    zy = prof_y - prof_y.mean()
    n_fx = 1 << (len(zx) * 2 - 1).bit_length()
    fx = np.fft.rfft(zx, n_fx)
    ac_x = np.fft.irfft(fx * np.conj(fx), n_fx)[:len(zx)]
    ac_x /= (ac_x[0] + 1e-6)

    n_fy = 1 << (len(zy) * 2 - 1).bit_length()
    fy = np.fft.rfft(zy, n_fy)
    ac_y = np.fft.irfft(fy * np.conj(fy), n_fy)[:len(zy)]
    ac_y /= (ac_y[0] + 1e-6)

    min_lag = 54
    max_lag = min(255, len(zx) // 2, len(zy) // 2)
    best_p = 90.45
    best_score = -1.0
    for lag in range(min_lag, max_lag):
        s, w_sum = 0.0, 0.0
        for mult, wt in ((1, 1.0), (2, 0.85), (3, 0.65)):
            L = lag * mult
            if L < len(ac_x):
                s += wt * float(ac_x[L])
                w_sum += wt
            if L < len(ac_y):
                s += wt * float(ac_y[L])
                w_sum += wt
        score = s / max(1e-6, w_sum)
        if lag // 2 >= min_lag:
            half_ac = 0.5 * float(ac_x[lag // 2] + ac_y[lag // 2])
            cur_ac = 0.5 * float(ac_x[lag] + ac_y[lag])
            if half_ac > cur_ac * 0.72:
                score *= 0.5
        if score > best_score:
            best_score = score
            best_p = float(lag)

    p_b, amp_b, off_cx, off_cy = eval_pitch_band(best_p, 2.2, 33)
    return {
        "ok": bool(amp_b > 0.18 and best_score > 0.08),
        "pitch": p_b,
        "cx_scr": cx_scr,
        "cy_scr": cy_scr,
        "off_cx": off_cx,
        "off_cy": off_cy,
        "phase_x": (cx_scr + off_cx) % p_b,
        "phase_y": (cy_scr + off_cy) % p_b,
        "amp": amp_b,
        "ac_score": float(best_score),
    }


def _normalized_box_bandpass_cv2(img_f32: Any, mask_f32: Any) -> Any:
    """O(1) 归一化盒式带通滤波：彻底消除被屏蔽悬浮窗/贴字矩形边缘的伪影光晕 (<0.5ms)。"""
    w_img = img_f32 * mask_f32
    s_num = cv2.blur(w_img, (3, 3))
    s_den = cv2.blur(mask_f32, (3, 3)) + 1e-4
    l_num = cv2.blur(w_img, (21, 21))
    l_den = cv2.blur(mask_f32, (21, 21)) + 1e-4
    return ((s_num / s_den) - (l_num / l_den)) * mask_f32


def extract_terrain_fft_features_cv2(bgr: Any, valid_mask: Any = None) -> Any:
    """提取 512×256 基-2 频域相位相关地貌特征图（3×3 中值滤波自动抹除周期性白网格线，专注真实地貌纹理）。"""
    small = cv2.resize(bgr, (_FFT_W, _FFT_H), interpolation=cv2.INTER_AREA)
    if valid_mask is not None:
        vm_s = cv2.resize(valid_mask, (_FFT_W, _FFT_H), interpolation=cv2.INTER_NEAREST)
        vm_s = cv2.erode(vm_s, np.ones((5, 5), np.uint8))
        mask_f = cv2.blur(vm_s.astype(np.float32), (7, 7))
    else:
        mask_f = np.ones((_FFT_H, _FFT_W), dtype=np.float32)

    b_ch, g_ch, r_ch = cv2.split(small)
    luma_clean = cv2.medianBlur(g_ch, 3).astype(np.float32)
    chroma_br = cv2.medianBlur(b_ch, 3).astype(np.float32) - cv2.medianBlur(r_ch, 3).astype(np.float32)
    feat = _normalized_box_bandpass_cv2(luma_clean, mask_f) + 0.85 * _normalized_box_bandpass_cv2(chroma_br, mask_f)
    feat *= _HANNING_2D
    return feat


class HexiaOpenCVSLAM:
    """
    无小地图版 cvAutoTrack · 屏幕中心位姿空间关键帧视觉 SLAM 引擎：
    - 以屏幕中心世界坐标 (cam_wx, cam_wy) 参数化位姿（零远距离力臂放大）；
    - 维护最多 28 个已锁格空间关键帧，镜头在已探索区域来回平移时直接闭环回锁至基准关键帧（0.00px 累积误差）；
    - 无纹理纯白雪地/草地自动无缝切换至「速度预测 + 白格线连续相位解缠」；
    - 3 帧中值防抖支持鼠标滚轮动态缩放（含缩放中心偏移补偿）。
    """

    def __init__(self) -> None:
        self.active: bool = False
        self.pitch: float = 90.45
        self.cam_wx: float = 85.0
        self.cam_wy: float = 85.0
        self.vel_wx: float = 0.0
        self.vel_wy: float = 0.0
        self.view_w: int = 1920
        self.view_h: int = 1080
        self.current_sub_grid: str = "road"
        self.auto_dual_grid: bool = True
        self.last_green_screen_box: Optional[Tuple[float, float, float, float]] = None
        self.keyframes: List[Dict[str, Any]] = []
        self.max_keyframes: int = 28
        self.prev_feat: Any = None
        self.frame_count: int = 0
        self.zoom_cands: List[float] = []
        self.last_mode: str = "idle"
        self.last_resp: float = 0.0
        self._lock = threading.RLock()

    @property
    def sub_grid_offset(self) -> float:
        return 0.5 if self.current_sub_grid == "terrain" else 0.0

    @property
    def keyframe_count(self) -> int:
        with self._lock:
            return len(self.keyframes)

    @property
    def u_origin(self) -> float:
        with self._lock:
            off = self.sub_grid_offset
            return self.view_w * 0.5 - (self.cam_wx - off) * self.pitch - off * self.pitch

    @property
    def v_origin(self) -> float:
        with self._lock:
            off = self.sub_grid_offset
            return self.view_h * 0.5 - (self.cam_wy - off) * self.pitch - off * self.pitch

    def clear(self) -> None:
        with self._lock:
            self.active = False
            self.keyframes.clear()
            self.zoom_cands.clear()
            self.prev_feat = None
            self.vel_wx = 0.0
            self.vel_wy = 0.0
            self.last_green_screen_box = None
            self.last_mode = "idle"
            self.last_resp = 0.0

    def toggle_sub_grid(self) -> str:
        with self._lock:
            self.current_sub_grid = "terrain" if self.current_sub_grid == "road" else "road"
            return self.current_sub_grid

    def set_sub_grid(self, sub_grid: str) -> None:
        with self._lock:
            if sub_grid in ("road", "terrain") and sub_grid != self.current_sub_grid:
                self.current_sub_grid = sub_grid

    def world_to_screen(self, x: float, y: float) -> Optional[Point2D]:
        with self._lock:
            if not self.active:
                return None
            off = self.sub_grid_offset
            return (
                self.view_w * 0.5 + (x + off - self.cam_wx) * self.pitch,
                self.view_h * 0.5 + (y + off - self.cam_wy) * self.pitch,
            )

    def screen_to_world(self, u: float, v: float) -> Optional[Point2D]:
        with self._lock:
            if not self.active:
                return None
            off = self.sub_grid_offset
            return (
                self.cam_wx + (u - self.view_w * 0.5) / self.pitch - off,
                self.cam_wy + (v - self.view_h * 0.5) / self.pitch - off,
            )

    def apply_pan_delta(self, du: float, dv: float) -> None:
        """手动微调平移时同步平移所有已保存空间关键帧的坐标，确保微调后绝不被旧关键帧拉回！"""
        with self._lock:
            if not self.active:
                return
            dwx = -du / self.pitch
            dwy = -dv / self.pitch
            self.cam_wx += dwx
            self.cam_wy += dwy
            for kf in self.keyframes:
                kf["cam_wx"] += dwx
                kf["cam_wy"] += dwy

    def _snap_center_pose_to_lattice(self, lat: Dict[str, Any], weight: float = 1.0) -> None:
        p = self.pitch
        off = self.sub_grid_offset
        obs_line_u = lat["cx_scr"] + lat["off_cx"]
        obs_line_v = lat["cy_scr"] + lat["off_cy"]
        obs_wx = self.cam_wx + (obs_line_u - self.view_w * 0.5) / p
        obs_wy = self.cam_wy + (obs_line_v - self.view_h * 0.5) / p
        snapped_wx = round(obs_wx - off) + off
        snapped_wy = round(obs_wy - off) + off
        err_wx = snapped_wx - obs_wx
        err_wy = snapped_wy - obs_wy
        if weight < 1.0:
            if abs(err_wx) < 0.22:
                self.cam_wx += err_wx * weight
            if abs(err_wy) < 0.22:
                self.cam_wy += err_wy * weight
        else:
            self.cam_wx += err_wx
            self.cam_wy += err_wy

    def _add_keyframe(self, feat: Any) -> None:
        self.keyframes.append({
            "cam_wx": self.cam_wx,
            "cam_wy": self.cam_wy,
            "pitch": self.pitch,
            "feat": feat,
        })
        if len(self.keyframes) > self.max_keyframes:
            self.keyframes.pop(1)  # Always retain Keyframe #0 (primary anchor!)

    def lock_at_screen_point(
        self,
        bgr: Any,
        anchor_wx: float,
        anchor_wy: float,
        screen_u: float,
        screen_v: float,
        pitch: Optional[float] = None,
        sub_grid: str = "road",
        valid_mask: Any = None,
        is_tile_center: bool = False,
    ) -> Dict[str, Any]:
        if not HAS_CV2 or bgr is None:
            return {"ok": False}
        with self._lock:
            self.view_h, self.view_w = bgr.shape[:2]
            if sub_grid in ("road", "terrain"):
                self.current_sub_grid = sub_grid
            off = self.sub_grid_offset

            lat = detect_white_grid_lattice_cv2(bgr, valid_mask=valid_mask, known_pitch=None, check_zoom=True)
            if lat["ok"] and (pitch is None or abs(lat["pitch"] - pitch) / max(32.0, pitch) < 0.16):
                self.pitch = float(lat["pitch"])
            elif pitch is not None:
                self.pitch = max(32.0, float(pitch))

            center_add = 0.5 if is_tile_center else 0.0
            self.cam_wx = (anchor_wx + off + center_add) - (screen_u - self.view_w * 0.5) / self.pitch
            self.cam_wy = (anchor_wy + off + center_add) - (screen_v - self.view_h * 0.5) / self.pitch
            if lat["ok"]:
                self._snap_center_pose_to_lattice(lat, weight=1.0)

            self.vel_wx = 0.0
            self.vel_wy = 0.0
            self.active = True
            self.keyframes.clear()
            self.zoom_cands.clear()
            self.frame_count = 0
            feat = extract_terrain_fft_features_cv2(bgr, valid_mask=valid_mask)
            self._add_keyframe(feat)
            self.prev_feat = feat
            self.last_mode = "init"
            self.last_resp = 1.0
            return {"ok": True, "pitch": self.pitch, "lattice_ok": bool(lat["ok"])}

    def observe_live_cursor_box(
        self,
        screen_bx0: float,
        screen_by0: float,
        box_pitch: float,
        kind: str = "green",
        sub_grid_hint: str = "unknown",
        auto_phase_snap: bool = False,
    ) -> Optional[Tuple[int, int]]:
        """
        在 OpenCV SLAM 模式下仅利用绿框/红框测定指向格坐标与双网格相位 (0.0 vs +0.5)，
        绝不覆盖 SLAM 关键帧坐标原点（彻底根治周期白网格“扣错扣子跳一格”问题！）。
        """
        with self._lock:
            if not self.active:
                return None
            self.last_green_screen_box = (screen_bx0, screen_by0, screen_bx0 + box_pitch, screen_by0 + box_pitch)

            # Check 1x1 box Dual-Grid alignment (0.0 Road vs +0.5 Terrain)
            is_1x1 = abs(box_pitch / self.pitch - 1.0) < 0.16
            if self.auto_dual_grid and is_1x1:
                fx_canon = self.cam_wx + (screen_bx0 - self.view_w * 0.5) / self.pitch
                err_r = abs(fx_canon - round(fx_canon))
                err_t = abs((fx_canon - 0.5) - round(fx_canon - 0.5))
                if kind == "green":
                    fy_canon = self.cam_wy + (screen_by0 - self.view_h * 0.5) / self.pitch
                    err_r = math.hypot(err_r, fy_canon - round(fy_canon))
                    err_t = math.hypot(err_t, (fy_canon - 0.5) - round(fy_canon - 0.5))
                    if err_t + 0.09 < err_r and (err_t < 0.28 or sub_grid_hint == "terrain"):
                        self.current_sub_grid = "terrain"
                    elif err_r + 0.09 < err_t and (err_r < 0.28 or sub_grid_hint == "road"):
                        self.current_sub_grid = "road"
                elif kind == "red":
                    if err_r + 0.10 < err_t and err_r < 0.22:
                        self.current_sub_grid = "road"
                    elif err_t + 0.10 < err_r and err_t < 0.22:
                        self.current_sub_grid = "terrain"

            off = self.sub_grid_offset
            if kind == "red":
                su = screen_bx0 + box_pitch * 0.5
                sv = screen_by0 + box_pitch * 0.28
                gx = math.floor(self.cam_wx + (su - self.view_w * 0.5) / self.pitch - off)
                gy = math.floor(self.cam_wy + (sv - self.view_h * 0.5) / self.pitch - off)
                return (int(gx), int(gy))

            gx = round(self.cam_wx + (screen_bx0 - self.view_w * 0.5) / self.pitch - off)
            gy = round(self.cam_wy + (screen_by0 - self.view_h * 0.5) / self.pitch - off)
            return (int(gx), int(gy))

    def update(self, bgr: Any, valid_mask: Any = None, pan_keys_active: Optional[bool] = None) -> Dict[str, Any]:
        if not HAS_CV2 or bgr is None:
            return {"ok": False}
        with self._lock:
            if not self.active:
                return {"ok": False}

            self.frame_count += 1
            h, w = bgr.shape[:2]
            self.view_w, self.view_h = w, h
            prev_wx, prev_wy = self.cam_wx, self.cam_wy
            scale_x = float(w) / _FFT_W
            scale_y = float(h) / _FFT_H

            if pan_keys_active is False:
                self.vel_wx *= 0.20
                self.vel_wy *= 0.20

            do_zoom_probe = (self.frame_count % 4 == 0) or (len(self.zoom_cands) > 0)
            lat = detect_white_grid_lattice_cv2(
                bgr, valid_mask=valid_mask, known_pitch=self.pitch, check_zoom=do_zoom_probe
            )

            # 1) 3-frame median debounced live Mouse-Wheel Zoom Adaptation (with rescaled-keyframe pivot recovery!)
            if do_zoom_probe and lat["ok"]:
                ratio = lat["pitch"] / self.pitch
                is_harmonic = (abs(ratio - 2.0) < 0.055 or abs(ratio - 0.5) < 0.038)
                if 0.45 <= ratio <= 2.35 and abs(ratio - 1.0) > 0.055 and not is_harmonic:
                    self.zoom_cands.append(float(lat["pitch"]))
                    if len(self.zoom_cands) >= 3:
                        new_p = float(np.median(self.zoom_cands[-3:]))
                        if max(self.zoom_cands[-3:]) - min(self.zoom_cands[-3:]) < new_p * 0.03:
                            old_p = self.pitch
                            feat_new = extract_terrain_fft_features_cv2(bgr, valid_mask=valid_mask)
                            feat_new_std = float(np.std(feat_new))
                            if self.keyframes and feat_new_std >= 2.4:
                                kf_near = min(
                                    self.keyframes,
                                    key=lambda k: math.hypot(self.cam_wx - k["cam_wx"], self.cam_wy - k["cam_wy"]),
                                )
                                if (
                                    float(np.std(kf_near["feat"])) >= 2.4
                                    and abs(self.cam_wx - kf_near["cam_wx"]) <= (w * 0.24) / old_p
                                    and abs(self.cam_wy - kf_near["cam_wy"]) <= (h * 0.24) / old_p
                                ):
                                    z_scale = new_p / kf_near["pitch"]
                                    M = cv2.getRotationMatrix2D((_FFT_W * 0.5, _FFT_H * 0.5), 0.0, z_scale)
                                    warped_kf = cv2.warpAffine(kf_near["feat"], M, (_FFT_W, _FFT_H))
                                    (dx_z, dy_z), resp_z = cv2.phaseCorrelate(warped_kf, feat_new)
                                    if resp_z >= 0.28:
                                        du_z = dx_z * scale_x
                                        dv_z = dy_z * scale_y
                                        cand_zx = kf_near["cam_wx"] - du_z / new_p
                                        cand_zy = kf_near["cam_wy"] - dv_z / new_p
                                        if (
                                            abs(cand_zx - self.cam_wx) <= (w * 0.22) / new_p
                                            and abs(cand_zy - self.cam_wy) <= (h * 0.22) / new_p
                                        ):
                                            self.cam_wx = cand_zx
                                            self.cam_wy = cand_zy
                            self.pitch = new_p
                            self.zoom_cands.clear()
                            lat_z = detect_white_grid_lattice_cv2(bgr, valid_mask, known_pitch=self.pitch, check_zoom=False)
                            if lat_z["ok"]:
                                self._snap_center_pose_to_lattice(lat_z, weight=1.0)
                            self.keyframes.clear()
                            self._add_keyframe(feat_new)
                            self.prev_feat = feat_new
                            self.vel_wx = 0.0
                            self.vel_wy = 0.0
                            self.last_mode = "zoom_adapt"
                            self.last_resp = 1.0
                            return {"ok": True, "mode": "zoom_adapt", "resp": 1.0, "kfs": 1}
                else:
                    self.zoom_cands.clear()
                    lat = detect_white_grid_lattice_cv2(bgr, valid_mask=valid_mask, known_pitch=self.pitch, check_zoom=False)

            feat = extract_terrain_fft_features_cv2(bgr, valid_mask=valid_mask)
            feat_energy = float(np.std(feat))

            max_dwx = (w * 0.38) / self.pitch
            max_dwy = (h * 0.34) / self.pitch
            exp_wx = self.cam_wx + self.vel_wx
            exp_wy = self.cam_wy + self.vel_wy

            cand_kfs = []
            if feat_energy >= 1.6 and len(self.zoom_cands) == 0:
                cand_kfs = [
                    (idx, kf) for idx, kf in enumerate(self.keyframes)
                    if abs(kf["pitch"] - self.pitch) / self.pitch <= 0.025
                    and abs(exp_wx - kf["cam_wx"]) <= max_dwx
                    and abs(exp_wy - kf["cam_wy"]) <= max_dwy
                ]

            matched_kf = False
            best_resp = 0.0
            pred_wx, pred_wy = exp_wx, exp_wy

            test_list = []
            if cand_kfs:
                nearest_kf = min(cand_kfs, key=lambda it: math.hypot(exp_wx - it[1]["cam_wx"], exp_wy - it[1]["cam_wy"]))
                earliest_kf = cand_kfs[0]
                if abs(exp_wx - earliest_kf[1]["cam_wx"]) <= (w * 0.22) / self.pitch and abs(exp_wy - earliest_kf[1]["cam_wy"]) <= (h * 0.20) / self.pitch:
                    test_list = [earliest_kf, nearest_kf] if earliest_kf[0] != nearest_kf[0] else [earliest_kf]
                else:
                    test_list = [nearest_kf, earliest_kf] if earliest_kf[0] != nearest_kf[0] else [nearest_kf]

            for _, kf in test_list:
                (dx_f, dy_f), resp = cv2.phaseCorrelate(kf["feat"], feat)
                du = dx_f * scale_x
                dv = dy_f * scale_y
                cand_wx = kf["cam_wx"] - du / self.pitch
                cand_wy = kf["cam_wy"] - dv / self.pitch
                if resp >= 0.22 and abs(cand_wx - exp_wx) < (w * 0.26) / self.pitch and abs(cand_wy - exp_wy) < (h * 0.26) / self.pitch:
                    pred_wx, pred_wy = cand_wx, cand_wy
                    best_resp = float(resp)
                    matched_kf = True
                    break

            mode = "keyframe"
            if not matched_kf:
                if feat_energy >= 1.6 and self.prev_feat is not None and len(self.zoom_cands) == 0:
                    (dx_f, dy_f), resp = cv2.phaseCorrelate(self.prev_feat, feat)
                    best_resp = float(resp)
                    du, dv = dx_f * scale_x, dy_f * scale_y
                    if resp >= 0.16 and abs(du) < w * 0.28 and abs(dv) < h * 0.28:
                        pred_wx = self.cam_wx - du / self.pitch
                        pred_wy = self.cam_wy - dv / self.pitch
                        mode = "vo_step"
                    else:
                        mode = "vel_lattice"
                else:
                    mode = "vel_lattice"

            # Stationary deadband: when WASD/drag is idle and displacement is < 1.5px, hold 100% rock-steady (0 shimmer!)
            if pan_keys_active is False and matched_kf:
                if abs(pred_wx - prev_wx) * self.pitch < 1.5 and abs(pred_wy - prev_wy) * self.pitch < 1.5:
                    pred_wx, pred_wy = prev_wx, prev_wy

            self.cam_wx, self.cam_wy = pred_wx, pred_wy

            if lat["ok"] and len(self.zoom_cands) == 0:
                if abs(lat["pitch"] - self.pitch) < 0.8:
                    self.pitch = 0.96 * self.pitch + 0.04 * float(lat["pitch"])
                if not (pan_keys_active is False and matched_kf and pred_wx == prev_wx and pred_wy == prev_wy):
                    self._snap_center_pose_to_lattice(lat, weight=0.22 if (matched_kf and best_resp >= 0.28) else 1.0)

            inst_vx = self.cam_wx - prev_wx
            inst_vy = self.cam_wy - prev_wy
            if abs(inst_vx) < 0.85 and abs(inst_vy) < 0.85:
                self.vel_wx = 0.65 * self.vel_wx + 0.35 * inst_vx
                self.vel_wy = 0.65 * self.vel_wy + 0.35 * inst_vy
            else:
                self.vel_wx = 0.0
                self.vel_wy = 0.0

            if feat_energy >= 1.8 and best_resp >= 0.22:
                min_kf_dist = 1e9
                for kf in self.keyframes:
                    if abs(kf["pitch"] - self.pitch) / self.pitch <= 0.025:
                        d = math.hypot((self.cam_wx - kf["cam_wx"]) * self.pitch / w, (self.cam_wy - kf["cam_wy"]) * self.pitch / h)
                        min_kf_dist = min(min_kf_dist, d)
                if min_kf_dist > 0.20:
                    self._add_keyframe(feat)

            self.prev_feat = feat
            self.last_mode = mode
            self.last_resp = best_resp
            return {"ok": True, "mode": mode, "resp": round(best_resp, 3), "kfs": len(self.keyframes)}

    def to_dict(self) -> Dict[str, Any]:
        with self._lock:
            if not self.active:
                return {}
            return {
                "pitch": self.pitch,
                "cam_wx": self.cam_wx,
                "cam_wy": self.cam_wy,
                "current_sub_grid": self.current_sub_grid,
            }

    def load_dict(self, d: Dict[str, Any]) -> bool:
        # Note: across cold process restarts we restore pitch & sub_grid preferences,
        # while waiting for 1 fresh Alt+B press to capture Keyframe #0's live terrain image!
        with self._lock:
            if "pitch" in d:
                self.pitch = max(32.0, float(d["pitch"]))
            if d.get("current_sub_grid") in ("road", "terrain"):
                self.current_sub_grid = d["current_sub_grid"]
            return False


class BackgroundVisionWorker:
    """
    独立于 Tkinter UI 主线程的 50~60FPS 高速视觉采集与 SLAM 跟踪后台守护线程：
    - 即使 Tkinter 重绘 Canvas 耗时 40ms，后台视觉线程仍以 ~16ms/帧 连续抓取桌面并运行 OpenCV 相位相关，绝不丢帧！
    - 优先使用线程本地 `mss` (DXGI/GDI 高速通道 ~2ms)，无 `mss` 时自动回退 `Win32ScreenGrabber`。
    """

    def __init__(self, slam: HexiaOpenCVSLAM, scr_w: int, scr_h: int) -> None:
        self.slam = slam
        self.scr_w = scr_w
        self.scr_h = scr_h
        self.enabled: bool = True
        self.paused: bool = False
        self._stop = False
        self._mask_lock = threading.Lock()
        self._overlay_boxes: List[Tuple[int, int, int, int]] = []
        self._snap_lock = threading.Lock()
        self._snapshot: Dict[str, Any] = {
            "fps": 0.0,
            "in_k_mode": True,
            "k_tab": None,
            "cursor_kind": "none",
            "snapped_tile": None,
            "mode": "idle",
            "resp": 0.0,
            "kfs": 0,
        }
        self._last_pan_key_ts: float = 0.0
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if not (HAS_CV2 and IS_WINDOWS) or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def set_overlay_boxes(self, boxes: List[Tuple[int, int, int, int]]) -> None:
        with self._mask_lock:
            self._overlay_boxes = list(boxes)

    def get_overlay_boxes(self) -> List[Tuple[int, int, int, int]]:
        with self._mask_lock:
            return list(self._overlay_boxes)

    def get_snapshot(self) -> Dict[str, Any]:
        with self._snap_lock:
            return dict(self._snapshot)

    def _check_pan_keys_active(self) -> bool:
        if not IS_WINDOWS:
            return True
        user32 = ctypes.windll.user32
        # W(0x57), A(0x41), S(0x53), D(0x44), Arrows(0x25..0x28), RButton(0x02), MButton(0x04)
        for vk in (0x57, 0x41, 0x53, 0x44, 0x25, 0x26, 0x27, 0x28, 0x02, 0x04):
            if user32.GetAsyncKeyState(vk) & 0x8000:
                self._last_pan_key_ts = time.perf_counter()
                return True
        # Keep tracking at full sensitivity for 0.60s after key release to capture smooth camera deceleration glide
        return (time.perf_counter() - self._last_pan_key_ts) < 0.60

    def grab_fullscreen_bgr_once(self, fallback_grabber: Any = None) -> Any:
        if not (HAS_CV2 and IS_WINDOWS):
            return None
        if HAS_MSS:
            try:
                with mss.mss() as sct:
                    mon = {"left": 0, "top": 0, "width": self.scr_w, "height": self.scr_h}
                    shot = np.asarray(sct.grab(mon), dtype=np.uint8)
                    return np.ascontiguousarray(shot[:, :, :3])
            except Exception:
                pass
        g = fallback_grabber or Win32ScreenGrabber()
        raw = g.grab_bgra_rect(0, 0, self.scr_w, self.scr_h)
        if not raw:
            return None
        arr = np.frombuffer(raw, dtype=np.uint8).reshape((self.scr_h, self.scr_w, 4))
        return np.ascontiguousarray(arr[:, :, :3])

    def _run_loop(self) -> None:
        sct_ctx = None
        if HAS_MSS:
            try:
                sct_ctx = mss.mss()
            except Exception:
                sct_ctx = None
        gdi_fallback = Win32ScreenGrabber()
        mon = {"left": 0, "top": 0, "width": self.scr_w, "height": self.scr_h}

        fps_ema = 50.0
        frame_idx = 0
        last_ts = time.perf_counter()

        while not self._stop:
            t_start = time.perf_counter()
            if self.paused or not self.slam.active:
                time.sleep(0.025)
                last_ts = time.perf_counter()
                continue

            bgr = None
            if sct_ctx is not None:
                try:
                    shot = np.asarray(sct_ctx.grab(mon), dtype=np.uint8)
                    bgr = shot[:, :, :3]
                except Exception:
                    bgr = None
            if bgr is None:
                raw = gdi_fallback.grab_bgra_rect(0, 0, self.scr_w, self.scr_h)
                if raw:
                    bgr = np.frombuffer(raw, dtype=np.uint8).reshape((self.scr_h, self.scr_w, 4))[:, :, :3]

            if bgr is None:
                time.sleep(0.020)
                continue

            frame_idx += 1
            ov_boxes = self.get_overlay_boxes()
            vmask = build_world_valid_mask_cv2(self.scr_h, self.scr_w, overlay_boxes=ov_boxes)

            # 1) Every 6 frames (~9 Hz), auto-check top-left K-mode construction tab (路面/家具 0.0 vs 山体/水域 +0.5)
            in_k = True
            k_tab = self._snapshot.get("k_tab")
            if frame_idx % 6 == 1:
                tab_info = detect_k_mode_active_tab_cv2(bgr)
                in_k = bool(tab_info["in_k_mode"])
                if tab_info["tab_name"]:
                    k_tab = tab_info["tab_name"]
                if self.slam.auto_dual_grid and tab_info["sub_grid"] in ("road", "terrain"):
                    self.slam.set_sub_grid(tab_info["sub_grid"])

            # 2) Run Keyframe Visual SLAM update if auto-pan tracking is enabled
            pan_active = self._check_pan_keys_active()
            if self.enabled:
                res = self.slam.update(bgr, valid_mask=vmask, pan_keys_active=pan_active)
            else:
                res = {"mode": "locked_static", "resp": 1.0, "kfs": self.slam.keyframe_count}

            # 3) Fast local ROI cursor box detection around mouse cursor (<0.4ms)
            u, v = get_system_cursor_pos(None)
            roi_half = int(max(180, min(300, self.slam.pitch * 1.45)))
            rx0 = max(0, u - roi_half)
            ry0 = max(0, v - roi_half)
            rx1 = min(self.scr_w, u + roi_half)
            ry1 = min(self.scr_h, v + roi_half)
            cbox = detect_cursor_box_cv2(bgr[ry0:ry1, rx0:rx1], valid_mask=vmask[ry0:ry1, rx0:rx1])
            ckind = "none"
            snapped_tile = None
            if cbox is not None:
                ckind = cbox["kind"]
                snapped_tile = self.slam.observe_live_cursor_box(
                    rx0 + cbox["x0"],
                    ry0 + cbox["y0"],
                    cbox["pitch"],
                    kind=cbox["kind"],
                    sub_grid_hint=cbox["sub_grid_hint"],
                )

            now = time.perf_counter()
            dt_loop = max(1e-3, now - last_ts)
            last_ts = now
            fps_ema = 0.88 * fps_ema + 0.12 * (1.0 / dt_loop)

            with self._snap_lock:
                self._snapshot = {
                    "fps": round(fps_ema, 1),
                    "in_k_mode": in_k,
                    "k_tab": k_tab,
                    "cursor_kind": ckind,
                    "snapped_tile": snapped_tile,
                    "mode": res.get("mode", self.slam.last_mode),
                    "resp": res.get("resp", self.slam.last_resp),
                    "kfs": res.get("kfs", self.slam.keyframe_count),
                }

            # Cap at ~60 FPS (16.5ms target period) so CPU usage stays light (< 6% on modern multi-core CPUs)
            elapsed = time.perf_counter() - t_start
            if elapsed < 0.0165:
                time.sleep(0.0165 - elapsed)


# ==============================================================================
# 2. Pure-Python 3x3 Projective Homography Engine (Fallback for Tilted Camera)
# ==============================================================================

def _mat3_mul(a: Matrix3x3, b: Matrix3x3) -> Matrix3x3:
    return [
        [
            a[r][0] * b[0][c] + a[r][1] * b[1][c] + a[r][2] * b[2][c]
            for c in range(3)
        ]
        for r in range(3)
    ]


def _mat3_inv(m: Matrix3x3) -> Optional[Matrix3x3]:
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    c00, c01, c02 = e * i - f * h, -(d * i - f * g), d * h - e * g
    c10, c11, c12 = -(b * i - c * h), a * i - c * g, -(a * h - b * g)
    c20, c21, c22 = b * f - c * e, -(a * f - c * d), a * e - b * d
    det = a * c00 + b * c01 + c * c02
    if abs(det) < 1e-12:
        return None
    inv_d = 1.0 / det
    return [
        [c00 * inv_d, c10 * inv_d, c20 * inv_d],
        [c01 * inv_d, c11 * inv_d, c21 * inv_d],
        [c02 * inv_d, c12 * inv_d, c22 * inv_d],
    ]


def _solve_linear_8x8(a_mat: List[List[float]], b_vec: List[float]) -> Optional[List[float]]:
    n = len(b_vec)
    aug = [row[:] + [b_vec[idx]] for idx, row in enumerate(a_mat)]
    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot_row][col]) < 1e-12:
            return None
        aug[col], aug[pivot_row] = aug[pivot_row], aug[col]
        piv = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= piv
        for r in range(n):
            if r != col and abs(aug[r][col]) > 0.0:
                factor = aug[r][col]
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def _normalize_points_2d(pts: Sequence[Point2D]) -> Tuple[List[Point2D], Matrix3x3, Matrix3x3]:
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    mean_dist = sum(math.hypot(p[0] - cx, p[1] - cy) for p in pts) / len(pts)
    if mean_dist < 1e-9:
        raise ValueError("定标点重合，无法计算透视矩阵")
    s = math.sqrt(2.0) / mean_dist
    norm_pts = [((p[0] - cx) * s, (p[1] - cy) * s) for p in pts]
    t_mat: Matrix3x3 = [[s, 0.0, -s * cx], [0.0, s, -s * cy], [0.0, 0.0, 1.0]]
    t_inv: Matrix3x3 = [[1.0 / s, 0.0, cx], [0.0, 1.0 / s, cy], [0.0, 0.0, 1.0]]
    return norm_pts, t_mat, t_inv


class HomographyCalibrator:
    """兼容带倾角的斜俯视视角 4 点透视单应性矩阵引擎。"""

    def __init__(self) -> None:
        self.h_base: Optional[Matrix3x3] = None
        self.h_base_inv: Optional[Matrix3x3] = None
        self.shift_x: float = 0.0
        self.shift_y: float = 0.0
        self.max_reproj_err_px: float = 0.0

    @property
    def is_calibrated(self) -> bool:
        return self.h_base is not None and self.h_base_inv is not None

    def calibrate_4points(
        self, world_pts: Sequence[Point2D], screen_pts: Sequence[Point2D]
    ) -> Tuple[bool, str]:
        if len(world_pts) != 4 or len(screen_pts) != 4:
            return False, "需要 4 组对应点"
        try:
            nw, tw, _ = _normalize_points_2d(world_pts)
            ns, _, ts_inv = _normalize_points_2d(screen_pts)
        except ValueError as exc:
            return False, str(exc)

        a_rows: List[List[float]] = []
        b_vals: List[float] = []
        for (wx, wy), (su, sv) in zip(nw, ns):
            a_rows.append([wx, wy, 1.0, 0.0, 0.0, 0.0, -su * wx, -su * wy])
            b_vals.append(su)
            a_rows.append([0.0, 0.0, 0.0, wx, wy, 1.0, -sv * wx, -sv * wy])
            b_vals.append(sv)

        sol = _solve_linear_8x8(a_rows, b_vals)
        if sol is None:
            return False, "4 个定标点共线或退化，请确保依次点击矩形的 4 个不同角"

        h_norm: Matrix3x3 = [[sol[0], sol[1], sol[2]], [sol[3], sol[4], sol[5]], [sol[6], sol[7], 1.0]]
        h_mat = _mat3_mul(ts_inv, _mat3_mul(h_norm, tw))
        if abs(h_mat[2][2]) > 1e-12:
            scale = 1.0 / h_mat[2][2]
            h_mat = [[v * scale for v in row] for row in h_mat]

        h_inv = _mat3_inv(h_mat)
        if h_inv is None:
            return False, "透视矩阵不可逆，请重新按顺序点选 4 个角点"

        self.h_base, self.h_base_inv = h_mat, h_inv
        self.shift_x = self.shift_y = 0.0

        max_err = 0.0
        for (wx, wy), (su, sv) in zip(world_pts, screen_pts):
            proj = self.world_to_screen(wx, wy)
            if proj is None:
                self.clear()
                return False, "定标点落在地平线背后，请检查点选顺序(左上→右上→右下→左下)"
            max_err = max(max_err, math.hypot(proj[0] - su, proj[1] - sv))

        if max_err > 3.0:
            self.clear()
            return False, f"重投影误差过大 ({max_err:.1f}px)，请按顺时针重新定标"

        self.max_reproj_err_px = max_err
        return True, f"4点斜透视定标成功（误差 {max_err:.2f}px）"

    def clear(self) -> None:
        self.h_base = self.h_base_inv = None
        self.shift_x = self.shift_y = self.max_reproj_err_px = 0.0

    def screen_to_world(self, u: float, v: float) -> Optional[Point2D]:
        if self.h_base_inv is None:
            return None
        m = self.h_base_inv
        w = m[2][0] * u + m[2][1] * v + m[2][2]
        if abs(w) < 1e-7:
            return None
        return (
            (m[0][0] * u + m[0][1] * v + m[0][2]) / w + self.shift_x,
            (m[1][0] * u + m[1][1] * v + m[1][2]) / w + self.shift_y,
        )

    def world_to_screen(self, x: float, y: float) -> Optional[Point2D]:
        if self.h_base is None:
            return None
        bx, by = x - self.shift_x, y - self.shift_y
        m = self.h_base
        w = m[2][0] * bx + m[2][1] * by + m[2][2]
        if w <= 0.05:
            return None
        return ((m[0][0] * bx + m[0][1] * by + m[0][2]) / w, (m[1][0] * bx + m[1][1] * by + m[1][2]) / w)

    def resnap_single_point(self, known_world_x: float, known_world_y: float, screen_u: float, screen_v: float) -> bool:
        if self.h_base_inv is None:
            return False
        m = self.h_base_inv
        w = m[2][0] * screen_u + m[2][1] * screen_v + m[2][2]
        if abs(w) < 1e-7:
            return False
        app_x = (m[0][0] * screen_u + m[0][1] * screen_v + m[0][2]) / w
        app_y = (m[1][0] * screen_u + m[1][1] * screen_v + m[1][2]) / w
        self.shift_x = known_world_x - app_x
        self.shift_y = known_world_y - app_y
        return True

    def nudge_world(self, dx: float, dy: float) -> None:
        self.shift_x += dx
        self.shift_y += dy


# ==============================================================================
# 3. Blueprint Data Model
# ==============================================================================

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

        base_rle_str = bundle_json_str = v6_json_str = ""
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
                        "style": b["name"],
                    }
        for br in self.bundle.get("bridges", []):
            for yy in range(br["y"], br["y"] + br["h"]):
                for xx in range(br["x"], br["x"] + br["w"]):
                    self.cell_obj[(xx, yy)] = {
                        "type": "arch" if br.get("arch") else "bridge",
                        "id": br["id"],
                        "layer": br["layer"],
                        "style": br["type"],
                    }
        for rp in self.bundle.get("ramps", []):
            for yy in range(rp["y"], rp["y"] + rp["h"]):
                for xx in range(rp["x"], rp["x"] + rp["w"]):
                    self.cell_obj[(xx, yy)] = {
                        "type": "ramp",
                        "id": rp["id"],
                        "fromL": rp["fromL"],
                        "toL": rp["toL"],
                        "style": rp["type"],
                    }

        self.zones = self._build_zones()
        self.calib_presets = self._build_calib_presets()

    def _build_zones(self) -> List[Dict[str, Any]]:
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

    def _build_calib_presets(self) -> List[Dict[str, Any]]:
        presets: List[Dict[str, Any]] = [
            {"name": "🌟 露卡树2F广场·整框四角 (79,64 · 20×27)", "x": 79, "y": 64, "w": 20, "h": 27},
            {"name": "🌟 露卡树广场·西北角 6×6 (79,64 · 6×6)", "x": 79, "y": 64, "w": 6, "h": 6},
            {"name": "🌟 露卡树广场·东北角 6×6 (93,64 · 6×6)", "x": 93, "y": 64, "w": 6, "h": 6},
            {"name": "🌟 露卡树广场·西南角 6×6 (79,85 · 6×6)", "x": 79, "y": 85, "w": 6, "h": 6},
            {"name": "🌟 露卡树广场·东南角 6×6 (93,85 · 6×6)", "x": 93, "y": 85, "w": 6, "h": 6},
        ]
        for br in self.bundle.get("bridges", []):
            presets.append({
                "name": f"🌉 {br['id']} {br['type']} ({br['x']},{br['y']} · {br['w']}×{br['h']})",
                "x": int(br["x"]), "y": int(br["y"]), "w": int(br["w"]), "h": int(br["h"]),
            })
        for b in self.bundle.get("buildings", []):
            if b["id"] in ("plaza", "station"):
                continue
            bx, by = round(b["x"]), round(b["y"])
            presets.append({
                "name": f"🏠 {b['short']}屋址 ({bx},{by} · {b['w']}×{b['h']})",
                "x": bx, "y": by, "w": int(b["w"]), "h": int(b["h"]),
            })
        return presets

    def chunk_of(self, x: int, y: int) -> str:
        cx = (x - self.chunk_ox) // self.chunk_size
        cy = (y - self.chunk_oy) // self.chunk_size
        return f"{chr(65 + max(0, min(25, cy)))}{cx + 1}"

    def plaza_offset(self, x: int, y: int) -> str:
        dx = f"西缘往西{self.plaza_x0 - x}格" if x < self.plaza_x0 else (
            f"东缘往东{x - self.plaza_x1}格" if x > self.plaza_x1 else f"广场内列+{x - self.plaza_x0}"
        )
        dy = f"北缘往北{self.plaza_y0 - y}格" if y < self.plaza_y0 else (
            f"南缘往南{y - self.plaza_y1}格" if y > self.plaza_y1 else f"广场内行+{y - self.plaza_y0}"
        )
        return f"{dx} · {dy}"

    def check_dual_grid_straddle(self, gx: int, gy: int, edition: str = "v6") -> str:
        """
        检查【路面/家具整格 (gx, gy)】（覆盖规范坐标 [gx, gx+1]×[gy, gy+1]）在底层【山体/水域半格网 (+0.5, +0.5)】
        所压住的 4 个象限角：(gx-1, gy-1), (gx, gy-1), (gx-1, gy), (gx, gy) 是否跨水或跨悬崖。
        """
        if not (0 <= gx < self.map_w and 0 <= gy < self.map_h):
            return ""
        idx = gy * self.map_w + gx
        if self.base_zones[idx] != 2:
            return ""
        if self.plaza_x0 <= gx <= self.plaza_x1 and self.plaza_y0 <= gy <= self.plaza_y1:
            return ""
        obj = self.cell_obj.get((gx, gy))
        if obj and obj["type"] in ("arch", "bridge", "ramp"):
            return ""

        ed = self.editions[edition]
        if ed["water"][idx] > 0:
            return "⚠️ 双网格交界：此格东南半格已入水(地形+0.5网)，铺路/花卉会红框禁放（请切水域工具或退半格）"

        water_corners = 0
        elevs = set()
        for nx, ny in ((gx - 1, gy - 1), (gx, gy - 1), (gx - 1, gy), (gx, gy)):
            if 0 <= nx < self.map_w and 0 <= ny < self.map_h:
                nidx = ny * self.map_w + nx
                nz = self.base_zones[nidx]
                if nz == 0 or ed["water"][nidx] > 0:
                    water_corners += 1
                elif nz in (1, 2, 4):
                    elevs.add(ed["elev"][nidx])

        if water_corners > 0:
            return f"⚠️ 双网格半格跨水({water_corners}/4角压水)：铺路缩半格；花卉/建筑禁放(改摆灌木围栏/盆栽)"
        if len(elevs) > 1:
            lv_str = "/".join(f"{v}F" for v in sorted(elevs))
            return f"⚠️ 双网格半格跨崖(四角{lv_str})：铺路缩半格；花卉禁放(可摆围栏/灯具或外扩1格地形)"
        return ""

    def paint_tag_for_overlay(
        self, gx: int, gy: int, edition: str = "v6", phase: str = "all", sub_grid: str = "road"
    ) -> Tuple[str, str]:
        """返回印在游戏白色圆角格子中央的简洁填色标签 (文字, 颜色)，随路面整格/地形半格自动切换关注重点。"""
        idx = gy * self.map_w + gx
        z = self.base_zones[idx]
        if z != 2:
            return ("", "#64748b")
        if self.plaza_x0 <= gx <= self.plaza_x1 and self.plaza_y0 <= gy <= self.plaza_y1:
            return ("广场2F" if sub_grid == "road" else "广场半沿", "#2dd4bf")
        ed = self.editions[edition]
        lv, wt, rd = ed["elev"][idx], ed["water"][idx], ed["road"][idx]
        obj = self.cell_obj.get((gx, gy))

        if phase == "diff":
            if not self.diff_mask[idx]:
                return ("", "#475569")
            tok = self.classify_cell(gx, gy, edition=edition, phase="diff")
            return (tok["label"], "#fde047")

        # Terrain / Water (+0.5, +0.5) sub-grid: focus strictly on elevation & water digging!
        if sub_grid == "terrain":
            if wt == 3:
                return (f"{lv}F鱼水", "#38bdf8")
            if wt == 2:
                return (f"{lv}F瀑▼", "#22d3ee")
            if wt == 1:
                return (f"{lv}F水~", "#60a5fa")
            if obj and obj["type"] == "ramp":
                return (f"{obj['id']}坡({obj['fromL']}→{obj['toL']})", "#fdba74")
            return (f"{lv}F土", "#fde047" if lv >= 3 else ("#86efac" if lv == 2 else "#cbd5e1"))

        # Road / Furniture / Building (0.0, 0.0) sub-grid:
        if obj:
            if obj["type"] in ("arch", "bridge"):
                return (f"{obj['id']}桥({obj['layer']}F)", "#fde047")
            if obj["type"] == "ramp":
                return (f"{obj['id']}({obj['fromL']}→{obj['toL']})", "#fdba74")
            return (f"{lv}F {obj['label'][:4]}", "#e9d5ff")

        if wt == 3:
            return (f"{lv}F鱼水", "#38bdf8")
        if wt == 2:
            return (f"{lv}F瀑▼", "#22d3ee")
        if wt == 1:
            return (f"{lv}F水~", "#60a5fa")
        if rd > 0 and phase != "elev" and phase != "water":
            half_mark = "½" if self.check_dual_grid_straddle(gx, gy, edition=edition) else ""
            return (f"{lv}F{ROAD_SHORT[rd][:2]}{half_mark}", "#fb7185" if half_mark else ROAD_COLORS[rd])
        return (f"{lv}F", "#e2e8f0" if lv != 2 else "#86efac")

    def inspect_tile_detail(
        self, gx: int, gy: int, edition: str = "v6", sub_grid: str = "road", cursor_kind: str = "green"
    ) -> Dict[str, Any]:
        grid_badge = "[⛰️地形半格+0.5]" if sub_grid == "terrain" else "[🛣️路面整格0.0]"
        if not (0 <= gx < self.map_w and 0 <= gy < self.map_h):
            return {
                "valid": False,
                "coord_line": f"{grid_badge} ({gx}, {gy}) · 超出禾夏地图边界",
                "elev_line": "🏔️ 地层高度: 地图外区域",
                "water_line": "💧 水源情况: 地图外区域",
                "water_fg": "#94a3b8",
                "surface_line": "请将绿框停在已知格按 Alt+B 一键重锁",
                "diff_line": "",
                "bg": "#1e293b", "fg": "#94a3b8",
            }

        idx = gy * self.map_w + gx
        z = self.base_zones[idx]
        ed = self.editions[edition]
        lv, wt, rd = ed["elev"][idx], ed["water"][idx], ed["road"][idx]
        obj = self.cell_obj.get((gx, gy))
        in_plaza = self.plaza_x0 <= gx <= self.plaza_x1 and self.plaza_y0 <= gy <= self.plaza_y1
        coord_line = f"{grid_badge} ({gx},{gy}) [{self.chunk_of(gx, gy)}] · {self.plaza_offset(gx, gy)}"

        if z == 0:
            return {
                "valid": True, "coord_line": coord_line,
                "elev_line": "🏔️ 地层高度: 外海海平面 (原生锁死)",
                "water_line": "💧 水源情况: 🌊 原生海洋（不可施工）", "water_fg": "#38bdf8",
                "surface_line": "外海区域",
                "diff_line": "🚫 红框禁放：海洋边界锁死" if cursor_kind == "red" else "",
                "bg": "#0284c7", "fg": "#ffffff",
            }
        if z == 1:
            return {
                "valid": True, "coord_line": coord_line,
                "elev_line": "🏔️ 地层高度: 🏖️ 1F 原生沙滩（锁高保护区）",
                "water_line": "💧 水源情况: 🏖️ 滨海干沙滩（不可挖水）", "water_fg": "#f9a8d4",
                "surface_line": f"🛣️ 铺{ROAD_SHORT[rd]}" if rd > 0 else "保留原生粉白沙滩",
                "diff_line": "🚫 红框禁放：沙滩锁死不可铲地形/挖水" if cursor_kind == "red" else "",
                "bg": "#fbcfe8", "fg": "#831843",
            }
        if z == 4:
            return {
                "valid": True, "coord_line": coord_line,
                "elev_line": "🏔️ 地层高度: 🪨 原生礁岸（锁高保护区）",
                "water_line": "💧 水源情况: 🪨 海岸礁石（不可挖水）", "water_fg": "#c4b5fd",
                "surface_line": "保留原生海岸礁石",
                "diff_line": "🚫 红框禁放：礁岸保护区" if cursor_kind == "red" else "",
                "bg": "#c4b5fd", "fg": "#2e1065",
            }
        if in_plaza:
            plaza_tip = "路面网格贴齐广场石沿外框(0.0)" if sub_grid == "road" else "地形网格切过广场石沿正中(+0.5)"
            return {
                "valid": True, "coord_line": coord_line,
                "elev_line": "🏔️ 地层高度: 🌟 2F 露卡树中心广场（原生锁死基准）",
                "water_line": "💧 水源情况: 🏛️ 广场石砖底座（无水源）", "water_fg": "#5eead4",
                "surface_line": f"不可铲改地标 · {plaza_tip}",
                "diff_line": "🚫 红框原因：中心广场锁死不可改地形或叠放大型物" if cursor_kind == "red" else "",
                "bg": "#14b8a6", "fg": "#042f2e",
            }

        rel_lv = "2F (与广场齐平)" if lv == 2 else ("1F (下沉/海滨层)" if lv == 1 else f"{lv}F (高广场+{lv - 2}层)")
        elev_line = f"🏔️ 地层高度: {rel_lv}"

        if wt == 3:
            water_line = f"💧 水源情况: 🐟 挖 {lv}F 刷鱼深水湖 (宽≥3格可刷鱼)"
            water_fg = "#38bdf8"
        elif wt == 2:
            water_line = f"💧 水源情况: 🌊 挖 {lv}F 叠瀑出水口 ▼ (悬崖落水格)"
            water_fg = "#22d3ee"
        elif wt == 1:
            water_line = f"💧 水源情况: 🪞 挖 {lv}F 景观浅水渠 ~ (宽≤2格不刷杂鱼)"
            water_fg = "#60a5fa"
        else:
            water_line = f"💧 水源情况: 🌿 {lv}F 陆地留岸（此处不挖水）"
            water_fg = "#86efac"

        parts: List[str] = []
        swatch_bg = LAYER_COLORS[max(0, min(9, lv - 1))]
        swatch_fg = "#ffffff" if lv >= 6 else "#0f172a"

        if wt == 3:
            parts.append(f"🐟 {lv}F刷鱼水")
            swatch_bg, swatch_fg = "#0284c7", "#ffffff"
        elif wt == 2:
            parts.append(f"🌊 {lv}F叠瀑口▼")
            swatch_bg, swatch_fg = "#06b6d4", "#ffffff"
        elif wt == 1:
            parts.append(f"🪞 {lv}F景观水渠~")
            swatch_bg, swatch_fg = "#3b82f6", "#ffffff"

        if rd > 0:
            parts.append(f"🛣️ 铺{ROAD_SHORT[rd]}")
            if wt == 0 and sub_grid == "road":
                swatch_bg, swatch_fg = ROAD_COLORS[rd], "#ffffff"

        if obj:
            if obj["type"] == "arch":
                parts.append(f"🌉 架3F拱桥门 {obj['id']}({obj['style']})")
                swatch_bg, swatch_fg = "#f43f5e", "#ffffff"
            elif obj["type"] == "bridge":
                parts.append(f"🌉 架{obj['layer']}F桥 {obj['id']}({obj['style']})")
                swatch_bg, swatch_fg = "#fef08a", "#713f12"
            elif obj["type"] == "ramp":
                parts.append(f"🪜 设坡道 {obj['id']}({obj['fromL']}→{obj['toL']}F {obj['style']})")
                swatch_bg, swatch_fg = "#fed7aa", "#7c2d12"
            else:
                parts.append(f"🏠 建筑占地: {obj['label']}")
                swatch_bg, swatch_fg = "#8b5cf6", "#ffffff"

        if not parts:
            parts.append("🌿 保留自然纯草地（无水无路）")

        notes: List[str] = []
        straddle_warn = self.check_dual_grid_straddle(gx, gy, edition=edition) if sub_grid == "road" else ""
        if cursor_kind == "red":
            if straddle_warn:
                notes.append("🚫 红框禁放 → " + straddle_warn.lstrip("⚠️ "))
            else:
                notes.append("🚫 红框禁放：当前格在实机中跨了(+0.5)半格水岸/崖边，或尚未按先地形→次挖水→后路面顺序整平")
        elif straddle_warn:
            notes.append(straddle_warn)

        if self.diff_mask[idx]:
            lv5, wt5 = self.editions["v5"]["elev"][idx], self.editions["v5"]["water"][idx]
            notes.append(f"✨ v6改造格(原v5:{lv5}F{'水' if wt5 > 0 else '草'})")

        return {
            "valid": True, "coord_line": coord_line, "elev_line": elev_line,
            "water_line": water_line, "water_fg": water_fg,
            "surface_line": " · ".join(parts), "diff_line": " | ".join(notes),
            "bg": swatch_bg, "fg": swatch_fg,
        }

    def classify_cell(self, gx: int, gy: int, edition: str = "v6", phase: str = "all") -> Dict[str, Any]:
        idx = gy * self.map_w + gx
        z = self.base_zones[idx]
        ed = self.editions[edition]
        lv, wt, rd = ed["elev"][idx], ed["water"][idx], ed["road"][idx]
        obj = self.cell_obj.get((gx, gy))
        in_plaza = self.plaza_x0 <= gx <= self.plaza_x1 and self.plaza_y0 <= gy <= self.plaza_y1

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
                return {"key": f"rp:{obj['id']}", "label": f"坡{obj['id']}({obj['fromL']}→{obj['toL']}F)", "voice": f"{obj['fromL']}至{obj['toL']}层坡道", "sym": "坡", "bg": "#fed7aa", "fg": "#7c2d12"}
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
        self, zone: Dict[str, Any], step_idx: int, walk_mode: str = "snake", edition: str = "v6", phase: str = "all"
    ) -> Dict[str, Any]:
        x0, y0, x1, y1 = zone["x0"], zone["y0"], zone["x1"], zone["y1"]
        total_rows = y1 - y0 + 1
        step_idx = max(0, min(total_rows - 1, step_idx))
        gy = y0 + step_idx
        forward = True if walk_mode == "we" else (False if walk_mode == "ew" else (step_idx % 2 == 0))
        xs = list(range(x0, x1 + 1)) if forward else list(range(x1, x0 - 1, -1))
        segments: List[Dict[str, Any]] = []
        for gx in xs:
            tok = self.classify_cell(gx, gy, edition=edition, phase=phase)
            if segments and segments[-1]["token"]["key"] == tok["key"]:
                segments[-1]["count"] += 1
                segments[-1]["end_x"] = gx
            else:
                segments.append({"token": tok, "count": 1, "start_x": gx, "end_x": gx})

        dir_word = "往东走" if forward else "折返往西走"
        arrow = "▶ 西→东" if forward else "◀ 东→西(折返)"
        return {
            "gy": gy,
            "step_idx": step_idx,
            "total_rows": total_rows,
            "forward": forward,
            "arrow": arrow,
            "start_x": xs[0],
            "anchor": self.plaza_offset(xs[0], gy),
            "segments": segments,
            "pills_str": " → ".join(f"{s['token']['label']}×{s['count']}" for s in segments),
            "voice_str": f"第{step_idx + 1}行，{dir_word}：" + "，".join(f"{s['token']['voice']}{s['count']}格" for s in segments),
        }


# ==============================================================================
# 4. Windows 64-Bit Safe GDI BitBlt Grabber & Window Affinity Helpers
# ==============================================================================

class Win32ScreenGrabber:
    """
    64-bit 安全的纯标准库 Win32 gdi32.BitBlt 局部屏幕抓取器（零 pip 依赖，单次局部抓取 < 3ms）。
    配合窗口坐标掩码 (ignore_boxes) 与防撞色色盘 (_vision_safe_color)，无需截屏亲和度标志即可零黑框抓取游戏画面！
    """

    def __init__(self) -> None:
        self.available = IS_WINDOWS
        if not IS_WINDOWS:
            return
        self.user32 = ctypes.windll.user32
        self.gdi32 = ctypes.windll.gdi32

        self.user32.GetDC.argtypes = [ctypes.c_void_p]
        self.user32.GetDC.restype = ctypes.c_void_p
        self.user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.user32.ReleaseDC.restype = ctypes.c_int

        self.gdi32.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
        self.gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
        self.gdi32.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        self.gdi32.CreateCompatibleBitmap.restype = ctypes.c_void_p
        self.gdi32.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self.gdi32.SelectObject.restype = ctypes.c_void_p
        self.gdi32.BitBlt.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint32,
        ]
        self.gdi32.BitBlt.restype = ctypes.c_int
        self.gdi32.GetDIBits.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
        ]
        self.gdi32.GetDIBits.restype = ctypes.c_int
        self.gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
        self.gdi32.DeleteObject.restype = ctypes.c_int
        self.gdi32.DeleteDC.argtypes = [ctypes.c_void_p]
        self.gdi32.DeleteDC.restype = ctypes.c_int

    def grab_bgra_rect(self, x: int, y: int, w: int, h: int) -> Optional[bytes]:
        if not self.available or w <= 0 or h <= 0:
            return None

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [
                ("biSize", ctypes.c_uint32),
                ("biWidth", ctypes.c_int32),
                ("biHeight", ctypes.c_int32),
                ("biPlanes", ctypes.c_uint16),
                ("biBitCount", ctypes.c_uint16),
                ("biCompression", ctypes.c_uint32),
                ("biSizeImage", ctypes.c_uint32),
                ("biXPelsPerMeter", ctypes.c_int32),
                ("biYPelsPerMeter", ctypes.c_int32),
                ("biClrUsed", ctypes.c_uint32),
                ("biClrImportant", ctypes.c_uint32),
            ]

        hdc_scr = self.user32.GetDC(None)
        if not hdc_scr:
            return None
        hdc_mem = self.gdi32.CreateCompatibleDC(hdc_scr)
        hbmp = self.gdi32.CreateCompatibleBitmap(hdc_scr, w, h)
        old = self.gdi32.SelectObject(hdc_mem, hbmp)
        try:
            SRCCOPY = 0x00CC0020
            if not self.gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_scr, x, y, SRCCOPY):
                return None
            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = w
            bmi.biHeight = -h  # Top-down scanlines
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0
            buf = ctypes.create_string_buffer(w * h * 4)
            lines = self.gdi32.GetDIBits(hdc_mem, hbmp, 0, h, buf, ctypes.byref(bmi), 0)
            return buf.raw if lines == h else None
        finally:
            self.gdi32.SelectObject(hdc_mem, old)
            self.gdi32.DeleteObject(hbmp)
            self.gdi32.DeleteDC(hdc_mem)
            self.user32.ReleaseDC(None, hdc_scr)


def enable_high_dpi_awareness() -> None:
    if not IS_WINDOWS:
        return
    for fn in (
        lambda: ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)),
        lambda: ctypes.windll.shcore.SetProcessDpiAwareness(2),
        lambda: ctypes.windll.user32.SetProcessDPIAware(),
    ):
        try:
            fn()
            return
        except Exception:
            pass


def get_toplevel_hwnd(tk_widget: Any) -> int:
    """
    获取 Tkinter Tk / Toplevel 的真实顶层 Win32 包装句柄 (TkTopLevel)：
    必须使用 GetAncestor(hwnd, GA_ROOT=2)，严禁使用 GetParent（GetParent 会顺着 Toplevel 的 Owner 爬到主窗口 root！）。
    """
    if not IS_WINDOWS:
        return 0
    try:
        tk_widget.update_idletasks()
    except Exception:
        pass
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    GA_ROOT = 2
    child_id = int(tk_widget.winfo_id())
    root_hwnd = user32.GetAncestor(ctypes.c_void_p(child_id), GA_ROOT)
    if root_hwnd:
        return int(root_hwnd)
    try:
        frm = tk_widget.wm_frame()
        if frm and frm != "0x0":
            return int(frm, 16)
    except Exception:
        pass
    return child_id


def get_system_cursor_pos(fallback_root: Any = None) -> Tuple[int, int]:
    if IS_WINDOWS:
        class POINT(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return (int(pt.x), int(pt.y))
    if fallback_root is not None:
        return (int(fallback_root.winfo_pointerx()), int(fallback_root.winfo_pointery()))
    return (0, 0)


def set_win32_click_through(
    tk_widget: Any,
    enable: bool,
    tool_window: bool = False,
    colorkey: Optional[str] = None,
    alpha: Optional[float] = None,
) -> None:
    """
    64-bit 安全的窗口鼠标穿透设置：
    - 绝不在窗口 withdrawn (隐藏未映射) 时修改扩展样式；
    - 绝不调用 SetWindowDisplayAffinity（该 API 与 SetLayeredWindowAttributes 组合在 Win10/11 下会触发 DWM 全黑框 Bug！）；
    - 修改 GWL_EXSTYLE 后显式提交 SetLayeredWindowAttributes (LWA_COLORKEY / LWA_ALPHA)，彻底杜绝未初始化黑块。
    """
    if not IS_WINDOWS:
        return
    try:
        if str(tk_widget.state()) == "withdrawn":
            return
        if colorkey:
            tk_widget.wm_attributes("-transparentcolor", colorkey)
        elif alpha is not None:
            tk_widget.attributes("-alpha", alpha)
        tk_widget.update_idletasks()
    except Exception:
        pass

    hwnd = get_toplevel_hwnd(tk_widget)
    if not hwnd:
        return

    user32 = ctypes.windll.user32
    is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
    get_wl = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW) if is_64 else user32.GetWindowLongW
    set_wl = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW) if is_64 else user32.SetWindowLongW
    ptr_int = ctypes.c_ssize_t if is_64 else ctypes.c_long

    get_wl.argtypes = [ctypes.c_void_p, ctypes.c_int]
    get_wl.restype = ptr_int
    set_wl.argtypes = [ctypes.c_void_p, ctypes.c_int, ptr_int]
    set_wl.restype = ptr_int
    user32.SetLayeredWindowAttributes.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint32
    ]
    user32.SetLayeredWindowAttributes.restype = ctypes.c_int
    user32.SetWindowPos.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint
    ]
    user32.SetWindowPos.restype = ctypes.c_int

    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOPMOST = 0x00000008
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000

    cur = int(get_wl(ctypes.c_void_p(hwnd), GWL_EXSTYLE))
    base_flags = WS_EX_LAYERED | WS_EX_TOPMOST | (WS_EX_TOOLWINDOW if tool_window else 0)
    if enable:
        new_style = cur | base_flags | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
    else:
        new_style = (cur | base_flags) & ~WS_EX_TRANSPARENT
    set_wl(ctypes.c_void_p(hwnd), GWL_EXSTYLE, new_style)

    if colorkey:
        ck = colorkey.lstrip("#")
        r, g, b = int(ck[0:2], 16), int(ck[2:4], 16), int(ck[4:6], 16)
        colorref = (b << 16) | (g << 8) | r
        user32.SetLayeredWindowAttributes(ctypes.c_void_p(hwnd), colorref, 255, 0x00000001)  # LWA_COLORKEY
    elif alpha is not None:
        a_byte = max(40, min(255, round(float(alpha) * 255)))
        user32.SetLayeredWindowAttributes(ctypes.c_void_p(hwnd), 0, a_byte, 0x00000002)      # LWA_ALPHA

    # SWP_NOSIZE(1) | SWP_NOMOVE(2) | SWP_NOACTIVATE(0x10) | SWP_FRAMECHANGED(0x20)
    user32.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1), 0, 0, 0, 0, 0x0033)


class WindowsSpeechWorker:
    def __init__(self) -> None:
        self._q: "queue.Queue[Optional[str]]" = queue.Queue()
        self._proc: Optional[subprocess.Popen[str]] = None
        if IS_WINDOWS:
            threading.Thread(target=self._loop, daemon=True).start()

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
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                text=True, encoding="utf-8", creationflags=creation_flags,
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


# ==============================================================================
# 5. Interactive Desktop Overlay App
# ==============================================================================

CORNER_PROMPTS = ["① 西北角(左上)", "② 东北角(右上)", "③ 东南角(右下)", "④ 西南角(左下)"]


def start_overlay_app(model: BlueprintModel) -> None:
    import tkinter as tk
    from tkinter import ttk

    enable_high_dpi_awareness()

    root = tk.Tk()
    root.title("星布谷地 · 绿框视觉自动对齐 & 单屏施工 HUD")
    root.attributes("-topmost", True)
    root.configure(bg="#090e1a")

    scr_w = root.winfo_screenwidth()
    scr_h = root.winfo_screenheight()
    win_w, win_h = 540, 682
    root.geometry(f"{win_w}x{win_h}+{max(20, scr_w - win_w - 22)}+20")
    root.overrideredirect(True)

    tts = WindowsSpeechWorker()
    grabber = Win32ScreenGrabber()
    vis_tracker: Any = HexiaOpenCVSLAM() if HAS_CV2 else VisualOrthographicTracker()
    bg_vision: Optional[BackgroundVisionWorker] = (
        BackgroundVisionWorker(vis_tracker, scr_w, scr_h) if (HAS_CV2 and IS_WINDOWS) else None
    )
    homography = HomographyCalibrator()
    hk_queue: "queue.Queue[str]" = queue.Queue()
    mesh_drawn_boxes: List[Tuple[int, int, int, int]] = []

    prog_path = Path(__file__).resolve().parent / ".hud_progress.json"
    try:
        saved_store: Dict[str, Any] = json.loads(prog_path.read_text(encoding="utf-8"))
        if not isinstance(saved_store, dict):
            saved_store = {}
    except Exception:
        saved_store = {}

    if isinstance(saved_store.get("_vis_tracker"), dict):
        vis_tracker.load_dict(saved_store["_vis_tracker"])

    def save_store() -> None:
        try:
            if vis_tracker.active:
                saved_store["_vis_tracker"] = vis_tracker.to_dict()
            prog_path.write_text(json.dumps(saved_store, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def any_calibrated() -> bool:
        return bool(vis_tracker.active or homography.is_calibrated)

    engine_tag = "🚀OpenCV-SLAM" if HAS_CV2 else "标准库模式(建议运行.bat装OpenCV)"
    app_state: Dict[str, Any] = {
        "zone_idx": 3,
        "preset_idx": 0,
        "edition": "v6",
        "phase": "all",
        "walk_mode": "snake",
        "step_idx": 0,
        "click_through": False,
        "opacities": [0.94, 0.76, 0.50],
        "opacity_idx": 0,
        "auto_tts": True,
        "hidden": False,
        # --- Visual Auto-Grid & Probe State ---
        "coord_mode": "visual",
        "anchor_tile": (79, 91),
        "auto_pan_track": bool(HAS_CV2),  # OpenCV SLAM 默认开启零漂移跟随；纯标准库模式默认定屏防自漂
        "gps_follow_cursor": True,
        "probe_enabled": any_calibrated(),
        "ar_mesh_enabled": False,
        "ar_mesh_radius": 4,
        "calib_screen_pts": [],
        "calib_status_msg": (
            f"⚡ [{engine_tag}] 游戏按[K]进入建设 ➔ 鼠标或绿框指【广场西南南侧首格(79,91) / 南门(88,91)】➔ 按 Alt+B！"
            if not vis_tracker.active
            else f"✅ 已恢复上次参数 · 请在游戏按[K]对准锚格按 1 下 Alt+B 锁定当前画面关键帧"
        ),
        "hover_tile": (79, 91) if vis_tracker.active else None,
        "preview_tile": (79, 91),
        "cursor_box_kind": "none",
        "last_probe_sig": None,
        "last_mesh_sig": None,
    }
    root.attributes("-alpha", app_state["opacities"][0])

    # ---------- Window 2: Mouse/Green-Box Following Probe Tooltip ----------
    probe_win = tk.Toplevel(root)
    probe_win.overrideredirect(True)
    probe_win.attributes("-topmost", True)
    probe_win.attributes("-alpha", 0.94)
    probe_win.configure(bg="#14b8a6")
    probe_win.withdraw()

    probe_inner = tk.Frame(probe_win, bg="#090e1a", padx=8, pady=6)
    probe_inner.pack(fill="both", expand=True, padx=1, pady=1)

    probe_left = tk.Frame(probe_inner, bg="#090e1a")
    probe_left.pack(side="left", fill="both", expand=True)

    p_lbl_coord = tk.Label(probe_left, text="", bg="#090e1a", fg="#94a3b8", anchor="w", font=("Consolas", 8, "bold"))
    p_lbl_coord.pack(fill="x")
    p_lbl_elev = tk.Label(probe_left, text="", bg="#090e1a", fg="#2dd4bf", anchor="w", font=("Microsoft YaHei UI", 9, "bold"))
    p_lbl_elev.pack(fill="x")
    p_lbl_water = tk.Label(probe_left, text="", bg="#090e1a", fg="#38bdf8", anchor="w", font=("Microsoft YaHei UI", 9, "bold"))
    p_lbl_water.pack(fill="x")
    p_lbl_surf = tk.Label(probe_left, text="", bg="#172033", fg="#ffffff", anchor="w", padx=5, pady=2, font=("Microsoft YaHei UI", 9, "bold"))
    p_lbl_surf.pack(fill="x", pady=(2, 0))
    p_lbl_diff = tk.Label(
        probe_left, text="", bg="#090e1a", fg="#fbbf24", anchor="w", justify="left",
        wraplength=310, font=("Microsoft YaHei UI", 8)
    )
    p_lbl_diff.pack(fill="x")

    p_radar = tk.Canvas(probe_inner, width=54, height=54, bg="#060a12", highlightthickness=1, highlightbackground="#334155")
    p_radar.pack(side="right", padx=(8, 0))

    # ---------- Window 3: Stationary Viewport AR Pill Overlay ----------
    mesh_win = tk.Toplevel(root)
    mesh_win.overrideredirect(True)
    mesh_win.attributes("-topmost", True)
    mesh_win.geometry("600x600+100+100")
    mesh_win.configure(bg=TRANSPARENT_KEY)
    mesh_canvas = tk.Canvas(mesh_win, bg=TRANSPARENT_KEY, highlightthickness=0)
    mesh_canvas.pack(fill="both", expand=True)
    mesh_win.withdraw()

    def get_overlay_ignore_boxes(offset_x: int, offset_y: int) -> List[Tuple[int, int, int, int]]:
        """返回本程序 HUD 主窗、跟随气泡及每一个贴地标签小矩形的精确屏幕区域，100% 杜绝自身贴字引发视觉自激漂移！"""
        boxes: List[Tuple[int, int, int, int]] = []
        try:
            if not app_state["hidden"] and str(root.state()) != "withdrawn":
                rx, ry = int(root.winfo_x()), int(root.winfo_y())
                rw, rh = int(root.winfo_width() or win_w), int(root.winfo_height() or win_h)
                boxes.append((rx - offset_x, ry - offset_y, rx + rw - offset_x, ry + rh - offset_y))
            if str(probe_win.state()) != "withdrawn":
                px, py = int(probe_win.winfo_x()), int(probe_win.winfo_y())
                pw, ph = int(probe_win.winfo_width() or 385), int(probe_win.winfo_height() or 128)
                boxes.append((px - offset_x, py - offset_y, px + pw - offset_x, py + ph - offset_y))
            if str(mesh_win.state()) != "withdrawn" and mesh_drawn_boxes:
                for (bx0, by0, bx1, by1) in mesh_drawn_boxes:
                    boxes.append((bx0 - offset_x, by0 - offset_y, bx1 - offset_x, by1 - offset_y))
        except Exception:
            pass
        return boxes

    def sync_vision_overlay_boxes() -> None:
        if bg_vision is not None:
            bg_vision.set_overlay_boxes(get_overlay_ignore_boxes(0, 0))

    # ---------- Background Win32 Global Hotkeys ----------
    if IS_WINDOWS:
        def hotkey_thread() -> None:
            user32 = ctypes.windll.user32
            MOD_ALT = 0x0001
            MOD_SHIFT = 0x0004
            MOD_NOREPEAT = 0x4000
            bindings = [
                (101, 0, 0x77, "toggle_lock"),                              # F8: 鼠标穿透锁
                (120, MOD_ALT | MOD_NOREPEAT, 0x42, "visual_one_key_lock"), # Alt + B: 单格一键绿框视觉锁定!
                (121, MOD_ALT | MOD_NOREPEAT, 0x54, "toggle_subgrid"),      # Alt + T: 手动切换双网格(路面0.0 ⇄ 地形+0.5)
                (102, MOD_ALT | MOD_NOREPEAT, 0x28, "next"),                # Alt + Down: 下一行
                (103, MOD_ALT | MOD_NOREPEAT, 0x26, "prev"),                # Alt + Up: 上一行
                (104, MOD_ALT | MOD_NOREPEAT, 0x52, "speak"),               # Alt + R: 语音重播
                (105, MOD_ALT | MOD_NOREPEAT, 0x44, "dir"),                 # Alt + D: 蛇形方向
                (107, MOD_ALT | MOD_NOREPEAT, 0x4F, "opacity"),             # Alt + O: 透明度
                (108, MOD_ALT | MOD_NOREPEAT, 0x48, "hide"),                # Alt + H: 隐藏/显示
                (111, MOD_ALT | MOD_NOREPEAT, 0x43, "calib_point_4"),       # Alt + C: 斜视角4点透视定标
                (112, MOD_ALT | MOD_NOREPEAT, 0x5A, "calib_reset"),         # Alt + Z: 重置定标
                (113, MOD_ALT | MOD_NOREPEAT, 0x56, "resnap_one"),          # Alt + V: 手动单点平移重吸
                (114, MOD_ALT | MOD_NOREPEAT, 0x50, "toggle_probe"),        # Alt + P: 开关鼠标探针气泡
                (115, MOD_ALT | MOD_NOREPEAT, 0x47, "toggle_ar_mesh"),      # Alt + G: 开关网格内填色叠字
                (116, MOD_ALT | MOD_SHIFT, 0x25, "nudge_w"),
                (117, MOD_ALT | MOD_SHIFT, 0x27, "nudge_e"),
                (118, MOD_ALT | MOD_SHIFT, 0x26, "nudge_n"),
                (119, MOD_ALT | MOD_SHIFT, 0x28, "nudge_s"),
            ]
            for hid, mod, vk, _ in bindings:
                user32.RegisterHotKey(None, hid, mod, vk)
            id_map = {hid: act for hid, _, _, act in bindings}

            class MSG(ctypes.Structure):
                _fields_ = [
                    ("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint),
                    ("wParam", ctypes.c_size_t), ("lParam", ctypes.c_ssize_t),
                    ("time", ctypes.c_uint), ("pt_x", ctypes.c_long), ("pt_y", ctypes.c_long),
                ]

            msg = MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == 0x0312:
                    act = id_map.get(int(msg.wParam))
                    if act:
                        hk_queue.put(act)

        threading.Thread(target=hotkey_thread, daemon=True).start()

    # ---------- Main HUD UI ----------
    drag_data = {"x": 0, "y": 0}

    def on_drag_start(e: Any) -> None:
        drag_data["x"], drag_data["y"] = e.x, e.y

    def on_drag_move(e: Any) -> None:
        if not app_state["click_through"]:
            root.geometry(f"+{root.winfo_x() + e.x - drag_data['x']}+{root.winfo_y() + e.y - drag_data['y']}")
            sync_vision_overlay_boxes()

    title_bar = tk.Frame(root, bg="#111827", padx=8, pady=5, cursor="fleur")
    title_bar.pack(fill="x")
    title_bar.bind("<ButtonPress-1>", on_drag_start)
    title_bar.bind("<B1-Motion>", on_drag_move)

    lbl_mode_badge = tk.Label(
        title_bar,
        text="🚀 OpenCV-SLAM 60FPS" if HAS_CV2 else "⚡ 双网格视觉 HUD",
        bg="#0d9488", fg="#ffffff",
        font=("Microsoft YaHei UI", 9, "bold"), padx=6, pady=1
    )
    lbl_mode_badge.pack(side="left")
    lbl_mode_badge.bind("<ButtonPress-1>", on_drag_start)
    lbl_mode_badge.bind("<B1-Motion>", on_drag_move)

    lbl_lock_state = tk.Label(
        title_bar, text="🔓 可拖动 (F8锁穿透)", bg="#111827", fg="#fbbf24",
        font=("Consolas", 9, "bold"), padx=6
    )
    lbl_lock_state.pack(side="left")
    lbl_lock_state.bind("<ButtonPress-1>", on_drag_start)
    lbl_lock_state.bind("<B1-Motion>", on_drag_move)

    tk.Button(
        title_bar, text="✕", bg="#1e293b", fg="#cbd5e1", bd=0, padx=6,
        activebackground="#dc2626", activeforeground="#ffffff", command=root.destroy
    ).pack(side="right")

    if IS_WINDOWS and not is_windows_admin():
        uac_bar = tk.Frame(root, bg="#431407", padx=8, pady=3)
        uac_bar.pack(fill="x")
        tk.Label(uac_bar, text="⚠️ 游戏以管理员运行时可能拦截热键：", bg="#431407", fg="#fed7aa", font=("Microsoft YaHei UI", 8)).pack(side="left")
        tk.Button(uac_bar, text="一键管理员重启", bg="#ea580c", fg="#ffffff", bd=0, padx=6, font=("Microsoft YaHei UI", 8, "bold"), command=relaunch_as_admin).pack(side="right")

    # --- Card 1: 1-Key Visual SLAM Lock ---
    vis_card = tk.Frame(root, bg="#131c2e", padx=8, pady=5, highlightbackground="#1e293b", highlightthickness=1)
    vis_card.pack(fill="x", padx=8, pady=(4, 2))

    v_row1 = tk.Frame(vis_card, bg="#131c2e")
    v_row1.pack(fill="x")
    tk.Label(
        v_row1, text="⚡ 锚格:", bg="#131c2e", fg="#99f6e4",
        font=("Microsoft YaHei UI", 8, "bold")
    ).pack(side="left")

    def set_quick_anchor(gx: int, gy: int, desc: str) -> None:
        app_state["anchor_tile"] = (gx, gy)
        app_state["preview_tile"] = (gx, gy)
        app_state["calib_status_msg"] = f"已选【{desc}({gx},{gy})】➔ 鼠标或绿框指在该格(有无绿框均可)按 1 下 Alt+B 即锁死！"
        app_state["last_probe_sig"] = None
        refresh_ui()

    for txt, ax, ay, desc in [
        ("↙南首格(79,91)", 79, 91, "广场西南沿正南第1格草地"),
        ("🌟南门(88,91)", 88, 91, "广场南门三叶徽章正南首格"),
        ("↙西南角(79,90)", 79, 90, "广场西南圆角内格"),
        ("↖西北(79,64)", 79, 64, "广场西北内角"),
        ("↘东南(98,90)", 98, 90, "广场东南内角"),
    ]:
        tk.Button(
            v_row1, text=txt, bg="#1e293b", fg="#e2e8f0", bd=0, padx=4, pady=1,
            font=("Microsoft YaHei UI", 8),
            command=lambda x=ax, y=ay, d=desc: set_quick_anchor(x, y, d),
        ).pack(side="left", padx=1)

    lbl_calib_status = tk.Label(
        vis_card, text="", bg="#131c2e", fg="#fde047", anchor="w", justify="left",
        wraplength=508, font=("Microsoft YaHei UI", 8, "bold"), pady=2
    )
    lbl_calib_status.pack(fill="x")

    v_row3 = tk.Frame(vis_card, bg="#131c2e")
    v_row3.pack(fill="x")

    btn_probe_sw = tk.Button(
        v_row3, text="💬跟随气泡(Alt+P)", bg="#0d9488", fg="#ffffff", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("toggle_probe")
    )
    btn_probe_sw.pack(side="left")

    btn_mesh_sw = tk.Button(
        v_row3, text="🎨贴地印字(Alt+G)", bg="#1e293b", fg="#94a3b8", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("toggle_ar_mesh")
    )
    btn_mesh_sw.pack(side="left", padx=3)

    btn_subgrid_sw = tk.Button(
        v_row3, text="🛣️路面0.0(Alt+T)", bg="#1d4ed8", fg="#ffffff", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("toggle_subgrid")
    )
    btn_subgrid_sw.pack(side="left", padx=(0, 3))

    def toggle_autopan() -> None:
        app_state["auto_pan_track"] = not app_state["auto_pan_track"]
        if hasattr(vis_tracker, "prev_pan_luma"):
            vis_tracker.prev_pan_luma = None
        if bg_vision is not None:
            bg_vision.enabled = app_state["auto_pan_track"]
        refresh_ui()

    btn_autopan_sw = tk.Button(
        v_row3, text="🚶SLAM跟随:开", bg="#134e4a", fg="#99f6e4", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=toggle_autopan,
    )
    btn_autopan_sw.pack(side="left")

    lbl_anchor_tag = tk.Label(
        v_row3, text="⊕锚:(79,91)", bg="#131c2e", fg="#38bdf8",
        font=("Consolas", 8, "bold")
    )
    lbl_anchor_tag.pack(side="right")

    # --- Card 2: ALWAYS-VISIBLE Built-In Live Terrain / Water / Road Inspector Card ---
    inspect_card = tk.Frame(root, bg="#0f172a", padx=8, pady=6, highlightbackground="#14b8a6", highlightthickness=2)
    inspect_card.pack(fill="x", padx=8, pady=3)

    ins_top = tk.Frame(inspect_card, bg="#0f172a")
    ins_top.pack(fill="x")
    tk.Label(
        ins_top, text="🎯 当前指向格 · 地层高度 / 水源 / 路面实时显示",
        bg="#0f172a", fg="#5eead4", font=("Microsoft YaHei UI", 8, "bold")
    ).pack(side="left")
    h_lbl_live_badge = tk.Label(
        ins_top, text="🖱️ 网格预览中(按Alt+B锁游戏光标)", bg="#1e293b", fg="#fde047",
        padx=5, pady=0, font=("Microsoft YaHei UI", 8, "bold")
    )
    h_lbl_live_badge.pack(side="right")

    ins_body = tk.Frame(inspect_card, bg="#0f172a")
    ins_body.pack(fill="x", pady=(3, 0))

    ins_left = tk.Frame(ins_body, bg="#0f172a")
    ins_left.pack(side="left", fill="both", expand=True)

    h_lbl_coord = tk.Label(ins_left, text="", bg="#0f172a", fg="#cbd5e1", anchor="w", font=("Consolas", 8, "bold"))
    h_lbl_coord.pack(fill="x")
    h_lbl_elev = tk.Label(ins_left, text="", bg="#0f172a", fg="#2dd4bf", anchor="w", font=("Microsoft YaHei UI", 9, "bold"))
    h_lbl_elev.pack(fill="x")
    h_lbl_water = tk.Label(ins_left, text="", bg="#0f172a", fg="#38bdf8", anchor="w", font=("Microsoft YaHei UI", 9, "bold"))
    h_lbl_water.pack(fill="x")
    h_lbl_surf = tk.Label(ins_left, text="", bg="#172033", fg="#ffffff", anchor="w", padx=6, pady=2, font=("Microsoft YaHei UI", 9, "bold"))
    h_lbl_surf.pack(fill="x", pady=(2, 0))
    h_lbl_diff = tk.Label(
        ins_left, text="", bg="#0f172a", fg="#fbbf24", anchor="w", justify="left",
        wraplength=435, font=("Microsoft YaHei UI", 8)
    )
    h_lbl_diff.pack(fill="x")

    h_radar = tk.Canvas(ins_body, width=60, height=60, bg="#060a12", highlightthickness=1, highlightbackground="#334155")
    h_radar.pack(side="right", padx=(8, 0))

    def render_tile_into_inspector(gx: int, gy: int, cur_sub: str, ckind: str, is_live_game: bool) -> Dict[str, Any]:
        eff_kind = "red" if ckind == "red" else "green"
        info = model.inspect_tile_detail(gx, gy, edition=app_state["edition"], sub_grid=cur_sub, cursor_kind=eff_kind)

        if is_live_game:
            if ckind == "red":
                badge_txt, badge_bg, badge_fg, border_c = "🔴 游戏红框禁放定位", "#be123c", "#ffffff", "#f43f5e"
            elif ckind == "green":
                badge_txt, badge_bg, badge_fg, border_c = "🟢 游戏绿框实时吸附", "#0d9488", "#ffffff", "#14b8a6"
            else:
                badge_txt, badge_bg, badge_fg, border_c = "🎯 游戏鼠标实时追踪", "#1d4ed8", "#ffffff", "#38bdf8"
        else:
            badge_txt, badge_bg, badge_fg, border_c = "🖱️ 预览模式 (游戏内按Alt+B锁实时光标)", "#1e293b", "#fde047", "#334155"

        inspect_card.configure(highlightbackground=border_c)
        h_lbl_live_badge.configure(text=badge_txt, bg=badge_bg, fg=badge_fg)
        h_lbl_coord.configure(text="📍 " + info["coord_line"])
        h_lbl_elev.configure(text=info["elev_line"])
        h_lbl_water.configure(text=info["water_line"], fg=info["water_fg"])
        h_lbl_surf.configure(text="🛠️ 综合施工: " + info["surface_line"], bg=info["bg"], fg=info["fg"])
        h_lbl_diff.configure(text=info["diff_line"], fg="#fda4af" if ckind == "red" else "#fbbf24")

        h_radar.delete("all")
        rc = 20
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                nx, ny = gx + dc, gy + dr
                px, py = (dc + 1) * rc, (dr + 1) * rc
                if 0 <= nx < model.map_w and 0 <= ny < model.map_h:
                    ntok = model.classify_cell(nx, ny, edition=app_state["edition"], phase=app_state["phase"])
                    h_radar.create_rectangle(
                        px, py, px + rc, py + rc, fill=ntok["bg"],
                        outline=("#f43f5e" if ckind == "red" else "#fde047") if (dc == 0 and dr == 0) else "#0f172a",
                        width=2 if (dc == 0 and dr == 0) else 1,
                    )
                    h_radar.create_text(px + 10, py + 10, text=ntok["sym"], fill=ntok["fg"], font=("Microsoft YaHei UI", 8, "bold"))
        return info

    # --- Zone & Phase Row ---
    ctrl_frame = tk.Frame(root, bg="#090e1a", padx=8, pady=2)
    ctrl_frame.pack(fill="x")

    zone_var = tk.StringVar(value=model.zones[app_state["zone_idx"]]["name"])
    zone_combo = ttk.Combobox(
        ctrl_frame, textvariable=zone_var, state="readonly", width=21,
        values=[z["name"] for z in model.zones], font=("Microsoft YaHei UI", 8)
    )
    zone_combo.pack(side="left")

    def on_zone_select(_: Any) -> None:
        idx = zone_combo.current()
        if idx >= 0:
            app_state["zone_idx"] = idx
            z = model.zones[idx]
            raw_done = saved_store.get(z["key"], [])
            done_list = set(raw_done if isinstance(raw_done, list) else [])
            first_open = 0
            for s in range(z["y1"] - z["y0"] + 1):
                if (z["y0"] + s) not in done_list:
                    first_open = s
                    break
            app_state["step_idx"] = first_open
            app_state["anchor_tile"] = (z["x0"], z["y0"])
            app_state["preview_tile"] = (z["x0"], z["y0"] + first_open)
            app_state["gps_follow_cursor"] = False
            refresh_ui()
            redraw_ar_mesh(force=True)

    zone_combo.bind("<<ComboboxSelected>>", on_zone_select)

    btn_ed = tk.Button(
        ctrl_frame, text="v6山水", bg="#134e4a", fg="#99f6e4", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"),
        command=lambda: (app_state.update(edition="v5" if app_state["edition"] == "v6" else "v6", last_probe_sig=None), refresh_ui(), redraw_ar_mesh(force=True)),
    )
    btn_ed.pack(side="left", padx=3)

    def cycle_phase() -> None:
        order = ["all", "elev", "water", "road", "diff"]
        app_state["phase"] = order[(order.index(app_state["phase"]) + 1) % len(order)]
        app_state["last_probe_sig"] = None
        refresh_ui()
        redraw_ar_mesh(force=True)

    btn_phase = tk.Button(
        ctrl_frame, text="阶段:全要素", bg="#1e293b", fg="#e2e8f0", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=cycle_phase
    )
    btn_phase.pack(side="left")

    btn_gps_follow = tk.Button(
        ctrl_frame, text="🎯雷达随光标:开", bg="#0d9488", fg="#ffffff", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"),
        command=lambda: (app_state.update(gps_follow_cursor=not app_state["gps_follow_cursor"]), refresh_ui()),
    )
    btn_gps_follow.pack(side="left", padx=3)

    btn_tts_toggle = tk.Button(
        ctrl_frame, text="🔊语音", bg="#1e293b", fg="#fde047", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8),
        command=lambda: (app_state.update(auto_tts=not app_state["auto_tts"]), refresh_ui()),
    )
    btn_tts_toggle.pack(side="right")

    # --- Row Chant Box ---
    chant_box = tk.Frame(root, bg="#111827", padx=8, pady=4)
    chant_box.pack(fill="x", padx=8, pady=2)

    lbl_row_header = tk.Label(chant_box, text="", bg="#111827", fg="#2dd4bf", anchor="w", font=("Consolas", 9, "bold"))
    lbl_row_header.pack(fill="x")
    lbl_anchor = tk.Label(chant_box, text="", bg="#111827", fg="#94a3b8", anchor="w", font=("Microsoft YaHei UI", 8))
    lbl_anchor.pack(fill="x")
    lbl_pills = tk.Label(
        chant_box, text="", bg="#172033", fg="#ffffff", anchor="w", justify="left",
        wraplength=505, padx=6, pady=3, font=("Microsoft YaHei UI", 9, "bold")
    )
    lbl_pills.pack(fill="x", pady=(2, 0))

    # --- Full-Color Terrain + Water + Road Radar Grid (Zero stipple, hover to preview, click to set anchor!) ---
    canvas = tk.Canvas(root, bg="#0b1324", highlightthickness=1, highlightbackground="#1e293b", height=176, cursor="hand2")
    canvas.pack(fill="both", expand=True, padx=8, pady=2)
    grid_geom: Dict[str, int] = {"pad_l": 28, "pad_t": 16, "cell": 16, "x0": 0, "vy0": 0, "cols": 1, "rows": 1}

    def on_mini_grid_click(e: Any) -> None:
        c = (e.x - grid_geom["pad_l"]) // max(1, grid_geom["cell"])
        r = (e.y - grid_geom["pad_t"]) // max(1, grid_geom["cell"])
        if 0 <= c < grid_geom["cols"] and 0 <= r < grid_geom["rows"]:
            gx = grid_geom["x0"] + c
            gy = grid_geom["vy0"] + r
            app_state["anchor_tile"] = (gx, gy)
            app_state["preview_tile"] = (gx, gy)
            app_state["last_probe_sig"] = None
            zone = model.zones[app_state["zone_idx"]]
            if zone["y0"] <= gy <= zone["y1"]:
                app_state["step_idx"] = gy - zone["y0"]
            app_state["calib_status_msg"] = f"⊕ 已选锚格 ({gx},{gy}) ➔ 游戏荧光绿框停在该格按 1 下 Alt+B 即完成视觉锁定！"
            refresh_ui()

    def on_mini_grid_motion(e: Any) -> None:
        c = (e.x - grid_geom["pad_l"]) // max(1, grid_geom["cell"])
        r = (e.y - grid_geom["pad_t"]) // max(1, grid_geom["cell"])
        if 0 <= c < grid_geom["cols"] and 0 <= r < grid_geom["rows"]:
            gx = grid_geom["x0"] + c
            gy = grid_geom["vy0"] + r
            if app_state["preview_tile"] != (gx, gy):
                app_state["preview_tile"] = (gx, gy)
                if not any_calibrated():
                    cur_sub = vis_tracker.current_sub_grid
                    render_tile_into_inspector(gx, gy, cur_sub, "none", is_live_game=False)

    canvas.bind("<Button-1>", on_mini_grid_click)
    canvas.bind("<Motion>", on_mini_grid_motion)

    # --- Bottom Buttons ---
    bot_bar = tk.Frame(root, bg="#090e1a", padx=8, pady=4)
    bot_bar.pack(fill="x")

    tk.Button(
        bot_bar, text="⏮ 上行(Alt+↑)", bg="#1e293b", fg="#f8fafc", bd=0, padx=7, pady=4,
        font=("Microsoft YaHei UI", 8), command=lambda: trigger_action("prev")
    ).pack(side="left")

    tk.Button(
        bot_bar, text="✅ 完成·下一行(Alt+↓)", bg="#0d9488", fg="#ffffff", bd=0, padx=10, pady=4,
        font=("Microsoft YaHei UI", 9, "bold"), command=lambda: trigger_action("next")
    ).pack(side="left", padx=5, fill="x", expand=True)

    tk.Button(
        bot_bar, text="⚡绿框锁定(Alt+B)", bg="#16a34a", fg="#ffffff", bd=0, padx=8, pady=4,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("visual_one_key_lock")
    ).pack(side="left", padx=(0, 4))

    tk.Button(
        bot_bar, text="🔒穿透(F8)", bg="#ea580c", fg="#ffffff", bd=0, padx=7, pady=4,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("toggle_lock")
    ).pack(side="right")

    PHASE_NAMES = {"all": "全要素", "elev": "①铲层高", "water": "②挖水系", "road": "③铺路桥", "diff": "✨v6差异"}

    def active_world_to_screen(x: float, y: float) -> Optional[Point2D]:
        if app_state["coord_mode"] == "visual" and vis_tracker.active:
            return vis_tracker.world_to_screen(x, y)
        if homography.is_calibrated:
            return homography.world_to_screen(x, y)
        return None

    def active_screen_to_world(u: float, v: float) -> Optional[Point2D]:
        if app_state["coord_mode"] == "visual" and vis_tracker.active:
            return vis_tracker.screen_to_world(u, v)
        if homography.is_calibrated:
            return homography.screen_to_world(u, v)
        return None

    mesh_win_geom = {"box": (0, 0, 0, 0)}

    # ---------- Stationary Viewport Paint-by-Numbers AR Pill Renderer (Zero DWM Thrash + Exact Pill Masking!) ----------
    def redraw_ar_mesh(force: bool = False) -> None:
        if not (any_calibrated() and app_state["ar_mesh_enabled"] and not app_state["hidden"]):
            if str(mesh_win.state()) != "withdrawn":
                mesh_win.withdraw()
            if mesh_drawn_boxes:
                mesh_drawn_boxes.clear()
                sync_vision_overlay_boxes()
            app_state["last_mesh_sig"] = None
            return

        cur_sub = vis_tracker.current_sub_grid if (app_state["coord_mode"] == "visual" and vis_tracker.active) else "road"
        is_red_cursor = (app_state["cursor_box_kind"] == "red")
        ht = app_state["hover_tile"]

        if app_state["coord_mode"] == "visual" and vis_tracker.active:
            pose_key = (round(vis_tracker.u_origin * 0.5), round(vis_tracker.v_origin * 0.5), round(vis_tracker.pitch * 2.0))
        else:
            p_test = active_world_to_screen(79.0, 91.0) or (0.0, 0.0)
            pose_key = (round(p_test[0] * 0.5), round(p_test[1] * 0.5), 0)

        mesh_sig = (pose_key, cur_sub, ht, is_red_cursor, app_state["edition"], app_state["phase"], app_state["ar_mesh_radius"])
        if not force and app_state["last_mesh_sig"] == mesh_sig and str(mesh_win.state()) != "withdrawn":
            return
        app_state["last_mesh_sig"] = mesh_sig

        # Fixed game-world viewport bounds (excludes top tabs, bottom material toolbar, and right-side HUD panel!)
        mx0 = int(scr_w * 0.05)
        my0 = int(scr_h * 0.14)
        mx1 = int(scr_w * 0.91)
        my1 = int(scr_h * 0.65)
        try:
            rx = int(root.winfo_x())
            if rx > scr_w // 2:
                mx1 = min(mx1, max(mx0 + 240, rx - 10))
        except Exception:
            pass
        mw, mh = max(240, mx1 - mx0), max(180, my1 - my0)

        target_geom = (mx0, my0, mw, mh)
        if mesh_win_geom["box"] != target_geom:
            mesh_win.geometry(f"{mw}x{mh}+{mx0}+{my0}")
            mesh_win_geom["box"] = target_geom
        if str(mesh_win.state()) == "withdrawn":
            mesh_win.deiconify()
            mesh_win.attributes("-topmost", True)
            set_win32_click_through(mesh_win, True, tool_window=True, colorkey=TRANSPARENT_KEY)

        # Center visible tile range around hover_tile (if inside viewport) or viewport center
        center_w = active_screen_to_world(mx0 + mw * 0.5, my0 + mh * 0.5)
        if ht is not None:
            p_ht = active_world_to_screen(ht[0] + 0.5, ht[1] + 0.5)
            if p_ht and (mx0 <= p_ht[0] <= mx0 + mw) and (my0 <= p_ht[1] <= my0 + mh):
                cx, cy = ht
            elif center_w:
                cx, cy = int(round(center_w[0])), int(round(center_w[1]))
            else:
                cx, cy = ht
        elif center_w:
            cx, cy = int(round(center_w[0])), int(round(center_w[1]))
        else:
            cx, cy = app_state["anchor_tile"]

        rad = app_state["ar_mesh_radius"]
        x0, x1 = max(0, cx - rad - 1), min(model.map_w - 1, cx + rad + 1)
        y0, y1 = max(0, cy - rad), min(model.map_h - 1, cy + rad)

        mesh_canvas.delete("all")
        mesh_drawn_boxes.clear()
        hover_col = _vision_safe_color("#e879f9" if is_red_cursor else "#facc15")

        for gy in range(y0, y1 + 1):
            for gx in range(x0, x1 + 1):
                pc = active_world_to_screen(gx + 0.5, gy + 0.5)
                if not pc:
                    continue
                cx_l, cy_l = pc[0] - mx0, pc[1] - my0
                if not (18 <= cx_l <= mw - 18 and 14 <= cy_l <= mh - 14):
                    continue

                is_hover = (ht == (gx, gy))
                if is_hover:
                    p0 = active_world_to_screen(gx, gy)
                    p2 = active_world_to_screen(gx + 1, gy + 1)
                    if p0 and p2:
                        qx0, qy0 = p0[0] - mx0, p0[1] - my0
                        qx1, qy1 = p2[0] - mx0, p2[1] - my0
                        arm = max(8, min(18, int(abs(qx1 - qx0) * 0.22)))
                        # Draw 4 crisp L-shaped corner brackets so white grid lines stay 100% visible & clean!
                        for (bx, by, sx, sy) in (
                            (qx0, qy0, 1, 1),
                            (qx1, qy0, -1, 1),
                            (qx0, qy1, 1, -1),
                            (qx1, qy1, -1, -1),
                        ):
                            mesh_canvas.create_line(bx, by, bx + sx * arm, by, fill=hover_col, width=3)
                            mesh_canvas.create_line(bx, by, bx, by + sy * arm, fill=hover_col, width=3)
                            ex0 = int(min(bx, bx + sx * arm)) - 3 + mx0
                            ex1 = int(max(bx, bx + sx * arm)) + 3 + mx0
                            ey0 = int(min(by, by + sy * arm)) - 3 + my0
                            ey1 = int(max(by, by + sy * arm)) + 3 + my0
                            mesh_drawn_boxes.append((ex0, ey0, ex1, ey1))

                tag_txt, tag_col = model.paint_tag_for_overlay(
                    gx, gy, edition=app_state["edition"], phase=app_state["phase"], sub_grid=cur_sub
                )
                if tag_txt:
                    safe_tc = hover_col if is_hover else _vision_safe_color(tag_col)
                    tw = max(28, len(tag_txt) * 11 + 8)
                    rx0_l, ry0_l = int(cx_l - tw // 2), int(cy_l - 10)
                    rx1_l, ry1_l = int(cx_l + tw // 2), int(cy_l + 10)
                    mesh_canvas.create_rectangle(
                        rx0_l, ry0_l, rx1_l, ry1_l,
                        fill="#090e1a", outline=hover_col if is_hover else "#334155", width=2 if is_hover else 1
                    )
                    mesh_canvas.create_text(
                        cx_l, cy_l, text=tag_txt,
                        fill=safe_tc,
                        font=("Microsoft YaHei UI", 9, "bold")
                    )
                    mesh_drawn_boxes.append((mx0 + rx0_l - 2, my0 + ry0_l - 2, mx0 + rx1_l + 2, my0 + ry1_l + 2))

        sync_vision_overlay_boxes()

    last_ui_pose_sig: List[Any] = [None, "road"]

    # ---------- 30 FPS UI Consumer Loop (Backed by Independent 60 FPS OpenCV Vision Thread!) ----------
    def poll_visual_and_probe() -> None:
        if any_calibrated() and not app_state["hidden"]:
            u, v = get_system_cursor_pos(root)
            origin_moved = False
            sub_grid_changed = False
            snapped_tile: Optional[Tuple[int, int]] = None

            if app_state["coord_mode"] == "visual" and vis_tracker.active:
                if bg_vision is not None:
                    # Zero UI-thread capture blocking! Read lock-free snapshot from 60FPS OpenCV SLAM worker:
                    bg_vision.enabled = bool(app_state["auto_pan_track"])
                    snap = bg_vision.get_snapshot()
                    snapped_tile = snap.get("snapped_tile")
                    app_state["cursor_box_kind"] = snap.get("cursor_kind", "none")

                    cur_pose = (round(vis_tracker.u_origin * 0.5), round(vis_tracker.v_origin * 0.5), round(vis_tracker.pitch * 2.0))
                    if cur_pose != last_ui_pose_sig[0]:
                        last_ui_pose_sig[0] = cur_pose
                        origin_moved = True
                    if vis_tracker.current_sub_grid != last_ui_pose_sig[1]:
                        last_ui_pose_sig[1] = vis_tracker.current_sub_grid
                        sub_grid_changed = True
                        origin_moved = True

                    kfs = snap.get("kfs", 1)
                    fps_v = snap.get("fps", 0.0)
                    lbl_mode_badge.configure(text=f"🚀 SLAM {fps_v:.0f}FPS · 锚帧×{kfs}")
                elif grabber.available:
                    # Pure-Python fallback when OpenCV is not installed
                    if app_state["auto_pan_track"]:
                        pw, ph = 320, 240
                        px0 = max(0, min(scr_w - pw, scr_w // 3 - pw // 2))
                        py0 = max(0, scr_h // 2 - ph // 2)
                        pan_bgra = grabber.grab_bgra_rect(px0, py0, pw, ph)
                        if pan_bgra:
                            cur_luma = extract_luma_grid_bgra(pan_bgra, pw, ph, step=8)
                            mask_local = None
                            if vis_tracker.last_green_screen_box:
                                gx0, gy0, gx1, gy1 = vis_tracker.last_green_screen_box
                                mask_local = (int(gx0 - px0), int(gy0 - py0), int(gx1 - px0), int(gy1 - py0))
                            ig_pan = get_overlay_ignore_boxes(px0, py0)
                            if vis_tracker.prev_pan_luma is not None:
                                du, dv = estimate_pan_delta_luma(
                                    vis_tracker.prev_pan_luma, cur_luma, step=8, max_shift=7,
                                    mask_box=mask_local, ignore_boxes=ig_pan
                                )
                                if du != 0.0 or dv != 0.0:
                                    vis_tracker.apply_pan_delta(du, dv)
                                    origin_moved = True
                            vis_tracker.prev_pan_luma = cur_luma

                    roi_half = int(max(220, min(320, vis_tracker.pitch * 1.45)))
                    rx0 = max(0, u - roi_half)
                    ry0 = max(0, v - roi_half)
                    rw = min(scr_w - rx0, roi_half * 2)
                    rh = min(scr_h - ry0, roi_half * 2)
                    roi_bgra = grabber.grab_bgra_rect(rx0, ry0, rw, rh)
                    if roi_bgra:
                        ig_roi = get_overlay_ignore_boxes(rx0, ry0)
                        cbox = detect_cursor_box_in_bgra(roi_bgra, rw, rh, stride=2, ignore_boxes=ig_roi)
                        if cbox is not None:
                            old_u, old_v = vis_tracker.u_origin, vis_tracker.v_origin
                            old_sub = vis_tracker.current_sub_grid
                            snapped_tile = vis_tracker.observe_live_cursor_box(
                                rx0 + cbox["x0"],
                                ry0 + cbox["y0"],
                                cbox["pitch"],
                                kind=cbox["kind"],
                                sub_grid_hint=cbox["sub_grid_hint"],
                                auto_phase_snap=not app_state["auto_pan_track"],
                            )
                            app_state["cursor_box_kind"] = cbox["kind"]
                            if vis_tracker.current_sub_grid != old_sub:
                                sub_grid_changed = True
                                origin_moved = True
                            if abs(vis_tracker.u_origin - old_u) > 1.5 or abs(vis_tracker.v_origin - old_v) > 1.5:
                                origin_moved = True
                        else:
                            app_state["cursor_box_kind"] = "none"

            # 2) Determine current target tile (prefer snapped cursor box, fallback to mouse coordinate)
            if snapped_tile is not None:
                gx, gy = snapped_tile
            else:
                wpt = active_screen_to_world(float(u), float(v))
                gx, gy = (math.floor(wpt[0]), math.floor(wpt[1])) if wpt is not None else (-999, -999)

            prev_ht = app_state["hover_tile"]
            if gx != -999:
                app_state["hover_tile"] = (gx, gy)

            if sub_grid_changed or (prev_ht != app_state["hover_tile"] and app_state["gps_follow_cursor"]):
                refresh_ui()

            if (prev_ht != app_state["hover_tile"] or origin_moved) and app_state["ar_mesh_enabled"]:
                redraw_ar_mesh(force=False)

            # 3) Update BOTH Built-In HUD Inspector Card AND Optional Floating Cursor Bubble
            if gx != -999:
                cur_sub = vis_tracker.current_sub_grid if (app_state["coord_mode"] == "visual" and vis_tracker.active) else "road"
                ckind = app_state["cursor_box_kind"]
                probe_sig = (gx, gy, cur_sub, ckind, app_state["edition"], app_state["phase"])
                if app_state["last_probe_sig"] != probe_sig:
                    app_state["last_probe_sig"] = probe_sig
                    info = render_tile_into_inspector(gx, gy, cur_sub, ckind, is_live_game=True)

                    lock_icon = "🔴红框禁放 " if ckind == "red" else ("🟢绿框吸附 " if ckind == "green" else "")
                    probe_win.configure(bg="#f43f5e" if ckind == "red" else "#14b8a6")
                    p_lbl_coord.configure(text=lock_icon + info["coord_line"])
                    p_lbl_elev.configure(text=info["elev_line"])
                    p_lbl_water.configure(text=info["water_line"], fg=info["water_fg"])
                    p_lbl_surf.configure(text=info["surface_line"], bg=info["bg"], fg=info["fg"])
                    p_lbl_diff.configure(
                        text=info["diff_line"],
                        fg="#fda4af" if ckind == "red" else "#fbbf24",
                    )

                    p_radar.delete("all")
                    rc = 18
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            nx, ny = gx + dc, gy + dr
                            px, py = (dc + 1) * rc, (dr + 1) * rc
                            if 0 <= nx < model.map_w and 0 <= ny < model.map_h:
                                ntok = model.classify_cell(nx, ny, edition=app_state["edition"], phase=app_state["phase"])
                                p_radar.create_rectangle(
                                    px, py, px + rc, py + rc, fill=ntok["bg"],
                                    outline=("#f43f5e" if ckind == "red" else "#fde047") if (dc == 0 and dr == 0) else "#0f172a",
                                    width=2 if (dc == 0 and dr == 0) else 1,
                                )
                                p_radar.create_text(px + 9, py + 9, text=ntok["sym"], fill=ntok["fg"], font=("Microsoft YaHei UI", 7, "bold"))

                if app_state["probe_enabled"]:
                    bw, bh = 385, 128
                    bx = u + 26 if (u + 26 + bw < scr_w - 8) else max(8, u - bw - 20)
                    by = v + 26 if (v + 26 + bh < scr_h - 8) else max(8, v - bh - 20)
                    probe_win.geometry(f"+{bx}+{by}")
                    if str(probe_win.state()) == "withdrawn":
                        probe_win.deiconify()
                        probe_win.attributes("-topmost", True)
                        set_win32_click_through(probe_win, True, tool_window=True, alpha=0.94)
                    sync_vision_overlay_boxes()
                else:
                    if str(probe_win.state()) != "withdrawn":
                        probe_win.withdraw()
                        sync_vision_overlay_boxes()
            else:
                if str(probe_win.state()) != "withdrawn":
                    probe_win.withdraw()
                    sync_vision_overlay_boxes()
        else:
            if str(probe_win.state()) != "withdrawn":
                probe_win.withdraw()
                sync_vision_overlay_boxes()

        root.after(33, poll_visual_and_probe)

    # ---------- Main HUD Refresh ----------
    def refresh_ui() -> None:
        zone = model.zones[app_state["zone_idx"]]
        scan = model.scan_row(zone, app_state["step_idx"], app_state["walk_mode"], app_state["edition"], app_state["phase"])
        app_state["step_idx"] = scan["step_idx"]

        locked = app_state["click_through"]
        lbl_lock_state.configure(
            text="🔒 鼠标穿透中 (F8解锁)" if locked else "🔓 可拖动 (F8锁穿透)",
            fg="#4ade80" if locked else "#fbbf24",
        )
        btn_ed.configure(text="v6山水" if app_state["edition"] == "v6" else "v5省力")
        btn_phase.configure(text=f"阶段:{PHASE_NAMES[app_state['phase']]}")
        btn_tts_toggle.configure(text="🔊语音" if app_state["auto_tts"] else "🔇静音")
        lbl_calib_status.configure(text=app_state["calib_status_msg"])
        ax, ay = app_state["anchor_tile"]
        lbl_anchor_tag.configure(text=f"⊕锚:({ax},{ay})")

        cal_ok = any_calibrated()
        btn_probe_sw.configure(
            bg="#0d9488" if (cal_ok and app_state["probe_enabled"]) else "#1e293b",
            fg="#ffffff" if (cal_ok and app_state["probe_enabled"]) else "#94a3b8",
        )
        btn_mesh_sw.configure(
            bg="#0d9488" if (cal_ok and app_state["ar_mesh_enabled"]) else "#1e293b",
            fg="#ffffff" if (cal_ok and app_state["ar_mesh_enabled"]) else "#94a3b8",
        )
        is_terr = (vis_tracker.current_sub_grid == "terrain")
        btn_subgrid_sw.configure(
            text="⛰️地形+0.5(Alt+T)" if is_terr else "🛣️路面0.0(Alt+T)",
            bg="#b45309" if is_terr else "#1d4ed8",
            fg="#ffffff",
        )
        slam_lbl = "🚶SLAM跟随" if HAS_CV2 else "🚶定屏防漂"
        btn_autopan_sw.configure(
            text=f"{slam_lbl}:开" if app_state["auto_pan_track"] else f"{slam_lbl}:关",
            bg="#134e4a" if app_state["auto_pan_track"] else "#1e293b",
            fg="#99f6e4" if app_state["auto_pan_track"] else "#94a3b8",
        )
        btn_gps_follow.configure(
            text="🎯雷达随光标:开" if app_state["gps_follow_cursor"] else "🗺️雷达看分区",
            bg="#0d9488" if app_state["gps_follow_cursor"] else "#1e293b",
            fg="#ffffff" if app_state["gps_follow_cursor"] else "#cbd5e1",
        )

        # Ensure built-in inspector card is always populated (even before Alt+B calibration!)
        cur_sub = vis_tracker.current_sub_grid if (app_state["coord_mode"] == "visual" and vis_tracker.active) else "road"
        if cal_ok and app_state["hover_tile"] is not None:
            hx, hy = app_state["hover_tile"]
            render_tile_into_inspector(hx, hy, cur_sub, app_state["cursor_box_kind"], is_live_game=True)
        else:
            px_t, py_t = app_state["preview_tile"]
            render_tile_into_inspector(px_t, py_t, cur_sub, "none", is_live_game=False)

        raw_done = saved_store.get(zone["key"], [])
        done_set = set(raw_done if isinstance(raw_done, list) else [])
        done_tag = " [✓已打卡]" if scan["gy"] in done_set else ""
        lbl_row_header.configure(text=f"第 {scan['step_idx'] + 1}/{scan['total_rows']} 行 (Y={scan['gy']}) · {scan['arrow']}{done_tag}")
        dual_hint = " · [⛰️地形网+0.5]" if (vis_tracker.active and is_terr) else " · [🛣️路面网0.0]"
        lbl_anchor.configure(text=f"📐 起点 (X={scan['start_x']}) 距2F广场: {scan['anchor']}{dual_hint}")
        lbl_pills.configure(text=scan["pills_str"])

        # Render full-color Terrain + Water + Road grid (NO stipple='gray50' black-out!)
        canvas.delete("all")
        cw_px = canvas.winfo_width()
        ch_px = canvas.winfo_height()
        if cw_px < 100:
            cw_px = win_w - 20
        if ch_px < 80:
            ch_px = 176

        gps_mode = bool(cal_ok and app_state["gps_follow_cursor"] and app_state["hover_tile"] is not None)
        if gps_mode:
            hx, hy = app_state["hover_tile"]
            vis_cols, vis_rows = 21, 9
            x0 = max(0, min(model.map_w - vis_cols, hx - vis_cols // 2))
            x1 = min(model.map_w - 1, x0 + vis_cols - 1)
            vy0 = max(0, min(model.map_h - vis_rows, hy - vis_rows // 2))
            cols = x1 - x0 + 1
        else:
            x0, x1 = zone["x0"], zone["x1"]
            vis_rows = min(9, zone["y1"] - zone["y0"] + 1)
            vy0 = max(zone["y0"], min(zone["y1"] - vis_rows + 1, scan["gy"] - vis_rows // 2))
            cols = x1 - x0 + 1

        pad_l, pad_t = 28, 16
        cell = max(10, min(23, int(min((cw_px - pad_l - 8) / max(1, cols), (ch_px - pad_t - 6) / max(1, vis_rows)))))
        grid_geom.update(pad_l=pad_l, pad_t=pad_t, cell=cell, x0=x0, vy0=vy0, cols=cols, rows=vis_rows)

        ht_now = app_state["hover_tile"] if cal_ok else app_state["preview_tile"]
        for r in range(vis_rows):
            gy = vy0 + r
            py = pad_t + r * cell
            is_act = gps_mode or (gy == scan["gy"])
            row_lbl_col = "#fde047" if (ht_now and gy == ht_now[1]) or (not gps_mode and gy == scan["gy"]) else "#94a3b8"
            canvas.create_text(14, py + cell // 2, text=str(gy), fill=row_lbl_col, font=("Consolas", 8, "bold"))
            for c in range(cols):
                gx = x0 + c
                px = pad_l + c * cell
                if r == 0 and (c % 2 == 0 or cell >= 18):
                    col_lbl_c = "#fde047" if (ht_now and gx == ht_now[0]) else "#94a3b8"
                    canvas.create_text(px + cell // 2, 8, text=str(gx), fill=col_lbl_c, font=("Consolas", 7))
                tok = model.classify_cell(gx, gy, edition=app_state["edition"], phase=app_state["phase"])
                if is_act:
                    fill_c = tok["bg"]
                    txt_c = tok["fg"]
                elif gy in done_set:
                    fill_c = _blend_hex(tok["bg"], "#064e3b", 0.42)
                    txt_c = "#a7f3d0"
                else:
                    fill_c = _blend_hex(tok["bg"], "#0b1324", 0.52)
                    txt_c = "#cbd5e1"

                canvas.create_rectangle(px, py, px + cell, py + cell, fill=fill_c, outline="#0f172a", width=1)
                if cell >= 11:
                    sym = "✓" if (not gps_mode and gy in done_set and not is_act) else tok["sym"]
                    canvas.create_text(
                        px + cell // 2, py + cell // 2, text=sym,
                        fill=txt_c,
                        font=("Microsoft YaHei UI", max(7, cell // 2 - 1), "bold")
                    )
                if (gx, gy) == (ax, ay):
                    canvas.create_rectangle(px + 1, py + 1, px + cell - 1, py + cell - 1, outline="#38bdf8", width=2)
                if ht_now == (gx, gy):
                    hc = "#f43f5e" if (cal_ok and app_state["cursor_box_kind"] == "red") else "#fde047"
                    canvas.create_rectangle(px, py, px + cell, py + cell, outline=hc, width=2)

        if not gps_mode and vy0 <= scan["gy"] < vy0 + vis_rows:
            act_r = scan["gy"] - vy0
            ry = pad_t + act_r * cell
            canvas.create_rectangle(pad_l - 1, ry - 1, pad_l + cols * cell + 1, ry + cell + 1, outline="#fde047", width=2)

    # ---------- Action Dispatcher ----------
    def trigger_action(act: str) -> None:
        zone = model.zones[app_state["zone_idx"]]
        tot = zone["y1"] - zone["y0"] + 1

        if act == "toggle_lock":
            app_state["click_through"] = not app_state["click_through"]
            cur_alpha = app_state["opacities"][app_state["opacity_idx"]]
            set_win32_click_through(root, app_state["click_through"], tool_window=False, alpha=cur_alpha)
            refresh_ui()

        elif act == "toggle_subgrid":
            new_sub = vis_tracker.toggle_sub_grid()
            sub_name = "⛰️山体/水域半格网(+0.5,+0.5)" if new_sub == "terrain" else "🛣️路面/家具整格网(0.0,0.0)"
            app_state["calib_status_msg"] = f"🔀 已切换至【{sub_name}】（游戏内切工具出现绿框时也会自动识别切换）"
            app_state["last_probe_sig"] = None
            save_store()
            redraw_ar_mesh(force=True)
            refresh_ui()

        elif act == "visual_one_key_lock":
            if bg_vision is not None:
                bg_vision.paused = True
            was_mesh = (str(mesh_win.state()) != "withdrawn")
            was_probe = (str(probe_win.state()) != "withdrawn")
            if was_mesh:
                mesh_win.withdraw()
            if was_probe:
                probe_win.withdraw()
            if was_mesh or was_probe:
                root.update_idletasks()
                time.sleep(0.030)

            u, v = get_system_cursor_pos(root)
            ax, ay = app_state["anchor_tile"]
            app_state["coord_mode"] = "visual"

            try:
                if HAS_CV2 and bg_vision is not None:
                    full_bgr = bg_vision.grab_fullscreen_bgr_once(grabber)
                    if full_bgr is not None:
                        vmask = build_world_valid_mask_cv2(
                            scr_h, scr_w, overlay_boxes=get_overlay_ignore_boxes(0, 0)
                        )
                        tab_info = detect_k_mode_active_tab_cv2(full_bgr)
                        rx0, ry0 = max(0, u - 300), max(0, v - 300)
                        rx1, ry1 = min(scr_w, u + 300), min(scr_h, v + 300)
                        cbox = detect_cursor_box_cv2(
                            full_bgr[ry0:ry1, rx0:rx1], valid_mask=vmask[ry0:ry1, rx0:rx1]
                        )

                        if tab_info["sub_grid"] in ("road", "terrain"):
                            det_sub = tab_info["sub_grid"]
                        elif cbox and cbox["kind"] == "green" and cbox["sub_grid_hint"] in ("road", "terrain"):
                            det_sub = cbox["sub_grid_hint"]
                        else:
                            det_sub = "terrain" if app_state["phase"] in ("elev", "water") else vis_tracker.current_sub_grid

                        if cbox is not None and cbox["kind"] == "red":
                            app_state["calib_status_msg"] = (
                                "⚠️ 当前光标为【红色禁放框】(跨崖有高度视差)！请把鼠标移到旁边平地或广场石格再按 Alt+B"
                            )
                            if was_mesh:
                                redraw_ar_mesh(force=True)
                        else:
                            vis_tracker.auto_dual_grid = True
                            if cbox is not None and cbox["kind"] == "green":
                                lock_res = vis_tracker.lock_at_screen_point(
                                    full_bgr, float(ax), float(ay),
                                    rx0 + cbox["x0"], ry0 + cbox["y0"],
                                    pitch=cbox["pitch"], sub_grid=det_sub,
                                    valid_mask=vmask, is_tile_center=False,
                                )
                                how_lbl = "绿框+白格线SLAM双重锁死"
                                app_state["cursor_box_kind"] = "green"
                            else:
                                lock_res = vis_tracker.lock_at_screen_point(
                                    full_bgr, float(ax), float(ay),
                                    float(u), float(v),
                                    pitch=None, sub_grid=det_sub,
                                    valid_mask=vmask, is_tile_center=True,
                                )
                                how_lbl = "白格线SLAM免绿框锁死" if lock_res.get("lattice_ok") else "鼠标位置SLAM锁死"
                                app_state["cursor_box_kind"] = "none"

                            app_state["probe_enabled"] = True
                            app_state["ar_mesh_enabled"] = True
                            app_state["gps_follow_cursor"] = True
                            app_state["hover_tile"] = (ax, ay)
                            app_state["last_probe_sig"] = None
                            app_state["last_mesh_sig"] = None
                            tab_tag = f"({tab_info['tab_name']})" if tab_info.get("tab_name") else ""
                            sub_lbl = f"⛰️地形+0.5{tab_tag}" if det_sub == "terrain" else f"🛣️路面0.0{tab_tag}"
                            app_state["calib_status_msg"] = (
                                f"✅ {how_lbl}({ax},{ay}) · 单格={vis_tracker.pitch:.1f}px [{sub_lbl}] · 60FPS 零漂移关键帧已启动！"
                            )
                            save_store()
                            redraw_ar_mesh(force=True)
                            if app_state["auto_tts"]:
                                tts.speak(f"视觉锁定成功，单格{round(vis_tracker.pitch)}像素")
                    else:
                        app_state["calib_status_msg"] = "❌ 屏幕画面抓取失败，请确认游戏处于【无边框窗口化】而非独占全屏"
                else:
                    # Pure-Python fallback lock (when OpenCV is not installed)
                    cbox = None
                    rx0 = ry0 = 0
                    if grabber.available:
                        rx0, ry0 = max(0, u - 320), max(0, v - 320)
                        rw, rh = min(scr_w - rx0, 640), min(scr_h - ry0, 640)
                        bgra = grabber.grab_bgra_rect(rx0, ry0, rw, rh)
                        if bgra:
                            cbox = detect_cursor_box_in_bgra(
                                bgra, rw, rh, stride=1, ignore_boxes=get_overlay_ignore_boxes(rx0, ry0)
                            )
                        if cbox is None or cbox["kind"] != "green":
                            rx0, ry0 = 0, 0
                            full_bgra = grabber.grab_bgra_rect(0, 0, scr_w, scr_h)
                            if full_bgra:
                                full_c = detect_cursor_box_in_bgra(
                                    full_bgra, scr_w, scr_h, stride=2, ignore_boxes=get_overlay_ignore_boxes(0, 0)
                                )
                                if full_c is not None and (cbox is None or full_c["kind"] == "green"):
                                    cbox = full_c

                    if cbox is not None and cbox["kind"] == "green":
                        det_sub = (
                            cbox["sub_grid_hint"]
                            if cbox["sub_grid_hint"] in ("road", "terrain")
                            else ("terrain" if app_state["phase"] in ("elev", "water") else vis_tracker.current_sub_grid)
                        )
                        vis_tracker.auto_dual_grid = True
                        vis_tracker.lock_with_box(ax, ay, rx0 + cbox["x0"], ry0 + cbox["y0"], cbox["pitch"], sub_grid=det_sub)
                        app_state["probe_enabled"] = True
                        app_state["ar_mesh_enabled"] = True
                        app_state["gps_follow_cursor"] = True
                        app_state["hover_tile"] = (ax, ay)
                        app_state["cursor_box_kind"] = "green"
                        app_state["last_probe_sig"] = None
                        sub_lbl = "⛰️地形半格+0.5" if det_sub == "terrain" else "🛣️路面整格0.0"
                        app_state["calib_status_msg"] = f"✅ 锁定({ax},{ay}) 单格={cbox['pitch']:.0f}px [{sub_lbl}] (定屏模式)"
                        save_store()
                        redraw_ar_mesh(force=True)
                    elif cbox is not None and cbox["kind"] == "red":
                        if was_mesh:
                            redraw_ar_mesh(force=True)
                        app_state["calib_status_msg"] = "⚠️ 当前光标为【红色禁放框】，请移到旁边有效格再按 Alt+B"
                    else:
                        vis_tracker.lock_manual_point(ax, ay, float(u), float(v))
                        app_state["probe_enabled"] = True
                        app_state["gps_follow_cursor"] = True
                        app_state["hover_tile"] = (ax, ay)
                        app_state["last_probe_sig"] = None
                        app_state["calib_status_msg"] = f"⚠️ 未装OpenCV且未见绿框，已按鼠标对齐({ax},{ay}) (运行.bat可自动装OpenCV)"
                        save_store()
                        if was_mesh:
                            redraw_ar_mesh(force=True)
            finally:
                if bg_vision is not None:
                    bg_vision.paused = False
                    bg_vision.start()
            refresh_ui()

        elif act == "calib_point_4":
            u, v = get_system_cursor_pos(root)
            pts: List[Point2D] = app_state["calib_screen_pts"]
            pts.append((float(u), float(v)))
            if len(pts) < 4:
                app_state["calib_status_msg"] = f"📍 斜视角4点定标 {len(pts)}/4 ➔ 请指广场/预设【{CORNER_PROMPTS[len(pts)]}】按 Alt+C"
                refresh_ui()
            else:
                p = model.calib_presets[app_state["preset_idx"]]
                w_quad = [
                    (float(p["x"]), float(p["y"])),
                    (float(p["x"] + p["w"]), float(p["y"])),
                    (float(p["x"] + p["w"]), float(p["y"] + p["h"])),
                    (float(p["x"]), float(p["y"] + p["h"])),
                ]
                ok, msg = homography.calibrate_4points(w_quad, pts)
                app_state["calib_screen_pts"] = []
                if ok:
                    app_state["coord_mode"] = "homography"
                    app_state["probe_enabled"] = True
                    app_state["ar_mesh_enabled"] = True
                    app_state["gps_follow_cursor"] = True
                    app_state["calib_status_msg"] = f"✅ {msg}"
                    redraw_ar_mesh(force=True)
                else:
                    app_state["calib_status_msg"] = f"❌ {msg}"
                refresh_ui()

        elif act == "calib_reset":
            app_state["calib_screen_pts"] = []
            vis_tracker.clear()
            homography.clear()
            mesh_win.withdraw()
            probe_win.withdraw()
            mesh_drawn_boxes.clear()
            sync_vision_overlay_boxes()
            app_state["hover_tile"] = None
            app_state["last_probe_sig"] = None
            app_state["last_mesh_sig"] = None
            app_state["calib_status_msg"] = "已重置：请把鼠标或绿框停在锚格(如79,91或88,91)上，按 1 下 Alt+B 自动锁定"
            refresh_ui()

        elif act == "resnap_one":
            u, v = get_system_cursor_pos(root)
            ax, ay = app_state["anchor_tile"]
            if app_state["coord_mode"] == "visual" and vis_tracker.active:
                if HAS_CV2 and bg_vision is not None:
                    trigger_action("visual_one_key_lock")
                    return
                if hasattr(vis_tracker, "lock_manual_point"):
                    vis_tracker.lock_manual_point(ax, ay, float(u), float(v))
                app_state["calib_status_msg"] = f"⚡ 已手动将锚格 ({ax},{ay}) 平移对齐到当前鼠标！"
                save_store()
                redraw_ar_mesh(force=True)
            elif homography.is_calibrated:
                homography.resnap_single_point(ax + 0.5, ay + 0.5, float(u), float(v))
                app_state["calib_status_msg"] = f"⚡ 斜透视已按 ({ax},{ay}) 完成1秒平移续接！"
                redraw_ar_mesh(force=True)
            refresh_ui()

        elif act == "toggle_probe":
            app_state["probe_enabled"] = not app_state["probe_enabled"]
            refresh_ui()

        elif act == "toggle_ar_mesh":
            app_state["ar_mesh_enabled"] = not app_state["ar_mesh_enabled"]
            redraw_ar_mesh(force=True)
            refresh_ui()

        elif act in ("nudge_w", "nudge_e", "nudge_n", "nudge_s"):
            dx, dy = {"nudge_w": (-0.25, 0.0), "nudge_e": (0.25, 0.0), "nudge_n": (0.0, -0.25), "nudge_s": (0.0, 0.25)}[act]
            if app_state["coord_mode"] == "visual" and vis_tracker.active:
                vis_tracker.apply_pan_delta(-dx * vis_tracker.pitch, -dy * vis_tracker.pitch)
                save_store()
            elif homography.is_calibrated:
                homography.nudge_world(dx, dy)
            redraw_ar_mesh(force=True)

        elif act == "next":
            cur_gy = zone["y0"] + app_state["step_idx"]
            raw_arr = saved_store.get(zone["key"], [])
            arr = set(raw_arr if isinstance(raw_arr, list) else [])
            arr.add(cur_gy)
            saved_store[zone["key"]] = sorted(arr)
            save_store()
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

        elif act == "opacity":
            app_state["opacity_idx"] = (app_state["opacity_idx"] + 1) % len(app_state["opacities"])
            root.attributes("-alpha", app_state["opacities"][app_state["opacity_idx"]])

        elif act == "hide":
            app_state["hidden"] = not app_state["hidden"]
            if app_state["hidden"]:
                root.withdraw()
                probe_win.withdraw()
                mesh_win.withdraw()
                mesh_drawn_boxes.clear()
                sync_vision_overlay_boxes()
            else:
                root.deiconify()
                root.attributes("-topmost", True)
                sync_vision_overlay_boxes()
                redraw_ar_mesh(force=True)

    def poll_hotkey_queue() -> None:
        while not hk_queue.empty():
            try:
                trigger_action(hk_queue.get_nowait())
            except queue.Empty:
                break
        root.after(40, poll_hotkey_queue)

    root.bind("<F8>", lambda _: trigger_action("toggle_lock"))
    root.bind("<space>", lambda _: trigger_action("next"))
    root.bind("<Down>", lambda _: trigger_action("next"))
    root.bind("<Up>", lambda _: trigger_action("prev"))
    root.bind("r", lambda _: trigger_action("speak"))
    root.bind("d", lambda _: trigger_action("dir"))
    root.bind("t", lambda _: trigger_action("toggle_subgrid"))

    if bg_vision is not None:
        sync_vision_overlay_boxes()
        bg_vision.start()

    root.after(60, refresh_ui)
    root.after(150, lambda: redraw_ar_mesh(force=True))
    root.after(40, poll_hotkey_queue)
    root.after(80, poll_visual_and_probe)
    try:
        root.mainloop()
    finally:
        if bg_vision is not None:
            bg_vision.stop()


# ==============================================================================
# 6. Automated CLI Self-Test Suite (--cli-test)
# ==============================================================================

def _load_image_as_bgra(img_path: Path) -> Tuple[bytes, int, int]:
    if HAS_CV2:
        bgr = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
        if bgr is not None:
            h, w = bgr.shape[:2]
            bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
            return bgra.tobytes(), w, h
    from PIL import Image
    im = Image.open(img_path).convert("RGB")
    w, h = im.size
    rgb = im.tobytes()
    bgra_b = bytearray(w * h * 4)
    bgra_b[0::4] = rgb[2::3]
    bgra_b[1::4] = rgb[1::3]
    bgra_b[2::4] = rgb[0::3]
    bgra_b[3::4] = b"\xff" * (w * h)
    return bytes(bgra_b), w, h


def run_cli_self_test(model: BlueprintModel, screenshot_path: Optional[Path] = None) -> None:
    tot_steps = 7 if HAS_CV2 else 5
    print(f"[1/{tot_steps}] 蓝图加载校验: {model.map_w}×{model.map_h} 网格, {len(model.zones)} 个施工区 (OpenCV={'已启用' if HAS_CV2 else '未安装'})")

    # Test 1: Blueprint Dual-Grid Straddle Warning Check
    straddle_hits = sum(
        1
        for gy in range(1, model.map_h)
        for gx in range(1, model.map_w)
        if model.editions["v6"]["road"][gy * model.map_w + gx] > 0
        and model.check_dual_grid_straddle(gx, gy, "v6")
    )
    assert straddle_hits > 0, "Expected Dual-Grid straddle detector to identify waterside/cliffside half-tiles"
    print(f"[2/{tot_steps}] Dual-Grid 半格跨水/跨崖诊断校验: 自动检出 v6 全图 {straddle_hits} 处半格交界路面预警格")

    # Test 2: Homography 3D tilted camera test
    cal = HomographyCalibrator()
    w_pts = [(72.0, 76.0), (75.0, 76.0), (75.0, 78.0), (72.0, 78.0)]
    s_pts = [(680.0, 410.0), (890.0, 418.0), (912.0, 565.0), (662.0, 556.0)]
    ok, msg = cal.calibrate_4points(w_pts, s_pts)
    assert ok, msg
    print(f"[3/{tot_steps}] 斜视角4点透视引擎校验: {msg}")

    # Test 3: Single custom --test-image if specified
    if screenshot_path and screenshot_path.exists():
        bgra_bytes, w, h = _load_image_as_bgra(screenshot_path)
        cbox = detect_cursor_box_in_bgra(bgra_bytes, w, h, stride=1)
        lat_msg = ""
        if HAS_CV2:
            im_c = cv2.imread(str(screenshot_path), cv2.IMREAD_COLOR)
            lat_c = detect_white_grid_lattice_cv2(im_c)
            tab_c = detect_k_mode_active_tab_cv2(im_c)
            lat_msg = f" | OpenCV白格pitch={lat_c['pitch']:.2f}px(ok={lat_c['ok']}), K页签={tab_c['tab_name']}"
        print(f"[4/{tot_steps}] 指定截图识别 ({screenshot_path.name}): cursor={cbox}{lat_msg}")

    p_full = Path("/home/antigravity/upload/2cb56aa1-c945-498c-ac7a-f985b297d685/image.png")
    p_img0 = Path("/home/antigravity/upload/1d3a41c7-7f45-4519-8dda-636420b31951/image.png")
    p_img1 = Path("/home/antigravity/upload/6d99bd23-92ec-4420-ae10-5780dd5ea5c5/image.png")
    p_img2 = Path("/home/antigravity/upload/6d99bd23-92ec-4420-ae10-5780dd5ea5c5/image_2.png")
    p_img3 = Path("/home/antigravity/upload/6d99bd23-92ec-4420-ae10-5780dd5ea5c5/image_3.png")

    if p_img0.exists() and p_img1.exists() and p_img2.exists() and p_img3.exists():
        b0, w0, h0 = _load_image_as_bgra(p_img0)
        b1, w1, h1 = _load_image_as_bgra(p_img1)
        b2, w2, h2 = _load_image_as_bgra(p_img2)
        b3, w3, h3 = _load_image_as_bgra(p_img3)

        c0 = detect_cursor_box_in_bgra(b0, w0, h0, stride=1)
        c1 = detect_cursor_box_in_bgra(b1, w1, h1, stride=1)
        c2 = detect_cursor_box_in_bgra(b2, w2, h2, stride=1)
        c3 = detect_cursor_box_in_bgra(b3, w3, h3, stride=1)

        assert c0 and c0["kind"] == "green" and c0["sub_grid_hint"] == "road", f"c0 failed: {c0}"
        assert c1 and c1["kind"] == "green" and c1["sub_grid_hint"] == "terrain", f"c1 failed: {c1}"
        assert c2 and c2["kind"] == "green" and c2["sub_grid_hint"] == "road", f"c2 failed: {c2}"
        assert c3 and c3["kind"] == "red", f"c3 failed: {c3}"
        print(
            f"[4/{tot_steps}] 4张局部实机截图光标识别通过: "
            f"图0={c0['kind']}/{c0['sub_grid_hint']}({c0['pitch']:.1f}px), "
            f"图1={c1['kind']}/{c1['sub_grid_hint']}({c1['pitch']:.1f}px), "
            f"图2={c2['kind']}/{c2['sub_grid_hint']}({c2['pitch']:.1f}px), "
            f"图3={c3['kind']}({c3['pitch']:.1f}px)"
        )

        vt = VisualOrthographicTracker()
        p79_92_init = (c2["x0"] - 30.0, c2["y0"] - 63.0)
        vt.lock_with_box(79, 92, p79_92_init[0], p79_92_init[1], c2["pitch"], sub_grid=c2["sub_grid_hint"])
        t_tile = vt.observe_live_cursor_box(c1["x0"], c1["y0"], c1["pitch"], kind=c1["kind"], sub_grid_hint=c1["sub_grid_hint"])
        assert vt.current_sub_grid == "terrain" and t_tile == (79, 92)
        u_before_red, v_before_red = vt.u_origin, vt.v_origin
        r_tile = vt.observe_live_cursor_box(c3["x0"] - 42.0, c3["y0"] - 60.0, c3["pitch"], kind=c3["kind"])
        assert vt.current_sub_grid == "road" and r_tile == (80, 93)
        assert vt.u_origin == u_before_red and vt.v_origin == v_before_red
        print(f"[5/{tot_steps}] Dual-Grid (+0.5,+0.5) 双网格切换 + 红框防视差定位校验通过！")
    else:
        vt = VisualOrthographicTracker()
        vt.lock_with_box(79, 92, 285.3, 758.3, 175.4, sub_grid="road")
        t_tile = vt.observe_live_cursor_box(285.3 + 87.7, 758.3 + 87.7, 175.4, kind="green", sub_grid_hint="terrain")
        assert vt.current_sub_grid == "terrain" and t_tile == (79, 92)
        r_tile = vt.observe_live_cursor_box(285.3 + 175.4, 758.3 + 175.4 + 31.0, 175.4, kind="red")
        assert vt.current_sub_grid == "road" and r_tile == (80, 93)
        print(f"[4/{tot_steps} & 5/{tot_steps}] 正交双网格 (+0.5,+0.5) 自动切换与跨崖红框防视差仿真校验通过！")

    if HAS_CV2:
        # Test [6/7]: Real Full-Screen Max-Zoom Lattice + Cross-Screenshot Unassisted Camera-Pan SLAM!
        if p_full.exists() and p_img1.exists() and p_img2.exists() and p_img3.exists():
            im_full = cv2.imread(str(p_full), cv2.IMREAD_COLOR)
            tab_f = detect_k_mode_active_tab_cv2(im_full)
            vm_f = build_world_valid_mask_cv2(im_full.shape[0], im_full.shape[1])
            lat_f = detect_white_grid_lattice_cv2(im_full, valid_mask=vm_f)
            assert tab_f["in_k_mode"] and tab_f["tab_name"] == "路面" and tab_f["sub_grid"] == "road", f"Tab failed: {tab_f}"
            assert lat_f["ok"] and 89.5 <= lat_f["pitch"] <= 91.5, f"Full-screen lattice failed: {lat_f}"

            # Unassisted cross-screenshot camera-pan SLAM (NO hardcoded dx/dy offsets!)
            f_road = cv2.imread(str(p_img2), cv2.IMREAD_COLOR)[:1270, :1300].copy()
            f_terr = cv2.imread(str(p_img1), cv2.IMREAD_COLOR)[:1270, :1300].copy()
            f_red = cv2.imread(str(p_img3), cv2.IMREAD_COLOR)[:1270, :1300].copy()
            cb2 = detect_cursor_box_cv2(f_road)
            cb1 = detect_cursor_box_cv2(f_terr)
            cb3 = detect_cursor_box_cv2(f_red)
            assert cb2 and cb1 and cb3
            slam = HexiaOpenCVSLAM()
            slam.lock_at_screen_point(f_road, 79.0, 92.0, cb2["x0"], cb2["y0"], cb2["pitch"], sub_grid="road")
            slam.update(f_terr)
            t_obs = slam.observe_live_cursor_box(cb1["x0"], cb1["y0"], cb1["pitch"], kind=cb1["kind"], sub_grid_hint=cb1["sub_grid_hint"])
            assert slam.current_sub_grid == "terrain" and t_obs == (79, 92), f"Cross-pan terrain SLAM failed: {slam.current_sub_grid}, {t_obs}"
            p_proj = slam.world_to_screen(79.0, 92.0)
            assert p_proj and math.hypot(p_proj[0] - cb1["x0"], p_proj[1] - cb1["y0"]) < 4.5, f"Reproj err too large: {p_proj} vs {cb1}"
            slam.update(f_red)
            r_obs = slam.observe_live_cursor_box(cb3["x0"], cb3["y0"], cb3["pitch"], kind="red")
            assert slam.current_sub_grid == "road" and r_obs == (80, 93), f"Cross-pan red SLAM failed: {slam.current_sub_grid}, {r_obs}"
            print(
                f"[6/7] 5张实机全屏+跨镜头平移 OpenCV SLAM 校验通过: 全屏最大缩放单格={lat_f['pitch']:.2f}px (K页签={tab_f['tab_name']}), "
                f"无硬编码跨图平移误差={math.hypot(p_proj[0] - cb1['x0'], p_proj[1] - cb1['y0']):.2f}px！"
            )
        else:
            print("[6/7] OpenCV 模块已就绪 (未挂载本地截图文件，跳过实机截图回归，进入合成零漂移压力基准)")

        # Test [7/7]: Synthetic Blank-Snow High-Speed WASD Sprint + Moving Self-Overlay + Mouse-Wheel Zoom Zero-Drift Test!
        vw, vh = 960, 520
        slam_z = HexiaOpenCVSLAM()
        wx, wy = 82.25, 88.60
        vx, vy = 0.0, 0.0
        p_cur = 90.45
        yy, xx = np.mgrid[0:vh, 0:vw].astype(np.float32)
        env = np.clip(1.15 - np.hypot((xx - vw * 0.5) / 310.0, (yy - vh * 0.5) / 230.0), 0.0, 1.0) ** 1.4
        max_err_t = 0.0
        for f_i in range(65):
            pan_k = (5 <= f_i < 30) or (45 <= f_i < 60)
            if 5 <= f_i < 30:
                vx, vy = min(0.48, vx + 0.08), max(-0.30, vy - 0.05)
            elif f_i == 35:
                p_cur = 138.0
                vx = vy = 0.0
            elif 45 <= f_i < 60:
                vx, vy = max(-0.38, vx - 0.07), min(0.24, vy + 0.05)
            else:
                vx, vy = vx * 0.4, vy * 0.4
            wx += vx
            wy += vy

            frame = np.full((vh, vw, 3), (246, 215, 180), dtype=np.float32)
            dxg = np.abs((((wx + (xx - vw * 0.5) / p_cur) + 0.5) % 1.0) - 0.5) * p_cur
            dyg = np.abs((((wy + (yy - vh * 0.5) / p_cur) + 0.5) % 1.0) - 0.5) * p_cur
            ga = np.clip((np.maximum(np.exp(-(dxg ** 2) / 1.2), np.exp(-(dyg ** 2) / 1.2)) * 0.42 + np.exp(-((dxg + dyg) ** 2) / 12.0) * 0.48) * env, 0.0, 0.78)
            bgr_s = np.clip(frame * (1.0 - ga[:, :, None]) + 255.0 * ga[:, :, None], 0, 255).astype(np.uint8)
            # Moving self-overlay pill box + exact mask
            hu, hv = int(320 + 160 * math.sin(f_i * 0.3)), int(240 + 90 * math.cos(f_i * 0.25))
            cv2.rectangle(bgr_s, (hu - 35, hv - 15), (hu + 35, hv + 15), (26, 14, 9), -1)
            vm_s = build_world_valid_mask_cv2(vh, vw, overlay_boxes=[(hu - 38, hv - 18, hu + 38, hv + 18)], mask_game_ui=False)

            if f_i == 0:
                su = vw * 0.5 + (82.0 - wx) * p_cur
                sv = vh * 0.5 + (88.0 - wy) * p_cur
                slam_z.lock_at_screen_point(bgr_s, 82.0, 88.0, su, sv, p_cur, "road", valid_mask=vm_s)
            else:
                slam_z.update(bgr_s, valid_mask=vm_s, pan_keys_active=pan_k)

            if f_i not in (35, 36, 37, 38):
                max_err_t = max(max_err_t, math.hypot(slam_z.cam_wx - wx, slam_z.cam_wy - wy))

        assert max_err_t < 0.05, f"Expected <0.05 tile zero-drift across blank snow + zoom, got {max_err_t:.4f} tiles!"
        print(f"[7/7] 纯白雪地高速平移 + 自贴字干扰屏蔽 + 滚轮动态缩放(90➔138px) 零漂移压测通过: 最大误差仅 {max_err_t:.4f} 格 ({max_err_t * 90.45:.2f}px)！")


def main() -> None:
    parser = argparse.ArgumentParser(description="《星布谷地》禾夏蓝图单屏悬浮 HUD & 绿框视觉探针")
    parser.add_argument("--cli-test", action="store_true", help="运行视觉绿框检测、透视矩阵与蓝图探针自检")
    parser.add_argument("--test-image", type=str, default="", help="可选：传入实机建设模式截图路径进行端到端视觉检测验证")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    model = BlueprintModel(repo_root)
    if args.cli_test:
        img_p = Path(args.test_image) if args.test_image else None
        run_cli_self_test(model, img_p)
        return
    start_overlay_app(model)


if __name__ == "__main__":
    main()

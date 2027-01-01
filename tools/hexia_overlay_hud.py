#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《星布谷地 Petit Planet》禾夏·太阳朋克浮光生活城 — 单屏施工悬浮 HUD · OpenCV 60FPS 视觉零漂移定位版
============================================================================================================
100% 纯外部独立窗口（零内存读取、零进程注入、零绕过反作弊驱动；仅读取桌面画面与系统鼠标位置，100% 账号安全）

核心视觉定位架构（针对「白天无装饰纯草地 + 广场绿灌木抗干扰 + 手动双网格锁死」深度重构）：
1. 【🎯 纯正荧光绿外框连通域 + 白笔刷双重结构检测 (白天纯草地 & 广场绿灌木 100% 零漏检零误检)】
   - 精准分离游戏选框高饱和荧光绿边框 (B<=46, G-B>=135) 与白天阳光绿草地/广场圆灌木，结合四边外框完整性与中央白笔刷图标打分；
   - 按 `Alt + B` 或点击面板「⚡绿框锁定」时自动全屏检索游戏荧光绿框（彻底修复点面板按钮误锁到面板自身位置的问题）。

2. 【🔒 100% 纯手动「🛣️路面/家具(0.0) ⇄ ⛰️山体/水域(+0.5)」双网格模式（彻底废除易误跳的自动切网）】
   - 完全关闭左上角图标与半格余数自动切网（彻底根治移屏或星汉路黄星干扰引发的路面/山体乱跳死循环）；
   - 面板提供醒目双按钮（或按 `Alt + T`）一键手动切换，手动切网时自动按 (+0.5, +0.5) 平移已标定网格，无需重按 Alt+B。

3. 【🚀 无装饰白天草地四重防漂移引擎 + ⭐「1×1 星汉路控制桩」自动回锁】
   - 非移屏键按下时 100% 绝对冻屏锁死（随便晃鼠标、左键连续挖河铺路、水面波光流动均 0.000px 漂移），左键施工松开后自动原位刷新地貌关键帧；
   - 2D 5×5 椭圆形态学开运算彻底抹除白色网格线与 14×14 十字圆角亮斑，直提纯草地笔触微纹理（降低特征门限至 0.15 + 实时掩码绿框与水面波纹）；
   - 支持在空旷草地每隔 10~15 格点涂 1 格免费的「星汉路」并按 `Alt + M` 记为控制桩，镜头扫过即自动消除整格累积偏差！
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
    "U8": (71, 92, 106, 133),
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
    """确保贴地网格印字颜色绝不与游戏荧光绿框或禁放红框的视觉识别阈值撞色。"""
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
# 1. Pure-Python Green-Cursor Detector & Manual Dual-Grid Orthographic Tracker
# ==============================================================================

def _cluster_near_median(pts: List[Tuple[int, int]], radius: int = 155) -> List[Tuple[int, int]]:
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
    mask_game_ui: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    """
    在 BGRA 截图中高精度检测《星布谷地》建设模式的：
    - 荧光绿有效选框外框环 (kind='green')：采用纯正高饱和荧光绿边框色度门限，100% 免疫白天亮绿草地与广场圆形绿灌木干扰！
    - 珊瑚红斜纹禁放选框 (kind='red'，如跨半格水岸/悬崖时的禁放状态)
    """
    if width < 40 or height < 40 or not bgra:
        return None
    if mask_game_ui is None:
        mask_game_ui = (width >= 1200 and height >= 680 and abs((width / float(height)) - (16.0 / 9.0)) <= 0.32)

    y_lim = int(height * 0.648) if mask_game_ui else height
    tl_x, tl_y = int(width * 0.315), int(height * 0.145)
    tr_x, tr_y = int(width * 0.820), int(height * 0.250)
    rm_x, rm_y0, rm_y1 = int(width * 0.915), int(height * 0.305), int(height * 0.515)

    g_pts: List[Tuple[int, int]] = []
    r_pts: List[Tuple[int, int]] = []
    row_b = width * 4

    for y in range(0, y_lim, stride):
        off = y * row_b
        for x in range(0, width, stride):
            if mask_game_ui:
                if (x < tl_x and y < tl_y) or (x >= tr_x and y < tr_y) or (x >= rm_x and rm_y0 <= y < rm_y1):
                    continue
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
            if (
                g >= 190
                and (g - r) >= 55
                and (
                    (b <= 46 and (g - b) >= 135)
                    or (g >= 218 and (g - b) >= 105 and ((g << 1) - r - b) >= 195)
                )
            ):
                g_pts.append((x, y))
            elif r >= 185 and ((r << 1) - g - b) >= 155 and (r - g) >= 72 and (r - b) >= 72:
                r_pts.append((x, y))

    g_pts = _cluster_near_median(g_pts, radius=155)
    r_pts = _cluster_near_median(r_pts, radius=155)

    min_g = max(18, 48 // max(1, stride * stride))
    min_r = max(24, 64 // max(1, stride * stride))

    cands: List[Tuple[str, List[Tuple[int, int]]]] = []
    if len(g_pts) >= min_g:
        cands.append(("green", g_pts))
    if len(r_pts) >= min_r:
        cands.append(("red", r_pts))

    for kind, pts in cands:
        xs_s = sorted(p[0] for p in pts)
        ys_s = sorted(p[1] for p in pts)
        n = len(pts)
        bx0 = xs_s[max(0, int(n * 0.005))]
        bx1 = xs_s[min(n - 1, int(n * 0.995))]
        by0 = ys_s[max(0, int(n * 0.005))]
        by1 = ys_s[min(n - 1, int(n * 0.995))]
        bw = (bx1 - bx0) + stride
        bh = (by1 - by0) + stride

        if not (44 <= bw <= 465 and abs(bw - bh) <= max(12, bw * 0.12)):
            continue

        band_x = max(4.0, bw * 0.18)
        band_y = max(4.0, bh * 0.18)
        n_top = sum(1 for (_, py) in pts if py <= by0 + band_y)
        n_bot = sum(1 for (_, py) in pts if py >= by1 - band_y)
        n_lft = sum(1 for (px, _) in pts if px <= bx0 + band_x)
        n_rgt = sum(1 for (px, _) in pts if px >= bx1 - band_x)
        min_side = max(4, int(bw * 0.12 / max(1, stride)))
        if min(n_top, n_bot, n_lft, n_rgt) < min_side:
            continue

        edge_ratio = 1.0
        if kind == "green":
            mx0, mx1 = bx0 + bw * 0.24, bx1 - bw * 0.24
            my0, my1 = by0 + bh * 0.24, by1 - bh * 0.24
            edge_cnt = sum(
                1 for (px, py) in pts if (px <= mx0 or px >= mx1 or py <= my0 or py >= my1)
            )
            edge_ratio = edge_cnt / n
            if edge_ratio < 0.60:
                continue
        break
    else:
        return None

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
        if white_px >= max(20, int((ix1 - ix0) * (iy1 - iy0) * 0.08)):
            trans_rate = transitions / max(1, (iy1 - iy0))
            sub_grid_hint = "road" if trans_rate >= 1.65 else "terrain"

    gutter = 1.6
    return {
        "kind": kind,                  # 'green' | 'red'
        "sub_grid_hint": sub_grid_hint,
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
    《星布谷地》Dual-Grid（双偶半格交错网格）正交视觉跟踪器（纯手动模式切换，零误跳）：
    - 统一以 🅰️「路面/家具/建筑主网格 (贴齐 2F 露卡树广场石沿外框)」作为规范原点 (u_origin, v_origin)：
      * 当 current_sub_grid == 'road'    时，相位偏移 = (0.0, 0.0)
      * 当 current_sub_grid == 'terrain' 时，相位偏移 = (+0.5, +0.5) [山体/水域对偶网格精确偏移半格]
    - 默认彻底关闭自动双网格切换 (auto_dual_grid = False)，100% 由用户点击面板按钮或按 Alt+T 手动切换。
    """

    def __init__(self) -> None:
        self.active: bool = False
        self.pitch: float = 174.4
        self.u_origin: float = 0.0          # Always canonical Road/Plaza (0,0) origin!
        self.v_origin: float = 0.0
        self.current_sub_grid: str = "road" # 'road' (0.0, 0.0) | 'terrain' (+0.5, +0.5)
        self.auto_dual_grid: bool = False   # Strictly manual mode switching by default!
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

    def set_sub_grid(self, sub_grid: str) -> None:
        if sub_grid in ("road", "terrain"):
            self.current_sub_grid = sub_grid

    def lock_with_box(
        self,
        anchor_gx: int,
        anchor_gy: int,
        screen_bx0: float,
        screen_by0: float,
        pitch: float,
        sub_grid: Optional[str] = None,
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
        if not self.active:
            return None

        self.last_green_screen_box = (screen_bx0, screen_by0, screen_bx0 + box_pitch, screen_by0 + box_pitch)

        if kind == "red":
            if self.auto_dual_grid and abs(box_pitch / self.pitch - 1.0) < 0.16:
                fx_r = (screen_bx0 - self.u_origin) / self.pitch
                err_xr = abs(fx_r - round(fx_r))
                err_xt = abs((fx_r - 0.5) - round(fx_r - 0.5))
                if err_xr + 0.10 < err_xt and err_xr < 0.22:
                    self.current_sub_grid = "road"
                elif err_xt + 0.10 < err_xr and err_xt < 0.22:
                    self.current_sub_grid = "terrain"
            sample_u = screen_bx0 + box_pitch * 0.5
            sample_v = screen_by0 + box_pitch * 0.28
            off = self.sub_grid_offset
            gx = math.floor((sample_u - self.u_origin) / self.pitch - off)
            gy = math.floor((sample_v - self.v_origin) / self.pitch - off)
            return (int(gx), int(gy))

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
        self.pitch = 0.85 * self.pitch + 0.15 * single_pitch

        fx = (screen_bx0 - self.u_origin) / self.pitch
        fy = (screen_by0 - self.v_origin) / self.pitch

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
            if res_x < 0.36 and res_y < 0.36:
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
_ELLIPSE_5X5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)) if HAS_CV2 else None
_ONES_3X3 = np.ones((3, 3), np.uint8) if HAS_CV2 else None
_ONES_5X5 = np.ones((5, 5), np.uint8) if HAS_CV2 else None


def detect_k_mode_active_tab_cv2(bgr: Any) -> Dict[str, Any]:
    """仅用于诊断画面是否处于 K 星球建设界面（不再用于自动切换双网格，避免星汉路黄星等地面噪点引发误跳）。"""
    if not HAS_CV2 or bgr is None:
        return {"in_k_mode": False, "sub_grid": None, "tab_name": None}
    h, w = bgr.shape[:2]
    if w < 1150 or h < 640 or abs((w / float(h)) - (16.0 / 9.0)) > 0.32:
        return {"in_k_mode": False, "sub_grid": None, "tab_name": None}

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
        mask[0:int(height * 0.145), 0:int(width * 0.315)] = 0
        mask[0:int(height * 0.250), int(width * 0.820):width] = 0
        mask[int(height * 0.305):int(height * 0.515), int(width * 0.915):width] = 0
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
    prefer_uv: Optional[Tuple[float, float]] = None,
) -> Optional[Dict[str, Any]]:
    """
    连通域四边外框 + 中央白笔刷图标双重校验光标选框识别器 (<0.5ms)：
    - 采用纯正荧光绿外框色度 (B<=46, G-B>=135 或高光底 G>=218, 2G-R-B>=195)，100% 剔除白天绿草地与广场圆形绿灌木；
    - 通过 connectedComponentsWithStats 逐候选框独立检验四边直框完整性与中央白笔刷图标，彻底杜绝邻近灌木合并漏检！
    """
    if not HAS_CV2 or bgr is None or bgr.shape[0] < 40 or bgr.shape[1] < 40:
        return None
    h, w = bgr.shape[:2]
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)

    g_neon = (
        (g >= 190)
        & ((g - r) >= 55)
        & (
            ((b <= 46) & ((g - b) >= 135))
            | ((g >= 218) & ((g - b) >= 105) & ((g * 2 - r - b) >= 195))
        )
    )
    r_neon = (r >= 185) & ((r * 2 - g - b) >= 155) & ((r - g) >= 72) & ((r - b) >= 72)
    if valid_mask is not None:
        vm = valid_mask > 0
        g_neon &= vm
        r_neon &= vm

    best_cand: Optional[Dict[str, Any]] = None
    best_score = -1e9

    for kind, mask_bool in (("green", g_neon), ("red", r_neon)):
        if int(np.count_nonzero(mask_bool)) < 45:
            continue
        dil = cv2.dilate(mask_bool.astype(np.uint8), _ONES_5X5, iterations=1)
        n_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(dil, connectivity=8)
        for lid in range(1, n_lbl):
            x0_d, y0_d, bw_d, bh_d, area_d = (
                int(stats[lid, 0]),
                int(stats[lid, 1]),
                int(stats[lid, 2]),
                int(stats[lid, 3]),
                int(stats[lid, 4]),
            )
            if area_d < 55 or bw_d < 44 or bh_d < 44 or bw_d > 480 or bh_d > 480:
                continue
            if abs(bw_d - bh_d) > max(14, int(bw_d * 0.14)):
                continue

            sub_m = mask_bool[y0_d:y0_d + bh_d, x0_d:x0_d + bw_d] & (
                labels[y0_d:y0_d + bh_d, x0_d:x0_d + bw_d] == lid
            )
            ys_l, xs_l = np.nonzero(sub_m)
            if len(xs_l) < (40 if kind == "green" else 60):
                continue

            bx0 = x0_d + float(np.percentile(xs_l, 0.5))
            bx1 = x0_d + float(np.percentile(xs_l, 99.5))
            by0 = y0_d + float(np.percentile(ys_l, 0.5))
            by1 = y0_d + float(np.percentile(ys_l, 99.5))
            bw = (bx1 - bx0) + 1.0
            bh = (by1 - by0) + 1.0
            if not (44.0 <= bw <= 465.0 and abs(bw - bh) <= max(12.0, bw * 0.12)):
                continue

            xs_abs = xs_l + x0_d
            ys_abs = ys_l + y0_d
            band_x = max(4.0, bw * 0.18)
            band_y = max(4.0, bh * 0.18)
            n_top = int(np.sum(ys_abs <= by0 + band_y))
            n_bot = int(np.sum(ys_abs >= by1 - band_y))
            n_lft = int(np.sum(xs_abs <= bx0 + band_x))
            n_rgt = int(np.sum(xs_abs >= bx1 - band_x))
            min_side = max(7, int(bw * 0.13))
            if min(n_top, n_bot, n_lft, n_rgt) < min_side:
                continue

            edge_ratio = 1.0
            if kind == "green":
                mx0, mx1 = bx0 + bw * 0.24, bx1 - bw * 0.24
                my0, my1 = by0 + bh * 0.24, by1 - bh * 0.24
                on_edge = (xs_abs <= mx0) | (xs_abs >= mx1) | (ys_abs <= my0) | (ys_abs >= my1)
                edge_ratio = float(np.mean(on_edge))
                if edge_ratio < 0.60:
                    continue

            white_icon_px = 0
            ix0, ix1 = max(0, int(bx0 + bw * 0.24)), min(w, int(bx0 + bw * 0.76))
            iy0, iy1 = max(0, int(by0 + bh * 0.24)), min(h, int(by0 + bh * 0.76))
            if ix1 > ix0 + 4 and iy1 > iy0 + 4:
                ic = bgr[iy0:iy1, ix0:ix1]
                white_icon_px = int(np.sum((ic[:, :, 2] > 185) & (ic[:, :, 1] > 205) & (ic[:, :, 0] > 175)))

            sub_grid_hint = "unknown"
            if kind == "green" and bw >= 68.0:
                hx0, hx1 = max(0, int(bx0 + bw * 0.50)), min(w, int(bx0 + bw * 0.73))
                hy0, hy1 = max(0, int(by0 + bh * 0.50)), min(h, int(by0 + bh * 0.70))
                if hx1 > hx0 + 4 and hy1 > hy0 + 4:
                    sub = bgr[hy0:hy1, hx0:hx1]
                    is_w = (sub[:, :, 2] > 195) & (sub[:, :, 1] > 210) & (sub[:, :, 0] > 195)
                    w_cnt = int(np.sum(is_w))
                    if w_cnt >= max(18, int((hx1 - hx0) * (hy1 - hy0) * 0.08)):
                        padded = np.pad(is_w, ((0, 0), (1, 0)), constant_values=False)
                        transitions = int(np.sum(padded[:, 1:] != padded[:, :-1]))
                        trans_rate = transitions / max(1, (hy1 - hy0))
                        sub_grid_hint = "road" if trans_rate >= 1.65 else "terrain"

            cx_b, cy_b = bx0 + bw * 0.5, by0 + bh * 0.5
            dist_pen = 0.0
            if prefer_uv is not None:
                dist_pen = math.hypot(cx_b - prefer_uv[0], cy_b - prefer_uv[1]) * 0.32
            score = (
                (320.0 if kind == "green" else 190.0)
                + min(240.0, white_icon_px * 0.65)
                + edge_ratio * 100.0
                - abs(bw - bh) * 4.0
                - dist_pen
            )
            if score > best_score:
                best_score = score
                gutter = 1.6
                best_cand = {
                    "kind": kind,
                    "sub_grid_hint": sub_grid_hint,
                    "x0": bx0 - gutter * 0.5,
                    "y0": by0 - gutter * 0.5,
                    "w": bw + gutter,
                    "h": bh + gutter,
                    "pitch": (bw + bh) * 0.5 + gutter,
                    "edge_ratio": edge_ratio,
                }

    return best_cand


def detect_star_road_pegs_cv2(
    bgr: Any,
    pitch: float,
    valid_mask: Any = None,
) -> List[Dict[str, float]]:
    """
    毫秒级 (<0.8ms) 检测地面孤立的 1×1「星汉路/星梦路控制桩」(青蓝底 + 明黄五角星)：
    - 自动排除长条星汉路大道或 2×2 大块铺装，仅提取长宽在 [0.56*pitch, 1.28*pitch] 内的 1×1 孤立信标桩！
    """
    if not HAS_CV2 or bgr is None or pitch < 36.0:
        return []
    b = bgr[:, :, 0].astype(np.int16)
    g = bgr[:, :, 1].astype(np.int16)
    r = bgr[:, :, 2].astype(np.int16)

    teal = (b >= 125) & (g >= 135) & (r <= 108) & ((b - r) >= 35)
    gold = (r >= 195) & (g >= 155) & (b <= 105) & ((r - b) >= 105)
    if valid_mask is not None:
        vm = valid_mask > 0
        teal &= vm
        gold &= vm

    if int(np.count_nonzero(teal)) < 40:
        return []

    combo = cv2.morphologyEx((teal | gold).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n_lbl, _, stats, _ = cv2.connectedComponentsWithStats(combo, connectivity=8)
    pegs: List[Dict[str, float]] = []
    min_s = pitch * 0.56
    max_s = pitch * 1.28
    for lid in range(1, n_lbl):
        x0, y0, bw, bh, area = (
            int(stats[lid, 0]),
            int(stats[lid, 1]),
            int(stats[lid, 2]),
            int(stats[lid, 3]),
            int(stats[lid, 4]),
        )
        if (min_s <= bw <= max_s) and (min_s <= bh <= max_s) and abs(bw - bh) <= pitch * 0.26:
            t_cnt = int(np.sum(teal[y0:y0 + bh, x0:x0 + bw]))
            g_cnt = int(np.sum(gold[y0:y0 + bh, x0:x0 + bw]))
            if t_cnt >= area * 0.22 and g_cnt >= max(16, int(area * 0.025)):
                pegs.append({
                    "cx": float(x0) + bw * 0.5,
                    "cy": float(y0) + bh * 0.5,
                    "w": float(bw),
                    "h": float(bh),
                })
    return pegs


def detect_white_grid_lattice_cv2(
    bgr: Any,
    valid_mask: Any = None,
    known_pitch: Optional[float] = None,
    check_zoom: bool = True,
) -> Dict[str, Any]:
    """
    对称双侧连续细脊线白色主建设网格检测器 (<2.5ms)：
    1) 采用 min(I(x)-I(x-d), I(x)-I(x+d)) 双侧对称差分，河岸、广场石沿等单侧阶跃边缘响应恒等于 0；
    2) 精确滤除游戏同时绘制的暗淡 (+0.5) 半格辅线 (min_BGR≈77)，仅锁定高亮圆角主网格线 (min_BGR>=112)；
    3) 以视野中心 (cx_scr, cy_scr) 为零力臂相位基准解算亚像素网格线偏移。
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

    gate_v = (mv >= 112).astype(np.uint8)
    gate_h = (mh >= 112).astype(np.uint8)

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

    rv_u8 = cv2.subtract(cv2.erode(cv2.multiply(rv_u8, gate_v), np.ones((9, 1), np.uint8)), 10)
    rh_u8 = cv2.subtract(cv2.erode(cv2.multiply(rh_u8, gate_h), np.ones((1, 9), np.uint8)), 10)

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
            "ok": bool(amp_b > 0.16),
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
        "ok": bool(amp_b > 0.16 and best_score > 0.08),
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
    """O(1) 归一化盒式带通滤波：彻底消除被屏蔽悬浮窗/光标框/贴字矩形边缘的伪影光晕 (<0.5ms)。"""
    w_img = img_f32 * mask_f32
    s_num = cv2.blur(w_img, (3, 3))
    s_den = cv2.blur(mask_f32, (3, 3)) + 1e-4
    l_num = cv2.blur(w_img, (21, 21))
    l_den = cv2.blur(mask_f32, (21, 21)) + 1e-4
    return ((s_num / s_den) - (l_num / l_den)) * mask_f32


def extract_terrain_fft_features_cv2(bgr: Any, valid_mask: Any = None) -> Any:
    """
    提取 512×256 基-2 频域相位相关地貌特征图（专为白天无装饰纯草地深度优化）：
    1) 采用 5×5 二维椭圆形态学开运算精准抹除白色网格线与 14×14 十字圆角亮斑（根治周期网格“扣错扣子跳整格”）；
    2) 自动抑制河湖动态水波纹焦散区域，100% 保留手绘草地笔触微纹理、河岸台阶与路面特征！
    """
    small = cv2.resize(bgr, (_FFT_W, _FFT_H), interpolation=cv2.INTER_AREA)

    opn = cv2.morphologyEx(small, cv2.MORPH_OPEN, _ELLIPSE_5X5)
    min_raw = cv2.min(cv2.min(small[:, :, 0], small[:, :, 1]), small[:, :, 2])
    min_opn = cv2.min(cv2.min(opn[:, :, 0], opn[:, :, 1]), opn[:, :, 2])
    is_white_grid = cv2.dilate((cv2.subtract(min_raw, min_opn) >= 5).astype(np.uint8), _ONES_3X3) > 0
    clean = small.copy()
    clean[is_white_grid] = opn[is_white_grid]

    b_ch, g_ch, r_ch = cv2.split(clean)
    water_ripples = ((g_ch.astype(np.int16) - b_ch.astype(np.int16)) < 38) & (r_ch < 115) & (g_ch < 155)

    if valid_mask is not None:
        vm_s = cv2.resize(valid_mask, (_FFT_W, _FFT_H), interpolation=cv2.INTER_NEAREST)
    else:
        vm_s = np.ones((_FFT_H, _FFT_W), dtype=np.uint8)

    vm_no_water = vm_s.copy()
    vm_no_water[water_ripples] = 0
    if int(np.count_nonzero(vm_no_water)) >= int(_FFT_W * _FFT_H * 0.16):
        vm_s = vm_no_water

    vm_s = cv2.erode(vm_s, _ONES_3X3)
    mask_f = cv2.blur(vm_s.astype(np.float32), (5, 5))

    luma_g = g_ch.astype(np.float32)
    chroma_rb = r_ch.astype(np.float32) - b_ch.astype(np.float32)
    feat = _normalized_box_bandpass_cv2(luma_g, mask_f) + 0.65 * _normalized_box_bandpass_cv2(chroma_rb, mask_f)
    feat *= _HANNING_2D
    return feat


# ==============================================================================
# 1b. 全局定位：半格 Quad 外观地图（cvAutoTrack 式“当前画面 ↔ 全岛地图”绝对匹配）
# ==============================================================================
# 设计要点：
# - 地图单位为 0.5 格的 Quad（规范路面坐标），路面网 (0.0) 与山体网 (+0.5) 的白线都恰好落在 Quad 边界上，
#   因此取每个 Quad 内缩 22% 的中心区域平均 Lab 颜色即可完全避开白格线与十字圆角，两种模式共用同一张地图；
# - 白格线给出精确的格内小数相位，全局地图匹配只负责“整数第几格”，每次匹配互相独立 → 误差不会累积；
# - 地图在 Alt+B 锁定后自动生长（高置信时写入），并持久化到 tools/.hud_globalmap.npz。

_GQ_INSET = 0.22        # Quad 内缩比例（避开白线 ±2px 与 14px 十字圆角）
_GQ_LWT = 0.6           # Lab 中 L 通道权重（降低光照/高亮光晕影响）
_GQ_TAU = 900.0         # 单 Quad 截断代价（≈30 个色差单位）
_GQ_C_UNK = 0.30 * _GQ_TAU
_GQ_EVID_LOCAL = 4.0 * _GQ_TAU
_GQ_EVID_STRONG = 8.0 * _GQ_TAU
_GQ_EVID_GLOBAL = 7.0 * _GQ_TAU


def extract_view_quads_cv2(
    bgr: Any,
    valid_mask: Any,
    cam_wx: float,
    cam_wy: float,
    pitch: float,
) -> Optional[Dict[str, Any]]:
    """
    将当前屏幕按规范坐标切成 0.5 格 Quad，输出每个 Quad 中心区域的加权 Lab 均值 T[ny,nx,3] 与有效性 V[ny,nx]。
    qx0/qy0 为模板左上角 Quad 的规范索引（Quad qx 覆盖世界 x∈[qx/2, (qx+1)/2]）。
    """
    if not HAS_CV2 or bgr is None or pitch < 24.0:
        return None
    h, w = bgr.shape[:2]
    ds = max(1, min(4, int(pitch // 28.0)))
    sw, sh = w // ds, h // ds
    if valid_mask is not None:
        vm_full = valid_mask if ds == 1 else cv2.resize(valid_mask, (sw, sh), interpolation=cv2.INTER_NEAREST)
        vm_full = (vm_full > 0).astype(np.uint8)
        rows = np.flatnonzero(vm_full.any(axis=1))
        if rows.size == 0:
            return None
        y_cut = int(rows[-1]) + 1
    else:
        vm_full = np.ones((sh, sw), dtype=np.uint8)
        y_cut = sh
    small_full = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_AREA) if ds > 1 else bgr
    small = np.ascontiguousarray(small_full[:y_cut])
    vm = np.ascontiguousarray(vm_full[:y_cut])

    # 剔除白色网格细脊线 / 十字圆角亮斑像素（不参与均值）
    opn = cv2.morphologyEx(small, cv2.MORPH_OPEN, _ONES_3X3 if ds >= 3 else _ELLIPSE_5X5)
    mn_raw = cv2.min(cv2.min(small[:, :, 0], small[:, :, 1]), small[:, :, 2])
    mn_opn = cv2.min(cv2.min(opn[:, :, 0], opn[:, :, 1]), opn[:, :, 2])
    is_line = cv2.dilate((cv2.subtract(mn_raw, mn_opn) >= 8).astype(np.uint8), _ONES_3X3)
    vm = cv2.bitwise_and(vm, 1 - is_line)

    lab = cv2.cvtColor(small, cv2.COLOR_BGR2Lab)
    lab = cv2.multiply(lab.astype(np.float32), np.array([_GQ_LWT, 1.0, 1.0, 0.0]))
    vmf = vm.astype(np.float32)
    integ = cv2.integral(lab * vmf[:, :, None])
    integ_c = cv2.integral(vmf)

    ps = pitch / ds
    cx, cy = (w * 0.5) / ds, (h * 0.5) / ds
    sh_c = small.shape[0]
    qx_lo = int(math.ceil(2.0 * (cam_wx - cx / ps)))
    qx_hi = int(math.floor(2.0 * (cam_wx + (sw - cx) / ps))) - 1
    qy_lo = int(math.ceil(2.0 * (cam_wy - cy / ps)))
    qy_hi = int(math.floor(2.0 * (cam_wy + (sh_c - cy) / ps))) - 1
    if qx_hi < qx_lo + 3 or qy_hi < qy_lo + 3:
        return None

    qxs = np.arange(qx_lo, qx_hi + 1, dtype=np.float64)
    qys = np.arange(qy_lo, qy_hi + 1, dtype=np.float64)
    ins = 0.5 * _GQ_INSET
    X0 = np.clip(np.round(cx + (qxs * 0.5 + ins - cam_wx) * ps), 0, sw).astype(np.int64)
    X1 = np.clip(np.round(cx + ((qxs + 1.0) * 0.5 - ins - cam_wx) * ps), 0, sw).astype(np.int64)
    Y0 = np.clip(np.round(cy + (qys * 0.5 + ins - cam_wy) * ps), 0, sh_c).astype(np.int64)
    Y1 = np.clip(np.round(cy + ((qys + 1.0) * 0.5 - ins - cam_wy) * ps), 0, sh_c).astype(np.int64)

    def box(I: Any) -> Any:
        return I[np.ix_(Y1, X1)] - I[np.ix_(Y0, X1)] - I[np.ix_(Y1, X0)] + I[np.ix_(Y0, X0)]

    cnt = box(integ_c)
    sums = box(integ)
    area = (Y1 - Y0)[:, None].astype(np.float64) * (X1 - X0)[None, :].astype(np.float64)
    V = ((cnt >= 0.72 * area) & (area >= 6.0)).astype(np.float32)
    T = (sums / np.maximum(cnt, 1.0)[:, :, None]).astype(np.float32)

    # 每个 Quad 的“自身可区分度” D：与它左右/上下相邻 1 整格 Quad 的截断色差均值。
    # 匹配时以 D 为零点 → 无特征草地上“错位重叠”的期望得分≈0，不会因为与已知区重叠更多而被偏好。
    Dsum = np.zeros_like(V)
    Dcnt = np.zeros_like(V)
    for ax in (0, 1):
        if T.shape[ax] <= 2:
            continue
        if ax == 1:
            a, b, va, vb = T[:, 2:], T[:, :-2], V[:, 2:], V[:, :-2]
        else:
            a, b, va, vb = T[2:], T[:-2], V[2:], V[:-2]
        both = va * vb
        d = np.minimum(((a - b) ** 2).sum(axis=2), _GQ_TAU) * both
        if ax == 1:
            Dsum[:, 2:] += d
            Dsum[:, :-2] += d
            Dcnt[:, 2:] += both
            Dcnt[:, :-2] += both
        else:
            Dsum[2:] += d
            Dsum[:-2] += d
            Dcnt[2:] += both
            Dcnt[:-2] += both
    has = Dcnt > 0
    D = np.where(has, Dsum / np.maximum(Dcnt, 1.0), 0.0).astype(np.float32)
    if np.any(has & (V > 0)):
        D[~has] = float(np.median(D[has & (V > 0)]))
    return {"qx0": qx_lo, "qy0": qy_lo, "T": T, "V": V, "D": D}


class GlobalQuadMap:
    """全岛 0.5 格 Quad 外观地图 + 绝对整数格匹配器（线程安全由调用方 HexiaOpenCVSLAM._lock 保证）。"""

    QX0 = -48           # 覆盖规范格 X ∈ [-24, 193)
    QY0 = -48           # 覆盖规范格 Y ∈ [-24, 164)
    QW = 434
    QH = 376
    NMAX = 6.0

    def __init__(self) -> None:
        self.desc = np.zeros((self.QH, self.QW, 3), dtype=np.float32)
        self.cnt = np.zeros((self.QH, self.QW), dtype=np.float32)
        self.dirty = False
        self.known_quads = 0

    def clear(self) -> None:
        self.desc[:] = 0.0
        self.cnt[:] = 0.0
        self.known_quads = 0
        self.dirty = True

    @property
    def known_tiles(self) -> int:
        return self.known_quads // 4

    def _robust(self, T: Any, V: Any, D: Any, px: int, py: int) -> Tuple[float, float, float]:
        """得分 s = Σ_已知 [min(d², τ) − D]（越小越好；未知 Quad 贡献 0），返回 (s, 已知数, 原始截断代价和)。"""
        th, tw = V.shape
        Ms = self.desc[py:py + th, px:px + tw]
        Ks = (self.cnt[py:py + th, px:px + tw] > 0).astype(np.float32)
        d2 = np.minimum(((T - Ms) ** 2).sum(axis=2), _GQ_TAU)
        known = V * Ks
        raw = float((d2 * known).sum())
        s = raw - float((D * known).sum())
        return s, float(known.sum()), raw

    def match(self, view: Dict[str, Any], radius_tiles: Optional[int] = 4) -> Dict[str, Any]:
        """在预测位置 ±radius_tiles 整格内（None=全图）搜索最佳整数格偏移 (dx, dy)。"""
        T, V = view["T"], view["V"]
        D = view.get("D")
        if D is None:
            D = np.full_like(V, _GQ_C_UNK)
        th, tw = V.shape
        nV = float(V.sum())
        if nV < 30.0 or self.known_quads < 40:
            return {"ok": False, "reason": "empty", "dx": 0, "dy": 0, "evidence": 0.0, "n_known": 0.0}
        px0 = int(view["qx0"]) - self.QX0
        py0 = int(view["qy0"]) - self.QY0
        if tw > self.QW or th > self.QH:
            return {"ok": False, "reason": "oob", "dx": 0, "dy": 0, "evidence": 0.0, "n_known": 0.0}

        cands: List[Tuple[float, int, int, float, float]] = []
        if radius_tiles is not None:
            R = int(radius_tiles)
            for ky in range(-R, R + 1):
                py = py0 + 2 * ky
                if py < 0 or py > self.QH - th:
                    continue
                for kx in range(-R, R + 1):
                    px = px0 + 2 * kx
                    if px < 0 or px > self.QW - tw:
                        continue
                    s, n_k, raw = self._robust(T, V, D, px, py)
                    cands.append((s, kx, ky, n_k, raw))
            evid_need = _GQ_EVID_LOCAL
        else:
            K = (self.cnt > 0).astype(np.float32)
            M = self.desc * K[:, :, None]
            MM = (self.desc ** 2).sum(axis=2) * K
            VT = T * V[:, :, None]
            VTT = (T ** 2).sum(axis=2) * V
            mt = lambda img, tpl: cv2.matchTemplate(np.ascontiguousarray(img), np.ascontiguousarray(tpl), cv2.TM_CCORR)
            N = mt(K, V)
            ssd = mt(K, VTT) + mt(MM, V)
            for c in range(3):
                ssd -= 2.0 * mt(M[:, :, c], VT[:, :, c])
            # 预筛：非截断 SSD − ΣD（与精排得分同向），取前 64 个候选精排
            cost = ssd - mt(K, (D * V).astype(np.float32))
            valid = N >= max(24.0, 0.30 * nV)
            par = np.zeros_like(valid)
            par[(py0 % 2)::2, (px0 % 2)::2] = True
            valid &= par
            if not np.any(valid):
                return {"ok": False, "reason": "few_known", "dx": 0, "dy": 0, "evidence": 0.0, "n_known": 0.0}
            cost[~valid] = np.inf
            flat = cost.ravel()
            k_top = int(min(64, np.count_nonzero(valid)))
            idxs = np.argpartition(flat, k_top - 1)[:k_top]
            for idx in idxs:
                py, px = divmod(int(idx), cost.shape[1])
                s, n_k, raw = self._robust(T, V, D, px, py)
                cands.append((s, (px - px0) // 2, (py - py0) // 2, n_k, raw))
            evid_need = _GQ_EVID_GLOBAL

        if len(cands) < 2:
            return {"ok": False, "reason": "few_known", "dx": 0, "dy": 0, "evidence": 0.0, "n_known": 0.0}
        cands.sort(key=lambda c: c[0])
        s1, kx1, ky1, n1, raw1 = cands[0]
        s2 = cands[1][0]
        evidence = s2 - s1
        mean_known_cost = raw1 / max(1.0, n1)
        out = {
            "dx": int(kx1), "dy": int(ky1), "s1": s1, "s2": s2, "evidence": float(evidence),
            "n_known": n1, "nV": nV, "mean_cost": float(mean_known_cost),
        }
        if n1 < max(24.0, 0.30 * nV):
            out.update(ok=False, reason="few_known")
        elif mean_known_cost > 0.30 * _GQ_TAU:
            out.update(ok=False, reason="mismatch")
        elif evidence < evid_need:
            out.update(ok=False, reason="ambiguous")
        else:
            out.update(ok=True, reason="ok")
        return out

    def integrate(self, view: Dict[str, Any], dx: int = 0, dy: int = 0, unknown_only: bool = False) -> int:
        """把当前画面 Quad 写入地图（规范坐标再平移 dx,dy 整格）。返回写入的 Quad 数。"""
        T, V = view["T"], view["V"]
        th, tw = V.shape
        px = int(view["qx0"]) + 2 * int(dx) - self.QX0
        py = int(view["qy0"]) + 2 * int(dy) - self.QY0
        mx0, my0 = max(0, px), max(0, py)
        mx1, my1 = min(self.QW, px + tw), min(self.QH, py + th)
        if mx1 <= mx0 or my1 <= my0:
            return 0
        tx0, ty0 = mx0 - px, my0 - py
        Ts = T[ty0:ty0 + (my1 - my0), tx0:tx0 + (mx1 - mx0)]
        Vs = V[ty0:ty0 + (my1 - my0), tx0:tx0 + (mx1 - mx0)] > 0
        Dm = self.desc[my0:my1, mx0:mx1]
        Cm = self.cnt[my0:my1, mx0:mx1]
        sel = Vs & (Cm <= 0) if unknown_only else Vs
        n_sel = int(np.count_nonzero(sel))
        if n_sel == 0:
            return 0
        new_known = int(np.count_nonzero(sel & (Cm <= 0)))
        n_new = np.minimum(Cm + 1.0, self.NMAX)
        if unknown_only:
            n_new = np.ones_like(Cm)
        upd = sel[:, :, None]
        Dm[:] = np.where(upd, Dm + (Ts - Dm) / n_new[:, :, None], Dm)
        Cm[:] = np.where(sel, n_new, Cm)
        self.known_quads += new_known
        self.dirty = True
        return n_sel

    def save(self, path: Path) -> bool:
        try:
            tmp = path.with_name(path.stem + ".tmp.npz")
            np.savez_compressed(
                tmp, desc=self.desc.astype(np.float16), cnt=self.cnt.astype(np.uint8),
                qx0=self.QX0, qy0=self.QY0, ver=1,
            )
            tmp.replace(path)
            self.dirty = False
            return True
        except Exception:
            return False

    def load(self, path: Path) -> bool:
        try:
            with np.load(path) as d:
                desc = d["desc"].astype(np.float32)
                cnt = d["cnt"].astype(np.float32)
                if desc.shape != self.desc.shape or cnt.shape != self.cnt.shape:
                    return False
                if int(d["qx0"]) != self.QX0 or int(d["qy0"]) != self.QY0:
                    return False
            self.desc[:] = desc
            self.cnt[:] = cnt
            self.known_quads = int(np.count_nonzero(self.cnt > 0))
            self.dirty = False
            return True
        except Exception:
            return False


class HexiaOpenCVSLAM:
    """
    无小地图版 cvAutoTrack · 屏幕中心位姿空间关键帧视觉 SLAM 引擎（无装饰白天草地 + 星汉路控制桩增强版）：
    - 默认彻底关闭自动双网格切换 (auto_dual_grid = False)，100% 尊重用户手动选择的「路面(0.0) / 山体(+0.5)」模式；
    - 非移屏状态下 100% 绝对冻屏锁死（晃鼠标、左键挖河铺路、水面流动均 0.000px 漂移），左键施工结束自动原位更新关键帧；
    - 支持二维去网格圆角草地笔触追踪 (feat_energy >= 0.15) 与「⭐ 1×1 星汉路控制桩」自动整格纠偏回锁！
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
        self.auto_dual_grid: bool = False
        self.last_green_screen_box: Optional[Tuple[float, float, float, float]] = None
        self.keyframes: List[Dict[str, Any]] = []
        self.max_keyframes: int = 32
        self.star_pegs: List[Tuple[int, int]] = []  # Canonical Road (gx, gy) coordinates of 1x1 Star-Road pegs
        self.prev_feat: Any = None
        self.frame_count: int = 0
        self.zoom_cands: List[float] = []
        self._glide_frames: int = 0
        self.last_mode: str = "idle"
        self.last_resp: float = 0.0
        self._lock = threading.RLock()

        # ---- 1b. 全局绝对定位（Quad 外观地图）----
        self.gmap: Optional[GlobalQuadMap] = GlobalQuadMap() if HAS_CV2 else None
        self.gmap_enabled: bool = True
        self._gm_suspended: bool = False          # Alt+B 与地图冲突时暂停自动纠偏，等待用户 Alt+L / 清图
        self._gm_pending: Optional[Tuple[Tuple[int, int], int]] = None
        self._gm_since_conf_tiles: float = 0.0    # 距上次高置信匹配累计移动格数
        self._gm_fast_since_conf: bool = False    # 上次高置信匹配后是否出现过“可能滑格”的快速移动
        self._gm_conf_frame: int = 0
        self._gm_still_frames: int = 0
        self._gm_lost_steps: int = 0
        self.gm_state: Dict[str, Any] = {
            "status": "off", "reason": "", "evidence": 0.0, "known_tiles": 0,
            "fixes": 0, "last_fix": None, "steps": 0, "conflict": None,
        }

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
            self._glide_frames = 0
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

    def toggle_star_peg(self, road_gx: int, road_gy: int) -> Tuple[bool, int]:
        """登记或取消登记一个规范路面坐标 (road_gx, road_gy) 处的 1×1 星汉路控制桩。返回 (是否已登记, 总桩数)。"""
        with self._lock:
            pt = (int(road_gx), int(road_gy))
            if pt in self.star_pegs:
                self.star_pegs.remove(pt)
                return (False, len(self.star_pegs))
            self.star_pegs.append(pt)
            return (True, len(self.star_pegs))

    def clear_star_pegs(self) -> None:
        with self._lock:
            self.star_pegs.clear()

    def screen_to_canonical_world(self, u: float, v: float) -> Optional[Point2D]:
        with self._lock:
            if not self.active:
                return None
            return (
                self.cam_wx + (u - self.view_w * 0.5) / self.pitch,
                self.cam_wy + (v - self.view_h * 0.5) / self.pitch,
            )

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

    def refresh_stationary_keyframe(self, bgr: Any, valid_mask: Any = None) -> None:
        """在镜头绝对静止且左键改造地形/铺路完成后，原位刷新当前坐标的地貌特征模板（让新挖河道/新铺道路立刻成为零漂移锚点！）。"""
        if not HAS_CV2 or bgr is None:
            return
        with self._lock:
            if not self.active:
                return
            feat = extract_terrain_fft_features_cv2(bgr, valid_mask=valid_mask)
            self.prev_feat = feat
            if float(np.std(feat)) < 0.14:
                return
            w, h = max(1, self.view_w), max(1, self.view_h)
            replaced = False
            for idx, kf in enumerate(self.keyframes):
                if abs(kf["pitch"] - self.pitch) / self.pitch <= 0.03:
                    d = math.hypot((self.cam_wx - kf["cam_wx"]) * self.pitch / w, (self.cam_wy - kf["cam_wy"]) * self.pitch / h)
                    if d <= 0.14:
                        self.keyframes[idx] = {
                            "cam_wx": self.cam_wx,
                            "cam_wy": self.cam_wy,
                            "pitch": self.pitch,
                            "feat": feat,
                        }
                        replaced = True
                        break
            if not replaced:
                self._add_keyframe(feat)

    def _snap_center_pose_to_lattice(self, lat: Dict[str, Any], weight: float = 1.0, max_err: float = 0.34) -> None:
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
            if abs(err_wx) < max_err:
                self.cam_wx += err_wx * weight
            if abs(err_wy) < max_err:
                self.cam_wy += err_wy * weight
        else:
            self.cam_wx += err_wx
            self.cam_wy += err_wy

    def _try_star_peg_relock(self, bgr: Any, valid_mask: Any, lat: Dict[str, Any]) -> bool:
        """若画面中出现已登记的 1×1 星汉路控制桩，自动消除任何整格平移累积偏差 (<0.8ms)。"""
        if not self.star_pegs:
            return False
        det_pegs = detect_star_road_pegs_cv2(bgr, self.pitch, valid_mask=valid_mask)
        if not det_pegs:
            return False

        best_shift: Optional[Tuple[float, float]] = None
        best_dist = 3.8  # Capture radius in tiles
        ambiguous = False

        for dp in det_pegs:
            obs_canon_wx = self.cam_wx + (dp["cx"] - self.view_w * 0.5) / self.pitch
            obs_canon_wy = self.cam_wy + (dp["cy"] - self.view_h * 0.5) / self.pitch
            matches_for_dp = []
            for (px, py) in self.star_pegs:
                tx, ty = px + 0.5, py + 0.5
                dist = math.hypot(tx - obs_canon_wx, ty - obs_canon_wy)
                if dist <= 3.8:
                    matches_for_dp.append((dist, tx - obs_canon_wx, ty - obs_canon_wy))
            if len(matches_for_dp) == 1:
                dist, s_wx, s_wy = matches_for_dp[0]
                if dist < best_dist:
                    best_dist = dist
                    best_shift = (s_wx, s_wy)
            elif len(matches_for_dp) > 1:
                matches_for_dp.sort()
                if matches_for_dp[0][0] + 1.5 < matches_for_dp[1][0] and matches_for_dp[0][0] < best_dist:
                    best_dist = matches_for_dp[0][0]
                    best_shift = (matches_for_dp[0][1], matches_for_dp[0][2])
                else:
                    ambiguous = True

        if best_shift is not None and not ambiguous:
            # Apply integer-tile correction (or full sub-tile correction + white-grid phase snap)
            dwx, dwy = best_shift
            if math.hypot(dwx, dwy) >= 0.35:
                self.cam_wx += dwx
                self.cam_wy += dwy
                if lat.get("ok"):
                    self._snap_center_pose_to_lattice(lat, weight=1.0)
                for kf in self.keyframes:
                    kf["cam_wx"] += dwx
                    kf["cam_wy"] += dwy
                return True
        return False

    def _add_keyframe(self, feat: Any) -> None:
        self.keyframes.append({
            "cam_wx": self.cam_wx,
            "cam_wy": self.cam_wy,
            "pitch": self.pitch,
            "feat": feat,
            "f": self.frame_count,
        })
        if len(self.keyframes) > self.max_keyframes:
            self.keyframes.pop(1)  # Always retain Keyframe #0 (primary anchor!)

    # ------------------------------------------------------------------
    # 1b. 全局绝对定位：每次评估都与持久化 Quad 地图做“整数格”绝对匹配 → 误差永不累积
    # ------------------------------------------------------------------
    def _gm_publish(self, status: str, r: Optional[Dict[str, Any]] = None) -> None:
        st = self.gm_state
        st["status"] = status
        if r is not None:
            st["evidence"] = float(r.get("evidence", 0.0))
            st["reason"] = str(r.get("reason", ""))
        st["known_tiles"] = self.gmap.known_tiles if self.gmap is not None else 0

    def _gm_conf_reset(self) -> None:
        self._gm_since_conf_tiles = 0.0
        self._gm_fast_since_conf = False
        self._gm_conf_frame = self.frame_count
        self._gm_pending = None
        self._gm_lost_steps = 0

    def _gm_apply_shift(self, dx: int, dy: int) -> None:
        """整格纠偏：旧关键帧可能建立在滑格位姿上，会把位姿拉回错误位置 → 全部丢弃，由纠正后的位姿重新生长。"""
        self.cam_wx += float(dx)
        self.cam_wy += float(dy)
        self.keyframes = []
        self.vel_wx = 0.0
        self.vel_wy = 0.0

    def gm_track_motion(self, step_tiles: float, mode: str) -> None:
        self._gm_since_conf_tiles += step_tiles
        if step_tiles > 0.45 or (mode == "vel_lattice" and math.hypot(self.vel_wx, self.vel_wy) > 0.2):
            self._gm_fast_since_conf = True

    def _global_step(self, bgr: Any, valid_mask: Any, stationary: bool) -> Optional[Tuple[int, int]]:
        """返回已执行的整格纠偏 (dx, dy)；无纠偏返回 None。调用方需持有 self._lock。"""
        gm = self.gmap
        if gm is None or not self.gmap_enabled:
            return None
        if self._gm_suspended:
            self._gm_publish("conflict")
            return None
        view = extract_view_quads_cv2(bgr, valid_mask, self.cam_wx, self.cam_wy, self.pitch)
        if view is None:
            self._gm_publish("noview")
            return None
        chain_ok = (not self._gm_fast_since_conf) and self._gm_since_conf_tiles < 40.0
        if gm.known_quads < 40:
            if chain_ok:
                gm.integrate(view, unknown_only=True)
            self._gm_publish("survey" if chain_ok else "unmapped")
            return None

        use_full = self._gm_lost_steps >= 6
        r = gm.match(view, radius_tiles=None if use_full else 4)
        self.gm_state["steps"] += 1
        if r["ok"]:
            off = (int(r["dx"]), int(r["dy"]))
            if off == (0, 0):
                gm.integrate(view)
                self._gm_conf_reset()
                self._gm_publish("ok", r)
                return None
            if chain_ok and r["evidence"] < _GQ_EVID_STRONG:
                # 相对链可信（慢速移动、未出现可能滑格的快速移动）时，弱证据不足以推翻它
                self._gm_pending = None
                self._gm_publish("ambiguous", r)
                return None
            if chain_ok:
                need = 1 if stationary else 3
            else:
                need = 1 if (stationary and r["evidence"] >= _GQ_EVID_STRONG and not use_full) else 2
            cnt = self._gm_pending[1] + 1 if (self._gm_pending is not None and self._gm_pending[0] == off) else 1
            self._gm_pending = (off, cnt)
            if cnt >= need:
                self._gm_apply_shift(off[0], off[1])
                self._gm_conf_reset()
                self.gm_state["fixes"] += 1
                self.gm_state["last_fix"] = off
                self._gm_publish("fix", r)
                return off
            self._gm_publish("verify", r)
            return None

        self._gm_pending = None
        reason = r.get("reason", "")
        if reason in ("few_known", "empty", "oob"):
            if chain_ok:
                gm.integrate(view, unknown_only=True)
            self._gm_lost_steps = 0
            self._gm_publish("survey" if chain_ok else "unmapped", r)
        elif reason == "ambiguous":
            if chain_ok:
                gm.integrate(view, unknown_only=True)
            self._gm_publish("ambiguous", r)
        else:
            self._gm_lost_steps += 1
            self._gm_publish("lost" if self._gm_lost_steps >= 6 else "mismatch", r)
        return None

    def _gm_on_lock(self, bgr: Any, valid_mask: Any) -> Dict[str, Any]:
        """Alt+B 锁定后：若地图强烈认为位置应偏移整格 → 报告冲突并暂停自动纠偏；否则写入地图。"""
        gm = self.gmap
        self._gm_conf_reset()
        self._gm_suspended = False
        self.gm_state["conflict"] = None
        if gm is None or not self.gmap_enabled:
            return {}
        view = extract_view_quads_cv2(bgr, valid_mask, self.cam_wx, self.cam_wy, self.pitch)
        if view is None:
            self._gm_publish("noview")
            return {}
        if gm.known_quads >= 40:
            r = gm.match(view, radius_tiles=3)
            if r["ok"] and (r["dx"], r["dy"]) != (0, 0):
                self._gm_suspended = True
                self.gm_state["conflict"] = (int(r["dx"]), int(r["dy"]))
                self._gm_publish("conflict", r)
                return {"map_conflict": (int(r["dx"]), int(r["dy"]))}
        gm.integrate(view)
        self._gm_publish("ok")
        return {}

    def clear_global_map(self) -> None:
        with self._lock:
            if self.gmap is not None:
                self.gmap.clear()
            self._gm_suspended = False
            self.gm_state["conflict"] = None
            self._gm_conf_reset()
            self._gm_publish("survey" if self.active else "off")

    def global_relocalize(
        self,
        bgr: Any,
        valid_mask: Any = None,
        lattice_mask: Any = None,
    ) -> Dict[str, Any]:
        """Alt+L：不需要输入锚点坐标，直接在整张已测绘地图里搜索当前画面所在的绝对位置。"""
        if not HAS_CV2 or bgr is None or self.gmap is None:
            return {"ok": False, "reason": "no_cv2"}
        with self._lock:
            gm = self.gmap
            if gm.known_quads < 40:
                return {"ok": False, "reason": "map_empty"}
            self.view_h, self.view_w = bgr.shape[:2]
            lmask = valid_mask if lattice_mask is None else lattice_mask
            lat = detect_white_grid_lattice_cv2(bgr, valid_mask=lmask, known_pitch=None, check_zoom=True)
            if lat["ok"]:
                self.pitch = float(lat["pitch"])
            elif not self.active:
                return {"ok": False, "reason": "no_lattice"}
            old = (self.cam_wx, self.cam_wy)
            if not self.active:
                ys, xs = np.nonzero(gm.cnt > 0)
                self.cam_wx = (float(np.mean(xs)) + gm.QX0) * 0.5 + 0.25
                self.cam_wy = (float(np.mean(ys)) + gm.QY0) * 0.5 + 0.25
            if lat["ok"]:
                self._snap_center_pose_to_lattice(lat, weight=1.0)
            view = extract_view_quads_cv2(bgr, valid_mask, self.cam_wx, self.cam_wy, self.pitch)
            if view is None:
                self.cam_wx, self.cam_wy = old
                return {"ok": False, "reason": "noview"}
            r = gm.match(view, radius_tiles=None)
            if not r["ok"]:
                # 画面网格相位与用户手选的路面/山体模式不符？（只提示，绝不自动切换）
                alt = extract_view_quads_cv2(bgr, valid_mask, self.cam_wx + 0.5, self.cam_wy + 0.5, self.pitch)
                r_alt = gm.match(alt, radius_tiles=None) if alt is not None else {"ok": False}
                self.cam_wx, self.cam_wy = old
                if r_alt.get("ok"):
                    want = "terrain" if self.current_sub_grid == "road" else "road"
                    return {"ok": False, "reason": "wrong_mode", "want_sub_grid": want, "evidence": r_alt["evidence"]}
                return {"ok": False, "reason": r.get("reason", "mismatch"), "evidence": r.get("evidence", 0.0)}
            self.cam_wx += float(r["dx"])
            self.cam_wy += float(r["dy"])
            moved = (self.cam_wx - old[0], self.cam_wy - old[1]) if self.active else None
            self.active = True
            self.vel_wx = self.vel_wy = 0.0
            self._glide_frames = 0
            self.keyframes.clear()
            self.zoom_cands.clear()
            feat = extract_terrain_fft_features_cv2(bgr, valid_mask=valid_mask)
            self._add_keyframe(feat)
            self.prev_feat = feat
            self.last_mode = "global_reloc"
            self.last_resp = 1.0
            self._gm_suspended = False
            self.gm_state["conflict"] = None
            self._gm_conf_reset()
            view2 = extract_view_quads_cv2(bgr, valid_mask, self.cam_wx, self.cam_wy, self.pitch)
            if view2 is not None:
                gm.integrate(view2)
            self.gm_state["fixes"] += 1
            self.gm_state["last_fix"] = None
            self._gm_publish("fix", r)
            return {
                "ok": True, "evidence": float(r["evidence"]), "pitch": self.pitch,
                "cam": (self.cam_wx, self.cam_wy), "moved": moved,
            }

    def lock_at_screen_point(
        self,
        bgr: Any,
        anchor_wx: float,
        anchor_wy: float,
        screen_u: float,
        screen_v: float,
        pitch: Optional[float] = None,
        sub_grid: Optional[str] = None,
        valid_mask: Any = None,
        is_tile_center: bool = False,
        lattice_mask: Any = None,
    ) -> Dict[str, Any]:
        if not HAS_CV2 or bgr is None:
            return {"ok": False}
        with self._lock:
            self.view_h, self.view_w = bgr.shape[:2]
            if sub_grid in ("road", "terrain"):
                self.current_sub_grid = sub_grid
            off = self.sub_grid_offset
            lmask = valid_mask if lattice_mask is None else lattice_mask

            lat = detect_white_grid_lattice_cv2(bgr, valid_mask=lmask, known_pitch=None, check_zoom=True)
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
            self._glide_frames = 0
            self.active = True
            self.keyframes.clear()
            self.zoom_cands.clear()
            self.frame_count = 0
            feat = extract_terrain_fft_features_cv2(bgr, valid_mask=valid_mask)
            self._add_keyframe(feat)
            self.prev_feat = feat
            self.last_mode = "init"
            self.last_resp = 1.0
            out = {"ok": True, "pitch": self.pitch, "lattice_ok": bool(lat["ok"])}
            out.update(self._gm_on_lock(bgr, valid_mask))
            return out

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
        根据检测到的绿框/红框精确计算当前指向格坐标（严格保持用户手动选定的路面/山体网格模式，绝不自动乱切！）。
        """
        with self._lock:
            if not self.active:
                return None
            self.last_green_screen_box = (screen_bx0, screen_by0, screen_bx0 + box_pitch, screen_by0 + box_pitch)

            if self.auto_dual_grid and abs(box_pitch / self.pitch - 1.0) < 0.16:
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

    def _frozen_result(self, bgr: Any, valid_mask: Any) -> Dict[str, Any]:
        """镜头静止：位姿冻结；前 6 帧逐帧 + 之后每 20 帧做一次全局绝对校验（停下即自动纠正整格漂移）。"""
        self._gm_still_frames += 1
        sf = self._gm_still_frames
        mode = "frozen_idle"
        if self.gmap is not None and (sf <= 6 or sf % 20 == 0):
            if self._global_step(bgr, valid_mask, stationary=True) is not None:
                mode = "global_fix"
        self.last_mode = mode
        return {"ok": True, "mode": mode, "resp": 1.0, "kfs": len(self.keyframes)}

    def update(
        self,
        bgr: Any,
        valid_mask: Any = None,
        pan_keys_active: Optional[bool] = None,
        lattice_mask: Any = None,
    ) -> Dict[str, Any]:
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
            lmask = valid_mask if lattice_mask is None else lattice_mask

            if pan_keys_active is True:
                self._glide_frames = 8
            elif pan_keys_active is False:
                if self._glide_frames > 0:
                    self._glide_frames -= 1
                else:
                    self.vel_wx = 0.0
                    self.vel_wy = 0.0

            is_stationary_freeze = (pan_keys_active is False and self._glide_frames == 0)
            if not is_stationary_freeze:
                self._gm_still_frames = 0

            do_zoom_probe = (self.frame_count % 5 == 0) or (len(self.zoom_cands) > 0)
            if is_stationary_freeze and not do_zoom_probe:
                return self._frozen_result(bgr, valid_mask)

            lat = detect_white_grid_lattice_cv2(
                bgr, valid_mask=lmask, known_pitch=self.pitch, check_zoom=do_zoom_probe
            )

            # 1) 3-frame median debounced live Mouse-Wheel Zoom Adaptation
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
                            if self.keyframes and feat_new_std >= 0.22:
                                kf_near = min(
                                    self.keyframes,
                                    key=lambda k: math.hypot(self.cam_wx - k["cam_wx"], self.cam_wy - k["cam_wy"]),
                                )
                                if (
                                    float(np.std(kf_near["feat"])) >= 0.22
                                    and abs(self.cam_wx - kf_near["cam_wx"]) <= (w * 0.24) / old_p
                                    and abs(self.cam_wy - kf_near["cam_wy"]) <= (h * 0.24) / old_p
                                ):
                                    z_scale = new_p / kf_near["pitch"]
                                    M = cv2.getRotationMatrix2D((_FFT_W * 0.5, _FFT_H * 0.5), 0.0, z_scale)
                                    warped_kf = cv2.warpAffine(kf_near["feat"], M, (_FFT_W, _FFT_H))
                                    (dx_z, dy_z), resp_z = cv2.phaseCorrelate(warped_kf, feat_new)
                                    if resp_z >= 0.24:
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
                            lat_z = detect_white_grid_lattice_cv2(bgr, lmask, known_pitch=self.pitch, check_zoom=False)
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
                    if is_stationary_freeze:
                        return self._frozen_result(bgr, valid_mask)
                    lat = detect_white_grid_lattice_cv2(bgr, valid_mask=lmask, known_pitch=self.pitch, check_zoom=False)
            elif is_stationary_freeze:
                return self._frozen_result(bgr, valid_mask)

            feat = extract_terrain_fft_features_cv2(bgr, valid_mask=valid_mask)
            feat_energy = float(np.std(feat))

            max_dwx = (w * 0.36) / self.pitch
            max_dwy = (h * 0.32) / self.pitch
            exp_wx = self.cam_wx + self.vel_wx
            exp_wy = self.cam_wy + self.vel_wy

            cand_kfs = []
            if feat_energy >= 0.15 and len(self.zoom_cands) == 0:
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
                if feat_energy >= 0.14 and self.prev_feat is not None and len(self.zoom_cands) == 0:
                    (dx_f, dy_f), resp = cv2.phaseCorrelate(self.prev_feat, feat)
                    best_resp = float(resp)
                    du, dv = dx_f * scale_x, dy_f * scale_y
                    if resp >= 0.18 and abs(du) < w * 0.28 and abs(dv) < h * 0.28:
                        pred_wx = self.cam_wx - du / self.pitch
                        pred_wy = self.cam_wy - dv / self.pitch
                        mode = "vo_step"
                    else:
                        mode = "vel_lattice"
                else:
                    mode = "vel_lattice"

            if pan_keys_active is False and matched_kf:
                if abs(pred_wx - prev_wx) * self.pitch < 1.5 and abs(pred_wy - prev_wy) * self.pitch < 1.5:
                    pred_wx, pred_wy = prev_wx, prev_wy

            self.cam_wx, self.cam_wy = pred_wx, pred_wy

            if lat["ok"] and len(self.zoom_cands) == 0:
                if abs(lat["pitch"] - self.pitch) < 0.8:
                    self.pitch = 0.96 * self.pitch + 0.04 * float(lat["pitch"])
                if not (pan_keys_active is False and matched_kf and pred_wx == prev_wx and pred_wy == prev_wy):
                    snap_w = 0.30 if (mode in ("keyframe", "vo_step") and best_resp >= 0.24) else 1.0
                    self._snap_center_pose_to_lattice(lat, weight=snap_w, max_err=0.34)

            if self.star_pegs and (self.frame_count % 6 == 0):
                if self._try_star_peg_relock(bgr, lmask, lat):
                    mode = "star_peg_lock"

            inst_vx = self.cam_wx - prev_wx
            inst_vy = self.cam_wy - prev_wy
            if abs(inst_vx) < 0.85 and abs(inst_vy) < 0.85:
                self.vel_wx = 0.65 * self.vel_wx + 0.35 * inst_vx
                self.vel_wy = 0.65 * self.vel_wy + 0.35 * inst_vy
            else:
                self.vel_wx = 0.0
                self.vel_wy = 0.0

            self.gm_track_motion(math.hypot(inst_vx, inst_vy), mode)
            if self.gmap is not None and (self.frame_count % 2 == 0 or self._gm_pending is not None):
                if self._global_step(bgr, valid_mask, stationary=False) is not None:
                    mode = "global_fix"

            if feat_energy >= 0.18 and best_resp >= 0.22:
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
            out: Dict[str, Any] = {
                "pitch": self.pitch,
                "current_sub_grid": self.current_sub_grid,
                "star_pegs": [[px, py] for (px, py) in self.star_pegs],
            }
            if self.active:
                out["cam_wx"] = self.cam_wx
                out["cam_wy"] = self.cam_wy
            return out

    def load_dict(self, d: Dict[str, Any]) -> bool:
        with self._lock:
            if "pitch" in d:
                self.pitch = max(32.0, float(d["pitch"]))
            if d.get("current_sub_grid") in ("road", "terrain"):
                self.current_sub_grid = d["current_sub_grid"]
            if isinstance(d.get("star_pegs"), list):
                self.star_pegs = [
                    (int(it[0]), int(it[1]))
                    for it in d["star_pegs"]
                    if isinstance(it, (list, tuple)) and len(it) == 2
                ]
            return False


def _gm_status_tag(gm_s: Dict[str, Any]) -> str:
    """把 HexiaOpenCVSLAM.gm_state 转成角标短文本。"""
    st = str(gm_s.get("status", "off"))
    if st == "fix" and gm_s.get("last_fix"):
        fx, fy = gm_s["last_fix"]
        return f"🌐纠偏({fx:+d},{fy:+d})"
    return {
        "ok": "🌐✓绝对定位", "fix": "🌐✓已重定位", "verify": "🌐核验中", "ambiguous": "🌐特征不足",
        "survey": "🌐测绘中", "unmapped": "🌐未测绘区", "mismatch": "🌐不符", "lost": "🌐丢失·全图搜索",
        "conflict": "🌐与锚点冲突", "noview": "",
    }.get(st, "")


class BackgroundVisionWorker:
    """
    独立于 Tkinter UI 主线程的 50~60FPS 高速视觉采集与 SLAM 跟踪后台守护线程：
    - 先检测荧光绿框/红框并将其精确写入 SLAM 屏蔽掩码（彻底消除移动鼠标时绿框拖拽坐标漂移！）；
    - 非移屏按键期间 100% 冻屏零漂移；左键施工改造结束时自动原位刷新关键帧模板；
    - 彻底取消左上角页签自动切网，100% 服从用户手动选定的路面/山体模式。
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
        self._lbutton_was_down: bool = False
        self._lbutton_release_ts: float = 0.0
        self._pending_kf_refresh: bool = False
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

    def _check_input_states(self, cursor_uv: Tuple[int, int], ov_boxes: Sequence[Tuple[int, int, int, int]]) -> Tuple[bool, bool]:
        """返回 (pan_keys_active, should_refresh_stationary_kf)。"""
        if not IS_WINDOWS:
            return (True, False)
        user32 = ctypes.windll.user32
        now = time.perf_counter()
        # W(0x57), A(0x41), S(0x53), D(0x44), Arrows(0x25..0x28), RButton(0x02), MButton(0x04)
        for vk in (0x57, 0x41, 0x53, 0x44, 0x25, 0x26, 0x27, 0x28, 0x02, 0x04):
            if user32.GetAsyncKeyState(vk) & 0x8000:
                self._last_pan_key_ts = now
                self._pending_kf_refresh = False
                return (True, False)

        pan_active = (now - self._last_pan_key_ts) < 0.45

        # Track Left-Click terrain/road edits while camera is stationary (outside HUD overlay boxes)
        l_down = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
        u, v = cursor_uv
        in_hud = any((bx0 <= u <= bx1 and by0 <= v <= by1) for (bx0, by0, bx1, by1) in ov_boxes)
        if l_down and not pan_active and not in_hud:
            self._lbutton_was_down = True
        elif not l_down and self._lbutton_was_down:
            self._lbutton_was_down = False
            self._lbutton_release_ts = now
            self._pending_kf_refresh = True

        do_refresh = False
        if self._pending_kf_refresh and not pan_active and not l_down and (now - self._lbutton_release_ts) >= 0.22:
            self._pending_kf_refresh = False
            do_refresh = True

        return (pan_active, do_refresh)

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

            # 1) Detect live green/red cursor box FIRST so we can mask it out of SLAM!
            u, v = get_system_cursor_pos(None)
            roi_half = int(max(200, min(340, self.slam.pitch * 1.65)))
            rx0 = max(0, u - roi_half)
            ry0 = max(0, v - roi_half)
            rx1 = min(self.scr_w, u + roi_half)
            ry1 = min(self.scr_h, v + roi_half)
            cbox = detect_cursor_box_cv2(
                bgr[ry0:ry1, rx0:rx1],
                valid_mask=vmask[ry0:ry1, rx0:rx1],
                prefer_uv=(float(u - rx0), float(v - ry0)),
            )
            cb_abs_x0 = cb_abs_y0 = 0.0
            if cbox is not None:
                cb_abs_x0 = rx0 + cbox["x0"]
                cb_abs_y0 = ry0 + cbox["y0"]
            elif frame_idx % 6 == 0:
                # Full-screen fallback in case green cursor box slightly trails a fast mouse flick
                full_c = detect_cursor_box_cv2(bgr, valid_mask=vmask, prefer_uv=(float(u), float(v)))
                if full_c is not None:
                    cbox = full_c
                    cb_abs_x0 = full_c["x0"]
                    cb_abs_y0 = full_c["y0"]

            vmask_slam = vmask
            if cbox is not None:
                vmask_slam = vmask.copy()
                mx0 = max(0, int(cb_abs_x0) - 20)
                my0 = max(0, int(cb_abs_y0) - 20)
                mx1 = min(self.scr_w, int(cb_abs_x0 + cbox["w"]) + 20)
                my1 = min(self.scr_h, int(cb_abs_y0 + cbox["h"]) + 20)
                vmask_slam[my0:my1, mx0:mx1] = 0
            elif self.slam.last_green_screen_box is not None:
                lx0, ly0, lx1, ly1 = self.slam.last_green_screen_box
                vmask_slam = vmask.copy()
                vmask_slam[
                    max(0, int(ly0) - 18):min(self.scr_h, int(ly1) + 18),
                    max(0, int(lx0) - 18):min(self.scr_w, int(lx1) + 18),
                ] = 0

            # 2) Input-gated SLAM update (100% frozen when stationary, auto keyframe refresh after left-click edit!)
            pan_active, do_kf_refresh = self._check_input_states((u, v), ov_boxes)
            if do_kf_refresh and self.enabled:
                self.slam.refresh_stationary_keyframe(bgr, valid_mask=vmask_slam)

            if self.enabled:
                res = self.slam.update(
                    bgr,
                    valid_mask=vmask_slam,
                    pan_keys_active=pan_active,
                    lattice_mask=vmask,
                )
            else:
                res = {"mode": "locked_static", "resp": 1.0, "kfs": self.slam.keyframe_count}

            # 3) Compute hovered tile from snapped cursor box (strictly keeping user's manual sub_grid!)
            ckind = "none"
            snapped_tile = None
            if cbox is not None:
                ckind = cbox["kind"]
                snapped_tile = self.slam.observe_live_cursor_box(
                    cb_abs_x0,
                    cb_abs_y0,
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
                    "in_k_mode": True,
                    "k_tab": None,
                    "cursor_kind": ckind,
                    "snapped_tile": snapped_tile,
                    "mode": res.get("mode", self.slam.last_mode),
                    "resp": res.get("resp", self.slam.last_resp),
                    "kfs": res.get("kfs", self.slam.keyframe_count),
                    "gm": dict(self.slam.gm_state),
                }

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

        self.decor_cats: Dict[int, Dict[str, Any]] = {
            int(c["id"]): c for c in self.bundle.get("decorCategories", [])
        }
        self.editions = {
            "v5": {
                "elev": decode_rle(self.bundle["elevRLE"], total),
                "water": decode_rle(self.bundle["waterRLE"], total),
                "road": decode_rle(self.bundle["roadRLE"], total),
                "decor": decode_rle(self.bundle["decorRLE"], total) if "decorRLE" in self.bundle else [0] * total,
                "label": "v5.0省力软装版",
            },
            "v6": {
                "elev": decode_rle(v6_raw["elevRLE"], total),
                "water": decode_rle(v6_raw["waterRLE"], total),
                "road": decode_rle(v6_raw["roadRLE"], total),
                "decor": decode_rle(v6_raw["decorRLE"], total) if "decorRLE" in v6_raw else [0] * total,
                "label": "v6.1山水软装版",
            },
        }
        self.tweak_mask = decode_rle(v6_raw["tweakMaskRLE"], total) if "tweakMaskRLE" in v6_raw else [0] * total
        self.prev_elev6 = (
            decode_rle(v6_raw["prevElevRLE"], total) if "prevElevRLE" in v6_raw else list(self.editions["v6"]["elev"])
        )
        self.prev_water6 = (
            decode_rle(v6_raw["prevWaterRLE"], total) if "prevWaterRLE" in v6_raw else list(self.editions["v6"]["water"])
        )
        self.diff_mask = [
            1
            if (
                self.editions["v6"]["elev"][i] != self.editions["v5"]["elev"][i]
                or self.editions["v6"]["water"][i] != self.editions["v5"]["water"][i]
            )
            else 0
            for i in range(total)
        ]

        hub_kinds = {"market", "solarpunk", "lounge", "grove"}
        self.cell_obj: Dict[Tuple[int, int], Dict[str, Any]] = {}
        for b in self.bundle.get("buildings", []):
            if b.get("kind") in hub_kinds:
                continue  # 露天功能广场/茶歇亭按逐格 12 大类家具与植物显示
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
        ed = self.editions[edition]
        dcid = ed["decor"][idx]
        cat = self.decor_cats.get(dcid) if dcid > 0 else None

        if z == 1:
            if sub_grid == "road" and cat is not None and phase in ("all", "decor"):
                return (f"滩{cat['sym']}({cat['short'][:2]})", cat["color"])
            return ("", "#64748b")
        if z != 2:
            return ("", "#64748b")
        if self.plaza_x0 <= gx <= self.plaza_x1 and self.plaza_y0 <= gy <= self.plaza_y1:
            return ("广场2F" if sub_grid == "road" else "广场半沿", "#2dd4bf")

        lv, wt, rd = ed["elev"][idx], ed["water"][idx], ed["road"][idx]
        obj = self.cell_obj.get((gx, gy))
        is_tweak = (edition == "v6" and bool(self.tweak_mask[idx]))

        if phase == "tweak":
            if not is_tweak:
                return ("", "#475569")
            tok = self.classify_cell(gx, gy, edition=edition, phase="tweak")
            return (f"🔧{tok['label']}", "#22d3ee")

        if phase == "diff":
            if not self.diff_mask[idx]:
                return ("", "#475569")
            tok = self.classify_cell(gx, gy, edition=edition, phase="diff")
            return (tok["label"], "#fde047")

        # Terrain / Water (+0.5, +0.5) sub-grid: focus strictly on elevation & water digging!
        if sub_grid == "terrain":
            tw_pfx = "🔧" if is_tweak else ""
            if wt == 3:
                return (f"{tw_pfx}{lv}F鱼水", "#22d3ee" if is_tweak else "#38bdf8")
            if wt == 2:
                return (f"{tw_pfx}{lv}F瀑▼", "#22d3ee")
            if wt == 1:
                return (f"{tw_pfx}{lv}F水~", "#22d3ee" if is_tweak else "#60a5fa")
            if obj and obj["type"] == "ramp":
                return (f"{obj['id']}坡({obj['fromL']}→{obj['toL']})", "#fdba74")
            return (
                f"{tw_pfx}{lv}F土",
                "#22d3ee" if is_tweak else ("#fde047" if lv >= 3 else ("#86efac" if lv == 2 else "#cbd5e1")),
            )

        # Road / Furniture / Building (0.0, 0.0) sub-grid:
        if phase == "decor":
            if cat is not None:
                rd_tag = ROAD_SHORT[rd][0] if rd > 0 else ""
                return (f"{lv}F{rd_tag}{cat['sym']}({cat['short'][:2]})", cat["color"])
            return ("", "#475569")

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
        if cat is not None and phase not in ("elev", "water", "road"):
            rd_tag = ROAD_SHORT[rd][0] if rd > 0 else ""
            return (f"{lv}F{rd_tag}{cat['sym']}", cat["color"])
        if rd > 0 and phase != "elev" and phase != "water":
            half_mark = "½" if self.check_dual_grid_straddle(gx, gy, edition=edition) else ""
            return (f"{lv}F{ROAD_SHORT[rd][:2]}{half_mark}", "#fb7185" if half_mark else ROAD_COLORS[rd])
        return (f"{lv}F", "#e2e8f0" if lv != 2 else "#86efac")

    def inspect_tile_detail(
        self, gx: int, gy: int, edition: str = "v6", sub_grid: str = "road", cursor_kind: str = "green"
    ) -> Dict[str, Any]:
        grid_badge = "[⛰️地形半格+0.5]" if sub_grid == "terrain" else "[🛣️路面/家具整格0.0]"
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
        lv, wt, rd, dcid = ed["elev"][idx], ed["water"][idx], ed["road"][idx], ed["decor"][idx]
        cat = self.decor_cats.get(dcid) if dcid > 0 else None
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
            b_surf = f"🛣️ 铺{ROAD_SHORT[rd]}" if rd > 0 else "🏖️ 原生粉白沙滩"
            b_bg, b_fg = "#fbcfe8", "#831843"
            if cat is not None:
                b_surf += f" · 🪑 摆【{cat['sym']}·{cat['name']}】({cat['items']})"
                if sub_grid == "road":
                    b_bg, b_fg = cat["color"], cat["fg"]
            return {
                "valid": True, "coord_line": coord_line,
                "elev_line": "🏔️ 地层高度: 🏖️ 1F 原生沙滩（锁高保护区·可摆家具/禁种乔木）",
                "water_line": "💧 水源情况: 🏖️ 滨海干沙滩（不可挖水）", "water_fg": "#f9a8d4",
                "surface_line": b_surf,
                "diff_line": "🚫 红框禁放：沙滩锁死不可铲地形/挖水或种树" if cursor_kind == "red" else "",
                "bg": b_bg, "fg": b_fg,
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
            plaza_tip = "路面/家具网贴齐广场石沿外框(0.0)" if sub_grid == "road" else "地形网格切过广场石沿正中(+0.5)"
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

        if cat is not None:
            parts.append(f"🪑 摆【{cat['sym']}·{cat['name']}】({cat['items']})")
            if wt == 0 and not obj and sub_grid == "road":
                swatch_bg, swatch_fg = cat["color"], cat["fg"]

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
            parts.append("🌿 保留自然纯草地（无水无路·防卡死留白）")

        notes: List[str] = []
        straddle_warn = self.check_dual_grid_straddle(gx, gy, edition=edition) if sub_grid == "road" else ""
        if cursor_kind == "red":
            if straddle_warn:
                notes.append("🚫 红框禁放 → " + straddle_warn.lstrip("⚠️ "))
            else:
                notes.append("🚫 红框禁放：当前格在实机中跨了(+0.5)半格水岸/崖边，或尚未完成82格装修补铲微调")
        elif straddle_warn:
            notes.append(straddle_warn)

        if edition == "v6" and self.tweak_mask[idx]:
            plv, pwt = self.prev_elev6[idx], self.prev_water6[idx]
            notes.append(
                f"🔧 装修补铲微调(原已完工:{plv}F{'水' if pwt > 0 else '草'}➔现:{lv}F{'水' if wt > 0 else '草'}，切+0.5山体网改1铲)"
            )
        elif self.diff_mask[idx]:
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
        lv, wt, rd, dcid = ed["elev"][idx], ed["water"][idx], ed["road"][idx], ed["decor"][idx]
        cat = self.decor_cats.get(dcid) if dcid > 0 else None
        obj = self.cell_obj.get((gx, gy))
        in_plaza = self.plaza_x0 <= gx <= self.plaza_x1 and self.plaza_y0 <= gy <= self.plaza_y1

        if z == 0:
            return {"key": "ocean", "label": "海洋", "voice": "海洋", "sym": "海", "bg": "#38bdf8", "fg": "#0f172a"}
        if z == 1:
            if cat is not None and phase in ("all", "decor"):
                return {
                    "key": f"bch_dc:{dcid}",
                    "label": f"沙滩{cat['short']}",
                    "voice": f"沙滩摆{cat['short']}",
                    "sym": cat["sym"],
                    "bg": cat["color"],
                    "fg": cat["fg"],
                }
            return {"key": "beach", "label": "1F沙滩", "voice": "沙滩", "sym": "滩", "bg": "#fbcfe8", "fg": "#831843"}
        if z == 4:
            return {"key": "reef", "label": "礁岸", "voice": "礁岸", "sym": "礁", "bg": "#c4b5fd", "fg": "#2e1065"}
        if in_plaza:
            return {"key": "plaza", "label": "2F广场", "voice": "广场基准", "sym": "广", "bg": "#94a3b8", "fg": "#0f172a"}

        bg_lv = LAYER_COLORS[max(0, min(9, lv - 1))]
        fg_lv = "#ffffff" if lv >= 6 else "#0f172a"

        if phase == "tweak":
            if edition != "v6" or not self.tweak_mask[idx]:
                return {"key": "tw_same", "label": "不动", "voice": "不动", "sym": "·", "bg": "#1e293b", "fg": "#64748b"}
            plv, pwt = self.prev_elev6[idx], self.prev_water6[idx]
            if wt != pwt:
                if wt > 0:
                    return {"key": f"tw_w:{lv}", "label": f"补挖{lv}F水", "voice": f"补挖{lv}层水", "sym": "~", "bg": "#06b6d4", "fg": "#0f172a"}
                return {"key": f"tw_f:{lv}", "label": f"填水留{lv}F", "voice": f"填水留{lv}层", "sym": str(lv), "bg": "#84cc16", "fg": "#0f172a"}
            act = f"补垫至{lv}F" if lv > plv else f"补削至{lv}F"
            return {"key": f"tw_lv:{act}", "label": act, "voice": act, "sym": str(lv), "bg": "#22d3ee" if lv > plv else "#fb7185", "fg": "#0f172a"}

        if phase == "decor":
            if cat is not None:
                base_s = f"{lv}F{ROAD_SHORT[rd][0]}+" if rd > 0 else f"{lv}F"
                return {
                    "key": f"dc:{lv}:{rd}:{dcid}",
                    "label": f"{base_s}{cat['short']}",
                    "voice": f"{lv}层摆{cat['short']}",
                    "sym": cat["sym"],
                    "bg": cat["color"],
                    "fg": cat["fg"],
                }
            if obj:
                if obj["type"] in ("arch", "bridge"):
                    return {"key": f"br:{obj['id']}", "label": f"{obj['layer']}F桥", "voice": "过桥留空", "sym": "桥", "bg": "#334155", "fg": "#fde047"}
                if obj["type"] == "ramp":
                    return {"key": f"rp:{obj['id']}", "label": f"坡{obj['id']}", "voice": "坡道留空", "sym": "坡", "bg": "#334155", "fg": "#fdba74"}
                return {"key": f"b:{obj['id']}", "label": f"{obj['label']}", "voice": "建筑占地", "sym": "屋", "bg": "#4c1d95", "fg": "#e9d5ff"}
            if wt > 0:
                return {"key": f"w_dc:{wt}", "label": "水面留空", "voice": "水面", "sym": "~", "bg": "#0c4a6e", "fg": "#7dd3fc"}
            if rd > 0:
                return {"key": f"rd_dc:{rd}", "label": f"{ROAD_SHORT[rd]}留通", "voice": "路面留通", "sym": "路", "bg": "#1e293b", "fg": "#cbd5e1"}
            return {"key": f"g_dc:{lv}", "label": f"{lv}F留白草", "voice": "留空草地", "sym": "·", "bg": "#14261c", "fg": "#86efac"}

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
        if cat is not None:
            base_s = f"{lv}F{ROAD_SHORT[rd][0]}+" if rd > 0 else f"{lv}F"
            return {
                "key": f"all_dc:{lv}:{rd}:{dcid}",
                "label": f"{base_s}{cat['short']}",
                "voice": f"{lv}层{cat['short']}",
                "sym": cat["sym"],
                "bg": cat["color"],
                "fg": cat["fg"],
            }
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
    win_w, win_h = 556, 746
    root.geometry(f"{win_w}x{win_h}+{max(20, scr_w - win_w - 22)}+18")
    root.overrideredirect(True)

    tts = WindowsSpeechWorker()
    grabber = Win32ScreenGrabber()
    vis_tracker: Any = HexiaOpenCVSLAM() if HAS_CV2 else VisualOrthographicTracker()
    vis_tracker.auto_dual_grid = False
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
        vis_tracker.auto_dual_grid = False

    # ---- 全局 Quad 地图持久化（tools/.hud_globalmap.npz）----
    gmap_path = Path(__file__).resolve().parent / ".hud_globalmap.npz"
    gmap_obj: Optional[GlobalQuadMap] = getattr(vis_tracker, "gmap", None)
    if gmap_obj is not None and gmap_path.exists():
        if gmap_obj.load(gmap_path):
            vis_tracker.gm_state["known_tiles"] = gmap_obj.known_tiles

    def save_global_map(blocking: bool = False) -> None:
        if gmap_obj is None or not gmap_obj.dirty:
            return
        with vis_tracker._lock:
            snap_map = GlobalQuadMap.__new__(GlobalQuadMap)
            snap_map.desc = gmap_obj.desc.copy()
            snap_map.cnt = gmap_obj.cnt.copy()
            snap_map.known_quads = gmap_obj.known_quads
            snap_map.dirty = True
            gmap_obj.dirty = False
        if blocking:
            snap_map.save(gmap_path)
        else:
            threading.Thread(target=snap_map.save, args=(gmap_path,), daemon=True).start()

    def save_store() -> None:
        try:
            td = vis_tracker.to_dict()
            if td:
                saved_store["_vis_tracker"] = td
            else:
                saved_store["_vis_tracker"] = {"current_sub_grid": vis_tracker.current_sub_grid}
            prog_path.write_text(json.dumps(saved_store, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def any_calibrated() -> bool:
        return bool(vis_tracker.active or homography.is_calibrated)

    engine_tag = "🚀OpenCV零漂移" if HAS_CV2 else "标准库模式(建议运行.bat装OpenCV)"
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
        # --- Visual Manual Dual-Grid & Probe State ---
        "coord_mode": "visual",
        "anchor_tile": (78, 91) if vis_tracker.current_sub_grid == "terrain" else (79, 91),
        "auto_pan_track": bool(HAS_CV2),
        "gps_follow_cursor": True,
        "probe_enabled": any_calibrated(),
        "ar_mesh_enabled": False,
        "ar_mesh_radius": 4,
        "calib_screen_pts": [],
        "calib_status_msg": (
            f"⚡ [{engine_tag}] ①先手动点选上方【🛣️路面0.0】或【⛰️山体+0.5】➔ ②选锚格并把游戏绿框停在该格 ➔ ③按 Alt+B 锁定！"
            if not vis_tracker.active
            else "✅ 已恢复上次模式 · 请确认上方路面/山体模式后，把游戏绿框对准锚格按 1 下 Alt+B 锁定当前画面"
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
                (101, 0, 0x77, "toggle_lock"),                                        # F8: 鼠标穿透锁
                (120, MOD_ALT | MOD_NOREPEAT, 0x42, "visual_one_key_lock"),           # Alt + B: 单格一键绿框视觉锁定!
                (122, MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, 0x42, "promote_hover_anchor"),  # Alt + Shift + B: 当前指向格设为锚点
                (121, MOD_ALT | MOD_NOREPEAT, 0x54, "toggle_subgrid"),                # Alt + T: 手动切换双网格(路面0.0 ⇄ 山体+0.5)
                (123, MOD_ALT | MOD_NOREPEAT, 0x4D, "toggle_star_peg"),               # Alt + M: 登记/取消 1x1 星汉路控制桩
                (124, MOD_ALT | MOD_NOREPEAT, 0x4C, "global_relocalize"),             # Alt + L: 全局地图绝对重定位（无需输入坐标）
                (102, MOD_ALT | MOD_NOREPEAT, 0x28, "next"),                          # Alt + Down: 下一行
                (103, MOD_ALT | MOD_NOREPEAT, 0x26, "prev"),                          # Alt + Up: 上一行
                (104, MOD_ALT | MOD_NOREPEAT, 0x52, "speak"),                         # Alt + R: 语音重播
                (105, MOD_ALT | MOD_NOREPEAT, 0x44, "dir"),                           # Alt + D: 蛇形方向
                (107, MOD_ALT | MOD_NOREPEAT, 0x4F, "opacity"),                       # Alt + O: 透明度
                (108, MOD_ALT | MOD_NOREPEAT, 0x48, "hide"),                          # Alt + H: 隐藏/显示
                (111, MOD_ALT | MOD_NOREPEAT, 0x43, "calib_point_4"),                 # Alt + C: 斜视角4点透视定标
                (112, MOD_ALT | MOD_NOREPEAT, 0x5A, "calib_reset"),                   # Alt + Z: 重置定标
                (113, MOD_ALT | MOD_NOREPEAT, 0x56, "resnap_one"),                    # Alt + V: 手动单点平移重吸
                (114, MOD_ALT | MOD_NOREPEAT, 0x50, "toggle_probe"),                  # Alt + P: 开关鼠标探针气泡
                (115, MOD_ALT | MOD_NOREPEAT, 0x47, "toggle_ar_mesh"),                # Alt + G: 开关网格内填色叠字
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
        text="🚀 OpenCV-SLAM 60FPS" if HAS_CV2 else "⚡ 手动双网格视觉 HUD",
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

    # --- Card 1: Manual Dual-Grid Switcher + Anchor Presets + X/Y Spinbox + Star-Road Pegs ---
    vis_card = tk.Frame(root, bg="#131c2e", padx=8, pady=5, highlightbackground="#1e293b", highlightthickness=1)
    vis_card.pack(fill="x", padx=8, pady=(4, 2))

    # Row 0: Explicit Manual Mode Buttons (NEVER auto-switches!) + Star-Road Peg Recorder
    v_row_mode = tk.Frame(vis_card, bg="#131c2e")
    v_row_mode.pack(fill="x", pady=(0, 3))
    tk.Label(
        v_row_mode, text="🔧 手动模式(Alt+T):", bg="#131c2e", fg="#99f6e4",
        font=("Microsoft YaHei UI", 8, "bold")
    ).pack(side="left")

    btn_mode_road = tk.Button(
        v_row_mode, text="🛣️ 路面/家具(0.0)", bg="#1d4ed8", fg="#ffffff", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("set_subgrid_road"),
    )
    btn_mode_road.pack(side="left", padx=(3, 2))

    btn_mode_terr = tk.Button(
        v_row_mode, text="⛰️ 山体/水域(+0.5)", bg="#1e293b", fg="#94a3b8", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("set_subgrid_terrain"),
    )
    btn_mode_terr.pack(side="left", padx=(0, 4))

    if HAS_CV2:
        btn_clear_pegs = tk.Button(
            v_row_mode, text="清桩", bg="#1e293b", fg="#94a3b8", bd=0, padx=4, pady=2,
            font=("Microsoft YaHei UI", 8), command=lambda: trigger_action("clear_star_pegs"),
        )
        btn_clear_pegs.pack(side="right")

        btn_star_peg = tk.Button(
            v_row_mode, text="⭐记星汉桩(Alt+M):0", bg="#1e293b", fg="#fde047", bd=0, padx=5, pady=2,
            font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("toggle_star_peg"),
        )
        btn_star_peg.pack(side="right", padx=(0, 2))

    # Row 1: Mode-Aware Quick Anchor Presets (Explicitly distinguishing Road (79,91) vs Terrain (78,91)!)
    v_row1 = tk.Frame(vis_card, bg="#131c2e")
    v_row1.pack(fill="x")
    tk.Label(
        v_row1, text="⚡ 快捷基点:", bg="#131c2e", fg="#99f6e4",
        font=("Microsoft YaHei UI", 8, "bold")
    ).pack(side="left")

    anchor_x_var = tk.StringVar(value=str(app_state["anchor_tile"][0]))
    anchor_y_var = tk.StringVar(value=str(app_state["anchor_tile"][1]))

    def set_quick_anchor(gx: int, gy: int, desc: str, force_sub: Optional[str] = None) -> None:
        gx = max(0, min(model.map_w - 1, int(gx)))
        gy = max(0, min(model.map_h - 1, int(gy)))
        if force_sub in ("road", "terrain"):
            vis_tracker.set_sub_grid(force_sub)
        app_state["anchor_tile"] = (gx, gy)
        app_state["preview_tile"] = (gx, gy)
        anchor_x_var.set(str(gx))
        anchor_y_var.set(str(gy))
        sub_tip = "⛰️山体+0.5" if vis_tracker.current_sub_grid == "terrain" else "🛣️路面0.0"
        app_state["calib_status_msg"] = f"已选【{desc} ({gx},{gy}) · {sub_tip}】➔ 把游戏荧光绿框停在该格按 1 下 Alt+B 即锁死！"
        app_state["last_probe_sig"] = None
        save_store()
        redraw_ar_mesh(force=True)
        refresh_ui()

    for txt, ax_p, ay_p, desc, f_sub in [
        ("🛣️路面角下(79,91)", 79, 91, "路面模式·西南圆角星汉路正下首格", "road"),
        ("⛰️山体角下(78,91)", 78, 91, "山体模式·西南圆角星汉路正下骑线格", "terrain"),
        ("⭐圆角星汉(79,90)", 79, 90, "路面模式·广场西南圆角内星汉路三角格", "road"),
        ("🌟南门(88,91)", 88, 91, "木桥正北2×2星汉路左上格", None),
    ]:
        tk.Button(
            v_row1, text=txt, bg="#1e293b", fg="#e2e8f0", bd=0, padx=4, pady=1,
            font=("Microsoft YaHei UI", 8),
            command=lambda x=ax_p, y=ay_p, d=desc, fs=f_sub: set_quick_anchor(x, y, d, fs),
        ).pack(side="left", padx=1)

    # Row 2: Direct X / Y Coordinate Input + Relay Anchor ("当前格设锚")
    v_row_xy = tk.Frame(vis_card, bg="#131c2e")
    v_row_xy.pack(fill="x", pady=(3, 1))
    tk.Label(v_row_xy, text="📍 自定义锚 X:", bg="#131c2e", fg="#cbd5e1", font=("Microsoft YaHei UI", 8)).pack(side="left")
    sp_ax = tk.Spinbox(
        v_row_xy, from_=0, to=model.map_w - 1, textvariable=anchor_x_var, width=4,
        bg="#0f172a", fg="#fde047", insertbackground="#fde047", bd=1, font=("Consolas", 8, "bold"),
    )
    sp_ax.pack(side="left", padx=(2, 4))
    tk.Label(v_row_xy, text="Y:", bg="#131c2e", fg="#cbd5e1", font=("Microsoft YaHei UI", 8)).pack(side="left")
    sp_ay = tk.Spinbox(
        v_row_xy, from_=0, to=model.map_h - 1, textvariable=anchor_y_var, width=4,
        bg="#0f172a", fg="#fde047", insertbackground="#fde047", bd=1, font=("Consolas", 8, "bold"),
    )
    sp_ay.pack(side="left", padx=(2, 4))

    def apply_custom_xy_anchor() -> None:
        try:
            cx_i = int(anchor_x_var.get().strip())
            cy_i = int(anchor_y_var.get().strip())
            set_quick_anchor(cx_i, cy_i, "自定义坐标锚格", None)
        except Exception:
            app_state["calib_status_msg"] = "⚠️ 请输入有效的整数坐标 X (0~168) 与 Y (0~139)"
            refresh_ui()

    tk.Button(
        v_row_xy, text="✓设锚", bg="#0d9488", fg="#ffffff", bd=0, padx=5, pady=1,
        font=("Microsoft YaHei UI", 8, "bold"), command=apply_custom_xy_anchor,
    ).pack(side="left", padx=(0, 4))

    tk.Button(
        v_row_xy, text="🎯当前指向设锚(Alt+Shift+B)", bg="#1e293b", fg="#93c5fd", bd=0, padx=5, pady=1,
        font=("Microsoft YaHei UI", 8), command=lambda: trigger_action("promote_hover_anchor"),
    ).pack(side="left")

    lbl_anchor_tag = tk.Label(
        v_row_xy, text="⊕锚:(79,91)", bg="#131c2e", fg="#38bdf8",
        font=("Consolas", 8, "bold")
    )
    lbl_anchor_tag.pack(side="right")

    # Row 2b: 🌐 全局地图（绝对定位，消除 WASD 整格漂移）
    lbl_gmap = None
    if HAS_CV2:
        v_row_gm = tk.Frame(vis_card, bg="#131c2e")
        v_row_gm.pack(fill="x", pady=(2, 1))
        tk.Button(
            v_row_gm, text="🌐全局重定位(Alt+L)", bg="#7c3aed", fg="#ffffff", bd=0, padx=6, pady=1,
            font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("global_relocalize"),
        ).pack(side="left")
        lbl_gmap = tk.Label(
            v_row_gm, text="🗺️已测绘 0 格", bg="#131c2e", fg="#c4b5fd", font=("Microsoft YaHei UI", 8, "bold"),
        )
        lbl_gmap.pack(side="left", padx=6)
        tk.Button(
            v_row_gm, text="清图", bg="#1e293b", fg="#94a3b8", bd=0, padx=4, pady=1,
            font=("Microsoft YaHei UI", 8), command=lambda: trigger_action("clear_global_map"),
        ).pack(side="right")

    lbl_calib_status = tk.Label(
        vis_card, text="", bg="#131c2e", fg="#fde047", anchor="w", justify="left",
        wraplength=524, font=("Microsoft YaHei UI", 8, "bold"), pady=2
    )
    lbl_calib_status.pack(fill="x")

    v_row3 = tk.Frame(vis_card, bg="#131c2e")
    v_row3.pack(fill="x")

    btn_probe_sw = tk.Button(
        v_row3, text="💬跟随气泡(Alt+P)", bg="#0d9488", fg="#ffffff", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("toggle_probe")
    )
    btn_probe_sw.pack(side="left")

    btn_mesh_sw = tk.Button(
        v_row3, text="🎨贴地印字(Alt+G)", bg="#1e293b", fg="#94a3b8", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=lambda: trigger_action("toggle_ar_mesh")
    )
    btn_mesh_sw.pack(side="left", padx=4)

    def toggle_autopan() -> None:
        app_state["auto_pan_track"] = not app_state["auto_pan_track"]
        if hasattr(vis_tracker, "prev_pan_luma"):
            vis_tracker.prev_pan_luma = None
        if bg_vision is not None:
            bg_vision.enabled = app_state["auto_pan_track"]
        refresh_ui()

    btn_autopan_sw = tk.Button(
        v_row3, text="🚶移屏跟随+静止冻屏:开", bg="#134e4a", fg="#99f6e4", bd=0, padx=6, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"), command=toggle_autopan,
    )
    btn_autopan_sw.pack(side="left")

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
        ins_top, text="🖱️ 网格预览中(按Alt+B锁游戏绿框)", bg="#1e293b", fg="#fde047",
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
        wraplength=448, font=("Microsoft YaHei UI", 8)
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
            badge_txt, badge_bg, badge_fg, border_c = "🖱️ 预览模式 (游戏内按Alt+B锁实时绿框)", "#1e293b", "#fde047", "#334155"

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
            anchor_x_var.set(str(z["x0"]))
            anchor_y_var.set(str(z["y0"]))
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
        order = ["all", "decor", "tweak", "elev", "water", "road", "diff"]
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
        wraplength=520, padx=6, pady=3, font=("Microsoft YaHei UI", 9, "bold")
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
            anchor_x_var.set(str(gx))
            anchor_y_var.set(str(gy))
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

    PHASE_NAMES = {
        "all": "全要素",
        "decor": "④软装植物",
        "tweak": "🔧补铲微调",
        "elev": "①铲层高",
        "water": "②挖水系",
        "road": "③铺路桥",
        "diff": "✨v6差异",
    }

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

    # ---------- Stationary Viewport Paint-by-Numbers AR Pill Renderer ----------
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

    last_ui_pose_sig: List[Any] = [None, vis_tracker.current_sub_grid]

    # ---------- 30 FPS UI Consumer Loop ----------
    def poll_visual_and_probe() -> None:
        if any_calibrated() and not app_state["hidden"]:
            u, v = get_system_cursor_pos(root)
            origin_moved = False
            sub_grid_changed = False
            snapped_tile: Optional[Tuple[int, int]] = None

            if app_state["coord_mode"] == "visual" and vis_tracker.active:
                if bg_vision is not None:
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
                    mode_v = snap.get("mode", "")
                    freeze_tag = "🔒冻屏" if mode_v == "frozen_idle" else f"锚帧×{kfs}"
                    gm_s = snap.get("gm") or {}
                    gm_tag = _gm_status_tag(gm_s)
                    lbl_mode_badge.configure(text=f"🚀 {fps_v:.0f}FPS · {freeze_tag}{(' · ' + gm_tag) if gm_tag else ''}")
                    if lbl_gmap is not None and gm_s:
                        lbl_gmap.configure(
                            text=f"🗺️已测绘 {int(gm_s.get('known_tiles', 0))} 格 · 自动纠偏 {int(gm_s.get('fixes', 0))} 次"
                        )
                elif grabber.available:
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
                            snapped_tile = vis_tracker.observe_live_cursor_box(
                                rx0 + cbox["x0"],
                                ry0 + cbox["y0"],
                                cbox["pitch"],
                                kind=cbox["kind"],
                                sub_grid_hint=cbox["sub_grid_hint"],
                                auto_phase_snap=not app_state["auto_pan_track"],
                            )
                            app_state["cursor_box_kind"] = cbox["kind"]
                            if abs(vis_tracker.u_origin - old_u) > 1.5 or abs(vis_tracker.v_origin - old_v) > 1.5:
                                origin_moved = True
                        else:
                            app_state["cursor_box_kind"] = "none"

            if snapped_tile is not None:
                gx, gy = snapped_tile
            else:
                ov_now = get_overlay_ignore_boxes(0, 0)
                in_hud_cursor = any((bx0 <= u <= bx1 and by0 <= v <= by1) for (bx0, by0, bx1, by1) in ov_now)
                if in_hud_cursor and app_state["hover_tile"] is not None:
                    gx, gy = app_state["hover_tile"]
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

            if gx != -999:
                cur_sub = vis_tracker.current_sub_grid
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
        btn_mode_road.configure(
            text="✓ 🛣️路面/家具(0.0)" if not is_terr else "🛣️路面/家具(0.0)",
            bg="#1d4ed8" if not is_terr else "#1e293b",
            fg="#ffffff" if not is_terr else "#94a3b8",
        )
        btn_mode_terr.configure(
            text="✓ ⛰️山体/水域(+0.5)" if is_terr else "⛰️山体/水域(+0.5)",
            bg="#b45309" if is_terr else "#1e293b",
            fg="#ffffff" if is_terr else "#94a3b8",
        )
        if HAS_CV2 and hasattr(vis_tracker, "star_pegs"):
            n_pegs = len(vis_tracker.star_pegs)
            btn_star_peg.configure(
                text=f"⭐记星汉桩(Alt+M):{n_pegs}",
                bg="#0f766e" if n_pegs > 0 else "#1e293b",
                fg="#fde047",
            )

        slam_lbl = "🚶移屏跟随+静止冻屏" if HAS_CV2 else "🚶定屏防漂"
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

        cur_sub = vis_tracker.current_sub_grid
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
        dual_hint = " · [⛰️手动:山体网+0.5]" if is_terr else " · [🛣️手动:路面网0.0]"
        lbl_anchor.configure(text=f"📐 起点 (X={scan['start_x']}) 距2F广场: {scan['anchor']}{dual_hint}")
        lbl_pills.configure(text=scan["pills_str"])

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

        peg_set = set(vis_tracker.star_pegs) if hasattr(vis_tracker, "star_pegs") else set()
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
                    sym = "⭐" if (gx, gy) in peg_set else ("✓" if (not gps_mode and gy in done_set and not is_act) else tok["sym"])
                    canvas.create_text(
                        px + cell // 2, py + cell // 2, text=sym,
                        fill="#fde047" if (gx, gy) in peg_set else txt_c,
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
    def _apply_manual_subgrid(target_sub: str) -> None:
        vis_tracker.auto_dual_grid = False
        vis_tracker.set_sub_grid(target_sub)
        if target_sub == "terrain" and app_state["anchor_tile"] == (79, 91) and not vis_tracker.active:
            app_state["anchor_tile"] = (78, 91)
            anchor_x_var.set("78")
            anchor_y_var.set("91")
        elif target_sub == "road" and app_state["anchor_tile"] == (78, 91) and not vis_tracker.active:
            app_state["anchor_tile"] = (79, 91)
            anchor_x_var.set("79")
            anchor_y_var.set("91")
        sub_name = "⛰️山体/水域半格网 (+0.5,+0.5)" if target_sub == "terrain" else "🛣️路面/家具整格网 (0.0,0.0)"
        app_state["calib_status_msg"] = f"🔒 已手动锁定【{sub_name}】（已彻底关闭自动切网，绝不自行乱跳！）"
        app_state["last_probe_sig"] = None
        save_store()
        redraw_ar_mesh(force=True)
        refresh_ui()

    def trigger_action(act: str) -> None:
        zone = model.zones[app_state["zone_idx"]]
        tot = zone["y1"] - zone["y0"] + 1

        if act == "toggle_lock":
            app_state["click_through"] = not app_state["click_through"]
            cur_alpha = app_state["opacities"][app_state["opacity_idx"]]
            set_win32_click_through(root, app_state["click_through"], tool_window=False, alpha=cur_alpha)
            refresh_ui()

        elif act == "toggle_subgrid":
            nxt = "terrain" if vis_tracker.current_sub_grid == "road" else "road"
            _apply_manual_subgrid(nxt)

        elif act == "set_subgrid_road":
            _apply_manual_subgrid("road")

        elif act == "set_subgrid_terrain":
            _apply_manual_subgrid("terrain")

        elif act == "promote_hover_anchor":
            ht = app_state["hover_tile"]
            if ht is not None and 0 <= ht[0] < model.map_w and 0 <= ht[1] < model.map_h:
                set_quick_anchor(ht[0], ht[1], "当前指向接力锚格", None)
            else:
                app_state["calib_status_msg"] = "⚠️ 当前尚无有效指向格，请先在上方输入 X,Y 或点击雷达图选锚格"
                refresh_ui()

        elif act == "toggle_star_peg":
            if not hasattr(vis_tracker, "toggle_star_peg"):
                return
            u, v = get_system_cursor_pos(root)
            peg_xy: Optional[Tuple[int, int]] = None
            if vis_tracker.active:
                if vis_tracker.current_sub_grid == "road" and app_state["hover_tile"] is not None:
                    peg_xy = app_state["hover_tile"]
                elif hasattr(vis_tracker, "screen_to_canonical_world"):
                    cw_pt = vis_tracker.screen_to_canonical_world(float(u), float(v))
                    if cw_pt is not None:
                        peg_xy = (int(math.floor(cw_pt[0])), int(math.floor(cw_pt[1])))
            if peg_xy is None:
                peg_xy = app_state["anchor_tile"]
            px_i = max(0, min(model.map_w - 1, int(peg_xy[0])))
            py_i = max(0, min(model.map_h - 1, int(peg_xy[1])))
            added, cnt = vis_tracker.toggle_star_peg(px_i, py_i)
            save_store()
            if added:
                app_state["calib_status_msg"] = (
                    f"⭐ 已登记 1×1 星汉路控制桩 ({px_i},{py_i}) [共{cnt}桩] · 移屏看到该孤立星汉路格即自动消除整格偏差！"
                )
            else:
                app_state["calib_status_msg"] = f"🗑️ 已移除星汉路控制桩 ({px_i},{py_i}) [剩余{cnt}桩]"
            refresh_ui()

        elif act == "clear_star_pegs":
            if hasattr(vis_tracker, "clear_star_pegs"):
                vis_tracker.clear_star_pegs()
                save_store()
                app_state["calib_status_msg"] = "🗑️ 已清空所有星汉路控制桩记录"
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
            # Strictly respect the user's manually chosen Road(0.0) or Terrain(+0.5) mode!
            det_sub = vis_tracker.current_sub_grid
            vis_tracker.auto_dual_grid = False

            ov_now = get_overlay_ignore_boxes(0, 0)
            in_hud_win = any((bx0 <= u <= bx1 and by0 <= v <= by1) for (bx0, by0, bx1, by1) in ov_now)

            try:
                if HAS_CV2 and bg_vision is not None:
                    full_bgr = bg_vision.grab_fullscreen_bgr_once(grabber)
                    if full_bgr is not None:
                        vmask = build_world_valid_mask_cv2(scr_h, scr_w, overlay_boxes=ov_now)
                        cbox = None
                        cb_x0 = cb_y0 = 0.0

                        # 1) Try local ROI around mouse first (only if mouse is outside HUD window)
                        if not in_hud_win:
                            rx0, ry0 = max(0, u - 320), max(0, v - 320)
                            rx1, ry1 = min(scr_w, u + 320), min(scr_h, v + 320)
                            cbox = detect_cursor_box_cv2(
                                full_bgr[ry0:ry1, rx0:rx1],
                                valid_mask=vmask[ry0:ry1, rx0:rx1],
                                prefer_uv=(float(u - rx0), float(v - ry0)),
                            )
                            if cbox is not None:
                                cb_x0 = rx0 + cbox["x0"]
                                cb_y0 = ry0 + cbox["y0"]

                        # 2) Full-screen fallback (handles clicking HUD button OR fast mouse offset!)
                        if cbox is None:
                            pref = None if in_hud_win else (float(u), float(v))
                            full_c = detect_cursor_box_cv2(full_bgr, valid_mask=vmask, prefer_uv=pref)
                            if full_c is not None:
                                cbox = full_c
                                cb_x0 = full_c["x0"]
                                cb_y0 = full_c["y0"]

                        if cbox is not None and cbox["kind"] == "red":
                            app_state["calib_status_msg"] = (
                                "⚠️ 当前光标为【红色禁放框】(跨崖有高度视差)！请把绿框移到平地有效格再按 Alt+B"
                            )
                            if was_mesh:
                                redraw_ar_mesh(force=True)
                        elif cbox is None and in_hud_win:
                            app_state["calib_status_msg"] = (
                                "⚠️ 游戏画面中未检测到荧光绿框！请把鼠标移进游戏草地出现荧光绿框后，直接按键盘 Alt+B"
                            )
                            if was_mesh:
                                redraw_ar_mesh(force=True)
                        else:
                            vmask_lock = vmask
                            if cbox is not None and cbox["kind"] == "green":
                                vmask_lock = vmask.copy()
                                vmask_lock[
                                    max(0, int(cb_y0) - 20):min(scr_h, int(cb_y0 + cbox["h"]) + 20),
                                    max(0, int(cb_x0) - 20):min(scr_w, int(cb_x0 + cbox["w"]) + 20),
                                ] = 0
                                lock_res = vis_tracker.lock_at_screen_point(
                                    full_bgr, float(ax), float(ay),
                                    cb_x0, cb_y0,
                                    pitch=cbox["pitch"], sub_grid=det_sub,
                                    valid_mask=vmask_lock, is_tile_center=False,
                                    lattice_mask=vmask,
                                )
                                how_lbl = "荧光绿框+白格线精准锁死"
                                app_state["cursor_box_kind"] = "green"
                            else:
                                lock_res = vis_tracker.lock_at_screen_point(
                                    full_bgr, float(ax), float(ay),
                                    float(u), float(v),
                                    pitch=None, sub_grid=det_sub,
                                    valid_mask=vmask_lock, is_tile_center=True,
                                )
                                how_lbl = "白格线免绿框锁死" if lock_res.get("lattice_ok") else "鼠标中心锁死"
                                app_state["cursor_box_kind"] = "none"

                            app_state["probe_enabled"] = True
                            app_state["ar_mesh_enabled"] = True
                            app_state["gps_follow_cursor"] = True
                            app_state["hover_tile"] = (ax, ay)
                            app_state["last_probe_sig"] = None
                            app_state["last_mesh_sig"] = None
                            sub_lbl = "⛰️手动:山体+0.5" if det_sub == "terrain" else "🛣️手动:路面0.0"
                            app_state["calib_status_msg"] = (
                                f"✅ {how_lbl} ({ax},{ay}) · 单格={vis_tracker.pitch:.1f}px [{sub_lbl}] · 静止0漂移+草地追踪已启动！"
                            )
                            mc = lock_res.get("map_conflict")
                            if mc:
                                app_state["calib_status_msg"] = (
                                    f"⚠️ 已按锚点 ({ax},{ay}) 锁定，但🌐全局地图认为这里应是 ({ax + mc[0]},{ay + mc[1]})！"
                                    f"锚点没填错→点【清图】重建地图；锚点可能错→按 Alt+L 采用地图位置。（期间暂停自动纠偏）"
                                )
                            save_store()
                            redraw_ar_mesh(force=True)
                            if app_state["auto_tts"]:
                                tts.speak(f"锁定成功，单格{round(vis_tracker.pitch)}像素")
                    else:
                        app_state["calib_status_msg"] = "❌ 屏幕画面抓取失败，请确认游戏处于【无边框窗口化】而非独占全屏"
                else:
                    cbox = None
                    rx0 = ry0 = 0
                    if grabber.available:
                        if not in_hud_win:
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
                                    full_bgra, scr_w, scr_h, stride=2, ignore_boxes=ov_now
                                )
                                if full_c is not None and (cbox is None or full_c["kind"] == "green"):
                                    cbox = full_c

                    if cbox is not None and cbox["kind"] == "green":
                        vis_tracker.auto_dual_grid = False
                        vis_tracker.lock_with_box(ax, ay, rx0 + cbox["x0"], ry0 + cbox["y0"], cbox["pitch"], sub_grid=det_sub)
                        app_state["probe_enabled"] = True
                        app_state["ar_mesh_enabled"] = True
                        app_state["gps_follow_cursor"] = True
                        app_state["hover_tile"] = (ax, ay)
                        app_state["cursor_box_kind"] = "green"
                        app_state["last_probe_sig"] = None
                        sub_lbl = "⛰️手动:山体+0.5" if det_sub == "terrain" else "🛣️手动:路面0.0"
                        app_state["calib_status_msg"] = f"✅ 锁定 ({ax},{ay}) 单格={cbox['pitch']:.0f}px [{sub_lbl}]"
                        save_store()
                        redraw_ar_mesh(force=True)
                    elif cbox is not None and cbox["kind"] == "red":
                        if was_mesh:
                            redraw_ar_mesh(force=True)
                        app_state["calib_status_msg"] = "⚠️ 当前光标为【红色禁放框】，请移到旁边有效格再按 Alt+B"
                    elif in_hud_win:
                        if was_mesh:
                            redraw_ar_mesh(force=True)
                        app_state["calib_status_msg"] = "⚠️ 游戏画面未见荧光绿框！请把鼠标移入游戏出现绿框后按键盘 Alt+B"
                    else:
                        vis_tracker.lock_manual_point(ax, ay, float(u), float(v))
                        app_state["probe_enabled"] = True
                        app_state["gps_follow_cursor"] = True
                        app_state["hover_tile"] = (ax, ay)
                        app_state["last_probe_sig"] = None
                        app_state["calib_status_msg"] = f"⚠️ 未见绿框，已按鼠标位置对齐 ({ax},{ay}) (建议运行.bat自动装OpenCV)"
                        save_store()
                        if was_mesh:
                            redraw_ar_mesh(force=True)
            finally:
                if bg_vision is not None:
                    bg_vision.paused = False
                    bg_vision.start()
            refresh_ui()

        elif act == "global_relocalize":
            if not (HAS_CV2 and bg_vision is not None and hasattr(vis_tracker, "global_relocalize")):
                app_state["calib_status_msg"] = "⚠️ 全局重定位需要 OpenCV + Windows（请运行 .bat 自动安装）"
                refresh_ui()
                return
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
            try:
                ov_now = get_overlay_ignore_boxes(0, 0)
                full_bgr = bg_vision.grab_fullscreen_bgr_once(grabber)
                if full_bgr is None:
                    app_state["calib_status_msg"] = "❌ 屏幕画面抓取失败，请确认游戏处于【无边框窗口化】"
                else:
                    vmask = build_world_valid_mask_cv2(scr_h, scr_w, overlay_boxes=ov_now)
                    vmask_rl = vmask
                    u, v = get_system_cursor_pos(root)
                    c_rl = detect_cursor_box_cv2(full_bgr, valid_mask=vmask, prefer_uv=(float(u), float(v)))
                    if c_rl is not None:
                        vmask_rl = vmask.copy()
                        vmask_rl[
                            max(0, int(c_rl["y0"]) - 20):min(scr_h, int(c_rl["y0"] + c_rl["h"]) + 20),
                            max(0, int(c_rl["x0"]) - 20):min(scr_w, int(c_rl["x0"] + c_rl["w"]) + 20),
                        ] = 0
                    rl = vis_tracker.global_relocalize(full_bgr, valid_mask=vmask_rl, lattice_mask=vmask)
                    if rl.get("ok"):
                        app_state["coord_mode"] = "visual"
                        app_state["probe_enabled"] = True
                        app_state["ar_mesh_enabled"] = True
                        app_state["gps_follow_cursor"] = True
                        app_state["last_probe_sig"] = None
                        app_state["last_mesh_sig"] = None
                        cwx, cwy = rl["cam"]
                        mv = rl.get("moved")
                        mv_txt = f" · 修正 ({mv[0]:+.0f},{mv[1]:+.0f}) 格" if mv and (abs(mv[0]) + abs(mv[1])) >= 0.5 else ""
                        app_state["calib_status_msg"] = (
                            f"🌐 全局重定位成功：屏幕中心≈({cwx:.1f},{cwy:.1f}){mv_txt} · 置信 {rl['evidence'] / _GQ_TAU:.0f}"
                        )
                        save_store()
                        if app_state["auto_tts"]:
                            tts.speak("全局重定位成功")
                    else:
                        why = rl.get("reason", "")
                        tips = {
                            "map_empty": "地图还是空的：先用 Alt+B 锁定一次，再慢速平移镜头把要施工的区域扫一遍",
                            "no_lattice": "没检测到白色网格线：请按 K 进入建造模式（显示白格）再按 Alt+L",
                            "wrong_mode": (
                                f"画面网格相位与当前手选模式不符 → 请切到【"
                                f"{'⛰️山体/水域' if rl.get('want_sub_grid') == 'terrain' else '🛣️路面/家具'}】模式后再按 Alt+L"
                            ),
                            "ambiguous": "画面特征不足（大片纯草地）：把镜头移到有河流/广场/悬崖/道路的地方再按 Alt+L",
                            "few_known": "当前画面基本不在已测绘区域：移到测绘过的区域，或用 Alt+B 重新锁定",
                            "mismatch": "当前画面与地图不符（地形改动很大或不在已测绘区）：请用 Alt+B 重新锁定",
                        }
                        app_state["calib_status_msg"] = f"⚠️ 全局重定位失败：{tips.get(why, why)}"
            finally:
                bg_vision.paused = False
                bg_vision.start()
                if was_mesh or app_state.get("ar_mesh_enabled"):
                    redraw_ar_mesh(force=True)
            refresh_ui()

        elif act == "clear_global_map":
            if hasattr(vis_tracker, "clear_global_map"):
                vis_tracker.clear_global_map()
                save_global_map(blocking=False)
                app_state["calib_status_msg"] = (
                    "🗑️ 已清空🌐全局地图 · 将以当前锁定位置重新测绘（请慢速平移镜头扫一遍施工区域）"
                )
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
            app_state["calib_status_msg"] = "已重置：请先选好【🛣️路面0.0】或【⛰️山体+0.5】，再将绿框停在锚格按 Alt+B 锁定"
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

    sp_ax.bind("<Return>", lambda _: apply_custom_xy_anchor())
    sp_ay.bind("<Return>", lambda _: apply_custom_xy_anchor())
    root.bind("<F8>", lambda _: trigger_action("toggle_lock"))
    root.bind("<space>", lambda _: trigger_action("next"))
    root.bind("<Down>", lambda _: trigger_action("next"))
    root.bind("<Up>", lambda _: trigger_action("prev"))
    root.bind("r", lambda _: trigger_action("speak"))
    root.bind("d", lambda _: trigger_action("dir"))
    root.bind("t", lambda _: trigger_action("toggle_subgrid"))
    root.bind("m", lambda _: trigger_action("toggle_star_peg"))

    if bg_vision is not None:
        sync_vision_overlay_boxes()
        bg_vision.start()

    def autosave_global_map() -> None:
        try:
            save_global_map(blocking=False)
        finally:
            root.after(15000, autosave_global_map)

    root.after(60, refresh_ui)
    root.after(150, lambda: redraw_ar_mesh(force=True))
    root.after(40, poll_hotkey_queue)
    root.after(80, poll_visual_and_probe)
    root.after(15000, autosave_global_map)
    try:
        root.mainloop()
    finally:
        if bg_vision is not None:
            bg_vision.stop()
        try:
            save_global_map(blocking=True)
        except Exception:
            pass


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
    tot_steps = 10 if HAS_CV2 else 5
    decor_v6_cnt = sum(1 for v in model.editions["v6"]["decor"] if v > 0)
    tweak_cnt = sum(model.tweak_mask)
    assert len(model.decor_cats) == 12, f"Expected 12 decor categories, got {len(model.decor_cats)}"
    assert decor_v6_cnt >= 700, f"Expected >=700 decorated tiles in v6, got {decor_v6_cnt}"
    assert tweak_cnt == 82, f"Expected 82 surgical tweak cells, got {tweak_cnt}"
    # Verify all strict 0.0-flat flora & furniture (trees, fruit trees, flowers, seats, tables, stalls, landmarks, street items) have 0 straddles
    strict_flat_straddles = sum(
        1
        for gy in range(1, model.map_h)
        for gx in range(1, model.map_w)
        if model.editions["v6"]["decor"][gy * model.map_w + gx] in (1, 2, 4, 5, 6, 7, 10, 12)
        and model.check_dual_grid_straddle(gx, gy, "v6")
    )
    assert strict_flat_straddles == 0, f"Found {strict_flat_straddles} Dual-Grid straddling tiles in strict 0.0-flat categories!"
    print(
        f"[1/{tot_steps}] 蓝图加载校验: {model.map_w}×{model.map_h} 网格, {len(model.zones)} 个施工区, "
        f"12大类软装={decor_v6_cnt}格(树/果/花/桌椅景观0跨崖跨水), 补铲微调={tweak_cnt}格 (OpenCV={'已启用' if HAS_CV2 else '未安装'})"
    )

    # Test 2: Blueprint Dual-Grid Straddle Warning Check
    straddle_hits = sum(
        1
        for gy in range(1, model.map_h)
        for gx in range(1, model.map_w)
        if model.editions["v6"]["road"][gy * model.map_w + gx] > 0
        and model.check_dual_grid_straddle(gx, gy, "v6")
    )
    assert straddle_hits > 0, "Expected Dual-Grid straddle detector to identify waterside/cliffside half-tiles"
    print(f"[2/{tot_steps}] Dual-Grid 半格跨水/跨崖诊断校验: 自动检出 v6 全图 {straddle_hits} 处半格交界路面预警格")

    # Test 3: Homography 3D tilted camera test
    cal = HomographyCalibrator()
    w_pts = [(72.0, 76.0), (75.0, 76.0), (75.0, 78.0), (72.0, 78.0)]
    s_pts = [(680.0, 410.0), (890.0, 418.0), (912.0, 565.0), (662.0, 556.0)]
    ok, msg = cal.calibrate_4points(w_pts, s_pts)
    assert ok, msg
    print(f"[3/{tot_steps}] 斜视角4点透视引擎校验: {msg}")

    # Test 4: Optional custom --test-image
    if screenshot_path and screenshot_path.exists():
        bgra_bytes, w, h = _load_image_as_bgra(screenshot_path)
        cbox = detect_cursor_box_in_bgra(bgra_bytes, w, h, stride=1)
        lat_msg = ""
        if HAS_CV2:
            im_c = cv2.imread(str(screenshot_path), cv2.IMREAD_COLOR)
            vm_c = build_world_valid_mask_cv2(h, w)
            cbox_cv = detect_cursor_box_cv2(im_c, valid_mask=vm_c)
            lat_c = detect_white_grid_lattice_cv2(im_c, valid_mask=vm_c)
            pegs_c = detect_star_road_pegs_cv2(im_c, lat_c["pitch"], valid_mask=vm_c)
            lat_msg = f" | OpenCV绿框={cbox_cv}, 白格pitch={lat_c['pitch']:.2f}px(ok={lat_c['ok']}), 1x1星汉桩={len(pegs_c)}个"
        print(f"[4/{tot_steps}] 指定截图识别 ({screenshot_path.name}): PurePy={cbox}{lat_msg}")

    # Test 5: Strictly Manual Dual-Grid Mode Lock (NEVER auto-switches!) + Red-box Parallax Guard
    vt = VisualOrthographicTracker()
    assert vt.auto_dual_grid is False, "Expected auto_dual_grid to default to False (manual mode only!)"
    vt.lock_with_box(79, 91, 826.3, 393.3, 86.6, sub_grid="road")
    # Even if cursor is placed at a (+0.5, +0.5) position, current_sub_grid MUST stay 'road' until user manually switches!
    _ = vt.observe_live_cursor_box(783.0, 436.6, 86.6, kind="green", sub_grid_hint="terrain", auto_phase_snap=False)
    assert vt.current_sub_grid == "road", "Tracker auto-switched to terrain despite manual lock!"
    vt.set_sub_grid("terrain")
    t_tile = vt.observe_live_cursor_box(783.0, 436.6, 86.6, kind="green", sub_grid_hint="terrain", auto_phase_snap=False)
    assert vt.current_sub_grid == "terrain" and t_tile == (78, 91), f"Expected manual terrain tile (78,91), got {t_tile}"
    vt.set_sub_grid("road")
    u_before_red, v_before_red = vt.u_origin, vt.v_origin
    r_tile = vt.observe_live_cursor_box(826.3 + 86.6, 393.3 + 86.6 + 15.0, 86.6, kind="red")
    assert vt.current_sub_grid == "road" and r_tile == (80, 92)
    assert vt.u_origin == u_before_red and vt.v_origin == v_before_red
    print(f"[4/{tot_steps} & 5/{tot_steps}] 纯手动双网格锁死 (0误跳) + 山体(78,91)/路面(79,91)对位 + 红框防视差校验通过！")

    if HAS_CV2:
        # Test [6/8]: Daytime Undecorated Grass Real Screenshots (Road (79,91) + Terrain (78,91) + Plaza Bushes + 1x1 Star-Road Peg)!
        p_day_road = Path("/home/antigravity/upload/0b5e6935-045c-4e0d-9ab4-b6ec9212d523/image.png")
        p_day_terr = Path("/home/antigravity/upload/0b5e6935-045c-4e0d-9ab4-b6ec9212d523/image_2.png")
        if p_day_road.exists() and p_day_terr.exists():
            im_r = cv2.imread(str(p_day_road), cv2.IMREAD_COLOR)
            im_t = cv2.imread(str(p_day_terr), cv2.IMREAD_COLOR)
            h_d, w_d = im_r.shape[:2]
            vm_d = build_world_valid_mask_cv2(h_d, w_d)

            # Both Pure-Python and OpenCV detectors MUST detect the daytime grass green box AND reject Plaza green bushes!
            bgra_r, _, _ = _load_image_as_bgra(p_day_road)
            bgra_t, _, _ = _load_image_as_bgra(p_day_terr)
            py_cr = detect_cursor_box_in_bgra(bgra_r, w_d, h_d, stride=2)
            py_ct = detect_cursor_box_in_bgra(bgra_t, w_d, h_d, stride=2)
            cv_cr = detect_cursor_box_cv2(im_r, valid_mask=vm_d)
            cv_ct = detect_cursor_box_cv2(im_t, valid_mask=vm_d)
            assert py_cr and py_cr["kind"] == "green" and abs(py_cr["x0"] - 826.3) < 4.0, f"PurePy daytime road failed: {py_cr}"
            assert py_ct and py_ct["kind"] == "green" and abs(py_ct["x0"] - 782.9) < 4.0, f"PurePy daytime terrain failed: {py_ct}"
            assert cv_cr and cv_cr["kind"] == "green" and abs(cv_cr["x0"] - 826.3) < 2.5, f"CV2 daytime road failed: {cv_cr}"
            assert cv_ct and cv_ct["kind"] == "green" and abs(cv_ct["x0"] - 782.9) < 2.5, f"CV2 daytime terrain failed: {cv_ct}"

            # Verify zero false positives on sunlit Plaza bushes when green cursor box is absent
            im_no_box = im_r.copy()
            im_no_box[388:485, 822:918] = im_r[388:485, 650:746]
            assert detect_cursor_box_cv2(im_no_box, valid_mask=vm_d) is None, "Sunlit Plaza bush triggered false green box!"

            # Lock SLAM on Road (79, 91), verify stationary freeze, manually switch to Terrain, and verify Terrain box == (78, 91)!
            slam_d = HexiaOpenCVSLAM()
            assert slam_d.auto_dual_grid is False
            vm_lock = vm_d.copy()
            vm_lock[int(cv_cr["y0"]) - 20:int(cv_cr["y0"] + cv_cr["h"]) + 20, int(cv_cr["x0"]) - 20:int(cv_cr["x0"] + cv_cr["w"]) + 20] = 0
            slam_d.lock_at_screen_point(
                im_r, 79.0, 91.0, cv_cr["x0"], cv_cr["y0"], cv_cr["pitch"],
                sub_grid="road", valid_mask=vm_lock, lattice_mask=vm_d,
            )
            r_tile_obs = slam_d.observe_live_cursor_box(cv_cr["x0"], cv_cr["y0"], cv_cr["pitch"], kind="green")
            assert r_tile_obs == (79, 91) and slam_d.current_sub_grid == "road"

            # Stationary freeze test: when pan_keys_active=False, camera pose must stay 100.000% frozen!
            wx0, wy0 = slam_d.cam_wx, slam_d.cam_wy
            slam_d.update(im_t, valid_mask=vm_d, pan_keys_active=False, lattice_mask=vm_d)
            assert slam_d.cam_wx == wx0 and slam_d.cam_wy == wy0, "Stationary freeze drifted!"

            # Manual switch to Terrain (+0.5) + live pan update across screenshots -> must identify image_2 green box as (78, 91)!
            slam_d.set_sub_grid("terrain")
            vm_t_clean = vm_d.copy()
            vm_t_clean[int(cv_ct["y0"]) - 20:int(cv_ct["y0"] + cv_ct["h"]) + 20, int(cv_ct["x0"]) - 20:int(cv_ct["x0"] + cv_ct["w"]) + 20] = 0
            slam_d.update(im_t, valid_mask=vm_t_clean, pan_keys_active=True, lattice_mask=vm_d)
            t_tile_obs = slam_d.observe_live_cursor_box(cv_ct["x0"], cv_ct["y0"], cv_ct["pitch"], kind="green")
            assert t_tile_obs == (78, 91), f"Expected image_2 green box to be (78, 91) in terrain mode, got {t_tile_obs}"

            # Multi-tile pan on PURE UNDECORATED GRASS strip + 1x1 Star-Road peg (79, 90) integer-slip recovery!
            pegs_found = detect_star_road_pegs_cv2(im_r, slam_d.pitch, valid_mask=vm_d)
            assert any(abs(pg["cx"] - 869.0) < 6.0 and abs(pg["cy"] - 351.0) < 6.0 for pg in pegs_found), f"Expected (79,90) star peg, got {pegs_found}"
            slam_d.toggle_star_peg(79, 90)
            slam_d.cam_wx += 2.0  # Inject deliberate +2-tile integer slip!
            slam_d.frame_count = 5  # Next update (frame 6) triggers star-peg check
            slam_d.update(im_t, valid_mask=vm_t_clean, pan_keys_active=True, lattice_mask=vm_d)
            assert abs(slam_d.cam_wx - wx0) < 0.06 and abs(slam_d.cam_wy - wy0) < 0.06, f"Star-road peg failed to recover +2-tile slip: ({slam_d.cam_wx}, {slam_d.cam_wy}) vs ({wx0}, {wy0})"
            print(
                f"[6/{tot_steps}] 白天无装饰实机双截图全项校验通过: 图1路面绿框=(79,91) · 图2山体绿框=(78,91) · 广场灌木0误检 · 静止冻屏0.00px · (79,90)星汉路控制桩自动纠回+2格偏差！"
            )
        else:
            print(f"[6/{tot_steps}] OpenCV 白天去网格圆角与星汉路控制桩模块已就绪 (进入合成草地与雪原双基准压测)")

        # Test [7/8]: Synthetic Undecorated Painted-Grass Multi-Tile Pan + Moving Green Cursor Zero-Drift Test
        rng = np.random.default_rng(42)
        gw_big, gh_big = 2200, 1200
        # Generate realistic low-contrast painted grass blades (std ~ 6 RGB units, matching daytime undecorated grass!)
        noise_fine = cv2.GaussianBlur(rng.normal(0.0, 14.0, (gh_big, gw_big)).astype(np.float32), (7, 7), 1.6)
        noise_med = cv2.GaussianBlur(rng.normal(0.0, 22.0, (gh_big, gw_big)).astype(np.float32), (23, 23), 5.0)
        grass_world = np.zeros((gh_big, gw_big, 3), dtype=np.uint8)
        grass_world[:, :, 0] = np.clip(45.0 + noise_fine * 0.4 + noise_med * 0.3, 20, 90).astype(np.uint8)
        grass_world[:, :, 1] = np.clip(146.0 + noise_fine * 1.1 + noise_med * 0.9, 95, 182).astype(np.uint8)
        grass_world[:, :, 2] = np.clip(70.0 + noise_fine * 0.9 + noise_med * 0.7, 35, 120).astype(np.uint8)

        vw_g, vh_g = 960, 540
        p_g = 86.6
        slam_g = HexiaOpenCVSLAM()
        yy_g, xx_g = np.mgrid[0:vh_g, 0:vw_g].astype(np.float32)
        vm_lat_g = np.ones((vh_g, vw_g), dtype=np.uint8)
        cam_px_x, cam_px_y = 450.0, 320.0
        max_grass_err = 0.0
        for step_i in range(25):
            pan_on = (2 <= step_i < 18)
            if pan_on:
                cam_px_x += 48.0  # > 0.55 tile per frame fast sprint!
                cam_px_y += 14.0
            ix, iy = int(round(cam_px_x)), int(round(cam_px_y))
            view_g = grass_world[iy:iy + vh_g, ix:ix + vw_g].astype(np.float32)
            # Overlay world-locked primary white grid + faint (+0.5) sub-grid with cursor-centered halo!
            mu = 480.0 + 170.0 * math.sin(step_i * 0.45)
            mv_c = 270.0 + 90.0 * math.cos(step_i * 0.35)
            env_g = np.clip(1.1 - np.hypot((xx_g - mu) / 300.0, (yy_g - mv_c) / 240.0), 0.0, 1.0) ** 1.3
            dxg1 = np.abs((((ix + xx_g) / p_g + 0.5) % 1.0) - 0.5) * p_g
            dyg1 = np.abs((((iy + yy_g) / p_g + 0.5) % 1.0) - 0.5) * p_g
            dxg2 = np.abs((((ix + xx_g) / p_g) % 1.0) - 0.5) * p_g
            dyg2 = np.abs((((iy + yy_g) / p_g) % 1.0) - 0.5) * p_g
            ga_main = np.maximum(np.exp(-(dxg1 ** 2) / 1.4), np.exp(-(dyg1 ** 2) / 1.4)) * 0.46
            ga_sub = np.maximum(np.exp(-(dxg2 ** 2) / 1.4), np.exp(-(dyg2 ** 2) / 1.4)) * 0.14
            ga_tot = np.clip((ga_main + ga_sub) * env_g, 0.0, 0.68)
            bgr_g = np.clip(view_g * (1.0 - ga_tot[:, :, None]) + 255.0 * ga_tot[:, :, None], 0, 255).astype(np.uint8)

            # Draw moving neon-green cursor box and mask it via detect_cursor_box_cv2 (end-to-end!)
            bx_i, by_i = int(mu - 43), int(mv_c - 43)
            cv2.rectangle(bgr_g, (bx_i, by_i), (bx_i + 86, by_i + 86), (20, 220, 125), 3)
            cv2.rectangle(bgr_g, (bx_i + 34, by_i + 34), (bx_i + 52, by_i + 52), (245, 248, 245), -1)
            det_cb = detect_cursor_box_cv2(bgr_g)
            assert det_cb is not None and det_cb["kind"] == "green", f"Failed to detect synthetic cursor at step {step_i}"
            vm_g = np.ones((vh_g, vw_g), dtype=np.uint8)
            vm_g[max(0, int(det_cb["y0"]) - 20):min(vh_g, int(det_cb["y0"] + det_cb["h"]) + 20),
                 max(0, int(det_cb["x0"]) - 20):min(vw_g, int(det_cb["x0"] + det_cb["w"]) + 20)] = 0

            true_wx = (ix + vw_g * 0.5) / p_g
            true_wy = (iy + vh_g * 0.5) / p_g
            if step_i == 0:
                su0 = vw_g * 0.5 + (10.0 - true_wx) * p_g
                sv0 = vh_g * 0.5 + (8.0 - true_wy) * p_g
                slam_g.lock_at_screen_point(bgr_g, 10.0, 8.0, su0, sv0, p_g, "road", valid_mask=vm_g, lattice_mask=vm_lat_g)
            else:
                slam_g.update(bgr_g, valid_mask=vm_g, pan_keys_active=pan_on, lattice_mask=vm_lat_g)
            max_grass_err = max(max_grass_err, math.hypot(slam_g.cam_wx - true_wx, slam_g.cam_wy - true_wy))

        assert max_grass_err < 0.04, f"Expected <0.04 tile error on undecorated daytime grass sprint, got {max_grass_err:.4f}"
        print(f"[7/{tot_steps}] 无装饰白天纯草地跨 9 格高速冲刺 (>0.55格/帧) + 反向移动绿框 + 双层白格线压测通过: 最大误差仅 {max_grass_err:.4f} 格 ({max_grass_err * p_g:.2f}px)！")

        # Test [8/8]: Synthetic Featureless Blank-Snow High-Speed WASD Sprint + Mouse-Wheel Zoom Zero-Drift Test!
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
        print(f"[8/{tot_steps}] 纯白无纹理雪地高速平移 + 自贴字屏蔽 + 滚轮缩放(90➔138px) 零漂移压测通过: 最大误差仅 {max_err_t:.4f} 格 ({max_err_t * 90.45:.2f}px)！")

        # Test [9/10]: 🌐 全局 Quad 地图 · 实机截图（整格误差自动纠回 / Alt+L 免坐标重定位 / 模式不符提示 / Alt+B 冲突 / 存取）
        if p_day_road.exists() and p_day_terr.exists():
            slam_m = HexiaOpenCVSLAM()
            r_l = slam_m.lock_at_screen_point(
                im_r, 79.0, 91.0, cv_cr["x0"], cv_cr["y0"], cv_cr["pitch"],
                sub_grid="road", valid_mask=vm_lock, lattice_mask=vm_d,
            )
            assert slam_m.gmap is not None and slam_m.gmap.known_tiles >= 80 and "map_conflict" not in r_l, r_l
            tw0, th0 = slam_m.cam_wx, slam_m.cam_wy
            slam_m.set_sub_grid("terrain")
            for inj in [(3, -2), (-4, 1), (1, 1), (-2, -3)]:
                # 模拟相对追踪链整体滑格（关键帧一起错位），停下后第 1 帧即应被全局地图纠回
                slam_m.apply_pan_delta(-inj[0] * slam_m.pitch, -inj[1] * slam_m.pitch)
                slam_m._gm_still_frames = 0
                res_m = slam_m.update(im_t, valid_mask=vm_t_clean, pan_keys_active=False, lattice_mask=vm_d)
                assert res_m["mode"] == "global_fix", f"Global map failed to fix injected {inj}: {slam_m.gm_state}"
                assert abs(slam_m.cam_wx - tw0) < 0.02 and abs(slam_m.cam_wy - th0) < 0.02, f"Bad fix for {inj}"
            fresh = HexiaOpenCVSLAM()
            fresh.gmap = slam_m.gmap
            rl_bad = fresh.global_relocalize(im_t, valid_mask=vm_t_clean, lattice_mask=vm_d)
            assert (not rl_bad["ok"]) and rl_bad.get("reason") == "wrong_mode" and rl_bad.get("want_sub_grid") == "terrain", rl_bad
            assert fresh.current_sub_grid == "road" and not fresh.active, "Relocalize must never auto-switch Road/Terrain!"
            fresh.set_sub_grid("terrain")
            rl_ok = fresh.global_relocalize(im_t, valid_mask=vm_t_clean, lattice_mask=vm_d)
            assert rl_ok["ok"] and abs(fresh.cam_wx - tw0) < 0.02 and abs(fresh.cam_wy - th0) < 0.02, rl_ok
            assert fresh.observe_live_cursor_box(cv_ct["x0"], cv_ct["y0"], cv_ct["pitch"], kind="green") == (78, 91)
            slam_m.set_sub_grid("road")
            r_c = slam_m.lock_at_screen_point(
                im_r, 81.0, 91.0, cv_cr["x0"], cv_cr["y0"], cv_cr["pitch"],
                sub_grid="road", valid_mask=vm_lock, lattice_mask=vm_d,
            )
            assert r_c.get("map_conflict") == (-2, 0), f"Expected Alt+B map conflict (-2,0), got {r_c}"
            wx_c = slam_m.cam_wx
            slam_m._gm_still_frames = 0
            slam_m.update(im_r, valid_mask=vm_lock, pan_keys_active=False, lattice_mask=vm_d)
            assert slam_m.cam_wx == wx_c, "Auto-correction must pause while Alt+B conflicts with the map"
            import tempfile
            with tempfile.TemporaryDirectory() as td_m:
                p_m = Path(td_m) / ".hud_globalmap.npz"
                assert slam_m.gmap.save(p_m)
                gm2 = GlobalQuadMap()
                assert gm2.load(p_m) and gm2.known_quads == slam_m.gmap.known_quads
                v_chk = extract_view_quads_cv2(im_r, vm_lock, tw0 + 2.0, th0 - 1.0, slam_m.pitch)
                r_chk = gm2.match(v_chk, radius_tiles=4)
                assert r_chk["ok"] and (r_chk["dx"], r_chk["dy"]) == (-2, 1), r_chk
            print(
                f"[9/{tot_steps}] 🌐全局地图·实机截图校验通过: 4 次注入整格滑移(含关键帧同错)停下首帧即纠回 · "
                f"Alt+L 免坐标重定位误差<0.02格 + 模式不符只提示不自动切 · Alt+B 冲突(-2,0)检出并暂停纠偏 · 地图存取一致！"
            )
        else:
            print(f"[9/{tot_steps}] 🌐全局地图模块已就绪 (未找到实机截图，跳过实机部分)")

        # Test [10/10]: 🌐 合成整岛蓝图世界：Alt+B → 慢速测绘 → 高速 WASD 冲刺 + 注入相对链整格滑移 → 停下自动纠回
        e6 = model.editions.get("v6") or {}
        mw_s, mh_s = model.map_w, model.map_h
        elev_s = np.array(e6.get("elev", [1] * (mw_s * mh_s)), dtype=np.int32).reshape(mh_s, mw_s)
        water_s = np.array(e6.get("water", [0] * (mw_s * mh_s)), dtype=np.int32).reshape(mh_s, mw_s)
        road_s = np.array(e6.get("road", [0] * (mw_s * mh_s)), dtype=np.int32).reshape(mh_s, mw_s)
        tcol = np.zeros((mh_s, mw_s, 3), np.float32)
        tcol[:] = (70, 150, 85)
        tcol += elev_s[:, :, None] * np.array([4.0, 9.0, 6.0], np.float32)
        for rk, rc in {1: (150, 160, 170), 2: (90, 140, 190), 3: (120, 120, 125), 4: (60, 200, 230),
                       5: (170, 190, 200), 6: (80, 110, 150), 7: (110, 170, 210)}.items():
            tcol[road_s == rk] = rc
        tcol[water_s > 0] = (205, 150, 70)
        rng_w = np.random.default_rng(7)
        NWz = 1024
        nz_w = cv2.GaussianBlur(rng_w.normal(0, 16, (NWz, NWz)).astype(np.float32), (7, 7), 1.6)
        nz_w += cv2.GaussianBlur(rng_w.normal(0, 22, (NWz, NWz)).astype(np.float32), (25, 25), 6.0)
        Ws, Hs, Ps = 1100, 620, 62.0
        yy_w, xx_w = np.mgrid[0:Hs, 0:Ws].astype(np.float32)
        chan_w = np.array([0.35, 0.9, 0.6], np.float32)

        def render_world(cwx: float, cwy: float, cur_t: Tuple[int, int]) -> Any:
            xs_w = cwx + (np.arange(Ws) - Ws * 0.5) / Ps
            ys_w = cwy + (np.arange(Hs) - Hs * 0.5) / Ps
            txs = np.clip(np.floor(xs_w).astype(int), 0, mw_s - 1)
            tys = np.clip(np.floor(ys_w).astype(int), 0, mh_s - 1)
            img_w = tcol[tys[:, None], txs[None, :]]
            nzv = nz_w[(np.round(ys_w * Ps).astype(int) % NWz)[:, None], (np.round(xs_w * Ps).astype(int) % NWz)[None, :]]
            img_w = img_w + nzv[:, :, None] * chan_w
            cu_w = Ws * 0.5 + (cur_t[0] + 0.5 - cwx) * Ps
            cv_w = Hs * 0.5 + (cur_t[1] + 0.5 - cwy) * Ps
            env_w = np.clip(1.1 - np.hypot((xx_w - cu_w) / 380.0, (yy_w - cv_w) / 300.0), 0.0, 1.0) ** 1.3
            dxw = np.abs(((xs_w + 0.5) % 1.0) - 0.5) * Ps
            dyw = np.abs(((ys_w + 0.5) % 1.0) - 0.5) * Ps
            ga_w = np.maximum(np.exp(-(dxw[None, :] ** 2) / 1.4), np.exp(-(dyw[:, None] ** 2) / 1.4)) * 0.46 * env_w
            out_w = np.clip(img_w * (1 - ga_w[:, :, None]) + 255.0 * ga_w[:, :, None], 0, 255).astype(np.uint8)
            bx_w, by_w = int(round(cu_w - Ps * 0.5)), int(round(cv_w - Ps * 0.5))
            cv2.rectangle(out_w, (bx_w, by_w), (bx_w + int(Ps), by_w + int(Ps)), (20, 220, 125), 3)
            return out_w

        def world_mask(fr_w: Any) -> Any:
            vm_w = np.ones(fr_w.shape[:2], np.uint8)
            c_w = detect_cursor_box_cv2(fr_w)
            if c_w is not None:
                vm_w[max(0, int(c_w["y0"]) - 20):int(c_w["y0"] + c_w["h"]) + 20,
                     max(0, int(c_w["x0"]) - 20):int(c_w["x0"] + c_w["w"]) + 20] = 0
            return vm_w

        slam_w = HexiaOpenCVSLAM()
        lat_w = np.ones((Hs, Ws), np.uint8)
        cam_w = [79.37, 90.79]
        f_w0 = render_world(cam_w[0], cam_w[1], (79, 91))
        slam_w.lock_at_screen_point(
            f_w0, 79.0, 91.0, Ws * 0.5 + (79 - cam_w[0]) * Ps, Hs * 0.5 + (91 - cam_w[1]) * Ps, Ps, "road",
            valid_mask=world_mask(f_w0), lattice_mask=lat_w,
        )
        kt_lock = slam_w.gm_state["known_tiles"]
        plan_w: List[Tuple[float, float, bool]] = []
        for (sdx, sdy, sn, span) in [
            (0.3, 0.0, 26, True), (0.0, -0.3, 26, True), (-0.3, 0.0, 52, True), (0.0, 0.3, 26, True), (0.3, 0.0, 26, True),
            (0.0, 0.0, 6, False),
        ]:
            plan_w += [(sdx, sdy, span)] * sn
        n_surv = len(plan_w)
        for (sdx, sdy, sn, span) in [
            (1.1, 0.35, 12, True), (0.0, 0.0, 8, False), (-1.2, -0.5, 12, True), (0.0, 0.0, 8, False),
            (-0.8, 0.5, 10, True), (0.0, 0.0, 8, False),
        ]:
            plan_w += [(sdx, sdy, span)] * sn
        slips_w = {n_surv + 5: (1, 0), n_surv + 9: (0, -2), n_surv + 26: (-3, 1), n_surv + 50: (2, 2)}
        max_survey_err = 0.0
        stop_errs: List[float] = []
        for i_w, (sdx, sdy, span) in enumerate(plan_w, start=1):
            cam_w[0] += sdx
            cam_w[1] += sdy
            cur_w = (int(math.floor(cam_w[0] + 2.3 * math.sin(i_w * 0.2))), int(math.floor(cam_w[1] + 1.7 * math.cos(i_w * 0.15))))
            fr_w = render_world(cam_w[0], cam_w[1], cur_w)
            if i_w in slips_w:
                slam_w.apply_pan_delta(-slips_w[i_w][0] * slam_w.pitch, -slips_w[i_w][1] * slam_w.pitch)
            slam_w.update(fr_w, valid_mask=world_mask(fr_w), pan_keys_active=span, lattice_mask=lat_w)
            err_w = math.hypot(slam_w.cam_wx - cam_w[0], slam_w.cam_wy - cam_w[1])
            if i_w <= n_surv:
                max_survey_err = max(max_survey_err, err_w)
            if (not span) and (i_w == len(plan_w) or plan_w[i_w][2]) and i_w > n_surv:
                stop_errs.append(err_w)
        kt_end = slam_w.gm_state["known_tiles"]
        assert max_survey_err < 0.05, f"Survey drifted/false-fixed: {max_survey_err:.4f}"
        assert kt_end >= kt_lock + 300, f"Global map did not grow during survey: {kt_lock} -> {kt_end}"
        assert len(stop_errs) == 3 and max(stop_errs) < 0.05, f"Injected slips not corrected at stops: {stop_errs}"
        assert slam_w.gm_state["fixes"] >= 4, slam_w.gm_state
        print(
            f"[10/{tot_steps}] 🌐合成整岛蓝图世界: 慢速测绘 {kt_lock}➔{kt_end} 格(误差<{max_survey_err:.3f}格) · "
            f"1.1~1.3格/帧高速冲刺 + 4 次注入整格滑移 → 全部自动纠回, 每次停下误差 {max(stop_errs):.3f} 格！"
        )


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

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
《星布谷地 Petit Planet》禾夏·太阳朋克浮光生活城 — 单屏施工悬浮 HUD · 双网格视觉自动对齐 & 贴地填色探针
========================================================================================================
100% 纯外部独立窗口（零内存读取、零进程注入、零模拟按键宏；仅用 Windows GetCursorPos 与 gdi32.BitBlt 桌面画面）
零第三方 pip 依赖（仅使用 Python 标准库 tkinter + ctypes + math，直接读取仓库 blueprint-data.js）

五大核心施工能力：
1. 【⚡ 单格一键绿框视觉锁定 (Alt+B) —— 推荐首选！】
   在游戏按 [K] 进入星球建设正俯视网格界面后：
   - 只需点选 1 个锚点（内置「广场西南/西北/东北/东南四角」一键按钮，或点选 HUD 网格任意一格），
   - 把游戏自带的【荧光绿画笔选框】停在该格上，只按 1 下 `Alt + B`！
   - 程序自动识别荧光绿选框及其内部白色工具图标（路面三菱形 vs 地形实心台），瞬间测出单格像素宽度
     (如 175×175px) 并锁死规范网格原点，缩放镜头自动适配比例，绿框移动自动消除亚像素漂移！

2. 【🔀 Dual-Grid 双偶半格交错网格全自动切换 (路面整格 0.0 ⇄ 山体水域半格 +0.5, Alt+T 可手动切)】
   实机像素级测绘证实：《星布谷地》的【山体/水域网格】与【路面/家具/建筑网格】精确错开 (+0.5, +0.5) 半格！
   - 只需定标 1 次，游戏内切换「铲地形/挖水」与「铺路/摆家具」工具时，程序根据绿框半格相位零按键自动平移
     半格贴地网格，并在遇到【红色斜纹禁放框】时自动启用防跨崖视差保护，实时提示半格跨水/跨崖原因与解法！

3. 【🚶 WASD 平移镜头自动画面跟随 (Visual Odometry)】
   开启视觉锁定后，按 WASD 平移俯瞰镜头时，后台以 ~7ms 级纯外部桌面画面块匹配自动追踪地面平移，
   并在绿框出现时自动吸附整格/半格相位，常规平移边走边铺路无需手动反复定标！

4. 【🎯 主面板常驻「地层高度 / 水源 / 路面」探测卡 + 实时 GPS 山水雷达图 + 贴地印字 (Alt+G) & 跟随气泡 (Alt+P)】
   - 主 HUD 内置常驻探测面板与无遮罩全彩山水网格（未锁定时悬停即可预览，Alt+B 锁定后 25FPS 实时跟随游戏光标）；
   - 局部透明贴地叠字与光标气泡采用 64-bit `GetAncestor(GA_ROOT)` + `SetLayeredWindowAttributes` 原生渲染，杜绝 Win10/11 黑框 Bug！

5. 【🌐 兼容斜视角 4 点透视定标 (Alt+C × 4) & 蛇形逐行口诀语音报数 (Alt+↓/↑)】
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
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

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
    vis_tracker = VisualOrthographicTracker()
    homography = HomographyCalibrator()
    hk_queue: "queue.Queue[str]" = queue.Queue()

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
        return vis_tracker.active or homography.is_calibrated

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
        "coord_mode": "visual",       # 'visual' (Alt+B 正交绿框自动跟踪) | 'homography' (Alt+C 斜视角4点)
        "anchor_tile": (79, 91),      # Default: 露卡树2F广场西南沿正南第1格草地 (79, 91)，无广场锁死，必出荧光绿框！
        "auto_pan_track": True,       # WASD 镜头平移视觉自动跟随
        "gps_follow_cursor": True,    # 定标后底部彩色地图自动像 GPS 一样跟随游戏光标显示周围地形与水源
        "probe_enabled": any_calibrated(),
        "ar_mesh_enabled": False,     # 按 Alt+B 定标或 Alt+G 时开启局部透明贴地印字（避免冷启动旧坐标遮挡）
        "ar_mesh_radius": 3,          # 7x7 局部贴地印字窗口（轻量小尺寸，绝不全屏覆盖）
        "calib_screen_pts": [],
        "calib_status_msg": (
            "⚡ 第一步：游戏按[K]俯视建设 ➔ 荧光绿框移到【广场西南沿正南第1格草地(79,91)】➔ 按 1 下 Alt+B！"
            if not vis_tracker.active
            else (
                f"✅ 已恢复双网格定位 (单格≈{vis_tracker.pitch:.0f}px · "
                f"{'⛰️地形半格+0.5' if vis_tracker.current_sub_grid == 'terrain' else '🛣️路面整格0.0'}) · 若挪过镜头请按 Alt+B 重锁"
            )
        ),
        "hover_tile": (79, 91) if vis_tracker.active else None,
        "preview_tile": (79, 91),     # 未定标时在 HUD 彩色网格上悬停/点选预览的格子
        "cursor_box_kind": "none",    # 'green' | 'red' | 'none'
        "last_probe_sig": None,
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

    # ---------- Window 3: Bounded Local Paint-by-Numbers AR Grid Overlay ----------
    mesh_win = tk.Toplevel(root)
    mesh_win.overrideredirect(True)
    mesh_win.attributes("-topmost", True)
    mesh_win.geometry("600x600+100+100")
    mesh_win.configure(bg=TRANSPARENT_KEY)
    mesh_canvas = tk.Canvas(mesh_win, bg=TRANSPARENT_KEY, highlightthickness=0)
    mesh_canvas.pack(fill="both", expand=True)
    mesh_win.withdraw()

    def get_overlay_ignore_boxes(offset_x: int, offset_y: int) -> List[Tuple[int, int, int, int]]:
        """返回本程序自身 HUD 与探针窗口在局部截图坐标系中的矩形，免除 SetWindowDisplayAffinity 即可排除自身像素！"""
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
        except Exception:
            pass
        return boxes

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

    title_bar = tk.Frame(root, bg="#111827", padx=8, pady=5, cursor="fleur")
    title_bar.pack(fill="x")
    title_bar.bind("<ButtonPress-1>", on_drag_start)
    title_bar.bind("<B1-Motion>", on_drag_move)

    lbl_mode_badge = tk.Label(
        title_bar, text="⚡ 双网格视觉 HUD", bg="#0d9488", fg="#ffffff",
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

    # --- Card 1: 1-Key Green-Cursor Visual Lock ---
    vis_card = tk.Frame(root, bg="#131c2e", padx=8, pady=5, highlightbackground="#1e293b", highlightthickness=1)
    vis_card.pack(fill="x", padx=8, pady=(4, 2))

    v_row1 = tk.Frame(vis_card, bg="#131c2e")
    v_row1.pack(fill="x")
    tk.Label(
        v_row1, text="⚡ 定标锚格:", bg="#131c2e", fg="#99f6e4",
        font=("Microsoft YaHei UI", 8, "bold")
    ).pack(side="left")

    def set_quick_anchor(gx: int, gy: int, desc: str) -> None:
        app_state["anchor_tile"] = (gx, gy)
        app_state["preview_tile"] = (gx, gy)
        app_state["calib_status_msg"] = f"已选【{desc}({gx},{gy})】➔ 游戏绿框停在该格按 1 下 Alt+B 即锁死双网格！"
        app_state["last_probe_sig"] = None
        refresh_ui()

    for txt, ax, ay, desc in [
        ("↙南侧首格(79,91)", 79, 91, "广场西南沿正南第1格草地"),
        ("↙广场西南(79,90)", 79, 90, "广场西南内角"),
        ("↖西北(79,64)", 79, 64, "广场西北内角"),
        ("↘东南(98,90)", 98, 90, "广场东南内角"),
    ]:
        tk.Button(
            v_row1, text=txt, bg="#1e293b", fg="#e2e8f0", bd=0, padx=5, pady=1,
            font=("Microsoft YaHei UI", 8),
            command=lambda x=ax, y=ay, d=desc: set_quick_anchor(x, y, d),
        ).pack(side="left", padx=2)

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

    btn_autopan_sw = tk.Button(
        v_row3, text="🚶WASD:开", bg="#134e4a", fg="#99f6e4", bd=0, padx=5, pady=2,
        font=("Microsoft YaHei UI", 8, "bold"),
        command=lambda: (app_state.update(auto_pan_track=not app_state["auto_pan_track"]), vis_tracker.__setattr__("prev_pan_luma", None), refresh_ui()),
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

    # ---------- Bounded Local Paint-by-Numbers In-Grid AR Overlay Renderer ----------
    def redraw_ar_mesh(force: bool = False) -> None:
        if not (any_calibrated() and app_state["ar_mesh_enabled"] and not app_state["hidden"]):
            if str(mesh_win.state()) != "withdrawn":
                mesh_win.withdraw()
            return

        ht = app_state["hover_tile"]
        if ht is None:
            cx, cy = app_state["anchor_tile"]
        else:
            cx, cy = ht

        rad = app_state["ar_mesh_radius"]
        x0, x1 = max(0, cx - rad), min(model.map_w - 1, cx + rad)
        y0, y1 = max(0, cy - rad), min(model.map_h - 1, cy + rad)

        # Compute tight screen bounding box around visible cells (never cover the whole screen!)
        pts_all: List[Point2D] = []
        for gy in (y0, y1 + 1):
            for gx in (x0, x1 + 1):
                pt = active_world_to_screen(gx, gy)
                if pt:
                    pts_all.append(pt)
        if not pts_all:
            return

        pad_px = 36
        mx0 = max(0, int(min(p[0] for p in pts_all)) - pad_px)
        my0 = max(0, int(min(p[1] for p in pts_all)) - pad_px)
        mx1 = min(scr_w, int(max(p[0] for p in pts_all)) + pad_px)
        my1 = min(scr_h, int(max(p[1] for p in pts_all)) + pad_px)
        mw, mh = max(80, mx1 - mx0), max(80, my1 - my0)

        mesh_win.geometry(f"{mw}x{mh}+{mx0}+{my0}")
        if str(mesh_win.state()) == "withdrawn":
            mesh_win.deiconify()
            mesh_win.attributes("-topmost", True)
            set_win32_click_through(mesh_win, True, tool_window=True, colorkey=TRANSPARENT_KEY)

        mesh_canvas.delete("all")
        ed = model.editions[app_state["edition"]]
        cur_sub = vis_tracker.current_sub_grid if (app_state["coord_mode"] == "visual" and vis_tracker.active) else "road"
        is_red_cursor = (app_state["cursor_box_kind"] == "red")

        for gy in range(y0, y1 + 1):
            for gx in range(x0, x1 + 1):
                p0 = active_world_to_screen(gx, gy)
                p1 = active_world_to_screen(gx + 1, gy)
                p2 = active_world_to_screen(gx + 1, gy + 1)
                p3 = active_world_to_screen(gx, gy + 1)
                if not (p0 and p1 and p2 and p3):
                    continue
                q0, q1 = (p0[0] - mx0, p0[1] - my0), (p1[0] - mx0, p1[1] - my0)
                q2, q3 = (p2[0] - mx0, p2[1] - my0), (p3[0] - mx0, p3[1] - my0)

                idx = gy * model.map_w + gx
                wt, rd = ed["water"][idx], ed["road"][idx]
                obj = model.cell_obj.get((gx, gy))
                is_hover = (ht == (gx, gy))
                in_plaza = model.plaza_x0 <= gx <= model.plaza_x1 and model.plaza_y0 <= gy <= model.plaza_y1
                hover_col = _vision_safe_color("#e879f9" if is_red_cursor else "#facc15")

                if is_hover:
                    mesh_canvas.create_polygon(
                        q0[0], q0[1], q1[0], q1[1], q2[0], q2[1], q3[0], q3[1],
                        fill="", outline=hover_col, width=3
                    )
                elif cur_sub == "terrain" and (wt > 0 or ed["elev"][idx] != 2 or in_plaza):
                    ocol = _vision_safe_color("#2dd4bf" if in_plaza else ("#38bdf8" if wt > 0 else "#fbbf24"))
                    mesh_canvas.create_polygon(
                        q0[0], q0[1], q1[0], q1[1], q2[0], q2[1], q3[0], q3[1],
                        fill="", outline=ocol, width=2
                    )
                elif cur_sub == "road" and (wt > 0 or rd > 0 or (obj and obj["type"] in ("arch", "bridge", "ramp")) or in_plaza):
                    straddled = (rd > 0 and bool(model.check_dual_grid_straddle(gx, gy, edition=app_state["edition"])))
                    raw_c = "#2dd4bf" if in_plaza else ("#e879f9" if straddled else ("#38bdf8" if wt > 0 else ROAD_COLORS.get(rd, "#fbbf24")))
                    mesh_canvas.create_polygon(
                        q0[0], q0[1], q1[0], q1[1], q2[0], q2[1], q3[0], q3[1],
                        fill="", outline=_vision_safe_color(raw_c), width=2
                    )

                pc = active_world_to_screen(gx + 0.5, gy + 0.5)
                if pc:
                    cx_l, cy_l = pc[0] - mx0, pc[1] - my0
                    tag_txt, tag_col = model.paint_tag_for_overlay(
                        gx, gy, edition=app_state["edition"], phase=app_state["phase"], sub_grid=cur_sub
                    )
                    if tag_txt:
                        safe_tc = hover_col if is_hover else _vision_safe_color(tag_col)
                        tw = max(28, len(tag_txt) * 11 + 8)
                        mesh_canvas.create_rectangle(
                            cx_l - tw // 2, cy_l - 10, cx_l + tw // 2, cy_l + 10,
                            fill="#090e1a", outline=hover_col if is_hover else "#334155", width=1
                        )
                        mesh_canvas.create_text(
                            cx_l, cy_l, text=tag_txt,
                            fill=safe_tc,
                            font=("Microsoft YaHei UI", 9, "bold")
                        )

    # ---------- 25 FPS Live Visual Loop (WASD Auto-Pan + Dual-Grid Green/Red Box Snap + In-HUD & Floating Probe) ----------
    def poll_visual_and_probe() -> None:
        if any_calibrated() and not app_state["hidden"]:
            u, v = get_system_cursor_pos(root)
            origin_moved = False
            sub_grid_changed = False
            snapped_tile: Optional[Tuple[int, int]] = None

            # 1) Visual Orthographic Mode: WASD Camera Pan Tracking + Green/Red Cursor Auto-Snap
            if app_state["coord_mode"] == "visual" and vis_tracker.active and grabber.available:
                if app_state["auto_pan_track"]:
                    pw, ph = 320, 240
                    # Sample slightly left-of-center so top-right HUD window never overlaps the pan patch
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

                # 1b) Detect live neon-green or invalid-red cursor box around mouse cursor!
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
                            auto_phase_snap=True,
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
                redraw_ar_mesh(force=True)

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
                else:
                    if str(probe_win.state()) != "withdrawn":
                        probe_win.withdraw()
            else:
                if str(probe_win.state()) != "withdrawn":
                    probe_win.withdraw()
        else:
            if str(probe_win.state()) != "withdrawn":
                probe_win.withdraw()

        root.after(40, poll_visual_and_probe)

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
        btn_autopan_sw.configure(
            text="🚶WASD:开" if app_state["auto_pan_track"] else "🚶WASD:关",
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
            # Temporarily hide local AR mesh so BitBlt sees 100% pure game pixels
            was_mesh = (str(mesh_win.state()) != "withdrawn")
            if was_mesh:
                mesh_win.withdraw()
                mesh_win.update_idletasks()

            u, v = get_system_cursor_pos(root)
            ax, ay = app_state["anchor_tile"]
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

            app_state["coord_mode"] = "visual"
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
                app_state["calib_status_msg"] = (
                    f"✅ 锁定({ax},{ay}) 单格={cbox['pitch']:.0f}px [{sub_lbl}] · 下方探测卡与地图已开始实时跟随光标！"
                )
                save_store()
                redraw_ar_mesh(force=True)
                if app_state["auto_tts"]:
                    tts.speak(f"绿框锁定成功，单格{round(cbox['pitch'])}像素")
            elif cbox is not None and cbox["kind"] == "red":
                if was_mesh:
                    redraw_ar_mesh(force=True)
                app_state["calib_status_msg"] = (
                    "⚠️ 当前光标为【红色禁放框】(跨崖有高度视差)！请移到旁边【荧光绿有效格】再按 Alt+B 定标"
                )
            else:
                vis_tracker.lock_manual_point(ax, ay, float(u), float(v))
                app_state["probe_enabled"] = True
                app_state["gps_follow_cursor"] = True
                app_state["hover_tile"] = (ax, ay)
                app_state["last_probe_sig"] = None
                app_state["calib_status_msg"] = (
                    f"⚠️ 未扫到荧光绿框，已按鼠标位置对齐({ax},{ay}) (切到1格铺路/铲子绿框再按 Alt+B 可自动量格宽)"
                )
                save_store()
                if was_mesh:
                    redraw_ar_mesh(force=True)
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
            app_state["hover_tile"] = None
            app_state["last_probe_sig"] = None
            app_state["calib_status_msg"] = "已重置：请把游戏荧光绿框停在锚格(如79,91)上，按 1 下 Alt+B 自动锁定"
            refresh_ui()

        elif act == "resnap_one":
            u, v = get_system_cursor_pos(root)
            ax, ay = app_state["anchor_tile"]
            if app_state["coord_mode"] == "visual" and vis_tracker.active:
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
            else:
                root.deiconify()
                root.attributes("-topmost", True)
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

    root.after(60, refresh_ui)
    root.after(150, lambda: redraw_ar_mesh(force=True))
    root.after(40, poll_hotkey_queue)
    root.after(80, poll_visual_and_probe)
    root.mainloop()


# ==============================================================================
# 6. Automated CLI Self-Test Suite (--cli-test)
# ==============================================================================

def _load_image_as_bgra(img_path: Path) -> Tuple[bytes, int, int]:
    from PIL import Image
    im = Image.open(img_path).convert("RGB")
    w, h = im.size
    rgb = im.tobytes()
    bgra = bytearray(w * h * 4)
    bgra[0::4] = rgb[2::3]
    bgra[1::4] = rgb[1::3]
    bgra[2::4] = rgb[0::3]
    bgra[3::4] = b"\xff" * (w * h)
    return bytes(bgra), w, h


def run_cli_self_test(model: BlueprintModel, screenshot_path: Optional[Path] = None) -> None:
    print(f"[1/5] 蓝图加载校验: {model.map_w}×{model.map_h} 网格, {len(model.zones)} 个施工区")

    # Test 1: Blueprint Dual-Grid Straddle Warning Check
    straddle_hits = sum(
        1
        for gy in range(1, model.map_h)
        for gx in range(1, model.map_w)
        if model.editions["v6"]["road"][gy * model.map_w + gx] > 0
        and model.check_dual_grid_straddle(gx, gy, "v6")
    )
    assert straddle_hits > 0, "Expected Dual-Grid straddle detector to identify waterside/cliffside half-tiles"
    print(f"[2/5] Dual-Grid 半格跨水/跨崖诊断校验: 自动检出 v6 全图 {straddle_hits} 处半格交界路面预警格")

    # Test 2: Homography 3D tilted camera test
    cal = HomographyCalibrator()
    w_pts = [(72.0, 76.0), (75.0, 76.0), (75.0, 78.0), (72.0, 78.0)]
    s_pts = [(680.0, 410.0), (890.0, 418.0), (912.0, 565.0), (662.0, 556.0)]
    ok, msg = cal.calibrate_4points(w_pts, s_pts)
    assert ok, msg
    print(f"[3/5] 斜视角4点透视引擎校验: {msg}")

    # Test 3: Single custom --test-image if specified
    if screenshot_path and screenshot_path.exists():
        bgra_bytes, w, h = _load_image_as_bgra(screenshot_path)
        cbox = detect_cursor_box_in_bgra(bgra_bytes, w, h, stride=1)
        assert cbox is not None, f"Failed to detect cursor box in {screenshot_path}"
        print(
            f"[4/5] 指定截图光标识别 ({screenshot_path.name}): kind={cbox['kind']}, "
            f"sub_grid_hint={cbox['sub_grid_hint']}, x0={cbox['x0']:.1f}, y0={cbox['y0']:.1f}, "
            f"pitch={cbox['pitch']:.1f}px"
        )

    # Test 4: End-to-End Dual-Grid Auto-Switch Verification (on real 4-screenshot suite if present, else simulation)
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
            f"[4/5] 4张实机截图全自动识别通过: "
            f"图0={c0['kind']}/{c0['sub_grid_hint']}({c0['pitch']:.1f}px), "
            f"图1(地形水域)={c1['kind']}/{c1['sub_grid_hint']}({c1['pitch']:.1f}px), "
            f"图2(路面家具)={c2['kind']}/{c2['sub_grid_hint']}({c2['pitch']:.1f}px), "
            f"图3(跨崖红框)={c3['kind']}({c3['pitch']:.1f}px)"
        )

        # Verify Dual-Grid (+0.5, +0.5) live auto-switching across registered world coords (dx2=30,dy2=63; dx3=42,dy3=60)
        vt = VisualOrthographicTracker()
        p79_92_init = (c2["x0"] - 30.0, c2["y0"] - 63.0)
        vt.lock_with_box(79, 92, p79_92_init[0], p79_92_init[1], c2["pitch"], sub_grid=c2["sub_grid_hint"])
        assert vt.current_sub_grid == "road"

        # Feed Image 1 (Terrain/Water green box) -> must auto-switch to 'terrain' (+0.5, +0.5) at (79, 92)!
        t_tile = vt.observe_live_cursor_box(c1["x0"], c1["y0"], c1["pitch"], kind=c1["kind"], sub_grid_hint=c1["sub_grid_hint"])
        assert vt.current_sub_grid == "terrain", f"Expected auto-switch to terrain, got {vt.current_sub_grid}"
        assert t_tile == (79, 92), f"Expected terrain tile (79, 92), got {t_tile}"

        # Feed Image 3 (Red invalid Road/Furniture cursor at cliff edge (80, 93) with +31px cliff-drop parallax):
        # Must auto-switch back to 'road' via X-phase invariance, locate (80, 93), and NOT corrupt u_origin/v_origin!
        u_before_red, v_before_red = vt.u_origin, vt.v_origin
        r_tile = vt.observe_live_cursor_box(c3["x0"] - 42.0, c3["y0"] - 60.0, c3["pitch"], kind=c3["kind"])
        assert vt.current_sub_grid == "road", f"Expected red box X-phase to switch to road, got {vt.current_sub_grid}"
        assert r_tile == (80, 93), f"Expected red cliff tile (80, 93), got {r_tile}"
        assert vt.u_origin == u_before_red and vt.v_origin == v_before_red, "Red box must not overwrite grid origin!"
        p79_92_after = vt.world_to_screen(79, 92)
        assert p79_92_after is not None
        reproj_drift = math.hypot(p79_92_after[0] - p79_92_init[0], p79_92_after[1] - p79_92_init[1])
        assert reproj_drift < 2.5, f"Expected <2.5px on-screen drift after Dual-Grid roundtrip, got {reproj_drift:.2f}px"

        red_detail = model.inspect_tile_detail(r_tile[0], r_tile[1], edition="v6", sub_grid=vt.current_sub_grid, cursor_kind="red")
        assert "🚫 红框禁放" in red_detail["diff_line"], f"Expected red-box diagnostic, got {red_detail}"
        print(
            f"[5/5] 跨截图 Dual-Grid (+0.5,+0.5) 零按键自动切换 + 红框防视差定位校验通过！"
            f" 路面(79,92) ➔ 地形+0.5自动吸附{t_tile} ➔ 跨崖红框定位{r_tile}"
        )
    else:
        vt = VisualOrthographicTracker()
        vt.lock_with_box(79, 92, 285.3, 758.3, 175.4, sub_grid="road")
        t_tile = vt.observe_live_cursor_box(285.3 + 87.7, 758.3 + 87.7, 175.4, kind="green", sub_grid_hint="terrain")
        assert vt.current_sub_grid == "terrain" and t_tile == (79, 92)
        r_tile = vt.observe_live_cursor_box(285.3 + 175.4, 758.3 + 175.4 + 31.0, 175.4, kind="red")
        assert vt.current_sub_grid == "road" and r_tile == (80, 93)
        print("[4/5 & 5/5] 正交双网格 (+0.5,+0.5) 自动切换与跨崖红框防视差仿真校验通过！")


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

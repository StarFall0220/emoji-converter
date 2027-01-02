#!/usr/bin/env python3
"""表情转换 — desktop panel for convert_to_gif."""

from __future__ import annotations

import json
import os
import queue
import string
import subprocess
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Callable, Optional

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk
except ImportError:
    sys.stderr.write("缺少 Pillow，请先运行：python -m pip install Pillow\n")
    raise SystemExit(1)

import convert_to_gif as converter


BG = "#F1F5FB"
CARD = "#FFFFFF"
BORDER = "#E2E9F3"
TEXT = "#14213D"
MUTED = "#61728A"
SUBTLE = "#94A3B8"
ACCENT = "#3B5BDB"
ACCENT_2 = "#5B7CFA"
ACCENT_SOFT = "#EEF3FF"
SUCCESS = "#0F766E"
SUCCESS_BG = "#E5F7F3"
WARN = "#B45309"
WARN_BG = "#FFF4E5"
DANGER = "#BE123C"
DANGER_BG = "#FDECEF"
TRACK = "#E7EDF7"
SURFACE_SOFT = "#F6F9FE"
SURFACE_HOVER = "#F1F5FF"

APP_TITLE = "表情转换"
DEFAULT_WIDTH = 1120
DEFAULT_HEIGHT = 640
MAX_LOG_LINES = 320
MAX_CACHE_ROWS = 4
UI_SCALE = 1.0


def px(value: float) -> int:
    """Scale a 96-DPI logical pixel value to the current display."""
    return max(1, int(round(value * UI_SCALE)))


def _enable_dpi_awareness() -> None:
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass
EXTRA_SEARCH_TARGETS = {
    "personal_emoji": ("qq_personal", "QQ NT 收藏"),
    "baseemojisyastems": ("qq_system", "QQ NT 系统表情"),
    "customemotion": ("wechat", "微信 3.x 收藏"),
}
EXTRA_SEARCH_SKIP_DIRS = {
    "$recycle.bin",
    "system volume information",
    "windows",
    "program files",
    "program files (x86)",
    "programdata",
    "node_modules",
    ".git",
    "appdata",
    "$windows.~bt",
    "$windows.~ws",
    "windowsapps",
    "steamapps",
    "recovery",
    "config.msi",
}


@dataclass
class CacheSource:
    kind: str
    label: str
    path: Optional[Path] = None
    subtitle: str = ""
    is_placeholder: bool = False


def _documents_directories() -> list[Path]:
    dirs: list[Path] = []
    try:
        import winreg  # type: ignore

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "Personal")
            expanded = os.path.expandvars(str(value))
            dirs.append(Path(expanded))
    except Exception:
        pass
    home = Path.home()
    dirs.extend([home / "Documents", home])
    unique: list[Path] = []
    seen: set[str] = set()
    for d in dirs:
        try:
            resolved = d.resolve()
        except OSError:
            continue
        key = str(resolved).casefold()
        if key not in seen and resolved.is_dir():
            seen.add(key)
            unique.append(resolved)
    return unique


def _qq_config_roots() -> list[Path]:
    """Read QQ's UserDataInfo.ini for a custom UserDataSavePath."""
    public_dir = Path(os.environ.get("PUBLIC") or r"C:\Users\Public")
    candidates = [
        public_dir / "Documents" / "Tencent" / "QQ" / "UserDataInfo.ini",
    ]
    roots: list[Path] = []
    for ini in candidates:
        try:
            if not ini.is_file():
                continue
            raw = ini.read_bytes()
        except OSError:
            continue
        text: Optional[str] = None
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            try:
                text = raw.decode("utf-16")
            except UnicodeDecodeError:
                text = None
        if text is None:
            for encoding in ("utf-8-sig", "gb18030"):
                try:
                    text = raw.decode(encoding)
                    break
                except UnicodeDecodeError:
                    continue
        if not text:
            continue
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith(("#", ";")) or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip().casefold() != "userdatasavepath":
                continue
            value = os.path.expandvars(value.strip().strip('"'))
            if not value:
                continue
            root = Path(value)
            try:
                if root.is_dir():
                    resolved = root.resolve()
                    if resolved not in roots:
                        roots.append(resolved)
            except OSError:
                continue
    return roots


def detect_cache_sources() -> list[CacheSource]:
    """Find local WeChat 3.x / QQ NT cache directories (read-only)."""
    home = Path.home()
    docs = _documents_directories()
    sources: list[CacheSource] = []
    seen: set[str] = set()

    def add(kind: str, label: str, path: Path) -> None:
        try:
            resolved = path.resolve()
        except OSError:
            return
        key = str(resolved).casefold()
        if key in seen:
            return
        seen.add(key)
        sources.append(CacheSource(kind, label, resolved, str(resolved)))

    wechat_roots = [d / "WeChat Files" for d in docs] + [home / "WeChat Files"]
    seen_roots: set[str] = set()
    for root in wechat_roots:
        try:
            root_resolved = root.resolve()
        except OSError:
            continue
        root_key = str(root_resolved).casefold()
        if root_key in seen_roots or not root_resolved.is_dir():
            continue
        seen_roots.add(root_key)
        try:
            accounts = sorted(root_resolved.iterdir(), key=lambda p: p.name.casefold())
        except OSError:
            continue
        for account in accounts:
            if account.is_dir():
                custom = account / "FileStorage" / "CustomEmotion"
                if custom.is_dir():
                    add("wechat", f"微信 3.x 收藏 · {account.name}", custom)

    qq_roots = _qq_config_roots() + [d / "Tencent Files" for d in docs] + [home / "Tencent Files"]
    seen_qq_roots: set[str] = set()
    for root in qq_roots:
        try:
            root_resolved = root.resolve()
        except OSError:
            continue
        root_key = str(root_resolved).casefold()
        if root_key in seen_qq_roots or not root_resolved.is_dir():
            continue
        seen_qq_roots.add(root_key)
        accounts: list[Path] = []
        try:
            accounts = sorted(
                (p for p in root_resolved.iterdir() if p.is_dir()),
                key=lambda p: p.name.casefold(),
            )
        except OSError:
            continue
        if (
            root_resolved.name.casefold() != "tencent files"
            and (root_resolved / "nt_qq" / "nt_data" / "Emoji").is_dir()
        ):
            accounts.insert(0, root_resolved)
        for account in accounts:
            if not account.is_dir():
                continue
            emoji = account / "nt_qq" / "nt_data" / "Emoji"
            personal = emoji / "personal_emoji"
            if personal.is_dir():
                add("qq_personal", f"QQ NT 收藏 · {account.name}", personal)
            system = emoji / "BaseEmojiSyastems"
            if system.is_dir():
                add("qq_system", f"QQ NT 系统表情 · {account.name}", system)

    order = {"wechat": 0, "qq_personal": 1, "qq_system": 2}
    sources.sort(key=lambda s: (order.get(s.kind, 9), s.label.casefold()))
    return sources


def has_wechat4_cache() -> bool:
    """Detect WeChat 4.x data directory (informational only, not supported)."""
    home = Path.home()
    candidates = [home / "xwechat_files"] + [d / "xwechat_files" for d in _documents_directories()]
    for path in candidates:
        try:
            if path.is_dir():
                return True
        except OSError:
            continue
    return False


def _extra_cache_label(path: Path, kind: str) -> str:
    prefix = {
        "wechat": "微信 3.x 收藏",
        "qq_personal": "QQ NT 收藏",
        "qq_system": "QQ NT 系统表情",
    }.get(kind, "表情缓存")
    anchor = "WeChat Files" if kind == "wechat" else "Tencent Files"
    account = ""
    parts = path.parts
    for i, part in enumerate(parts):
        if part.casefold() == anchor.casefold() and i + 1 < len(parts):
            account = parts[i + 1]
            break
    if account:
        return f"{prefix} · {account}"
    return f"{prefix} · 其他磁盘"


def search_other_drives_for_caches(max_depth: int = 7) -> list[CacheSource]:
    """Search non-system fixed drives for known cache folder names.

    Runs in a background thread from the GUI. Only directory names are walked,
    system/very large non-cache trees are pruned, and non-fixed drives (network,
    removable, CD-ROM) are ignored.
    """
    sources: list[CacheSource] = []
    seen: set[str] = set()
    system_drive = os.environ.get("SystemDrive", "C:").upper()
    try:
        import ctypes
        have_ctypes = True
    except Exception:
        have_ctypes = False

    for letter in string.ascii_uppercase:
        root_text = f"{letter}:\\"
        if not os.path.isdir(root_text):
            continue
        if f"{letter}:".upper() == system_drive:
            continue
        if have_ctypes:
            try:
                func = ctypes.windll.kernel32.GetDriveTypeW
                func.argtypes = [ctypes.c_wchar_p]
                func.restype = ctypes.c_uint
                if func(root_text) != 3:
                    continue
            except Exception:
                pass
        for dirpath, dirs, _files in os.walk(root_text, topdown=True, onerror=lambda _e: None):
            depth = len(Path(dirpath).relative_to(root_text).parts)
            kept: list[str] = []
            for name in dirs:
                key = name.casefold()
                full = Path(dirpath) / name
                target = EXTRA_SEARCH_TARGETS.get(key)
                if target:
                    try:
                        resolved = full.resolve()
                    except OSError:
                        continue
                    dedupe = str(resolved).casefold()
                    if dedupe not in seen:
                        seen.add(dedupe)
                        kind, _prefix = target
                        sources.append(
                            CacheSource(
                                kind,
                                _extra_cache_label(resolved, kind),
                                resolved,
                                str(resolved),
                            )
                        )
                    continue
                if key in EXTRA_SEARCH_SKIP_DIRS or key.startswith("."):
                    continue
                if depth >= max_depth:
                    continue
                kept.append(name)
            dirs[:] = kept
    return sources


def _app_directory() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def default_gui_output_path(input_path: Path) -> Path:
    """Use a writable output folder next to the program (never the cache)."""
    return _app_directory() / "output"


def output_dir_is_writable(directory: Path) -> tuple[bool, str]:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        fd, probe = converter._create_temp_file(directory, prefix=".write_check_", suffix="")
        os.close(fd)
        probe.unlink(missing_ok=True)
        return True, ""
    except OSError as exc:
        return False, str(exc)


def _font_family(root: tk.Misc) -> str:
    families = set(tkfont.families(root))
    for name in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", "Segoe UI"):
        if name in families:
            return name
    return "TkDefaultFont"


def _pil_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    names = (
        ("msyhbd.ttc", "seguisb.ttf", "arialbd.ttf")
        if bold
        else ("msyh.ttc", "segoeui.ttf", "arial.ttf")
    )
    for name in names:
        path = Path("C:/Windows/Fonts") / name
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    value = color.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))


def _gradient_image(width: int, height: int, c1: str, c2: str) -> Image.Image:
    rgb1, rgb2 = _hex_to_rgb(c1), _hex_to_rgb(c2)
    image = Image.new("RGB", (max(1, width), max(1, height)))
    draw = ImageDraw.Draw(image)
    for x in range(max(1, width)):
        t = x / max(1, width - 1)
        draw.line([(x, 0), (x, height)], fill=_lerp_color(rgb1, rgb2, t))
    return image


def _rounded_mask(width: int, height: int, radius: int) -> Image.Image:
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=radius, fill=255)
    return mask


def _center_text(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], text: str, font, fill: str) -> None:
    left, top, right, bottom = box
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    x = left + (right - left - text_w) / 2 - bbox[0]
    y = top + (bottom - top - text_h) / 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=fill)


def make_app_icon(size: int = 56) -> Image.Image:
    resource = Path(getattr(sys, "_MEIPASS", "")) / "app_icon.png"
    if not resource.is_file():
        resource = Path(__file__).resolve().parent / "app_icon.png"
    if resource.is_file():
        try:
            with Image.open(resource) as source:
                return source.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
        except OSError:
            pass
    scale = 4
    W = size * scale
    canvas = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    grad = _gradient_image(W, W, "#7D9BFF", "#3554D8").convert("RGBA")
    mask = _rounded_mask(W, W, int(W * 0.27))
    canvas.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(canvas)
    inset = int(W * 0.20)
    draw.rounded_rectangle(
        (inset, inset, W - inset, W - inset),
        radius=int(W * 0.14),
        outline=(255, 255, 255, 240),
        width=max(2, int(W * 0.035)),
    )
    font = _pil_font(int(W * 0.30), bold=True)
    _center_text(draw, (inset, inset, W - inset, W - inset), "GIF", font, "#FFFFFF")
    sx, sy, r = int(W * 0.83), int(W * 0.17), int(W * 0.07)
    draw.polygon([(sx, sy - r), (sx + r * 0.25, sy - r * 0.25), (sx + r, sy),
                  (sx + r * 0.25, sy + r * 0.25), (sx, sy + r),
                  (sx - r * 0.25, sy + r * 0.25), (sx - r, sy),
                  (sx - r * 0.25, sy - r * 0.25)], fill=(255, 255, 255, 230))
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


def _draw_line_icon(
    draw: ImageDraw.ImageDraw, kind: str, cx: float, cy: float, size: float, color: str
) -> None:
    """Draw consistent crisp line icons at supersampled coordinates."""
    s = size
    w = max(2, int(round(s * 0.10)))
    if kind == "play":
        r = s * 0.34
        draw.polygon([(cx - r * 0.55, cy - r), (cx - r * 0.55, cy + r), (cx + r, cy)], fill=color)
        return
    if kind == "folder":
        draw.rounded_rectangle(
            (cx - s * 0.42, cy - s * 0.24, cx + s * 0.42, cy + s * 0.36),
            radius=s * 0.10, outline=color, width=w,
        )
        draw.line(
            [(cx - s * 0.42, cy - s * 0.06), (cx - s * 0.12, cy - s * 0.06),
             (cx - s * 0.02, cy - s * 0.24), (cx + s * 0.10, cy - s * 0.24)],
            fill=color, width=w, joint="curve",
        )
        return
    if kind == "refresh":
        draw.arc((cx - s * 0.36, cy - s * 0.36, cx + s * 0.36, cy + s * 0.36),
                 start=35, end=315, fill=color, width=w)
        ax, ay = cx + s * 0.28, cy - s * 0.26
        draw.polygon([(ax - s * 0.06, ay + s * 0.26), (ax + s * 0.22, ay + s * 0.06),
                      (ax - s * 0.02, ay - s * 0.18)], fill=color)
        return
    if kind == "settings":
        draw.ellipse((cx - s * 0.15, cy - s * 0.15, cx + s * 0.15, cy + s * 0.15),
                     outline=color, width=w)
        import math
        for i in range(8):
            ang = i * math.pi / 4
            x1 = cx + math.cos(ang) * s * 0.25
            y1 = cy + math.sin(ang) * s * 0.25
            x2 = cx + math.cos(ang) * s * 0.40
            y2 = cy + math.sin(ang) * s * 0.40
            draw.line([(x1, y1), (x2, y2)], fill=color, width=w)
        return
    if kind == "open":
        draw.rounded_rectangle(
            (cx - s * 0.37, cy - s * 0.02, cx + s * 0.18, cy + s * 0.36),
            radius=s * 0.08, outline=color, width=w,
        )
        draw.line([(cx + s * 0.02, cy - s * 0.10), (cx + s * 0.36, cy - s * 0.36)],
                  fill=color, width=w)
        draw.line([(cx + s * 0.16, cy - s * 0.36), (cx + s * 0.36, cy - s * 0.36),
                   (cx + s * 0.36, cy - s * 0.16)], fill=color, width=w)
        return
    if kind == "preview":
        draw.rounded_rectangle(
            (cx - s * 0.40, cy - s * 0.32, cx + s * 0.40, cy + s * 0.32),
            radius=s * 0.09, outline=color, width=w,
        )
        draw.ellipse((cx - s * 0.24, cy - s * 0.20, cx - s * 0.10, cy - s * 0.06), fill=color)
        draw.line([(cx - s * 0.28, cy + s * 0.22), (cx - s * 0.05, cy - s * 0.02),
                   (cx + s * 0.08, cy + s * 0.10), (cx + s * 0.20, cy - s * 0.02),
                   (cx + s * 0.32, cy + s * 0.22)], fill=color, width=w, joint="curve")
        return
    if kind == "report":
        draw.rounded_rectangle(
            (cx - s * 0.30, cy - s * 0.38, cx + s * 0.30, cy + s * 0.38),
            radius=s * 0.07, outline=color, width=w,
        )
        for yoff, xend in ((-0.16, 0.12), (0.0, 0.18), (0.16, 0.04)):
            draw.line([(cx - s * 0.14, cy + s * yoff), (cx + s * xend, cy + s * yoff)],
                      fill=color, width=w)
        return
    if kind == "log":
        for yoff in (-0.22, 0.0, 0.22):
            draw.line([(cx - s * 0.34, cy + s * yoff), (cx + s * 0.34, cy + s * yoff)],
                      fill=color, width=w)
        return
    if kind == "lock":
        draw.rounded_rectangle(
            (cx - s * 0.32, cy - s * 0.02, cx + s * 0.32, cy + s * 0.36),
            radius=s * 0.08, outline=color, width=w,
        )
        draw.arc((cx - s * 0.22, cy - s * 0.36, cx + s * 0.22, cy + s * 0.10),
                 start=180, end=360, fill=color, width=w)
        return


def make_sticker_art(size: int = 88) -> Image.Image:
    """A sharp indigo sticker illustration matching the new theme."""
    S = 4
    W = size * S
    canvas = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    glow = Image.new("RGBA", (W, W), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((W * 0.05, W * 0.18, W * 0.70, W * 0.82), fill=(124, 156, 255, 60))
    gd.ellipse((W * 0.34, W * 0.38, W * 0.98, W * 0.98), fill=(45, 212, 191, 45))
    glow = glow.filter(ImageFilter.GaussianBlur(W * 0.045))
    canvas.alpha_composite(glow)

    body_size = int(W * 0.68)
    body = Image.new("RGBA", (body_size, body_size), (0, 0, 0, 0))
    grad = _gradient_image(body_size, body_size, "#8EA2FF", "#3F5BE0").convert("RGBA")
    body.paste(grad, (0, 0), _rounded_mask(body_size, body_size, int(body_size * 0.26)))
    bd = ImageDraw.Draw(body)
    eye_y = int(body_size * 0.40)
    eye_r = int(body_size * 0.048)
    for cx in (int(body_size * 0.36), int(body_size * 0.64)):
        bd.ellipse((cx - eye_r, eye_y - eye_r * 1.35, cx + eye_r, eye_y + eye_r * 1.35), fill="#14213D")
    cheek_y = int(body_size * 0.56)
    for cx in (int(body_size * 0.27), int(body_size * 0.73)):
        bd.ellipse((cx - body_size * 0.075, cheek_y - body_size * 0.035,
                    cx + body_size * 0.075, cheek_y + body_size * 0.035), fill=(255, 255, 255, 95))
    bd.arc((body_size * 0.36, body_size * 0.46, body_size * 0.64, body_size * 0.72),
           start=15, end=165, fill="#FFFFFF", width=max(2, int(body_size * 0.035)))
    bd.arc((body_size * 0.12, body_size * 0.10, body_size * 0.58, body_size * 0.56),
           start=205, end=275, fill=(255, 255, 255, 150), width=max(2, int(body_size * 0.028)))
    body = body.rotate(-8, expand=True, resample=Image.Resampling.BICUBIC)
    bx = (W - body.width) // 2 + int(W * 0.01)
    by = (W - body.height) // 2 + int(W * 0.02)
    canvas.alpha_composite(body, (bx, by))

    d = ImageDraw.Draw(canvas)
    pill_w, pill_h = int(W * 0.31), int(W * 0.16)
    px, py = int(W * 0.59), int(W * 0.73)
    pill = _gradient_image(pill_w, pill_h, "#5EEAD4", "#2DD4BF").convert("RGBA")
    pill.putalpha(_rounded_mask(pill_w, pill_h, pill_h // 2))
    canvas.alpha_composite(pill, (px, py))
    font = _pil_font(int(pill_h * 0.56), bold=True)
    _center_text(d, (px, py, px + pill_w, py + pill_h), "GIF", font, "#0B3142")
    def star(cx: float, cy: float, radius: float, color):
        d.polygon([
            (cx, cy - radius), (cx + radius * 0.24, cy - radius * 0.24),
            (cx + radius, cy), (cx + radius * 0.24, cy + radius * 0.24),
            (cx, cy + radius), (cx - radius * 0.24, cy + radius * 0.24),
            (cx - radius, cy), (cx - radius * 0.24, cy - radius * 0.24),
        ], fill=color)
    star(W * 0.15, W * 0.20, W * 0.065, "#5B7CFA")
    star(W * 0.86, W * 0.34, W * 0.04, "#2DD4BF")
    d.ellipse((W * 0.74, W * 0.16, W * 0.78, W * 0.20), fill="#60A5FA")
    d.ellipse((W * 0.24, W * 0.80, W * 0.285, W * 0.845), fill="#2DD4BF")
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


class RoundedCard(tk.Canvas):
    def __init__(
        self,
        parent: tk.Misc,
        height: int,
        page_bg: str = BG,
        pad_x: int = 22,
        pad_top: int = 17,
        pad_bottom: int = 17,
        radius: int = 20,
        fill_color: str = CARD,
    ):
        height = px(height)
        pad_x = px(pad_x)
        pad_top = px(pad_top)
        pad_bottom = px(pad_bottom)
        radius = px(radius)
        super().__init__(
            parent,
            height=height,
            bg=page_bg,
            highlightthickness=0,
            bd=0,
            takefocus=0,
        )
        self._height = height
        self._pad_x = pad_x
        self._pad_top = pad_top
        self._pad_bottom = pad_bottom
        self._radius = radius
        self._fill = fill_color
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._bg_item: Optional[int] = None
        self._last_size: tuple[int, int] = (0, 0)
        self._render_job: Optional[str] = None
        self.body = tk.Frame(self, bg=fill_color)
        self._window = self.create_window(
            pad_x,
            pad_top,
            anchor="nw",
            window=self.body,
            width=max(10, 300 - pad_x * 2),
            height=max(10, height - pad_top - pad_bottom),
        )
        self.bind("<Configure>", self._on_configure)

    def _on_configure(self, event: tk.Event) -> None:
        width, height = max(event.width, 20), max(event.height, 20)
        x = self._pad_x
        y = self._pad_top
        self.coords(self._window, x, y)
        self.itemconfigure(
            self._window,
            width=max(10, width - x * 2),
            height=max(10, height - y - self._pad_bottom),
        )
        if (width, height) != self._last_size:
            self._last_size = (width, height)
            if self._render_job is not None:
                self.after_cancel(self._render_job)
            self._render_job = self.after(20, self._render)

    def _render(self) -> None:
        self._render_job = None
        width, height = self._last_size
        if width < 20 or height < 20:
            return
        scale = 2
        W, H = width * scale, height * scale
        r = self._radius * scale
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shadow)
        sd.rounded_rectangle(
            (px(2) * scale, px(5) * scale, (width - px(2)) * scale, (height - px(1)) * scale),
            radius=r,
            fill=(30, 50, 100, 16),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(px(5) * scale))
        image.alpha_composite(shadow)
        card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        cd = ImageDraw.Draw(card)
        cd.rounded_rectangle(
            (1 * scale, 1 * scale, (width - 3) * scale, (height - 4) * scale),
            radius=r,
            fill=_hex_to_rgb(self._fill) + (255,),
            outline=(226, 233, 243, 255),
            width=scale,
        )
        image.alpha_composite(card)
        final = image.resize((width, height), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(final)
        if self._bg_item is None:
            self._bg_item = self.create_image(0, 0, anchor="nw", image=self._photo)
            self.tag_lower(self._bg_item)
        else:
            self.itemconfigure(self._bg_item, image=self._photo)
            self.tag_lower(self._bg_item)


class PillButton(tk.Canvas):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Optional[Callable[[], None]] = None,
        width: int = 160,
        height: int = 44,
        style: str = "primary",
        font_size: int = 13,
        icon: Optional[str] = None,
        bg: Optional[str] = None,
        enabled: bool = True,
    ):
        width = px(width)
        height = px(height)
        font_size = font_size * UI_SCALE
        try:
            canvas_bg = bg or parent.cget("bg")
        except tk.TclError:
            canvas_bg = CARD
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=canvas_bg,
            highlightthickness=0,
            bd=0,
            takefocus=1,
        )
        self._text = text
        self._command = command
        self._style = style
        self._font_size = font_size
        self._icon = icon
        self._enabled = enabled
        self._hover = False
        self._pressed = False
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._image_item: Optional[int] = None
        self._last_size = (width, height)
        self._render(width, height)
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Return>", lambda _e: self._invoke())
        self.bind("<space>", lambda _e: self._invoke())

    def _on_configure(self, event: tk.Event) -> None:
        if event.width < 4 or event.height < 4:
            return
        if (event.width, event.height) != self._last_size:
            self._last_size = (event.width, event.height)
            self._render(event.width, event.height)

    def _render(self, width: int, height: int) -> None:
        scale = 2
        W, H = width * scale, height * scale
        radius = min(px(14), height // 3) * scale
        mask = _rounded_mask(W, H, radius)
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if self._style == "primary":
            if not self._enabled:
                c1, c2, fg = "#DCE6F7", "#D4DFF2", "#FFFFFF"
            elif self._pressed:
                c1, c2, fg = "#3554D8", "#2845B8", "#FFFFFF"
            elif self._hover:
                c1, c2, fg = "#6C8DFF", "#4C6AE6", "#FFFFFF"
            else:
                c1, c2, fg = "#5B7CFA", "#3B5BDB", "#FFFFFF"
            fill = _gradient_image(W, H, c1, c2).convert("RGBA")
            fill.putalpha(mask)
            image.alpha_composite(fill)
            font = _pil_font(max(10, int(self._font_size * scale)), bold=True)
        else:
            if not self._enabled:
                fill_color, outline, fg = "#F8FAFE", "#E7EDF7", "#AEB9CD"
            elif self._pressed:
                fill_color, outline, fg = "#E4ECFF", "#AFC0F4", ACCENT
            elif self._hover:
                fill_color, outline, fg = "#F1F5FF", "#C7D5F7", ACCENT
            elif self._style == "ghost":
                fill_color, outline, fg = "#F6F9FE", "#E9EFF8", ACCENT
            else:
                fill_color, outline, fg = "#FFFFFF", "#DCE4F1", ACCENT
            draw_tmp = ImageDraw.Draw(image)
            draw_tmp.rounded_rectangle(
                (1 * scale, 1 * scale, (width - 2) * scale, (height - 2) * scale),
                radius=radius, fill=fill_color, outline=outline, width=scale,
            )
            font = _pil_font(max(9, int(self._font_size * scale)), bold=False)
        draw = ImageDraw.Draw(image)
        text_w = draw.textlength(self._text, font=font)
        icon_px = (self._font_size * 1.15 * scale) if self._icon else 0.0
        gap = (self._font_size * 0.42 * scale) if self._icon else 0.0
        total_w = text_w + icon_px + gap
        start_x = (W - total_w) / 2
        if self._icon:
            _draw_line_icon(draw, self._icon, start_x + icon_px / 2, H / 2, icon_px * 0.82, fg)
        bbox = draw.textbbox((0, 0), self._text, font=font)
        ty = (H - (bbox[3] - bbox[1])) / 2 - bbox[1]
        draw.text((start_x + icon_px + gap, ty), self._text, font=font, fill=fg)
        final = image.resize((width, height), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(final)
        if self._image_item is None:
            self._image_item = self.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            self.itemconfigure(self._image_item, image=self._photo)
        self.configure(cursor="hand2" if self._enabled else "arrow")
        self.configure(takefocus=1 if self._enabled else 0)

    def _on_enter(self, _event: tk.Event) -> None:
        if self._enabled:
            self._hover = True
            self._render(*self._last_size)

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover or self._pressed:
            self._hover = False
            self._pressed = False
            self._render(*self._last_size)

    def _on_press(self, _event: tk.Event) -> None:
        if self._enabled:
            self.focus_set()
            self._pressed = True
            self._render(*self._last_size)

    def _on_release(self, event: tk.Event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        if self._enabled:
            self._render(*self._last_size)
            if was_pressed and 0 <= event.x <= self._last_size[0] and 0 <= event.y <= self._last_size[1]:
                self._invoke()

    def _invoke(self) -> None:
        if self._enabled and self._command is not None:
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        if self._enabled != enabled:
            self._enabled = enabled
            self._hover = False
            self._pressed = False
            self._render(*self._last_size)

    def set_text(self, text: str) -> None:
        if self._text != text:
            self._text = text
            self._render(*self._last_size)


class ToggleSwitch(tk.Canvas):
    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.BooleanVar,
        command: Optional[Callable[[], None]] = None,
        width: int = 44,
        height: int = 24,
    ):
        width = px(width)
        height = px(height)
        self._width = width
        self._height = height
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=parent.cget("bg"),
            highlightthickness=0,
            bd=0,
            takefocus=1,
        )
        self._var = variable
        self._command = command
        self._enabled = True
        self._photos = {
            True: self._make_image(True),
            False: self._make_image(False),
        }
        self._image_item = self.create_image(0, 0, anchor="nw")
        self._draw()
        self.bind("<Button-1>", self._toggle)
        self.bind("<space>", self._toggle)

    def _make_image(self, on: bool) -> ImageTk.PhotoImage:
        scale = 4
        W, H = self._width * scale, self._height * scale
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        track = ACCENT if on else "#D7DFEA"
        draw.rounded_rectangle((0, 1 * scale, W - 1, H - 1 * scale), radius=H // 2, fill=track)
        d = H - px(8) * scale
        x = (W - d - px(4) * scale) if on else px(4) * scale
        y = px(4) * scale
        draw.ellipse((x, y + px(2) * scale, x + d, y + d + px(2) * scale), fill=(25, 45, 90, 30))
        draw.ellipse((x, y, x + d, y + d), fill="#FFFFFF", outline="#E3EAF5", width=max(1, scale // 2))
        return ImageTk.PhotoImage(image.resize((self._width, self._height), Image.Resampling.LANCZOS))

    def _draw(self) -> None:
        self.itemconfigure(self._image_item, image=self._photos[bool(self._var.get())])
        self.configure(cursor="hand2" if self._enabled else "arrow")

    def _toggle(self, _event: Optional[tk.Event] = None) -> None:
        if not self._enabled:
            return
        self._var.set(not bool(self._var.get()))
        self._draw()
        if self._command:
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self.configure(takefocus=1 if enabled else 0)
        self._draw()


class StatusPill(tk.Canvas):
    def __init__(self, parent: tk.Misc, text: str = "准备就绪", height: int = 28):
        height = px(height)
        try:
            bg = parent.cget("bg")
        except tk.TclError:
            bg = CARD
        super().__init__(parent, height=height, width=90, bg=bg, highlightthickness=0, bd=0)
        self._font = tkfont.Font(family=_font_family(parent), size=9, weight="bold")
        self._height = height
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._item: Optional[int] = None
        self.set(text, MUTED, SURFACE_SOFT)

    def set(self, text: str, fg: str, bg: str) -> None:
        width = max(px(72), self._font.measure(text) + px(26))
        self.configure(width=width)
        scale = 2
        W, H = width * scale, self._height * scale
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((0, 0, W - 1, H - 1), radius=H // 2, fill=bg)
        font = _pil_font(max(9, int(9 * scale * UI_SCALE)), bold=True)
        _center_text(draw, (0, 0, W, H), text, font, fg)
        self._photo = ImageTk.PhotoImage(image.resize((width, self._height), Image.Resampling.LANCZOS))
        if self._item is None:
            self._item = self.create_image(0, 0, anchor="nw", image=self._photo)
        else:
            self.itemconfigure(self._item, image=self._photo)


class ProgressBar(tk.Canvas):
    def __init__(self, parent: tk.Misc, height: int = 12):
        height = px(height)
        super().__init__(parent, height=height, bg=parent.cget("bg"), highlightthickness=0, bd=0)
        self._ratio = 0.0
        self.bind("<Configure>", lambda _e: self._redraw())

    def set_ratio(self, ratio: float) -> None:
        self._ratio = max(0.0, min(1.0, ratio))
        self._redraw()

    def _redraw(self) -> None:
        self.delete("all")
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        cy = height / 2
        lw = px(8)
        x0, x1 = px(4), width - px(4)
        self.create_line(x0, cy, x1, cy, width=lw, capstyle=tk.ROUND, fill=TRACK)
        if self._ratio > 0 and x1 > x0:
            x = x0 + (x1 - x0) * self._ratio
            x = max(x0 + lw, x)
            self.create_line(x0, cy, x, cy, width=lw, capstyle=tk.ROUND, fill=ACCENT)


class CacheRow(tk.Canvas):
    """One clickable detected cache directory in the import card."""

    def __init__(
        self,
        parent: tk.Misc,
        source: CacheSource,
        command: Callable[[CacheSource], None],
        font_family: str,
        selected: bool = False,
        enabled: bool = True,
    ):
        self._row_height = px(40)
        super().__init__(
            parent,
            height=self._row_height,
            width=100,
            bg=parent.cget("bg"),
            highlightthickness=0,
            bd=0,
            takefocus=1,
        )
        self.source = source
        self._command = command
        self._selected = selected
        self._enabled = enabled
        self._hover = False
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._bg_item: Optional[int] = None
        self._last_width = 0
        self._title_font = tkfont.Font(family=font_family, size=9, weight="bold")
        self._sub_font = tkfont.Font(family=font_family, size=8)
        self._full_subtitle = source.subtitle or ""
        self._title_item = self.create_text(
            px(28), px(12), anchor="w", text=source.label,
            font=self._title_font, fill=TEXT,
        )
        self._sub_item = self.create_text(
            px(28), px(27), anchor="w", text=self._full_subtitle,
            font=self._sub_font, fill=MUTED,
        )
        self._check_item = self.create_text(
            0, px(20), anchor="e", text="✓",
            font=(font_family, 10, "bold"), fill=ACCENT, state="hidden",
        )
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.after_idle(self._redraw)

    @staticmethod
    def _ellipsize(text: str, font: tkfont.Font, max_width: int, middle: bool = False) -> str:
        if len(text) <= 2 or font.measure(text) <= max_width:
            return text
        if middle and len(text) > 12:
            tail = text[-min(24, max(8, len(text) // 2)) :]
            head = text[: -len(tail)]
            while len(head) > 3 and font.measure(head + "…" + tail) > max_width:
                head = head[:-1]
            if len(head) > 3 and font.measure(head + "…" + tail) <= max_width:
                return head + "…" + tail
        cut = text
        while len(cut) > 1 and font.measure(cut + "…") > max_width:
            cut = cut[:-1]
        return cut + "…"

    def _on_configure(self, event: tk.Event) -> None:
        if event.width >= 4:
            self._last_width = event.width
            self._redraw(event.width)

    def _redraw(self, width: Optional[int] = None) -> None:
        width = max(80, int(width or self.winfo_width() or 380))
        height = self._row_height
        scale = 2
        W, H = width * scale, height * scale
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        placeholder = self.source.is_placeholder
        if placeholder:
            fill_color, outline = "#FBFCFE", "#EDF1F8"
        elif self._selected:
            fill_color, outline = "#EEF3FF", "#B8C8F8"
        elif self._hover and self._enabled:
            fill_color, outline = "#F5F8FF", "#D1DDF7"
        else:
            fill_color, outline = "#FAFCFF", "#E7EDF7"
        draw.rounded_rectangle(
            (scale, scale, (width - 2) * scale, (height - 2) * scale),
            radius=px(9) * scale,
            fill=fill_color,
            outline=outline,
            width=scale,
        )
        # platform dot
        dot_color = {
            "wechat": "#12B886",
            "qq_personal": "#3B82F6",
            "qq_system": "#6D6BF5",
        }.get(self.source.kind, "#C2CCDB")
        if placeholder:
            dot_color = "#C2CCDB"
        cx, cy, r = px(15) * scale, H / 2, px(3.6) * scale
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=dot_color)
        final = image.resize((width, height), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(final)
        if self._bg_item is None:
            self._bg_item = self.create_image(0, 0, anchor="nw", image=self._photo)
            self.tag_lower(self._bg_item)
        else:
            self.itemconfigure(self._bg_item, image=self._photo)
            self.tag_lower(self._bg_item)

        title_color = SUBTLE if placeholder else (ACCENT if self._selected else TEXT)
        sub_color = SUBTLE if placeholder else MUTED
        self.itemconfigure(self._title_item, fill=title_color)
        self.itemconfigure(self._sub_item, fill=sub_color)
        self.itemconfigure(
            self._title_item,
            text=self._ellipsize(self.source.label, self._title_font, max(px(40), width - px(28) - px(24))),
        )
        self.itemconfigure(
            self._sub_item,
            text=self._ellipsize(
                self._full_subtitle, self._sub_font, max(px(40), width - px(28) - px(34)), middle=True
            ),
        )
        self.coords(self._title_item, px(28), px(12))
        self.coords(self._sub_item, px(28), px(27))
        self.coords(self._check_item, width - px(14), px(20))
        self.itemconfigure(
            self._check_item,
            state="normal" if self._selected and not placeholder else "hidden",
        )
        active = self._enabled and not placeholder
        self.configure(cursor="hand2" if active else "arrow")
        self.configure(takefocus=1 if active else 0)

    def _on_enter(self, _event: tk.Event) -> None:
        if self._enabled and not self.source.is_placeholder:
            self._hover = True
            self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover:
            self._hover = False
            self._redraw()

    def _click(self, _event: Optional[tk.Event] = None) -> None:
        if self._enabled and not self.source.is_placeholder:
            self.focus_set()
            self._command(self.source)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._hover = False
        self._redraw()

    def set_selected(self, selected: bool) -> None:
        if self._selected != selected:
            self._selected = selected
            self._redraw()


class SelectZone(tk.Canvas):
    def __init__(self, parent: tk.Misc, command: Callable[[], None], font_family: str):
        super().__init__(parent, height=84, bg=parent.cget("bg"), highlightthickness=0, bd=0, takefocus=1)
        self._command = command
        self._hover = False
        self._enabled = True
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._bg_item: Optional[int] = None
        self._title = self.create_text(
            82, 31, text="选择表情文件夹", anchor="w",
            font=(font_family, 11, "bold"), fill=TEXT,
        )
        self._subtitle = self.create_text(
            82, 54, text="点击选择 · 支持微信 3.x / QQ NT 缓存目录", anchor="w",
            font=(font_family, 9), fill=MUTED,
        )
        self.bind("<Configure>", self._on_configure)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._click)
        self.bind("<Return>", self._click)
        self.bind("<space>", self._click)
        self.after_idle(self._redraw)

    def _on_configure(self, event: tk.Event) -> None:
        self._redraw(event.width, event.height)

    def _redraw(self, width: Optional[int] = None, height: Optional[int] = None) -> None:
        width = max(40, width or self.winfo_width() or 360)
        height = height or int(self.cget("height")) or 84
        scale = 2
        W, H = width * scale, height * scale
        image = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        if self._enabled and self._hover:
            fill, outline = "#F1F3FF", "#BEC4F3"
        elif not self._enabled:
            fill, outline = "#F8F9FC", "#E7EAF3"
        else:
            fill, outline = "#F7F8FE", "#DCE1F2"
        draw.rounded_rectangle(
            (1 * scale, 1 * scale, (width - 2) * scale, (height - 2) * scale),
            radius=13 * scale,
            fill=fill,
            outline=outline,
            width=scale,
        )
        # folder badge
        tile = 46 * scale
        tx, ty = 20 * scale, (H - tile) // 2
        draw.rounded_rectangle(
            (tx, ty, tx + tile, ty + tile),
            radius=13 * scale,
            fill="#E7E9FF" if self._enabled else "#EDEFF5",
        )
        ink = "#5754EA" if self._enabled else "#A9B1C4"
        fx0, fx1 = tx + int(tile * 0.22), tx + int(tile * 0.78)
        fy0, fy1 = ty + int(tile * 0.30), ty + int(tile * 0.72)
        # folder back
        draw.rounded_rectangle((fx0, fy0, fx1, fy1), radius=int(tile * 0.07), fill=ink)
        draw.rounded_rectangle(
            (fx0, fy0 - int(tile * 0.09), fx0 + int(tile * 0.28), fy0 + int(tile * 0.12)),
            radius=int(tile * 0.045), fill=ink,
        )
        draw.rounded_rectangle(
            (fx0 + int(tile * 0.03), fy0 + int(tile * 0.06), fx1, fy1),
            radius=int(tile * 0.06), fill="#FFFFFF",
        )
        draw.line(
            [(fx0 + int(tile * 0.12), fy0 + int(tile * 0.20)), (fx1 - int(tile * 0.12), fy0 + int(tile * 0.20))],
            fill=ink, width=max(2, int(tile * 0.055)),
        )
        final = image.resize((width, height), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(final)
        if self._bg_item is None:
            self._bg_item = self.create_image(0, 0, anchor="nw", image=self._photo)
            self.tag_lower(self._bg_item)
        else:
            self.itemconfigure(self._bg_item, image=self._photo)
        self.itemconfigure(self._title, fill=TEXT if self._enabled else SUBTLE)
        self.itemconfigure(self._subtitle, fill=MUTED if self._enabled else SUBTLE)
        self.coords(self._title, 82, 31)
        self.coords(self._subtitle, 82, 54)
        self.configure(cursor="hand2" if self._enabled else "arrow")
        self.configure(takefocus=1 if self._enabled else 0)

    def _on_enter(self, _event: tk.Event) -> None:
        if self._enabled:
            self._hover = True
            self._redraw()

    def _on_leave(self, _event: tk.Event) -> None:
        if self._hover:
            self._hover = False
            self._redraw()

    def _click(self, _event: Optional[tk.Event] = None) -> None:
        if self._enabled:
            self.focus_set()
            self._command()

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        self._hover = False
        self._redraw()


class StickerConverterApp:
    def __init__(self, root: tk.Tk):
        global UI_SCALE
        self.root = root
        try:
            UI_SCALE = max(1.0, min(2.0, root.winfo_fpixels("1i") / 96.0))
        except tk.TclError:
            UI_SCALE = 1.0
        self.font_family = _font_family(root)
        self.root.title(APP_TITLE)
        self.root.configure(bg=BG)
        self.root.resizable(False, False)
        try:
            self.icon_photo = ImageTk.PhotoImage(make_app_icon(px(64)))
            self.root.iconphoto(True, self.icon_photo)
        except Exception:
            self.icon_photo = None

        self.queue: queue.Queue = queue.Queue()
        self.input_path: Optional[Path] = None
        self.output_path: Optional[Path] = None
        self.output_custom = False
        self.running = False
        self.cancel_event: Optional[threading.Event] = None
        self._placeholder_visible = True
        self._close_requested = False
        self.extra_cache_sources: list[CacheSource] = []
        self._extra_search_running = False
        self._loading_settings = False

        self.var_dedupe = tk.BooleanVar(value=True)
        self.var_skip_thumbs = tk.BooleanVar(value=True)
        self.var_preview = tk.BooleanVar(value=True)
        self.var_recursive = tk.BooleanVar(value=True)
        self.var_client_order = tk.BooleanVar(value=True)
        self.var_compress_large = tk.BooleanVar(value=False)

        self._make_layout()
        self._build_log_window()
        self._build_settings_window()
        self._refresh_cache_sources()
        self._center_window()
        self._show_placeholder_log()
        self._load_settings()
        self._start_extra_cache_search()
        self.root.after(60, self._poll_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- layout ----------
    def _make_layout(self) -> None:
        ff = self.font_family
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=px(28), pady=(px(22), px(18)))

        # Header
        header = tk.Frame(outer, bg=BG, height=px(58))
        header.pack(fill="x")
        header.pack_propagate(False)
        icon_image = ImageTk.PhotoImage(make_app_icon(px(48)))
        self._header_icon = icon_image
        tk.Label(header, image=icon_image, bg=BG).pack(side="left", padx=(0, px(12)))
        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left", fill="y")
        tk.Label(
            titles, text="表情转换", font=(ff, 20, "bold"), bg=BG, fg=TEXT, anchor="w",
        ).pack(anchor="w", pady=(px(2), 0))
        tk.Label(
            titles, text="QQ / 微信表情，一键转成通用 GIF",
            font=(ff, 9), bg=BG, fg=MUTED, anchor="w",
        ).pack(anchor="w", pady=(px(2), 0))
        self.settings_btn = PillButton(
            header, "转换设置", self._show_settings_window, width=112, height=36,
            style="ghost", font_size=10, icon="settings", bg=BG,
        )
        self.settings_btn.pack(side="right", anchor="center")
        privacy = StatusPill(header, "本地处理", height=28)
        privacy.pack(side="right", anchor="center", padx=(0, px(10)))
        privacy.set("本地处理", SUCCESS, SUCCESS_BG)
        self.privacy_pill = privacy

        # Main area
        content = tk.Frame(outer, bg=BG)
        content.pack(fill="both", expand=True, pady=(px(14), 0))
        content.grid_columnconfigure(0, minsize=px(448), weight=0)
        content.grid_columnconfigure(1, weight=1)
        content.grid_rowconfigure(0, weight=1)
        left = tk.Frame(content, bg=BG, width=px(448))
        left.grid(row=0, column=0, sticky="nsew")
        left.grid_propagate(False)
        right = tk.Frame(content, bg=BG)
        right.grid(row=0, column=1, sticky="nsew", padx=(px(18), 0))

        # ----- Left: source card -----
        self.import_card = RoundedCard(
            left, height=500, pad_x=24, pad_top=22, pad_bottom=20, radius=22,
        )
        self.import_card.pack(fill="x")
        ib = self.import_card.body
        section = tk.Frame(ib, bg=CARD)
        section.pack(fill="x")
        tk.Label(
            section, text="01", font=(ff, 9, "bold"), bg=ACCENT_SOFT, fg=ACCENT,
            padx=px(9), pady=px(2),
        ).pack(side="left")
        tk.Label(
            section, text="选择来源", font=(ff, 13, "bold"), bg=CARD, fg=TEXT,
        ).pack(side="left", padx=(px(8), 0))

        src_panel = RoundedCard(
            ib, height=92, page_bg=CARD, pad_x=16, pad_top=12, pad_bottom=12,
            radius=14, fill_color=SURFACE_SOFT,
        )
        src_panel.pack(fill="x", pady=(px(10), px(12)))
        sp = src_panel.body
        self.source_name_label = tk.Label(
            sp, text="尚未选择来源文件夹", font=(ff, 11, "bold"),
            bg=SURFACE_SOFT, fg=TEXT, anchor="w",
        )
        self.source_name_label.pack(anchor="w")
        self.source_path_label = tk.Label(
            sp, text="从下方缓存目录选择，或点击「自定义文件夹」", font=(ff, 8),
            bg=SURFACE_SOFT, fg=MUTED, anchor="w",
        )
        self.source_path_label.pack(anchor="w", pady=(px(2), 0))

        cache_head = tk.Frame(ib, bg=CARD)
        cache_head.pack(fill="x", pady=(px(2), px(6)))
        tk.Label(
            cache_head, text="常用缓存目录", font=(ff, 9, "bold"), bg=CARD, fg=MUTED,
        ).pack(side="left")
        self.custom_input_btn = PillButton(
            cache_head, "自定义文件夹", self._choose_input, width=118, height=28,
            style="secondary", font_size=9, icon="folder", bg=CARD,
        )
        self.custom_input_btn.pack(side="right")
        self.refresh_cache_label = tk.Label(
            cache_head, text="刷新", font=(ff, 9), bg=CARD, fg=ACCENT, cursor="hand2",
        )
        self.refresh_cache_label.pack(side="right", padx=(0, px(10)), pady=(px(4), 0))
        self.refresh_cache_label.bind("<Button-1>", lambda _e: self._manual_refresh())

        self.cache_list_frame = tk.Frame(ib, bg=CARD, height=px(176))
        self.cache_list_frame.pack(fill="x")
        self.cache_list_frame.pack_propagate(False)
        self.cache_rows: list[CacheRow] = []

        out_panel = RoundedCard(
            ib, height=64, page_bg=CARD, pad_x=14, pad_top=8, pad_bottom=8,
            radius=14, fill_color=SURFACE_SOFT,
        )
        out_panel.pack(fill="x", pady=(px(10), 0))
        out_row = tk.Frame(out_panel.body, bg=SURFACE_SOFT)
        out_row.pack(fill="x")
        out_info = tk.Frame(out_row, bg=SURFACE_SOFT)
        out_info.pack(side="left", fill="x", expand=True)
        tk.Label(
            out_info, text="输出目录", font=(ff, 8), bg=SURFACE_SOFT, fg=SUBTLE, anchor="w",
        ).pack(anchor="w")
        self.output_path_label = tk.Label(
            out_info, text="选择来源后自动生成", font=(ff, 9, "bold"),
            bg=SURFACE_SOFT, fg=TEXT, anchor="w",
        )
        self.output_path_label.pack(anchor="w", pady=(px(1), 0))
        self.change_output_btn = PillButton(
            out_row, "更改", self._choose_output, width=64, height=30,
            style="ghost", font_size=9, bg=SURFACE_SOFT,
        )
        self.open_output_dir_btn = PillButton(
            out_row, "打开文件夹", self._open_output, width=100, height=30,
            style="secondary", font_size=9, icon="open", bg=SURFACE_SOFT, enabled=False,
        )
        self.open_output_dir_btn.pack(side="right", anchor="center")
        self.change_output_btn.pack(side="right", anchor="center", padx=(0, px(6)))

        # ----- Right: action card -----
        self.status_card = RoundedCard(
            right, height=500, pad_x=24, pad_top=22, pad_bottom=20, radius=22,
        )
        self.status_card.pack(fill="x")
        sb = self.status_card.body
        top = tk.Frame(sb, bg=CARD)
        top.pack(fill="x")
        tk.Label(
            top, text="02", font=(ff, 9, "bold"), bg=ACCENT_SOFT, fg=ACCENT,
            padx=px(9), pady=px(2),
        ).pack(side="left")
        tk.Label(
            top, text="开始转换", font=(ff, 13, "bold"), bg=CARD, fg=TEXT,
        ).pack(side="left", padx=(px(8), 0))
        self.status_pill = StatusPill(top, "准备就绪")
        self.status_pill.pack(side="right")
        self.status_pill.set("准备就绪", MUTED, SURFACE_SOFT)

        hero = tk.Frame(sb, bg=CARD, height=px(132))
        hero.pack(fill="x", pady=(px(8), px(12)))
        hero.pack_propagate(False)
        art = ImageTk.PhotoImage(make_sticker_art(px(112)))
        self._hero_art = art
        tk.Label(hero, image=art, bg=CARD).pack(side="left", padx=(0, px(16)))
        hero_text = tk.Frame(hero, bg=CARD)
        hero_text.pack(side="left", fill="both", expand=True)
        self.hero_title = tk.Label(
            hero_text, text="准备把表情变成 GIF？", font=(ff, 17, "bold"),
            bg=CARD, fg=TEXT, anchor="w",
        )
        self.hero_title.pack(anchor="w", pady=(px(22), px(4)))
        self.hero_sub = tk.Label(
            hero_text, text="选择来源后点击开始，所有处理都在本机完成。",
            font=(ff, 10), bg=CARD, fg=MUTED, anchor="w", justify="left",
            wraplength=px(360),
        )
        self.hero_sub.pack(anchor="w")

        action_row = tk.Frame(sb, bg=CARD)
        action_row.pack(fill="x")
        self.start_btn = PillButton(
            action_row, "开始转换", self._start_conversion, height=50, style="primary",
            font_size=14, icon="play", bg=CARD,
        )
        self.start_btn.pack(side="left", fill="x", expand=True)
        self.cancel_btn = PillButton(
            action_row, "停止", self._cancel_conversion, width=96, height=50,
            style="secondary", font_size=12, bg=CARD,
        )
        self._cancel_packed = False

        prog_frame = tk.Frame(sb, bg=CARD)
        prog_frame.pack(fill="x", pady=(px(14), 0))
        self.progress_text = tk.Label(
            prog_frame, text="等待开始", font=(ff, 8), bg=CARD, fg=MUTED, anchor="w",
        )
        self.progress_text.pack(side="left")
        self.percent_label = tk.Label(
            prog_frame, text="0%", font=(ff, 8, "bold"), bg=CARD, fg=ACCENT, anchor="e",
        )
        self.percent_label.pack(side="right")
        self.progress_bar = ProgressBar(sb, height=12)
        self.progress_bar.pack(fill="x", pady=(px(6), px(10)))

        metrics = tk.Frame(sb, bg=CARD, height=px(80))
        metrics.pack(fill="x")
        metrics.pack_propagate(False)
        self.metric_values: dict[str, tk.Label] = {}
        metric_defs = [
            ("converted", "已转换", ACCENT),
            ("duplicates", "重复跳过", MUTED),
            ("failed", "失败", DANGER),
            ("unsupported", "不支持", WARN),
        ]
        for col, (key, caption, color) in enumerate(metric_defs):
            metrics.grid_columnconfigure(col, weight=1)
            cell = tk.Frame(metrics, bg=CARD)
            cell.grid(row=0, column=col, sticky="nsew")
            value = tk.Label(cell, text="0", font=(ff, 22, "bold"), bg=CARD, fg=color)
            value.pack(pady=(px(4), 0))
            tk.Label(cell, text=caption, font=(ff, 9), bg=CARD, fg=MUTED).pack()
            self.metric_values[key] = value
        for col in (1, 2, 3):
            sep = tk.Frame(metrics, bg="#E9EFF8", width=1)
            sep.place(relx=col / 4, rely=0.16, relheight=0.68, anchor="n")

        actions = tk.Frame(sb, bg=CARD)
        actions.pack(fill="x", pady=(px(14), 0))
        self.open_out_btn = PillButton(
            actions, "打开输出文件夹", self._open_output, width=144, height=32,
            style="secondary", font_size=9, icon="folder", bg=CARD, enabled=False,
        )
        self.open_out_btn.pack(side="left")
        self.open_preview_btn = PillButton(
            actions, "查看预览", self._open_preview, width=102, height=32,
            style="ghost", font_size=9, icon="preview", bg=CARD, enabled=False,
        )
        self.open_preview_btn.pack(side="left", padx=(px(8), 0))
        self.open_report_btn = PillButton(
            actions, "查看报告", self._open_report, width=102, height=32,
            style="ghost", font_size=9, icon="report", bg=CARD, enabled=False,
        )
        self.open_report_btn.pack(side="left", padx=(px(8), 0))
        self.open_log_btn = PillButton(
            actions, "查看日志", self._show_log_window, width=94, height=32,
            style="ghost", font_size=9, icon="log", bg=CARD,
        )
        self.open_log_btn.pack(side="left", padx=(px(8), 0))
        tk.Label(
            sb, text="输出格式 GIF · 本地处理，不上传文件",
            font=(ff, 8), bg=CARD, fg=SUBTLE,
        ).pack(side="bottom", pady=(0, px(2)))

        tk.Label(
            outer, text="只在本机处理 · 自动跳过重复和缩略图 · 自动记住上次设置",
            font=(ff, 8), bg=BG, fg=SUBTLE,
        ).pack(pady=(px(6), 0))

    def _build_settings_window(self) -> None:
        ff = self.font_family
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("转换设置 · 表情转换")
        win.configure(bg=BG)
        win.transient(self.root)
        container = tk.Frame(win, bg=BG)
        container.pack(fill="both", expand=True, padx=px(18), pady=px(16))
        header = tk.Frame(container, bg=BG)
        header.pack(fill="x")
        tk.Label(header, text="转换设置", font=(ff, 13, "bold"), bg=BG, fg=TEXT).pack(side="left")
        close_btn = PillButton(
            header, "关闭", win.withdraw, width=64, height=30, style="ghost",
            font_size=9, bg=BG,
        )
        close_btn.pack(side="right")
        card = RoundedCard(container, height=460)
        card.pack(fill="both", expand=True, pady=(px(10), 0))
        ob = card.body
        self.switches: list[ToggleSwitch] = []
        self.option_widgets: list[tk.Misc] = []
        option_defs = [
            ("自动去重", "按文件内容和像素指纹，重复的只保留一张", self.var_dedupe),
            ("跳过缩略图", "忽略 Thumb / Preview 等缩略图目录", self.var_skip_thumbs),
            ("生成预览", "输出 preview.png，方便快速查看效果", self.var_preview),
            ("递归子目录", "扫描来源目录下的所有子文件夹", self.var_recursive),
            (
                "压缩超大表情",
                "超 1024px 或 1MB 时自动缩小，适配微信/QQ",
                self.var_compress_large,
            ),
            (
                "读取 QQ 收藏面板顺序",
                "首次需 QQ 登录；读取收藏排序并安全缓存",
                self.var_client_order,
            ),
        ]
        for idx, (title, desc, var) in enumerate(option_defs):
            row = tk.Frame(ob, bg=CARD, height=px(54))
            row.pack(fill="x")
            row.pack_propagate(False)
            text_col = tk.Frame(row, bg=CARD)
            text_col.pack(side="left", fill="both", expand=True, pady=(px(7), 0))
            t_label = tk.Label(
                text_col, text=title, font=(ff, 10, "bold"), bg=CARD, fg=TEXT, anchor="w",
            )
            t_label.pack(anchor="w")
            d_label = tk.Label(
                text_col, text=desc, font=(ff, 8), bg=CARD, fg=MUTED, anchor="w",
            )
            d_label.pack(anchor="w", pady=(px(1), 0))
            switch = ToggleSwitch(row, var, command=self._save_settings)
            switch.pack(side="right", anchor="center")
            for widget in (row, text_col, t_label, d_label):
                widget.bind("<Button-1>", lambda _e, s=switch: s._toggle())
            self.switches.append(switch)
            self.option_widgets.extend([row, text_col, t_label, d_label])
            if idx < len(option_defs) - 1:
                tk.Frame(ob, bg="#EEF2F9", height=1).pack(fill="x")
        tk.Label(
            ob, text="微信：仅支持 3.9.x 及更早的 3.x 版本；微信 4.x 暂无法直接转换",
            font=(ff, 8), bg=CARD, fg=WARN, anchor="w",
        ).pack(anchor="w", pady=(px(10), 0))
        tk.Label(
            ob, text="QQ 排序密钥用 Windows DPAPI 加密，仅当前 Windows 用户可解密",
            font=(ff, 8), bg=CARD, fg=MUTED, anchor="w",
        ).pack(anchor="w", pady=(px(3), 0))
        win.geometry(f"{px(520)}x{px(525)}")
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        self.settings_window = win

    def _show_settings_window(self) -> None:
        self.settings_window.deiconify()
        self.settings_window.lift()
        self.settings_window.focus_set()

    def _build_log_window(self) -> None:
        ff = self.font_family
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.title("运行日志 · 表情转换")
        win.configure(bg=BG)
        win.transient(self.root)
        container = tk.Frame(win, bg=BG)
        container.pack(fill="both", expand=True, padx=px(16), pady=px(14))
        log_top = tk.Frame(container, bg=BG)
        log_top.pack(fill="x")
        tk.Label(log_top, text="运行日志", font=(ff, 12, "bold"), bg=BG, fg=TEXT).pack(side="left")
        clear_label = tk.Label(
            log_top, text="清空", font=(ff, 9), bg=BG, fg=MUTED, cursor="hand2",
        )
        clear_label.pack(side="right", pady=(3, 0))
        clear_label.bind("<Button-1>", lambda _e: self._clear_log())
        card = RoundedCard(container, height=360)
        card.pack(fill="both", expand=True, pady=(8, 0))
        lb = card.body
        log_wrap = tk.Frame(lb, bg=SURFACE_SOFT)
        log_wrap.pack(fill="both", expand=True)
        self.log_text = tk.Text(
            log_wrap, bg=SURFACE_SOFT, fg="#44546A", relief="flat", bd=0,
            highlightthickness=0, wrap="word", state="disabled",
            font=(ff, 9), padx=10, pady=7, spacing1=2, spacing3=2,
            cursor="arrow", height=14,
        )
        log_scroll = tk.Scrollbar(
            log_wrap, orient="vertical", command=self.log_text.yview,
            width=10, relief="flat", bd=0, bg=SURFACE_SOFT, troughcolor=SURFACE_SOFT,
            activebackground="#D5DFEF",
        )
        self.log_text.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.tag_configure("muted", foreground=SUBTLE)
        self.log_text.tag_configure("ok", foreground=SUCCESS)
        self.log_text.tag_configure("warn", foreground=WARN)
        self.log_text.tag_configure("err", foreground=DANGER)
        self.log_text.tag_configure("accent", foreground=ACCENT)
        win.geometry(f"{px(820)}x{px(460)}")
        win.protocol("WM_DELETE_WINDOW", win.withdraw)
        self.log_window = win

    def _show_log_window(self) -> None:
        self.log_window.deiconify()
        self.log_window.lift()
        self.log_text.see("end")
        self.log_window.focus_set()

    def _center_window(self) -> None:
        self.root.update_idletasks()
        width, height = px(DEFAULT_WIDTH), px(DEFAULT_HEIGHT)
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2 - 10)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    # ---------- log & status helpers ----------
    def _show_placeholder_log(self) -> None:
        self._placeholder_visible = True
        self._write_log("从「常用缓存目录」选择，或点击「自定义文件夹」后，再点开始转换。", "muted")
        self._write_log("已经是 GIF 的表情会原样保留；APNG / 动图 WebP 会转成多帧 GIF。", "muted")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._placeholder_visible = False

    def _write_log(self, line: str, tag: str = "info") -> None:
        self._write_logs([(line, tag)])

    def _write_logs(self, entries: list[tuple[str, str]]) -> None:
        if not entries:
            return
        if self._placeholder_visible:
            self._clear_log()
            self._placeholder_visible = False
        self.log_text.configure(state="normal")
        for line, tag in entries:
            self.log_text.insert("end", line + "\n", tag)
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > MAX_LOG_LINES:
            self.log_text.delete("1.0", f"{lines - MAX_LOG_LINES}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _classify_log(self, line: str) -> str:
        if line.startswith(("完成", "已停止")) or "已选择" in line:
            return "accent"
        if line.startswith("错误") or " 失败:" in line or "失败:" in line:
            return "err"
        if "跳过（不支持）" in line:
            return "warn"
        if "重复（" in line or " 重复:" in line:
            return "muted"
        if "OK [" in line:
            return "ok"
        return "info"

    def _set_status(self, text: str, fg: str, bg: str) -> None:
        self.status_pill.set(text, fg, bg)

    def _set_running_ui(self, running: bool) -> None:
        self.running = running
        self.start_btn.set_enabled(not running)
        self.start_btn.set_text("正在转换…" if running else "开始转换")
        self.custom_input_btn.set_enabled(not running)
        for row in self.cache_rows:
            row.set_enabled(not running)
        self.change_output_btn.set_enabled(not running)
        for switch in self.switches:
            switch.set_enabled(not running)
        if running:
            if not self._cancel_packed:
                self.cancel_btn.pack(side="left", padx=(10, 0))
                self._cancel_packed = True
        else:
            if self._cancel_packed:
                self.cancel_btn.pack_forget()
                self._cancel_packed = False

    def _reset_result_state(self) -> None:
        for label in self.metric_values.values():
            label.configure(text="0")
        self.progress_bar.set_ratio(0.0)
        self.percent_label.configure(text="0%")
        self.progress_text.configure(text="准备开始…")
        self.open_out_btn.set_enabled(False)
        self.open_preview_btn.set_enabled(False)
        self.open_report_btn.set_enabled(False)

    # ---------- actions ----------
    def _truncate_path(self, path: Path, limit: int = 48) -> str:
        text = str(path)
        if len(text) <= limit:
            return text
        keep = max(8, limit // 2 - 1)
        return text[:keep] + "…" + text[-(keep):]

    def _settings_candidates(self) -> list[Path]:
        candidates = [_app_directory() / "settings.json"]
        appdata = os.environ.get("APPDATA")
        if appdata:
            candidates.append(Path(appdata) / "StickerGIF" / "settings.json")
        return candidates

    def _save_settings(self) -> None:
        if getattr(self, "_loading_settings", False):
            return
        data = {
            "input": str(self.input_path) if self.input_path else "",
            "output": str(self.output_path) if self.output_path else "",
            "output_custom": bool(self.output_custom),
            "dedupe": bool(self.var_dedupe.get()),
            "skip_thumbs": bool(self.var_skip_thumbs.get()),
            "preview": bool(self.var_preview.get()),
            "recursive": bool(self.var_recursive.get()),
            "client_order": bool(self.var_client_order.get()),
            "compress_large": bool(self.var_compress_large.get()),
        }
        for path in self._settings_candidates():
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, path)
                return
            except OSError:
                continue

    def _load_settings(self) -> None:
        data: Optional[dict] = None
        for path in self._settings_candidates():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    break
                data = None
            except (OSError, json.JSONDecodeError):
                continue
        if not isinstance(data, dict):
            return
        self._loading_settings = True
        try:
            for key, var in (
                ("dedupe", self.var_dedupe),
                ("skip_thumbs", self.var_skip_thumbs),
                ("preview", self.var_preview),
                ("recursive", self.var_recursive),
                ("client_order", self.var_client_order),
                ("compress_large", self.var_compress_large),
            ):
                if key in data:
                    var.set(bool(data[key]))
            for switch in self.switches:
                switch._draw()
            saved_input = data.get("input") or ""
            saved_output = data.get("output") or ""
            output_custom = bool(data.get("output_custom", False))
            if saved_input:
                saved_path = Path(saved_input).expanduser()
                if saved_path.exists():
                    display_name = None
                    for row in self.cache_rows:
                        if row.source.path is not None and self._same_path(row.source.path, saved_path):
                            display_name = row.source.label
                            break
                    self._set_input_path(saved_path, display_name=display_name, log=False, save=False)
                    if output_custom and saved_output:
                        self.output_path = Path(saved_output).expanduser()
                        self.output_custom = True
                        self._update_output_label()
                    self._write_log(f"已恢复上次来源：{self.input_path}", "accent")
        finally:
            self._loading_settings = False

    def _refresh_cache_sources(self) -> None:
        if self.running:
            return
        detected = detect_cache_sources()
        combined = list(detected) + list(self.extra_cache_sources)
        deduped: list[CacheSource] = []
        seen_paths: set[str] = set()
        for source in combined:
            if source.path is None:
                continue
            try:
                key = str(source.path.resolve()).casefold()
            except OSError:
                key = str(source.path).casefold()
            if key in seen_paths:
                continue
            seen_paths.add(key)
            deduped.append(source)
        order = {"wechat": 0, "qq_personal": 1, "qq_system": 2}
        deduped.sort(key=lambda s: (order.get(s.kind, 9), s.label.casefold()))
        row_sources: list[CacheSource] = list(deduped[:MAX_CACHE_ROWS])
        kinds = {s.kind for s in deduped}
        if "wechat" not in kinds and len(row_sources) < MAX_CACHE_ROWS:
            wechat4 = has_wechat4_cache()
            row_sources.append(
                CacheSource(
                    "placeholder",
                    "微信 4.x 暂无法转换 · 仅支持 3.9.x 及更早的 3.x 版本",
                    None,
                    (
                        "检测到微信 4.x 数据（加密，无法读取）；请手动导出后转换"
                        if wechat4
                        else r"仅支持 3.9.x 及更早 3.x · 缓存目录 CustomEmotion"
                    ),
                    is_placeholder=True,
                )
            )
        if not any(k in kinds for k in ("qq_personal", "qq_system")) and len(row_sources) < MAX_CACHE_ROWS:
            row_sources.append(
                CacheSource(
                    "placeholder",
                    "QQ NT · 未检测到缓存",
                    None,
                    r"Tencent Files\<QQ号>\nt_qq\nt_data\Emoji\personal_emoji",
                    is_placeholder=True,
                )
            )
        for row in self.cache_rows:
            row.destroy()
        self.cache_rows = []
        for source in row_sources:
            selected = (
                self.input_path is not None
                and source.path is not None
                and self._same_path(self.input_path, source.path)
            )
            row = CacheRow(
                self.cache_list_frame,
                source,
                self._select_cache_source,
                self.font_family,
                selected=selected,
                enabled=not self.running,
            )
            row.pack(fill="x", pady=(0, px(4)))
            self.cache_rows.append(row)

    def _manual_refresh(self) -> None:
        if self.running:
            return
        self._refresh_cache_sources()
        self._start_extra_cache_search()

    def _start_extra_cache_search(self) -> None:
        if self._extra_search_running:
            return
        self._extra_search_running = True

        def worker() -> None:
            try:
                found = search_other_drives_for_caches()
            except Exception:
                found = []
            self.queue.put(("extra_sources", found))

        threading.Thread(target=worker, daemon=True, name="extra-cache-search").start()

    def _merge_extra_sources(self, found: list[CacheSource]) -> None:
        self._extra_search_running = False
        existing: set[str] = set()
        for source in list(detect_cache_sources()) + list(self.extra_cache_sources):
            if source.path is not None:
                try:
                    existing.add(str(source.path.resolve()).casefold())
                except OSError:
                    existing.add(str(source.path).casefold())
        new_sources: list[CacheSource] = []
        for source in found:
            if source.path is None:
                continue
            try:
                key = str(source.path.resolve()).casefold()
            except OSError:
                key = str(source.path).casefold()
            if key in existing:
                continue
            existing.add(key)
            self.extra_cache_sources.append(source)
            new_sources.append(source)
        if new_sources:
            self._refresh_cache_sources()
            for source in new_sources:
                self._write_log(f"在其他磁盘发现缓存：{source.path}", "accent")

    @staticmethod
    def _same_path(a: Path, b: Path) -> bool:
        try:
            return a.resolve() == b.resolve()
        except OSError:
            return str(a).casefold() == str(b).casefold()

    def _refresh_cache_selection(self) -> None:
        for row in self.cache_rows:
            source = row.source
            selected = (
                self.input_path is not None
                and source.path is not None
                and self._same_path(self.input_path, source.path)
            )
            row.set_selected(selected)

    def _select_cache_source(self, source: CacheSource) -> None:
        if self.running or source.path is None:
            return
        self._set_input_path(source.path, display_name=source.label)

    def _set_input_path(
        self,
        folder: Path,
        display_name: Optional[str] = None,
        log: bool = True,
        save: bool = True,
    ) -> None:
        self.input_path = Path(folder).resolve()
        self.source_name_label.configure(text=display_name or self.input_path.name or str(self.input_path))
        self.source_path_label.configure(text=self._truncate_path(self.input_path, 52))
        if not self.output_custom:
            self.output_path = default_gui_output_path(self.input_path)
            self._update_output_label()
        if log:
            self._write_log(f"已选择来源：{self.input_path}", "accent")
            self._set_status("准备就绪", MUTED, SURFACE_SOFT)
            self.hero_title.configure(text="准备把表情变成 GIF？")
            self.hero_sub.configure(text="来源已选择。点击「开始转换」，剩下的交给工具。")
            self.progress_text.configure(text="等待开始")
        self._refresh_cache_selection()
        if save:
            self._save_settings()

    def _choose_input(self) -> None:
        if self.running:
            return
        initial = str(self.input_path) if self.input_path else str(Path.home())
        folder = filedialog.askdirectory(parent=self.root, title="选择任意表情文件夹", initialdir=initial, mustexist=True)
        if not folder:
            return
        self._set_input_path(Path(folder))

    def _choose_output(self) -> None:
        if self.running:
            return
        initial = str(self.output_path.parent if self.output_path else (self.input_path or Path.home()))
        folder = filedialog.askdirectory(parent=self.root, title="选择输出文件夹", initialdir=initial)
        if not folder:
            return
        chosen = Path(folder).resolve()
        if self.input_path is not None and self.input_path.is_dir() and chosen == self.input_path:
            messagebox.showerror("输出位置不合适", "输出目录不能和来源目录相同，请另选一个文件夹。", parent=self.root)
            return
        ok, message = output_dir_is_writable(chosen)
        if not ok:
            messagebox.showerror(
                "输出目录不可写",
                f"这个文件夹当前无法写入：\n{chosen}\n\n{message}\n\n"
                "请换到程序所在文件夹下的 output 目录，或选择其他可写文件夹。",
                parent=self.root,
            )
            return
        self.output_path = chosen
        self.output_custom = True
        self._update_output_label()
        self._save_settings()

    def _update_output_label(self) -> None:
        if self.output_path is None:
            self.output_path_label.configure(text="选择来源后自动生成")
            self.open_output_dir_btn.set_enabled(False)
        else:
            self.output_path_label.configure(text=self._truncate_path(self.output_path, 24))
            self.open_output_dir_btn.set_enabled(True)

    def _start_conversion(self) -> None:
        if self.running:
            return
        if self.input_path is None or not self.input_path.exists():
            messagebox.showwarning("还没有选择来源", "请先选择一个表情缓存文件夹。", parent=self.root)
            return
        if self.output_path is None:
            self.output_path = default_gui_output_path(self.input_path)
            self._update_output_label()
        if self.input_path.is_dir() and self.output_path.resolve() == self.input_path.resolve():
            messagebox.showerror("输出位置不合适", "输出目录不能和来源目录相同，请点击「更改」另选。", parent=self.root)
            return
        self._reset_result_state()
        self._clear_log()
        self._write_log(f"开始转换：{self.input_path}", "accent")
        self._set_running_ui(True)
        self._set_status("转换中", ACCENT, ACCENT_SOFT)
        self.hero_title.configure(text="正在转换表情…")
        self.hero_sub.configure(text="正在逐个读取并转换，请稍候。可以随时点击「停止」结束任务。")
        self.cancel_event = threading.Event()

        input_path = self.input_path
        output_path = self.output_path
        options = {
            "dedupe": bool(self.var_dedupe.get()),
            "skip_thumbs": bool(self.var_skip_thumbs.get()),
            "preview": bool(self.var_preview.get()),
            "recursive": bool(self.var_recursive.get()),
            "client_order": bool(self.var_client_order.get()),
            "compress_large": bool(self.var_compress_large.get()),
        }
        worker = threading.Thread(
            target=self._worker,
            args=(input_path, output_path, options, self.cancel_event),
            daemon=True,
        )
        worker.start()

    def _worker(self, input_path: Path, output_path: Path, options: dict, cancel_event: threading.Event) -> None:
        def on_log(msg: str) -> None:
            self.queue.put(("log", msg))

        def on_progress(done: int, total: int, current: str) -> None:
            self.queue.put(("progress", done, total, current))

        try:
            code = converter.process(
                input_path,
                output_path,
                recursive=options["recursive"],
                include_thumbnails=not options["skip_thumbs"],
                keep_duplicates=not options["dedupe"],
                make_preview=options["preview"],
                quiet=True,
                log_callback=on_log,
                progress_callback=on_progress,
                cancel_event=cancel_event,
                use_client_order=options["client_order"],
                compress_large=options["compress_large"],
            )
            self.queue.put(("done", code, None))
        except Exception as exc:
            self.queue.put(("done", 1, f"{type(exc).__name__}: {exc}"))

    def _cancel_conversion(self) -> None:
        if self.running and self.cancel_event is not None:
            self.cancel_event.set()
            self.cancel_btn.set_enabled(False)
            self.cancel_btn.set_text("正在停止…")
            self.progress_text.configure(text="正在停止…")
            self._write_log("收到停止请求，将在当前文件完成后结束。", "warn")

    def _poll_queue(self) -> None:
        processed = 0
        logs: list[tuple[str, str]] = []
        last_progress: Optional[tuple[int, int, str]] = None
        done_item: Optional[tuple[int, Optional[str]]] = None
        extra_sources: Optional[list[CacheSource]] = None
        while processed < 800:
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                break
            processed += 1
            kind = item[0]
            if kind == "log":
                line = item[1]
                logs.append((line, self._classify_log(line)))
            elif kind == "progress":
                last_progress = (int(item[1]), int(item[2]), str(item[3]))
            elif kind == "done":
                done_item = (int(item[1]), item[2])
            elif kind == "extra_sources":
                extra_sources = item[1]
        if logs:
            self._write_logs(logs)
        if last_progress is not None:
            done, total, current = last_progress
            if total <= 0:
                self.progress_bar.set_ratio(0.0)
                self.percent_label.configure(text="0%")
                self.progress_text.configure(text="正在扫描文件…")
            else:
                ratio = min(1.0, max(0.0, done / total))
                self.progress_bar.set_ratio(ratio)
                self.percent_label.configure(text=f"{round(ratio * 100)}%")
                if current:
                    name = current if len(current) <= 40 else "…" + current[-39:]
                    self.progress_text.configure(text=f"正在处理 {done}/{total} · {name}")
                else:
                    self.progress_text.configure(text=f"正在处理 {done}/{total}")
        if extra_sources is not None:
            self._merge_extra_sources(extra_sources)
        if done_item is not None:
            self._finish_conversion(done_item[0], done_item[1])
            if self._close_requested:
                self.root.destroy()
                return
        try:
            if self.root.winfo_exists():
                self.root.after(60, self._poll_queue)
        except tk.TclError:
            return

    def _finish_conversion(self, code: int, error: Optional[str]) -> None:
        self._set_running_ui(False)
        self.cancel_btn.set_enabled(True)
        self.cancel_btn.set_text("停止")
        cancelled = bool(self.cancel_event is not None and self.cancel_event.is_set())
        manifest: Optional[dict] = None
        if self.output_path is not None:
            manifest_path = self.output_path / "manifest.json"
            if manifest_path.exists():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    manifest = None
        if error:
            self._set_status("运行出错", DANGER, DANGER_BG)
            self.hero_title.configure(text="转换时遇到问题")
            self.hero_sub.configure(text=error)
            self.progress_text.configure(text="未完成")
            self._write_log(f"错误：{error}", "err")
            return
        if manifest is None and code != 0:
            self._set_status("无法开始", DANGER, DANGER_BG)
            self.hero_title.configure(text="转换没有开始")
            self.hero_sub.configure(text="请点击「查看日志」查看错误提示。")
            self.progress_text.configure(text="未完成")
            return
        if manifest is not None:
            stats = manifest.get("stats", {})
            for key in ("converted", "duplicates", "failed", "unsupported"):
                value = int(stats.get(key, 0))
                self.metric_values[key].configure(text=str(value))
            total = max(1, int(stats.get("scanned", 0)))
            self.progress_bar.set_ratio(1.0)
            self.percent_label.configure(text="100%")
        stats = manifest.get("stats", {}) if manifest else {}
        converted = int(stats.get("converted", 0))
        duplicates = int(stats.get("duplicates", 0))
        failed = int(stats.get("failed", 0))
        unsupported = int(stats.get("unsupported", 0))
        compressed = int(stats.get("compressed", 0))
        scanned = int(stats.get("scanned", 0))
        was_cancelled = cancelled or bool(manifest and manifest.get("cancelled"))
        if was_cancelled:
            self._set_status("已停止", WARN, WARN_BG)
            self.hero_title.configure(text="转换已停止")
            self.hero_sub.configure(text=f"已保留完成的结果：转换 {converted} 个，重复跳过 {duplicates} 个。")
            self.progress_text.configure(text="任务已停止")
        elif converted == 0 and duplicates == 0:
            self._set_status("没有可转换文件", WARN, WARN_BG)
            self.hero_title.configure(text="没有找到可转换的表情")
            self.hero_sub.configure(
                text=f"扫描了 {scanned} 个文件，可能来源目录不正确或都是不支持的文件。"
            )
            self.progress_text.configure(text="没有生成 GIF")
        elif failed > 0:
            self._set_status("部分完成", WARN, WARN_BG)
            self.hero_title.configure(text="转换完成，但有文件失败")
            self.hero_sub.configure(
                text=f"成功 {converted} 个；失败 {failed} 个，详情见 report.txt。"
            )
            self.progress_text.configure(
                text=f"完成 · 共扫描 {scanned} 个文件"
                + (f" · 压缩 {compressed} 个" if compressed else "")
            )
        else:
            self._set_status("转换完成", SUCCESS, SUCCESS_BG)
            self.hero_title.configure(text="转换完成！")
            self.hero_sub.configure(
                text=(
                    f"成功转换 {converted} 个 GIF"
                    + (f"，其中压缩 {compressed} 个" if compressed else "")
                    + f"，重复跳过 {duplicates} 个。输出已准备好。"
                )
            )
            self.progress_text.configure(
                text=f"完成 · 共扫描 {scanned} 个文件"
                + (f" · 压缩 {compressed} 个" if compressed else "")
            )
        order_info = manifest.get("order", {}) if manifest else {}
        if (
            not was_cancelled
            and (converted > 0 or duplicates > 0)
            and order_info.get("status") == "fallback"
        ):
            self._set_status("转换完成 · 文件名排序", WARN, WARN_BG)
            self.hero_title.configure(text="转换完成，但未读取 QQ 收藏顺序")
            self.hero_sub.configure(
                text="本次已按来源文件名排序输出。请确认 QQ 已登录并打开过表情面板，详情见日志。"
            )
            self.progress_text.configure(text="QQ 面板顺序未读取 · 已按文件名完成")
        if self.output_path is not None:
            self.open_out_btn.set_enabled(self.output_path.exists())
            self.open_preview_btn.set_enabled((self.output_path / "preview.png").exists())
            self.open_report_btn.set_enabled((self.output_path / "report.txt").exists())
        self._progress_finished = True

    def _open_with_default(self, target: Path) -> None:
        if not target.exists():
            messagebox.showinfo("文件不存在", f"找不到：\n{target}", parent=self.root)
            return
        try:
            if sys.platform.startswith("win"):
                if target.is_dir():
                    # Launch Explorer directly. os.startfile() can return
                    # WinError 5 when the process is started from a restricted
                    # shell/sandbox even though the folder itself is readable.
                    subprocess.Popen(["explorer.exe", str(target)], close_fds=True)
                else:
                    try:
                        os.startfile(str(target))
                    except OSError:
                        subprocess.Popen(
                            ["explorer.exe", "/select,", str(target)], close_fds=True
                        )
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except OSError as exc:
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(str(target))
            except tk.TclError:
                pass
            messagebox.showerror(
                "打开失败",
                f"{exc}\n\n路径已复制到剪贴板，可以粘贴到资源管理器地址栏：\n{target}",
                parent=self.root,
            )

    def _open_output(self) -> None:
        if self.output_path is None:
            messagebox.showinfo("还没有输出文件夹", "请先选择一个来源文件夹。", parent=self.root)
            return
        try:
            self.output_path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror("无法打开输出文件夹", str(exc), parent=self.root)
            return
        self._open_with_default(self.output_path)

    def _open_preview(self) -> None:
        if self.output_path is not None:
            self._open_with_default(self.output_path / "preview.png")

    def _open_report(self) -> None:
        if self.output_path is not None:
            self._open_with_default(self.output_path / "report.txt")

    def _on_close(self) -> None:
        if self.running:
            if not messagebox.askyesno("正在转换", "转换还没有完成，确定要退出吗？", parent=self.root):
                return
            self._save_settings()
            if self.cancel_event is not None:
                self.cancel_event.set()
            self._close_requested = True
            self.cancel_btn.set_enabled(False)
            self.cancel_btn.set_text("正在停止…")
            self.progress_text.configure(text="正在停止当前任务，请稍候…")
            self._write_log("收到退出请求，正在停止当前任务…", "warn")
            return
        self._save_settings()
        self.root.destroy()


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == "--convert":
        input_path = Path(sys.argv[2]).expanduser()
        output_path: Optional[Path] = None
        compress_large = False
        use_client_order = True
        for argument in sys.argv[3:]:
            if argument == "--compress-large":
                compress_large = True
            elif argument == "--filename-order":
                use_client_order = False
            elif output_path is None:
                output_path = Path(argument).expanduser()
        return converter.process(
            input_path,
            output_path or default_gui_output_path(input_path),
            quiet=True,
            use_client_order=use_client_order,
            compress_large=compress_large,
        )

    _enable_dpi_awareness()
    root = tk.Tk()
    app = StickerConverterApp(root)

    def report_callback_exception(exc_type, exc_value, exc_tb) -> None:  # noqa: ANN001
        messagebox.showerror("程序错误", f"{exc_type.__name__}: {exc_value}", parent=root)

    root.report_callback_exception = report_callback_exception
    if len(sys.argv) > 1:
        candidate = Path(sys.argv[1]).expanduser()
        if candidate.exists():
            app._set_input_path(candidate, log=False)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Batch convert QQ / WeChat sticker cache files to GIF.

Only Pillow is required. The input files are opened read-only; results are
written into the output directory (never into the client cache).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys
import threading
import uuid
import warnings
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import client_order as client_orders

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    sys.stderr.write(
        "缺少 Pillow。请先运行：python -m pip install Pillow\n"
        "（本机自带的 DSH Python 已包含 Pillow，可直接用 run.bat 启动）\n"
    )
    raise SystemExit(1)


FORMAT_LABELS = {
    "gif": "GIF",
    "png": "PNG",
    "apng": "APNG",
    "jpeg": "JPG",
    "webp": "WebP",
    "bmp": "BMP",
}
THUMBNAIL_DIRS = {
    "thumb",
    "thumbs",
    "thumbnail",
    "thumbnails",
    "thumbtemp",
    "preview",
    "previews",
}
IGNORED_METADATA_EXTENSIONS = {
    ".json", ".zip", ".txt", ".ini", ".db", ".xml", ".log",
    ".lnk", ".cfg", ".plist", ".yaml", ".yml",
}
ALPHA_THRESHOLD = 128
DEFAULT_FRAME_MS = 100
MIN_FRAME_MS = 20
MAX_PREVIEW_ITEMS = 120
COMPRESS_MAX_DIMENSION = 1024
COMPRESS_MAX_BYTES = 1024 * 1024
COMPRESS_COLOR_STEPS = (256, 128, 64, 32, 16)
COMPRESS_FRAME_STEPS = (2, 3, 4, 6, 8, 12, 16, 24, 32, 48, 64, 96, 128)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _png_is_apng(path: Path, file_size: int) -> bool:
    """An APNG has an acTL chunk before the first IDAT chunk."""
    with path.open("rb") as fh:
        fh.seek(8)
        while fh.tell() + 8 <= file_size:
            header = fh.read(8)
            if len(header) < 8:
                break
            length = int.from_bytes(header[:4], "big")
            ctype = header[4:8]
            if ctype == b"acTL":
                return True
            if ctype == b"IDAT":
                return False
            next_pos = fh.tell() + length + 4
            if length > file_size or next_pos > file_size:
                break
            fh.seek(next_pos)
    return False


def sniff_format(path: Path) -> Optional[str]:
    """Detect the real container by magic bytes, ignoring file extensions."""
    try:
        file_size = path.stat().st_size
        with path.open("rb") as fh:
            head = fh.read(32)
    except OSError:
        return None
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "apng" if _png_is_apng(path, file_size) else "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"BM"):
        return "bmp"
    return None


def sanitize_prefix(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_-")
    return (cleaned or "sticker")[:32]


def _natural_sort_key(value: str) -> tuple:
    """Sort names the way sticker packs are numbered (1, 2, 10, not 1, 10, 2).

    Case-insensitive with a deterministic tie-breaker, and pure Python so the
    result is the same on Windows, Linux and macOS.
    """
    folded = value.casefold()
    chunks = re.split(r"([0-9]+)", folded)
    return (
        tuple(
            (1, int(chunk)) if chunk.isdigit() else (0, chunk)
            for chunk in chunks
        ),
        folded,
        value,
    )


def default_output_path(input_path: Path) -> Path:
    resolved = input_path.resolve()
    return resolved.parent / f"{resolved.name}_gif"


def collect_files(
    input_path: Path,
    output_dir: Path,
    recursive: bool,
    include_thumbnails: bool,
    exclude_dirs: list[str],
) -> tuple[list[Path], list[str]]:
    """Return input files in natural order and the directories we skipped."""
    if input_path.is_file():
        return [input_path], []
    excluded = {d.casefold() for d in exclude_dirs}
    if not include_thumbnails:
        excluded |= THUMBNAIL_DIRS

    output_resolved = output_dir.resolve()
    files: list[Path] = []
    skipped_dirs: list[str] = []

    def on_walk_error(error: OSError) -> None:
        print(f"[警告] 无法读取目录 {error.filename}: {error}", file=sys.stderr)

    if not recursive:
        candidates = sorted(
            input_path.iterdir(), key=lambda p: _natural_sort_key(p.name)
        )
        return [
            p for p in candidates
            if p.is_file() and not _is_ignored_metadata(p)
        ], []

    for root, dirs, names in os.walk(input_path, onerror=on_walk_error):
        root_path = Path(root)
        kept_dirs = []
        for d in sorted(dirs, key=_natural_sort_key):
            candidate = (root_path / d).resolve()
            if d.startswith(".") or d.casefold() in excluded:
                skipped_dirs.append(str((root_path / d).relative_to(input_path)))
                continue
            if candidate == output_resolved or candidate.is_relative_to(output_resolved):
                skipped_dirs.append(str((root_path / d).relative_to(input_path)))
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs
        for name in sorted(names, key=_natural_sort_key):
            path = root_path / name
            if path.is_file() and not _is_ignored_metadata(path):
                files.append(path)
    files.sort(
        key=lambda p: _natural_sort_key(p.relative_to(input_path).as_posix())
    )
    return files, skipped_dirs


def _is_ignored_metadata(path: Path) -> bool:
    if path.name.casefold() == ".ds_store":
        return True
    return path.suffix.casefold() in IGNORED_METADATA_EXTENSIONS


def filter_qq_system_resources(input_path: Path, files: list[Path]) -> list[Path]:
    """For QQ BaseEmojiSyastems keep one best source per system emoji.

    QQ stores each system emoji as EmojiSystermResource/<id>/apng/<id>.png
    and additional png/lottie variants. Converting every variant produces
    hundreds of redundant GIFs and takes much longer, so prefer the APNG
    animation and fall back to the PNG variant only when there is no APNG.
    """
    resource_root = input_path / "EmojiSystermResource"
    if not resource_root.is_dir():
        return files
    groups: dict[str, list[Path]] = {}
    others: list[Path] = []
    for path in files:
        try:
            relative = path.relative_to(resource_root)
        except ValueError:
            others.append(path)
            continue
        parts = relative.parts
        if len(parts) >= 3:
            groups.setdefault(parts[0], []).append(path)
        else:
            others.append(path)
    selected: list[Path] = []
    for paths in groups.values():
        apng_files = [
            p for p in paths
            if len(p.relative_to(resource_root).parts) >= 3
            and p.relative_to(resource_root).parts[1].casefold() == "apng"
        ]
        png_files = [
            p for p in paths
            if len(p.relative_to(resource_root).parts) >= 3
            and p.relative_to(resource_root).parts[1].casefold() == "png"
        ]
        candidates = apng_files or png_files
        if candidates:
            selected.append(_best_variant(candidates))
    # keep any files outside the standard id/variant/file layout
    selected.extend(others)
    selected.sort(
        key=lambda p: _natural_sort_key(p.relative_to(input_path).as_posix())
    )
    return selected


def _best_variant(paths: list[Path]) -> Path:
    if len(paths) == 1:
        return paths[0]

    def score(path: Path) -> tuple[int, int, int]:
        try:
            with Image.open(path) as img:
                width, height = img.size
                frames = int(getattr(img, "n_frames", 1) or 1)
            pixel_area = width * height * frames
        except Exception:
            pixel_area = 0
        try:
            size = path.stat().st_size
        except OSError:
            size = 0
        return pixel_area, size, len(path.name)

    return max(paths, key=score)


def _apply_client_panel_order(
    files: list[Path], ranks: dict[str, int]
) -> tuple[list[Path], int]:
    """Put files in the client panel order, keeping unmatched files at the end.

    Returns (ordered_files, matched_count). Missing panel data never removes a
    file from the conversion; it only changes its position.
    """
    ranked: list[tuple[int, tuple, Path]] = []
    unmatched: list[Path] = []
    for path in files:
        md5 = client_orders.favorite_md5_from_path(path)
        rank = ranks.get(md5) if md5 else None
        if rank is None:
            unmatched.append(path)
        else:
            ranked.append((rank, _natural_sort_key(path.name), path))
    if not ranked:
        return files, 0
    ranked.sort(key=lambda item: (item[0], item[1]))
    unmatched.sort(key=lambda path: _natural_sort_key(path.name))
    return [item[2] for item in ranked] + unmatched, len(ranked)


def _duration_to_ms(value: object) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return 0


def read_frames(
    path: Path, max_frames: int = 0
) -> tuple[list[Image.Image], list[int], int, bool, tuple[int, int]]:
    """Decode every frame to full-canvas RGBA.

    Returns (frames, durations_ms, loop, truncated, (width, height)).
    """
    with Image.open(path) as img:
        width, height = img.size
        total = max(1, int(getattr(img, "n_frames", 1) or 1))
        count = total
        truncated = False
        if max_frames > 0 and total > max_frames:
            count = max_frames
            truncated = True
        frames: list[Image.Image] = []
        durations: list[int] = []
        loop_raw = img.info.get("loop", 0)
        for index in range(count):
            try:
                img.seek(index)
                img.load()
            except EOFError:
                break
            frames.append(img.convert("RGBA"))
            durations.append(_duration_to_ms(img.info.get("duration", 0)))
        if not frames:
            raise ValueError("图片没有任何可解码的帧")
        if len(frames) == 1:
            durations = [0]
            loop = 0
        else:
            durations = [
                max(MIN_FRAME_MS, d or DEFAULT_FRAME_MS) for d in durations
            ]
            try:
                loop = int(loop_raw)
            except (TypeError, ValueError):
                loop = 0
        return frames, durations, loop, truncated, (width, height)


def pixel_fingerprint(
    frames: list[Image.Image], durations: list[int], loop: int
) -> str:
    """Hash decoded RGBA pixels + timing so re-encoded copies dedupe."""
    digest = hashlib.sha256()
    frame0 = frames[0]
    digest.update(f"{frame0.width}x{frame0.height}|frames={len(frames)}|loop={loop}|".encode())
    animated = len(frames) > 1
    for frame, duration in zip(frames, durations):
        if animated:
            digest.update(int(duration).to_bytes(8, "little"))
        digest.update(frame.tobytes())
    return digest.hexdigest()


def _palette_from_frames(
    frames: list[Image.Image],
    reserve_transparency: bool,
    colors: int = 256,
) -> bytes:
    """Build one shared palette from sampled frames."""
    colors = max(2, min(256, int(colors)))
    max_colors = colors - 1 if reserve_transparency else colors
    sample_count = min(len(frames), 24)
    if sample_count == 1:
        indices = [0]
    else:
        indices = sorted(
            {round(i * (len(frames) - 1) / (sample_count - 1)) for i in range(sample_count)}
        )
    cell = 96
    cols = min(8, len(indices))
    rows = (len(indices) + cols - 1) // cols
    mosaic = Image.new("RGB", (cols * cell, rows * cell), (0, 0, 0))
    for slot, frame_idx in enumerate(indices):
        thumb = frames[frame_idx].convert("RGB")
        thumb.thumbnail((cell, cell), Image.Resampling.LANCZOS)
        x = (slot % cols) * cell + (cell - thumb.width) // 2
        y = (slot // cols) * cell + (cell - thumb.height) // 2
        mosaic.paste(thumb, (x, y))
    quantized = mosaic.quantize(
        colors=max_colors,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )
    raw = list(quantized.getpalette() or [])
    palette = bytearray(768)
    usable = min(len(raw), max_colors * 3)
    palette[:usable] = bytes(raw[:usable])
    # Fill unused entries with colour 0 so mapping them away later is lossless.
    for index in range(max(1, max_colors), 256):
        palette[index * 3 : index * 3 + 3] = palette[0:3]
    if reserve_transparency:
        transparency_index = colors - 1
        palette[transparency_index * 3 : transparency_index * 3 + 3] = palette[0:3]
    return bytes(palette)


def _frames_to_gif_frames(
    frames: list[Image.Image],
    palette_bytes: bytes,
    reserve_transparency: bool,
    colors: int = 256,
    dither: Image.Dither = Image.Dither.FLOYDSTEINBERG,
) -> list[Image.Image]:
    palette_img = Image.new("P", (1, 1))
    palette_img.putpalette(palette_bytes)
    colors = max(2, min(256, int(colors)))
    converted: list[Image.Image] = []
    for frame in frames:
        p = frame.convert("RGB").quantize(
            palette=palette_img,
            dither=dither,
        )
        if colors < 256:
            # The palette image has 256 slots; unused slots are filler copies
            # of colour 0. Point them back at colour 0 for a tiny local table.
            p = p.point(lambda value: value if value < colors else 0)
        p.putpalette(palette_bytes)
        if reserve_transparency:
            transparency_index = colors - 1
            reserved_mask = p.point(
                lambda value, index=transparency_index: 255 if value == index else 0,
                mode="1",
            )
            p.paste(0, mask=reserved_mask)
            alpha = frame.getchannel("A")
            transparent_mask = alpha.point(
                lambda a: 255 if a < ALPHA_THRESHOLD else 0, mode="1"
            )
            p.paste(transparency_index, mask=transparent_mask)
            p.putpalette(palette_bytes)
        converted.append(p)
    return converted


def _frame_to_paletted(
    frame: Image.Image,
    reserve_transparency: bool,
    colors: int = 256,
    dither: Image.Dither = Image.Dither.FLOYDSTEINBERG,
) -> tuple[Image.Image, Optional[int]]:
    """Quantize one frame with its own optimal 255/256-colour palette.

    Per-frame local palettes preserve many more colours than one shared
    palette across an animation, making gradients and multi-colour stickers
    visibly clearer.
    """
    colors = max(2, min(256, int(colors)))
    opaque_colors = colors - 1 if reserve_transparency else colors
    p = frame.convert("RGB").quantize(
        colors=max(1, opaque_colors),
        method=Image.Quantize.MEDIANCUT,
        dither=dither,
    )
    palette = list(p.getpalette() or [])
    palette = (palette + [0] * (768 - len(palette)))[:768]
    transparency_index: Optional[int] = None
    if reserve_transparency:
        transparency_index = colors - 1
        palette[transparency_index * 3 : transparency_index * 3 + 3] = palette[0:3]
        p.putpalette(palette)
        # Quantizers normally stop at colors-1, but guard against a palette
        # slot colliding with the reserved transparent index.
        reserved_mask = p.point(
            lambda value, index=transparency_index: 255 if value == index else 0,
            mode="1",
        )
        p.paste(0, mask=reserved_mask)
        alpha = frame.getchannel("A")
        transparent_mask = alpha.point(
            lambda a: 255 if a < ALPHA_THRESHOLD else 0, mode="1"
        )
        p.paste(transparency_index, mask=transparent_mask)
    p.putpalette(palette)
    return p, transparency_index


def _encode_gif_bytes(
    frames: list[Image.Image],
    durations: list[int],
    loop: int,
    *,
    colors: int = 256,
    dither: bool = True,
    optimize: bool = False,
) -> bytes:
    """Encode RGBA frames to GIF bytes without touching the output directory."""
    if not frames:
        raise ValueError("图片没有任何可解码的帧")
    has_transparency = any(
        frame.getchannel("A").getextrema()[0] < ALPHA_THRESHOLD for frame in frames
    )
    dither_mode = (
        Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE
    )
    gif_frames: list[Image.Image] = []
    transparency_index: Optional[int] = None
    for frame in frames:
        paletted, index = _frame_to_paletted(
            frame, has_transparency, colors=colors, dither=dither_mode
        )
        gif_frames.append(paletted)
        if index is not None:
            transparency_index = index
    save_kwargs: dict[str, object] = {
        "format": "GIF",
        "optimize": optimize,
    }
    if has_transparency:
        save_kwargs["transparency"] = (
            transparency_index if transparency_index is not None else 255
        )
    if len(gif_frames) > 1:
        save_kwargs.update(
            save_all=True,
            append_images=gif_frames[1:],
            duration=durations,
            loop=loop,
            disposal=2,
        )
    else:
        save_kwargs.update(disposal=2)
    buffer = io.BytesIO()
    gif_frames[0].save(buffer, **save_kwargs)
    return buffer.getvalue()


def _encode_gif_bytes_shared(
    frames: list[Image.Image],
    durations: list[int],
    loop: int,
    *,
    colors: int = 256,
    dither: bool = True,
    optimize: bool = True,
) -> bytes:
    """Fast GIF encode using one palette sampled across all frames."""
    if not frames:
        raise ValueError("图片没有任何可解码的帧")
    colors = max(2, min(256, int(colors)))
    has_transparency = any(
        frame.getchannel("A").getextrema()[0] < ALPHA_THRESHOLD for frame in frames
    )
    palette = _palette_from_frames(frames, has_transparency, colors)
    gif_frames = _frames_to_gif_frames(
        frames,
        palette,
        has_transparency,
        colors=colors,
        dither=Image.Dither.FLOYDSTEINBERG if dither else Image.Dither.NONE,
    )
    save_kwargs: dict[str, object] = {
        "format": "GIF",
        "optimize": optimize,
    }
    if has_transparency:
        save_kwargs["transparency"] = colors - 1
    if len(gif_frames) > 1:
        save_kwargs.update(
            save_all=True,
            append_images=gif_frames[1:],
            duration=durations,
            loop=loop,
            disposal=2,
        )
    else:
        save_kwargs.update(disposal=2)
    buffer = io.BytesIO()
    gif_frames[0].save(buffer, **save_kwargs)
    return buffer.getvalue()


def _write_gif_bytes(output_path: Path, payload: bytes) -> None:
    fd, tmp_path = _create_temp_file(output_path.parent, prefix=".tmp_", suffix=".gif")
    os.close(fd)
    try:
        tmp_path.write_bytes(payload)
        os.replace(tmp_path, output_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def save_gif(
    frames: list[Image.Image],
    durations: list[int],
    loop: int,
    output_path: Path,
) -> None:
    payload = _encode_gif_bytes(frames, durations, loop)
    _write_gif_bytes(output_path, payload)


def _scale_frames(
    frames: list[Image.Image], max_dimension: int
) -> list[Image.Image]:
    max_dimension = max(1, int(max_dimension))
    width, height = frames[0].size
    longest = max(width, height)
    if longest <= max_dimension:
        return list(frames)
    scale = max_dimension / float(longest)
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return [frame.resize(size, Image.Resampling.LANCZOS) for frame in frames]


def _thin_frames(
    frames: list[Image.Image], durations: list[int], step: int
) -> tuple[list[Image.Image], list[int]]:
    """Keep every Nth frame and merge the dropped display time into the keeper."""
    if step <= 1 or len(frames) <= 1:
        return list(frames), list(durations)
    picked: list[Image.Image] = []
    merged: list[int] = []
    for index in range(0, len(frames), step):
        picked.append(frames[index])
        merged.append(sum(durations[index : min(index + step, len(durations))]))
    if len(picked) == 1:
        merged = [0]
    return picked, merged


def save_gif_limited(
    frames: list[Image.Image],
    durations: list[int],
    loop: int,
    output_path: Path,
    *,
    max_dimension: int = COMPRESS_MAX_DIMENSION,
    max_bytes: int = COMPRESS_MAX_BYTES,
) -> dict[str, Any]:
    """Encode a GIF that fits the QQ/WeChat custom-sticker compatibility box.

    The longest side is capped first. If the GIF is still too large, the
    encoder tries (in order) fewer palette colours, a lower frame rate with
    merged durations, and finally smaller dimensions. The first candidate that
    fits is kept. A single-frame fallback guarantees a bounded result.
    """
    if not frames:
        raise ValueError("图片没有任何可解码的帧")
    if max_bytes < 512:
        raise ValueError("max_bytes 太小")
    max_dimension = max(4, int(max_dimension))
    source_width, source_height = frames[0].size
    source_frames = len(frames)
    source_duration_ms = sum(durations)
    base_frames = _scale_frames(frames, max_dimension)
    base_durations = list(durations)
    base_limit = max(base_frames[0].size)
    attempts = 0

    def try_payload(
        candidate_frames: list[Image.Image],
        candidate_durations: list[int],
        colors: int,
        dither: bool,
        step: int,
        limit_used: int,
    ) -> Optional[dict[str, Any]]:
        nonlocal attempts
        attempts += 1
        payload = _encode_gif_bytes_shared(
            candidate_frames,
            candidate_durations,
            loop,
            colors=colors,
            dither=dither,
            optimize=True,
        )
        if len(payload) > max_bytes:
            return None
        _write_gif_bytes(output_path, payload)
        output_width, output_height = candidate_frames[0].size
        output_frames = len(candidate_frames)
        reduced = bool(
            (output_width, output_height) != (source_width, source_height)
            or colors < 256
            or not dither
            or output_frames < source_frames
            or step > 1
        )
        compression = {
            "max_dimension": max_dimension,
            "max_bytes": max_bytes,
            "source_width": source_width,
            "source_height": source_height,
            "source_frames": source_frames,
            "source_total_duration_ms": source_duration_ms,
            "output_width": output_width,
            "output_height": output_height,
            "output_frames": output_frames,
            "output_total_duration_ms": sum(candidate_durations),
            "output_bytes": len(payload),
            "colors": colors,
            "dither": bool(dither),
            "frame_step": step,
            "limit_used": limit_used,
            "attempts": attempts,
            "reduced": reduced,
        }
        return {
            "width": output_width,
            "height": output_height,
            "frames": output_frames,
            "durations": list(candidate_durations),
            "loop": loop if output_frames > 1 else 0,
            "preview_frame": candidate_frames[0].copy(),
            "compression": compression,
        }

    # 1) Preserve every frame, but first try full quality at the capped size,
    # then progressively fewer colours without dithering.
    for index, colors in enumerate(COMPRESS_COLOR_STEPS):
        result = try_payload(
            base_frames,
            base_durations,
            colors,
            index == 0,
            1,
            base_limit,
        )
        if result is not None:
            return result

    # 2) Reduce dimensions while keeping every frame. This is often preferable
    # to dropping animation frames for average stickers.
    for factor in (0.8, 0.5):
        limit = max(16, round(base_limit * factor))
        if limit >= base_limit:
            continue
        dim_frames = _scale_frames(frames, limit)
        for colors in (128, 64, 32, 16):
            result = try_payload(
                dim_frames, base_durations, colors, False, 1, limit
            )
            if result is not None:
                return result

    # 3) Thin animation frames. Durations are merged so playback speed is kept.
    last_frames = base_frames
    last_durations = base_durations
    last_step = 1
    if source_frames > 1:
        for step in COMPRESS_FRAME_STEPS:
            thinned, thinned_durations = _thin_frames(
                base_frames, base_durations, step
            )
            if len(thinned) >= len(last_frames):
                continue
            last_frames = thinned
            last_durations = thinned_durations
            last_step = step
            color_steps = (128, 64, 32, 16) if step <= 3 else (64, 32, 16)
            for colors in color_steps:
                result = try_payload(
                    thinned,
                    thinned_durations,
                    colors,
                    False,
                    step,
                    base_limit,
                )
                if result is not None:
                    return result
            if len(thinned) == 1:
                break

    # 4) Last staged attempt: shrink the already-thinned frames.
    for factor in (0.35, 0.25, 0.18, 0.125, 0.09, 0.0625, 0.04):
        limit = max(16, round(base_limit * factor))
        if limit >= max(last_frames[0].size):
            continue
        dim_frames = _scale_frames(last_frames, limit)
        for colors in (128, 64, 32, 16):
            result = try_payload(
                dim_frames,
                last_durations,
                colors,
                False,
                last_step,
                limit,
            )
            if result is not None:
                return result

    # 5) Guaranteed bounded fallback: a single still frame at a small size.
    for limit in (256, 128, 64, 32, 16, 8):
        still_frames = _scale_frames([frames[0]], limit)
        for colors in (256, 128, 64, 32, 16, 8):
            result = try_payload(
                still_frames,
                [0],
                colors,
                False,
                source_frames,
                limit,
            )
            if result is not None:
                return result
    raise RuntimeError("无法将表情压缩到目标大小")


def copy_file_atomic(source: Path, output_path: Path) -> None:
    fd, tmp_path = _create_temp_file(output_path.parent, prefix=".tmp_", suffix=".gif")
    os.close(fd)
    try:
        shutil.copyfile(source, tmp_path)
        os.replace(tmp_path, output_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _create_temp_file(
    directory: Path, prefix: str = ".tmp_", suffix: str = ".gif", attempts: int = 64
) -> tuple[int, Path]:
    """Create a unique temp file with bounded retries and a clear permission error.

    Windows Python 3.12's tempfile.mkstemp can loop for a very long time when
    os.open raises PermissionError and os.access() still reports the folder as
    writable (for example when a security product blocks writes). Use our own
    bounded retry loop so blocked output directories fail fast with an
    actionable error instead of spinning at 100% CPU.
    """
    flags = os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0)
    last_error: Optional[BaseException] = None
    for _ in range(max(1, attempts)):
        target = directory / f"{prefix}{uuid.uuid4().hex[:12]}{suffix}"
        try:
            return os.open(str(target), flags, 0o600), target
        except FileExistsError as exc:
            last_error = exc
            continue
        except PermissionError as exc:
            raise PermissionError(
                f"无法写入输出目录：{directory}。请换到程序目录下的 output 文件夹或其他可写目录，"
                "或检查 Windows 安全中心/杀毒软件是否拦截了本程序写入文件。"
            ) from exc
        except OSError as exc:
            raise OSError(f"无法在输出目录创建临时文件：{directory} ({exc})") from exc
    raise FileExistsError(f"无法在输出目录生成唯一临时文件：{directory}") from last_error


def _load_font(size: int = 12) -> ImageFont.ImageFont:
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def build_preview(
    previews: list[tuple[str, Image.Image]], output_path: Path
) -> Optional[Path]:
    if not previews:
        return None
    previews = previews[:MAX_PREVIEW_ITEMS]
    cols = min(6, len(previews))
    rows = (len(previews) + cols - 1) // cols
    cell = 180
    label_h = 26
    pad = 10
    width = cols * cell + (cols + 1) * pad
    height = rows * (cell + label_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (width, height), (24, 24, 28))
    draw = ImageDraw.Draw(sheet)
    font = _load_font(12)

    for index, (name, first_frame) in enumerate(previews):
        row, col = divmod(index, cols)
        x = pad + col * (cell + pad)
        y = pad + row * (cell + label_h + pad)
        tile = Image.new("RGBA", (cell, cell), (0, 0, 0, 0))
        thumb = first_frame.copy()
        thumb.thumbnail((cell - 8, cell - 8), Image.Resampling.LANCZOS)
        tile.alpha_composite(thumb, ((cell - thumb.width) // 2, (cell - thumb.height) // 2))
        # checkerboard so transparent GIFs are readable in the preview
        checker = Image.new("RGB", (cell, cell), (40, 40, 46))
        cdraw = ImageDraw.Draw(checker)
        step = 16
        for cy in range(0, cell, step):
            for cx in range(0, cell, step):
                if ((cx // step) + (cy // step)) % 2 == 0:
                    cdraw.rectangle(
                        (cx, cy, cx + step - 1, cy + step - 1), fill=(56, 56, 64)
                    )
        checker_rgba = checker.convert("RGBA")
        checker_rgba.alpha_composite(tile)
        sheet.paste(checker_rgba.convert("RGB"), (x, y))
        label = name if len(name) <= 30 else "…" + name[-29:]
        bbox = draw.textbbox((0, 0), label, font=font)
        text_w = bbox[2] - bbox[0]
        draw.text(
            (x + (cell - text_w) // 2, y + cell + 5),
            label,
            fill=(225, 225, 230),
            font=font,
        )
    sheet.save(output_path, "PNG")
    return output_path


def write_report(path: Path, manifest: dict) -> None:
    stats = manifest["stats"]
    items = manifest["items"]
    lines = [
        "表情转换 报告",
        f"生成时间: {manifest['generated_at']}",
        f"输入: {manifest['input']}",
        f"输出: {manifest['output']}",
        f"排序方式: {manifest.get('order', {}).get('label', '来源文件名自然顺序')}",
        "",
        f"扫描文件: {stats['scanned']}",
        f"成功转换: {stats['converted']}（其中直接复制 GIF: {stats['copied_gif']}，重新编码: {stats['encoded']}）",
        f"压缩为微信/QQ 兼容尺寸: {stats.get('compressed', 0)}",
        f"重复跳过: {stats['duplicates']}",
        f"失败: {stats['failed']}",
        f"不支持: {stats['unsupported']}",
        f"跳过缩略图/预览目录: {stats['skipped_directories']}",
        "",
        "—— 成功 ——",
    ]
    for item in items:
        if item["status"] == "converted":
            notes: list[str] = []
            if item.get("truncated"):
                notes.append("已截断帧数")
            if item.get("compressed"):
                notes.append(
                    f"已压缩 {item.get('source_width')}x{item.get('source_height')}"
                    f" → {item['width']}x{item['height']}"
                )
            extra = f"（{'；'.join(notes)}）" if notes else ""
            lines.append(
                f"[{item['action']}] {item['source_rel']} -> {item['output_file']} "
                f"[{item['source_format']}, {item['frames']} 帧, {item['width']}x{item['height']}]{extra}"
            )
    lines.extend(["", "—— 重复 ——"])
    for item in items:
        if item["status"] == "duplicate":
            lines.append(
                f"{item['source_rel']} 与 {item['duplicate_of']} 重复（按 {item['matched_by']}）"
            )
    lines.extend(["", "—— 失败 / 不支持 ——"])
    for item in items:
        if item["status"] in ("failed", "unsupported"):
            lines.append(f"[{item['status']}] {item['source_rel']}: {item['error']}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def process(
    input_path: Path,
    output_dir: Path,
    *,
    prefix: Optional[str] = None,
    recursive: bool = True,
    include_thumbnails: bool = False,
    exclude_dirs: Optional[list[str]] = None,
    keep_duplicates: bool = False,
    max_frames: int = 0,
    make_preview: bool = True,
    quiet: bool = False,
    log_callback: Optional[Callable[[str], None]] = None,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    cancel_event: Optional[Any] = None,
    workers: int = 0,
    use_client_order: bool = True,
    compress_large: bool = False,
) -> int:
    warnings.simplefilter("ignore", Image.DecompressionBombWarning)
    emit_lock = threading.Lock()

    def emit(message: str) -> None:
        with emit_lock:
            if log_callback is not None:
                log_callback(message)
            elif not quiet:
                print(message)

    def emit_error(message: str) -> None:
        with emit_lock:
            if log_callback is not None:
                log_callback("错误：" + message)
            else:
                print(message, file=sys.stderr)

    def report_progress(done: int, total: int, current: str = "") -> None:
        if progress_callback is not None:
            progress_callback(done, total, current)

    def is_cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    input_path = input_path.expanduser()
    output_dir = output_dir.expanduser()
    if not input_path.exists():
        emit_error(f"输入路径不存在：{input_path}")
        return 1
    input_path = input_path.resolve()
    if input_path.is_dir():
        source_prefix = input_path.name
    else:
        source_prefix = input_path.parent.name
    prefix = sanitize_prefix(prefix or source_prefix)
    output_dir = output_dir.resolve()
    if input_path.is_dir() and output_dir == input_path:
        emit_error("输出目录不能和输入目录相同，请换一个输出目录。")
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        probe_fd, probe_path = _create_temp_file(
            output_dir, prefix=".write_check_", suffix=""
        )
        os.close(probe_fd)
        probe_path.unlink(missing_ok=True)
    except OSError as exc:
        emit_error(str(exc))
        return 1

    report_progress(0, 0, "正在扫描文件")
    files, skipped_dirs = collect_files(
        input_path,
        output_dir,
        recursive,
        include_thumbnails,
        exclude_dirs or [],
    )
    if input_path.is_dir():
        files = filter_qq_system_resources(input_path, files)
    base_dir = input_path if input_path.is_dir() else input_path.parent

    order_info: dict[str, Any] = {
        "mode": "natural-filename",
        "status": "filename",
        "label": "来源文件名自然顺序",
        "matched": 0,
        "total": len(files),
    }
    if input_path.is_dir() and use_client_order:
        order_db = client_orders.find_qq_favorite_db(input_path)
        if order_db is not None:
            report_progress(0, len(files), "正在读取 QQ 收藏面板顺序…")
            emit("[排序] 正在读取 QQ 收藏面板顺序…")
            try:
                panel_order = client_orders.read_qq_client_order(
                    input_path, log=emit, cancel_event=cancel_event
                )
            except client_orders.ClientOrderCancelled:
                panel_order = None
                order_info.update(
                    status="cancelled",
                    label="来源文件名自然顺序（已停止读取 QQ 面板顺序）",
                )
                emit("[排序] 已停止读取 QQ 收藏面板顺序。")
            except client_orders.ClientOrderUnavailable as exc:
                panel_order = None
                order_info.update(
                    status="fallback",
                    label="来源文件名自然顺序（QQ 面板顺序未读取）",
                    message=str(exc),
                )
                emit(f"[排序] 无法读取 QQ 收藏面板顺序：{exc}")
                emit("[排序] 本次按来源文件名自然顺序输出。")
            if panel_order is not None:
                original_count = len(files)
                ordered, matched = _apply_client_panel_order(files, panel_order.ranks)
                if matched:
                    files = ordered
                    unmatched = original_count - matched
                    order_info.update(
                        mode=panel_order.kind,
                        status="client-panel",
                        label=panel_order.label,
                        matched=matched,
                        total=original_count,
                    )
                    if unmatched:
                        order_info["message"] = (
                            f"有 {unmatched} 个文件不在当前 QQ 收藏面板中，已排在最后。"
                        )
                        emit(f"[排序] {order_info['message']}")
                    emit(
                        f"[排序] 已按 QQ 收藏面板顺序排列：匹配 {matched}/{original_count} 个文件。"
                    )
                else:
                    order_info.update(
                        status="fallback",
                        label="来源文件名自然顺序（QQ 面板顺序未匹配）",
                        message="QQ 收藏面板中的表情文件与来源目录中的文件没有匹配项。",
                    )
                    emit("[排序] QQ 收藏面板顺序与来源文件没有匹配项，本次按文件名顺序输出。")
            report_progress(0, len(files), "准备扫描文件")

    items: list[dict] = []
    previews: list[tuple[str, Image.Image]] = []
    seen_bytes: dict[str, str] = {}
    seen_pixels: dict[str, str] = {}
    state_lock = threading.Lock()
    progress_lock = threading.Lock()
    completed_count = 0
    if workers and workers > 0:
        worker_count = workers
    else:
        worker_count = min(4, max(1, os.cpu_count() or 1))
    chunk_size = max(1, worker_count * 4)
    stats = {
        "scanned": len(files),
        "converted": 0,
        "copied_gif": 0,
        "encoded": 0,
        "duplicates": 0,
        "failed": 0,
        "unsupported": 0,
        "compressed": 0,
        "skipped_directories": len(skipped_dirs),
    }

    emit(f"输入: {input_path}")
    emit(f"输出: {output_dir}")
    emit(f"待扫描文件: {len(files)}；跳过目录: {len(skipped_dirs)}")
    report_progress(0, len(files), "准备扫描文件")

    def progress_done() -> int:
        with progress_lock:
            return completed_count

    def advance_progress(rel: str) -> None:
        nonlocal completed_count
        with progress_lock:
            completed_count += 1
            done = completed_count
        report_progress(done, len(files), rel)

    def process_one(
        position: int, source: Path
    ) -> tuple[Optional[dict], Optional[tuple[str, Image.Image]]]:
        try:
            rel = source.relative_to(base_dir).as_posix()
        except ValueError:
            rel = source.name
        if is_cancelled():
            return None, None
        report_progress(progress_done(), len(files), rel)
        fmt = sniff_format(source)
        if fmt is None:
            item = {
                "status": "unsupported",
                "source": str(source),
                "source_rel": rel,
                "error": "无法识别的图片格式（脚本不处理微信 4.x 加密库 / QQ marketface 等专有格式）",
            }
            emit(f"[{position}/{len(files)}] 跳过（不支持）: {rel}")
            advance_progress(rel)
            return item, None

        source_hash: Optional[str] = None
        pixel_hash: Optional[str] = None
        reserved = False
        output_name = ""
        output_path: Optional[Path] = None
        try:
            source_hash = sha256_file(source)
            if not keep_duplicates:
                with state_lock:
                    duplicate_of = seen_bytes.get(source_hash)
                if duplicate_of:
                    item = {
                        "status": "duplicate",
                        "source": str(source),
                        "source_rel": rel,
                        "source_format": fmt,
                        "sha256": source_hash,
                        "matched_by": "bytes",
                        "duplicate_of": duplicate_of,
                    }
                    emit(f"[{position}/{len(files)}] 重复（字节）: {rel} == {duplicate_of}")
                    advance_progress(rel)
                    return item, None

            frames, durations, loop, truncated, (width, height) = read_frames(
                source, max_frames=max_frames
            )
            pixel_hash = pixel_fingerprint(frames, durations, loop)
            with state_lock:
                duplicate_of = None
                matched_by = ""
                if not keep_duplicates:
                    if source_hash in seen_bytes:
                        duplicate_of = seen_bytes[source_hash]
                        matched_by = "bytes"
                    elif pixel_hash in seen_pixels:
                        duplicate_of = seen_pixels[pixel_hash]
                        matched_by = "pixels"
                if duplicate_of is None:
                    output_name = f"{prefix}_{position:04d}_{source_hash[:8]}.gif"
                    output_path = output_dir / output_name
                    if not keep_duplicates:
                        seen_bytes[source_hash] = output_name
                        seen_pixels[pixel_hash] = output_name
                        reserved = True

            if duplicate_of is not None:
                item = {
                    "status": "duplicate",
                    "source": str(source),
                    "source_rel": rel,
                    "source_format": fmt,
                    "sha256": source_hash,
                    "matched_by": matched_by,
                    "duplicate_of": duplicate_of,
                }
                if matched_by == "pixels":
                    item["pixel_sha256"] = pixel_hash
                label = "字节" if matched_by == "bytes" else "像素"
                emit(f"[{position}/{len(files)}] 重复（{label}）: {rel} == {duplicate_of}")
                advance_progress(rel)
                return item, None

            assert output_path is not None
            source_size = source.stat().st_size
            compression_info: Optional[dict] = None
            compressed = False
            if compress_large:
                oversized_gif_source = fmt == "gif" and (
                    width > COMPRESS_MAX_DIMENSION
                    or height > COMPRESS_MAX_DIMENSION
                    or source_size > COMPRESS_MAX_BYTES
                )
                if (
                    fmt == "gif"
                    and not truncated
                    and not oversized_gif_source
                ):
                    copy_file_atomic(source, output_path)
                    action = "copied"
                    output_width, output_height = width, height
                    output_frames = len(frames)
                    output_durations = durations
                    output_loop = loop
                    preview_frame = frames[0].copy() if make_preview else None
                else:
                    action = "encoded"
                    normal_output_too_large = False
                    needs_resize = (
                        width > COMPRESS_MAX_DIMENSION
                        or height > COMPRESS_MAX_DIMENSION
                    )
                    if not (oversized_gif_source or needs_resize):
                        # Try the normal high-quality encode first; most small
                        # images never need the shared-palette compression path.
                        save_gif(frames, durations, loop, output_path)
                        normal_output_too_large = (
                            output_path.stat().st_size > COMPRESS_MAX_BYTES
                        )
                        output_width, output_height = width, height
                        output_frames = len(frames)
                        output_durations = durations
                        output_loop = loop
                        preview_frame = frames[0].copy() if make_preview else None
                    if oversized_gif_source or needs_resize or normal_output_too_large:
                        limited = save_gif_limited(
                            frames,
                            durations,
                            loop,
                            output_path,
                        )
                        output_width = int(limited["width"])
                        output_height = int(limited["height"])
                        output_frames = int(limited["frames"])
                        output_durations = list(limited["durations"])
                        output_loop = int(limited["loop"])
                        preview_frame = (
                            limited["preview_frame"] if make_preview else None
                        )
                        compression_info = limited["compression"]
                        compressed = bool(
                            compression_info.get("reduced")
                            or oversized_gif_source
                            or normal_output_too_large
                        )
            else:
                if fmt == "gif" and not truncated:
                    copy_file_atomic(source, output_path)
                    action = "copied"
                else:
                    save_gif(frames, durations, loop, output_path)
                    action = "encoded"
                output_width, output_height = width, height
                output_frames = len(frames)
                output_durations = durations
                output_loop = loop
                preview_frame = frames[0].copy() if make_preview else None

            item = {
                "status": "converted",
                "action": action,
                "source": str(source),
                "source_rel": rel,
                "source_format": fmt,
                "source_bytes": source_size,
                "output_path": str(output_path),
                "output_file": output_name,
                "output_bytes": output_path.stat().st_size,
                "sha256": source_hash,
                "pixel_sha256": pixel_hash,
                "width": output_width,
                "height": output_height,
                "source_width": width,
                "source_height": height,
                "frames": output_frames,
                "source_frames": len(frames),
                "is_animated": output_frames > 1,
                "total_duration_ms": sum(output_durations),
                "loop": output_loop,
                "truncated": truncated,
                "compressed": compressed,
            }
            if compressed and compression_info is not None:
                item["compression"] = compression_info
            preview = (
                (output_name, preview_frame) if make_preview and preview_frame is not None else None
            )
            trunc = "（截断）" if truncated else ""
            comp = ""
            if compressed:
                comp = (
                    f"；压缩 {width}x{height} → {output_width}x{output_height}，"
                    f"{source_size / 1024:.0f}KB → {output_path.stat().st_size / 1024:.0f}KB，"
                    f"{len(frames)} → {output_frames} 帧"
                )
            emit(
                f"[{position}/{len(files)}] OK [{fmt}] {rel} -> "
                f"{output_name} ({output_frames} 帧{trunc}{comp})"
            )
            advance_progress(rel)
            return item, preview
        except Exception as exc:  # keep batch going on a bad file
            if reserved and output_name:
                with state_lock:
                    if source_hash is not None and seen_bytes.get(source_hash) == output_name:
                        del seen_bytes[source_hash]
                    if pixel_hash is not None and seen_pixels.get(pixel_hash) == output_name:
                        del seen_pixels[pixel_hash]
            item = {
                "status": "failed",
                "source": str(source),
                "source_rel": rel,
                "source_format": fmt,
                "error": f"{type(exc).__name__}: {exc}",
            }
            emit(f"[{position}/{len(files)}] 失败: {rel} ({type(exc).__name__}: {exc})")
            advance_progress(rel)
            return item, None

    cancelled = False
    with ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="sticker") as executor:
        for start in range(0, len(files), chunk_size):
            if is_cancelled():
                cancelled = True
                break
            chunk: list[tuple[int, Path]] = [
                (position, files[position - 1])
                for position in range(start + 1, min(start + chunk_size, len(files)) + 1)
            ]
            results = list(executor.map(lambda pair: process_one(pair[0], pair[1]), chunk))
            for item, preview in results:
                if item is None:
                    continue
                items.append(item)
                status = item["status"]
                if status == "converted":
                    stats["converted"] += 1
                    if item.get("compressed"):
                        stats["compressed"] += 1
                    if item.get("action") == "copied":
                        stats["copied_gif"] += 1
                    else:
                        stats["encoded"] += 1
                elif status == "duplicate":
                    stats["duplicates"] += 1
                elif status == "failed":
                    stats["failed"] += 1
                elif status == "unsupported":
                    stats["unsupported"] += 1
                if preview is not None and len(previews) < MAX_PREVIEW_ITEMS:
                    previews.append(preview)
            if is_cancelled():
                cancelled = True
                break

    manifest = {
        "schema": "sticker-gif-converter/1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "cancelled": cancelled,
        "input": str(input_path),
        "output": str(output_dir),
        "options": {
            "prefix": prefix,
            "recursive": recursive,
            "include_thumbnails": include_thumbnails,
            "exclude_dirs": exclude_dirs or [],
            "keep_duplicates": keep_duplicates,
            "max_frames": max_frames,
            "workers": worker_count,
            "source_order": order_info["mode"],
            "use_client_order": use_client_order,
            "compress_large": compress_large,
            "compress_max_dimension": COMPRESS_MAX_DIMENSION,
            "compress_max_bytes": COMPRESS_MAX_BYTES,
        },
        "order": order_info,
        "stats": stats,
        "items": items,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_report(output_dir / "report.txt", manifest)
    if make_preview and previews:
        build_preview(previews, output_dir / "preview.png")
        manifest["preview"] = "preview.png"
        (output_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    emit("")
    emit(f"排序方式: {order_info['label']}")
    if order_info.get("message"):
        emit(f"排序提示: {order_info['message']}")
    emit(
        f"{'已停止' if cancelled else '完成'}：转换 {stats['converted']}，"
        f"压缩 {stats['compressed']}，重复 {stats['duplicates']}，"
        f"失败 {stats['failed']}，不支持 {stats['unsupported']}"
    )
    emit(f"报告: {output_dir / 'report.txt'}")
    if make_preview and previews:
        emit(f"预览: {output_dir / 'preview.png'}")
    if not cancelled:
        report_progress(len(files), len(files), "")
    return 0 if (stats["converted"] or stats["duplicates"]) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="把 QQ / 微信表情缓存批量转换为 GIF（只读输入，不修改客户端目录）",
    )
    parser.add_argument("input", type=Path, help="输入文件夹或单个文件")
    parser.add_argument(
        "-o", "--output", type=Path, default=None,
        help="输出文件夹；默认在输入旁边生成 <名称>_gif",
    )
    parser.add_argument(
        "--prefix", default=None,
        help="输出文件名前缀；默认取输入文件夹名（非 ASCII 字符替换为 sticker）",
    )
    parser.add_argument(
        "--no-recursive", action="store_true", help="只扫描输入文件夹第一层",
    )
    parser.add_argument(
        "--include-thumbnails", action="store_true",
        help="默认跳过 Thumb/Preview 目录；加上后也处理它们",
    )
    parser.add_argument(
        "--exclude-dir", action="append", default=[],
        help="额外跳过指定目录名（可重复）",
    )
    parser.add_argument(
        "--keep-duplicates", action="store_true",
        help="不去重，全部转换",
    )
    parser.add_argument(
        "--max-frames", type=int, default=0,
        help="每个动图最多保留多少帧（0=不限制）",
    )
    parser.add_argument(
        "--workers", type=int, default=0,
        help="并发转换线程数（0=自动，最多 4）",
    )
    parser.add_argument(
        "--no-preview", action="store_true", help="不生成 preview.png",
    )
    parser.add_argument(
        "--filename-order", action="store_true",
        help="不使用 QQ 收藏面板顺序，只按来源文件名自然顺序输出",
    )
    parser.add_argument(
        "--compress-large",
        action="store_true",
        help=(
            f"压缩超大表情：最长边超过 {COMPRESS_MAX_DIMENSION}px 或文件超过 "
            f"{COMPRESS_MAX_BYTES // 1024 // 1024}MB 时，缩放到微信/QQ 自定义表情兼容尺寸"
        ),
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="只打印最终汇总")
    return parser


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.max_frames < 0:
        parser.error("--max-frames 不能为负数")
    if args.workers < 0:
        parser.error("--workers 不能为负数")
    output = args.output or default_output_path(args.input)
    try:
        return process(
            args.input,
            output,
            prefix=args.prefix,
            recursive=not args.no_recursive,
            include_thumbnails=args.include_thumbnails,
            exclude_dirs=args.exclude_dir,
            keep_duplicates=args.keep_duplicates,
            max_frames=args.max_frames,
            make_preview=not args.no_preview,
            quiet=args.quiet,
            workers=args.workers,
            use_client_order=not args.filename_order,
            compress_large=args.compress_large,
        )
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from PIL import Image

PROJECT_DIR = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_DIR / "convert_to_gif.py"
sys.path.insert(0, str(PROJECT_DIR))
import convert_to_gif as app  # noqa: E402


def make_frames(size=(32, 32)):
    red = Image.new("RGBA", size, (220, 30, 30, 255))
    blue = Image.new("RGBA", size, (30, 60, 220, 128))
    return [red, blue]


class SniffTests(unittest.TestCase):
    def test_sniff_formats_without_extensions(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = make_frames()
            gif_path = root / "a"
            frames[0].save(gif_path, format="GIF", save_all=True, append_images=frames[1:], duration=100, loop=0)
            self.assertEqual(app.sniff_format(gif_path), "gif")
            png_path = root / "b"
            frames[0].save(png_path, format="PNG")
            self.assertEqual(app.sniff_format(png_path), "png")
            apng_path = root / "c"
            frames[0].save(apng_path, format="PNG", save_all=True, append_images=frames[1:], duration=100, loop=0)
            self.assertEqual(app.sniff_format(apng_path), "apng")
            webp_path = root / "d"
            frames[0].save(webp_path, format="WEBP")
            self.assertEqual(app.sniff_format(webp_path), "webp")
            jpg_path = root / "e"
            frames[0].convert("RGB").save(jpg_path, format="JPEG")
            self.assertEqual(app.sniff_format(jpg_path), "jpeg")
            self.assertIsNone(app.sniff_format(root / "missing"))


class ConvertTests(unittest.TestCase):
    def run_cli(self, input_path: Path, *extra: str):
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        return subprocess.run(
            [sys.executable, str(SCRIPT), str(input_path), *extra],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

    def test_static_png_with_transparency_to_single_frame_gif(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "sticker"
            src.mkdir()
            image = Image.new("RGBA", (32, 32), (0, 0, 0, 0))
            image.paste((220, 30, 30, 255), (8, 8, 24, 24))
            image.save(src / "no_ext", format="PNG")
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            gifs = list(out.glob("*.gif"))
            self.assertEqual(len(gifs), 1)
            with Image.open(gifs[0]) as im:
                self.assertFalse(getattr(im, "is_animated", False))
                self.assertEqual(im.size, (32, 32))
                im.load()
                rgba = im.convert("RGBA")
                self.assertEqual(rgba.getpixel((0, 0))[3], 0)
                self.assertGreater(rgba.getpixel((16, 16))[3], 200)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["stats"]["converted"], 1)
            self.assertEqual(manifest["items"][0]["source_format"], "png")

    def test_natural_filename_order_controls_output_numbering(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "sticker_pack"
            src.mkdir()
            for name, color in (
                ("表情10.png", (10, 200, 30)),
                ("表情2.png", (20, 40, 200)),
                ("表情1.png", (200, 30, 40)),
            ):
                Image.new("RGB", (12, 12), color).save(src / name)
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                [item["source_rel"] for item in manifest["items"]],
                ["表情1.png", "表情2.png", "表情10.png"],
            )
            for position, item in enumerate(manifest["items"], 1):
                self.assertTrue(
                    item["output_file"].startswith(
                        f"sticker_pack_{position:04d}_"
                    )
                )
            self.assertEqual(
                manifest["options"]["source_order"], "natural-filename"
            )
            first_gif = out / manifest["items"][0]["output_file"]
            with Image.open(first_gif) as image:
                self.assertGreater(image.convert("RGB").getpixel((6, 6))[0], 150)

    def test_natural_sort_handles_text_and_numbers(self):
        names = [
            "sticker10.png",
            "Sticker2.png",
            "sticker1.png",
            "sticker02.png",
            "pack10_2.png",
            "pack2_10.png",
            "pack2_2.png",
        ]
        self.assertEqual(
            sorted(names, key=app._natural_sort_key),
            [
                "pack2_2.png",
                "pack2_10.png",
                "pack10_2.png",
                "sticker1.png",
                "sticker02.png",
                "Sticker2.png",
                "sticker10.png",
            ],
        )

    def test_compress_large_is_optional_and_respects_compatibility_limits(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "large"
            src.mkdir()
            gradient = Image.linear_gradient("L").resize((1100, 700))
            colored = Image.merge(
                "RGB", (gradient, gradient.rotate(180), gradient)
            ).convert("RGBA")
            image = Image.new("RGBA", (1200, 800), (0, 0, 0, 0))
            image.paste(colored, (50, 50))
            image.save(src / "large.png")
            out = root / "out"
            out2 = root / "out2"

            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                (manifest["items"][0]["width"], manifest["items"][0]["height"]),
                (1200, 800),
            )
            self.assertFalse(manifest["options"]["compress_large"])
            self.assertFalse(manifest["items"][0]["compressed"])

            result = self.run_cli(
                src, "-o", str(out2), "--no-preview", "--compress-large"
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            manifest = json.loads((out2 / "manifest.json").read_text(encoding="utf-8"))
            item = manifest["items"][0]
            self.assertTrue(manifest["options"]["compress_large"])
            self.assertTrue(item["compressed"])
            self.assertEqual(manifest["stats"]["compressed"], 1)
            self.assertLessEqual(max(item["width"], item["height"]), 1024)
            self.assertLessEqual(item["output_bytes"], app.COMPRESS_MAX_BYTES)
            self.assertEqual((item["source_width"], item["source_height"]), (1200, 800))
            self.assertIn("压缩为微信/QQ 兼容尺寸: 1", (out2 / "report.txt").read_text(encoding="utf-8"))
            with Image.open(out2 / item["output_file"]) as compressed:
                self.assertLessEqual(max(compressed.size), 1024)
                rgba = compressed.convert("RGBA")
                self.assertEqual(rgba.getpixel((0, 0))[3], 0)

    def test_compress_large_leaves_small_gif_byte_identical(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            frames = make_frames()
            gif_path = src / "small.gif"
            frames[0].save(
                gif_path,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=100,
                loop=0,
            )
            out = root / "out"
            result = self.run_cli(
                src, "-o", str(out), "--no-preview", "--compress-large"
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            item = manifest["items"][0]
            self.assertEqual(item["action"], "copied")
            self.assertFalse(item["compressed"])
            self.assertEqual(
                (out / item["output_file"]).read_bytes(), gif_path.read_bytes()
            )

    def test_compress_large_shrinks_oversized_animation(self):
        import random
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            rng = random.Random(99)
            frames = [
                Image.frombytes("RGBA", (440, 440), rng.randbytes(440 * 440 * 4))
                for _ in range(10)
            ]
            durations = [100] * 10
            data = app._encode_gif_bytes_shared(
                frames, durations, 0, colors=256, dither=True, optimize=False
            )
            self.assertGreater(len(data), app.COMPRESS_MAX_BYTES)
            (src / "big_anim.gif").write_bytes(data)
            out = root / "out"
            result = self.run_cli(
                src, "-o", str(out), "--no-preview", "--compress-large"
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            item = manifest["items"][0]
            self.assertTrue(item["compressed"])
            self.assertEqual(item["source_frames"], 10)
            self.assertLessEqual(item["output_bytes"], app.COMPRESS_MAX_BYTES)
            self.assertLessEqual(max(item["width"], item["height"]), 1024)
            with Image.open(out / item["output_file"]) as compressed:
                self.assertEqual(getattr(compressed, "n_frames", 1), item["frames"])
                self.assertLessEqual(
                    (out / item["output_file"]).stat().st_size,
                    app.COMPRESS_MAX_BYTES,
                )

    def test_thin_frames_merges_durations(self):
        frames = [Image.new("RGBA", (8, 8), (i, i, i, 255)) for i in range(3)]
        thinned, durations = app._thin_frames(frames, [100, 150, 200], 2)
        self.assertEqual(len(thinned), 2)
        self.assertEqual(durations, [250, 200])
        single, single_durations = app._thin_frames(frames, [100, 150, 200], 3)
        self.assertEqual(len(single), 1)
        self.assertEqual(single_durations, [0])

    def test_qq_panel_order_controls_output_numbering(self):
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "personal_emoji"
            src.mkdir()
            names = ["A" * 32 + ".jpg", "B" * 32 + ".jpg", "C" * 32 + ".jpg"]
            for index, name in enumerate(names):
                Image.new("RGB", (12, 12), (30 * index, 80, 160)).save(
                    src / name, format="PNG"
                )
            panel = app.client_orders.ClientPanelOrder(
                kind="qq-client-panel",
                label="QQ 收藏面板顺序",
                ranks={"C" * 32: 0, "A" * 32: 1, "B" * 32: 2},
            )
            out = root / "out"
            with mock.patch.object(
                app.client_orders, "find_qq_favorite_db", return_value=root / "emoji.db"
            ), mock.patch.object(
                app.client_orders, "read_qq_client_order", return_value=panel
            ):
                code = app.process(src, out, quiet=True, make_preview=False)
            self.assertEqual(code, 0)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                [item["source_rel"] for item in manifest["items"]],
                [f"C{'C' * 31}.jpg", f"A{'A' * 31}.jpg", f"B{'B' * 31}.jpg"],
            )
            self.assertEqual(manifest["options"]["source_order"], "qq-client-panel")
            self.assertEqual(manifest["order"]["status"], "client-panel")
            self.assertEqual(manifest["order"]["matched"], 3)

    def test_qq_panel_failure_marks_filename_fallback(self):
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "personal_emoji"
            src.mkdir()
            for name in ("b.jpg", "a.jpg"):
                Image.new("RGB", (12, 12), (30, 80, 160)).save(src / name, format="PNG")
            out = root / "out"
            with mock.patch.object(
                app.client_orders, "find_qq_favorite_db", return_value=root / "emoji.db"
            ), mock.patch.object(
                app.client_orders,
                "read_qq_client_order",
                side_effect=app.client_orders.ClientOrderUnavailable("QQ 未运行"),
            ):
                code = app.process(src, out, quiet=True, make_preview=False)
            self.assertEqual(code, 0)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(
                [item["source_rel"] for item in manifest["items"]],
                ["a.jpg", "b.jpg"],
            )
            self.assertEqual(manifest["order"]["status"], "fallback")
            self.assertIn("QQ 未运行", manifest["order"]["message"])

    def test_apng_to_animated_gif_keeps_frames_and_durations(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            frames = make_frames()
            frames[0].save(
                src / "anim_no_ext",
                format="PNG",
                save_all=True,
                append_images=frames[1:],
                duration=[100, 250],
                loop=0,
            )
            out = root / "out"
            result = self.run_cli(src, "-o", str(out))
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            gif = next(out.glob("*.gif"))
            with Image.open(gif) as im:
                self.assertTrue(im.is_animated)
                self.assertEqual(im.n_frames, 2)
                self.assertEqual(im.info.get("loop"), 0)
                durations = []
                colors = []
                for i in range(im.n_frames):
                    im.seek(i)
                    im.load()
                    durations.append(im.info.get("duration"))
                    colors.append(im.convert("RGBA").getpixel((16, 16)))
            self.assertEqual(durations, [100, 250])
            self.assertGreater(colors[0][0], 150)
            self.assertGreater(colors[1][2], 150)
            self.assertTrue((out / "preview.png").exists())

    def test_gif_input_is_copied_unchanged_and_dedupe_works(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            frames = make_frames()
            gif_path = src / "raw_no_ext"
            frames[0].save(
                gif_path,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=100,
                loop=0,
            )
            (src / "copy_no_ext").write_bytes(gif_path.read_bytes())
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            gifs = list(out.glob("*.gif"))
            self.assertEqual(len(gifs), 1)
            self.assertEqual(gifs[0].read_bytes(), gif_path.read_bytes())
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["stats"]["converted"], 1)
            self.assertEqual(manifest["stats"]["duplicates"], 1)
            duplicate = next(i for i in manifest["items"] if i["status"] == "duplicate")
            self.assertEqual(duplicate["matched_by"], "bytes")

    def test_pixel_duplicate_and_failure_do_not_stop_batch(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            image = Image.new("RGB", (20, 20), (10, 120, 200))
            image.save(src / "one.png", format="PNG")
            image.save(src / "two", format="BMP")
            (src / "garbage").write_bytes(b"not an image at all")
            broken = src / "broken.png"
            broken.write_bytes(b"\x89PNG\r\n\x1a\n" + b"broken-data")
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["stats"]["converted"], 1)
            self.assertEqual(manifest["stats"]["duplicates"], 1)
            dup = next(i for i in manifest["items"] if i["status"] == "duplicate")
            self.assertEqual(dup["matched_by"], "pixels")
            self.assertEqual(manifest["stats"]["failed"], 1)
            self.assertEqual(manifest["stats"]["unsupported"], 1)
            self.assertTrue((out / "report.txt").exists())

    def test_thumbnail_dirs_are_skipped_by_default_and_included_on_request(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            (src / "Thumb").mkdir(parents=True)
            (src / "Ori").mkdir(parents=True)
            Image.new("RGB", (16, 16), (1, 2, 3)).save(src / "Thumb" / "t.png")
            Image.new("RGB", (16, 16), (4, 5, 6)).save(src / "Ori" / "o.png")
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertEqual(len(list(out.glob("*.gif"))), 1)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["stats"]["skipped_directories"], 1)
            out2 = root / "out2"
            result2 = self.run_cli(
                src, "-o", str(out2), "--no-preview", "--include-thumbnails"
            )
            self.assertEqual(result2.returncode, 0, result2.stderr + result2.stdout)
            self.assertEqual(len(list(out2.glob("*.gif"))), 2)

    def test_animated_webp_is_supported(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            frames = make_frames()
            frames[0].save(
                src / "a_webp_no_ext",
                format="WEBP",
                save_all=True,
                append_images=frames[1:],
                duration=[100, 200],
                loop=0,
            )
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            gif = next(out.glob("*.gif"))
            with Image.open(gif) as im:
                self.assertEqual(getattr(im, "n_frames", 1), 2)
                self.assertEqual(im.info.get("loop"), 0)

    def test_max_frames_reencodes_gif_and_refuses_same_output_dir(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            src.mkdir()
            frames = make_frames()
            gif_path = src / "anim"
            frames[0].save(
                gif_path,
                format="GIF",
                save_all=True,
                append_images=frames[1:],
                duration=100,
                loop=0,
            )
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview", "--max-frames", "1")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            gif = next(out.glob("*.gif"))
            with Image.open(gif) as im:
                self.assertEqual(getattr(im, "n_frames", 1), 1)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["items"][0]["action"], "encoded")
            self.assertTrue(manifest["items"][0]["truncated"])
            same = self.run_cli(src, "-o", str(src), "--no-preview")
            self.assertEqual(same.returncode, 1)

    def test_qq_system_cache_uses_one_variant_per_emoji(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "BaseEmojiSyastems"
            resource = src / "EmojiSystermResource"
            frames = make_frames()
            for emoji_id, animated in (("101", True), ("102", False)):
                (resource / emoji_id / "apng").mkdir(parents=True)
                (resource / emoji_id / "png").mkdir(parents=True)
                (resource / emoji_id / "lottie").mkdir(parents=True)
                (resource / emoji_id / "lottie" / f"{emoji_id}.json").write_text("{}", encoding="utf-8")
                if animated:
                    frames[0].save(
                        resource / emoji_id / "apng" / f"{emoji_id}.png",
                        format="PNG", save_all=True, append_images=frames[1:],
                        duration=100, loop=0,
                    )
                Image.new("RGB", (24, 24), (10, 20, 30)).save(
                    resource / emoji_id / "png" / f"{emoji_id}.png"
                )
                Image.new("RGB", (48, 48), (40, 50, 60)).save(
                    resource / emoji_id / "png" / f"{emoji_id}_0.png"
                )
            thumbtemp = src / "ThumbTemp"
            thumbtemp.mkdir()
            (thumbtemp / "cache.zip").write_bytes(b"PK\x03\x04not-an-image")
            out = root / "out"
            result = self.run_cli(src, "-o", str(out), "--no-preview")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            gifs = sorted(out.glob("*.gif"))
            self.assertEqual(len(gifs), 2)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["stats"]["scanned"], 2)
            self.assertEqual(manifest["stats"]["converted"], 2)
            animated_found = False
            for gif in gifs:
                with Image.open(gif) as im:
                    animated_found = animated_found or getattr(im, "n_frames", 1) > 1
            self.assertTrue(animated_found)

    def test_temp_file_permission_error_fails_fast(self):
        from unittest import mock

        with mock.patch("os.open", side_effect=PermissionError(13, "denied")) as mocked:
            with self.assertRaises(PermissionError) as ctx:
                app._create_temp_file(Path("C:/not-writable"))
            self.assertEqual(mocked.call_count, 1)
            self.assertIn("无法写入输出目录", str(ctx.exception))


if __name__ == "__main__":
    unittest.main(verbosity=2)

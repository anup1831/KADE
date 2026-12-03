from __future__ import annotations

import hashlib
import io
import json
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps, ImageStat
from pillow_heif import register_heif_opener

from kade.core.paths import DATA, CONFIG, ensure_directories
from .models import Capture, ProcessResult

RAW_EXTS = {".nef", ".cr2", ".cr3", ".arw", ".dng", ".raf", ".orf", ".rw2"}
HEIF_EXTS = {".heic", ".heif"}
STANDARD_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"} | HEIF_EXTS
JPEG_EXTS = {".jpg", ".jpeg"}
ProgressFn = Callable[[int, int, str], None]


class ImageStudioEngine:
    def __init__(self):
        register_heif_opener()
        ensure_directories()
        cfg = json.loads((CONFIG / "image_profiles.json").read_text(encoding="utf-8"))
        self.processing = cfg["processing"]
        self.background_removal = cfg.get("background_removal", {})
        self.modes = cfg["modes"]
        self.exports = cfg["exports"]
        self.background_dir = CONFIG / "background_presets"
        self.background_dir.mkdir(parents=True, exist_ok=True)
        self._rembg_sessions = {}
        self._preview_cutout_cache = {}

    def available_backgrounds(self):
        return [
            p for p in sorted(self.background_dir.iterdir())
            if p.is_file() and p.suffix.lower() in STANDARD_EXTS
        ]

    def rembg_available(self):
        try:
            import rembg  # noqa: F401
            return True
        except Exception:
            return False

    def scan_folder(self, folder: Path):
        if not folder.exists() or not folder.is_dir():
            raise FileNotFoundError(f"Input folder not found: {folder}")

        groups = defaultdict(list)
        for p in sorted(folder.iterdir()):
            if p.is_file() and p.suffix.lower() in RAW_EXTS | STANDARD_EXTS:
                groups[p.stem.lower()].append(p)

        out = []
        for stem, items in sorted(groups.items()):
            raws = [p for p in items if p.suffix.lower() in RAW_EXTS]
            std = [p for p in items if p.suffix.lower() in STANDARD_EXTS - HEIF_EXTS]
            jpg = [p for p in std if p.suffix.lower() in JPEG_EXTS]

            if raws and jpg:
                out.append(Capture(stem, "raw+jpeg", raws[0], jpg[0]))
            elif raws:
                out.append(Capture(stem, "raw", raws[0], None))
            elif std:
                out.append(Capture(stem, "standard", None, std[0]))
            # Keep HEIC and its same-stem JPEG distinct.
            for image in items:
                if image.suffix.lower() in HEIF_EXTS:
                    out.append(Capture(image.name.lower(), "standard", None, image))
        return out

    def _native_raw_convert(self, path):
        raw_dir = DATA / "work/raw_converted"
        raw_dir.mkdir(parents=True, exist_ok=True)

        decoded = raw_dir / f"{path.stem}_decoded.jpg"

        if decoded.exists() and decoded.stat().st_mtime >= path.stat().st_mtime:
            return decoded

        result = subprocess.run(
            [
                "sips",
                "-s", "format", "jpeg",
                "-s", "formatOptions", "best",
                str(path),
                "--out", str(decoded),
            ],
            capture_output=True,
            text=True,
        )

        if result.returncode != 0 or not decoded.exists():
            raise RuntimeError(
                result.stderr.strip() or f"RAW conversion failed for {path.name}"
            )

        return decoded


    def suggest_auto_finish(self, capture):
        source, _ = self._resolve_source(capture)

        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened).convert("RGB")

        sample = image.copy()
        sample.thumbnail((700, 700), Image.Resampling.BILINEAR)

        arr = np.asarray(sample, dtype=np.float32)

        lum = (
            0.2126 * arr[..., 0]
            + 0.7152 * arr[..., 1]
            + 0.0722 * arr[..., 2]
        )

        mean_luma = float(np.mean(lum))
        p10 = float(np.percentile(lum, 10))
        p90 = float(np.percentile(lum, 90))

        brightness = 0.0
        if mean_luma < 120:
            brightness = min(
                30.0,
                (130.0 - mean_luma) * 0.42,
            )
        elif mean_luma > 175:
            brightness = max(
                -10.0,
                (165.0 - mean_luma) * 0.20,
            )

        shadows = 0.0
        if p10 < 50:
            shadows = min(
                22.0,
                (55.0 - p10) * 0.42,
            )

        highlights = 0.0
        if p90 > 225:
            highlights = max(
                -20.0,
                -(p90 - 220.0) * 0.42,
            )

        return {
            "brightness_boost": round(brightness, 1),
            "lighting_balance": 22.0,
            "highlights": round(highlights, 1),
            "shadows": round(shadows, 1),
            "vibrance": 12.0,
            "saturation": 0.0,
            "corner_light": 0.0,
        }

    @staticmethod
    def _luminance(image):
        sample = image.convert("RGB")
        sample.thumbnail((400, 400), Image.Resampling.LANCZOS)
        return float(ImageStat.Stat(sample.convert("L")).mean[0])

    def _equalize_subject_illumination(self, rgba, lighting_balance):
        """Mask-aware broad illumination correction.

        lighting_balance=0 is truly neutral. Only visible garment pixels
        contribute to the estimated light field, so transparent/background
        pixels cannot create a false dark centre or bright edge.
        """
        strength = max(0.0, min(1.0, float(lighting_balance) / 100.0))
        rgba = rgba.convert("RGBA")
        if strength <= 0.001:
            return rgba

        rgb_full = np.asarray(rgba.convert("RGB"), dtype=np.float32)
        alpha_full_img = rgba.getchannel("A")
        alpha_full = np.asarray(alpha_full_img, dtype=np.float32) / 255.0

        work = rgba.copy()
        max_side = 720
        if max(work.size) > max_side:
            work.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)

        work_rgb = np.asarray(work.convert("RGB"), dtype=np.float32)
        work_alpha = np.asarray(work.getchannel("A"), dtype=np.float32) / 255.0
        lum = (
            0.2126 * work_rgb[..., 0]
            + 0.7152 * work_rgb[..., 1]
            + 0.0722 * work_rgb[..., 2]
        )
        mask = np.clip((work_alpha - 0.05) / 0.95, 0.0, 1.0)

        lum_weighted = Image.fromarray(
            np.clip(lum * mask, 0, 255).astype(np.uint8), "L"
        )
        mask_img = Image.fromarray(
            np.clip(mask * 255.0, 0, 255).astype(np.uint8), "L"
        )

        radius = max(12, int(max(work.size) * 0.16))
        blurred_lum = np.asarray(
            lum_weighted.filter(ImageFilter.GaussianBlur(radius=radius)),
            dtype=np.float32,
        )
        blurred_mask = np.asarray(
            mask_img.filter(ImageFilter.GaussianBlur(radius=radius)),
            dtype=np.float32,
        ) / 255.0

        field = blurred_lum / np.maximum(blurred_mask, 0.08)
        valid = field[mask > 0.35]
        if valid.size < 100:
            return rgba

        target = float(np.median(valid))
        raw_gain = target / np.maximum(field, 24.0)
        gain_small = 1.0 + strength * (raw_gain - 1.0)
        gain_small = np.clip(gain_small, 0.72, 1.42)

        encoded = np.clip(
            (gain_small - 0.72) / (1.42 - 0.72) * 65535.0,
            0,
            65535,
        ).astype(np.uint16)
        gain_img = Image.fromarray(encoded).resize(
            rgba.size, Image.Resampling.BILINEAR
        )
        gain = (
            np.asarray(gain_img, dtype=np.float32) / 65535.0
            * (1.42 - 0.72)
            + 0.72
        )
        gain = 1.0 + (gain - 1.0) * alpha_full

        corrected = np.clip(
            rgb_full * gain[..., None], 0, 255
        ).astype(np.uint8)
        result = Image.fromarray(corrected, "RGB").convert("RGBA")
        result.putalpha(alpha_full_img)
        return result

    @staticmethod
    def _apply_highlights_shadows(rgba, highlights=0.0, shadows=0.0):
        h = np.clip(float(highlights), -100.0, 100.0) / 100.0
        s = np.clip(float(shadows), -100.0, 100.0) / 100.0

        if abs(h) < 0.001 and abs(s) < 0.001:
            return rgba.convert("RGBA")

        rgba = rgba.convert("RGBA")
        alpha = np.asarray(rgba.getchannel("A"), dtype=np.uint8)
        rgb = np.asarray(rgba.convert("RGB"), dtype=np.float32)

        lum = (
            0.2126 * rgb[..., 0]
            + 0.7152 * rgb[..., 1]
            + 0.0722 * rgb[..., 2]
        ) / 255.0

        highlight_mask = np.clip((lum - 0.45) / 0.55, 0.0, 1.0)
        shadow_mask = np.clip((0.55 - lum) / 0.55, 0.0, 1.0)

        gain = np.ones_like(lum, dtype=np.float32)
        gain += h * 0.45 * highlight_mask
        gain += s * 0.55 * shadow_mask
        gain = np.clip(gain, 0.55, 1.55)

        corrected = np.clip(rgb * gain[..., None], 0, 255).astype(np.uint8)
        out = Image.fromarray(corrected, "RGB").convert("RGBA")
        out.putalpha(Image.fromarray(alpha, "L"))
        return out

    @staticmethod
    def _apply_color_controls(rgba, saturation=0.0, vibrance=0.0):
        sat = np.clip(float(saturation), -100.0, 100.0) / 100.0
        vib = np.clip(float(vibrance), -100.0, 100.0) / 100.0

        if abs(sat) < 0.001 and abs(vib) < 0.001:
            return rgba.convert("RGBA")

        rgba = rgba.convert("RGBA")
        alpha = rgba.getchannel("A")
        rgb = np.asarray(rgba.convert("RGB"), dtype=np.float32) / 255.0

        gray = (
            0.2126 * rgb[..., 0]
            + 0.7152 * rgb[..., 1]
            + 0.0722 * rgb[..., 2]
        )[..., None]

        # Normal saturation: uniform chroma scaling.
        sat_factor = 1.0 + sat
        rgb = gray + (rgb - gray) * sat_factor

        # Vibrance prefers less-saturated pixels and protects already vivid colours.
        maxc = rgb.max(axis=2, keepdims=True)
        minc = rgb.min(axis=2, keepdims=True)
        chroma = np.clip(maxc - minc, 0.0, 1.0)
        vib_weight = 1.0 - chroma
        vib_factor = 1.0 + vib * vib_weight
        rgb = gray + (rgb - gray) * vib_factor

        rgb = np.clip(rgb * 255.0, 0, 255).astype(np.uint8)

        out = Image.fromarray(rgb, "RGB").convert("RGBA")
        out.putalpha(alpha)
        return out

    @staticmethod
    def _apply_corner_light(rgba, amount=0.0):
        """Symmetric radial correction centred on the visible garment."""
        strength = np.clip(float(amount), 0.0, 100.0) / 100.0
        rgba = rgba.convert("RGBA")
        if strength <= 0.001:
            return rgba

        alpha_img = rgba.getchannel("A")
        alpha = np.asarray(alpha_img, dtype=np.float32) / 255.0
        rgb = np.asarray(rgba.convert("RGB"), dtype=np.float32)

        ys, xs = np.where(alpha > 0.15)
        if len(xs) < 50:
            return rgba

        left, right = float(xs.min()), float(xs.max())
        top, bottom = float(ys.min()), float(ys.max())
        cx, cy = (left + right) / 2.0, (top + bottom) / 2.0
        rx = max((right - left) / 2.0, 1.0)
        ry = max((bottom - top) / 2.0, 1.0)

        yy, xx = np.mgrid[0:rgba.height, 0:rgba.width]
        radius = np.sqrt(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)
        edge_weight = np.clip((radius - 0.25) / 0.95, 0.0, 1.0) ** 1.7
        gain = 1.0 + strength * 0.38 * edge_weight
        gain = 1.0 + (gain - 1.0) * alpha

        corrected = np.clip(rgb * gain[..., None], 0, 255).astype(np.uint8)
        out = Image.fromarray(corrected, "RGB").convert("RGBA")
        out.putalpha(alpha_img)
        return out

    def _adjust_subject(
        self,
        image,
        mode,
        brightness_boost=0.0,
        lighting_balance=0.0,
        highlights=0.0,
        shadows=0.0,
        saturation=0.0,
        vibrance=0.0,
        corner_light=0.0,
    ):
        """Neutral-by-default garment adjustment."""
        p = self.processing
        rgba = image.convert("RGBA")
        rgba = self._equalize_subject_illumination(rgba, lighting_balance)
        rgba = self._apply_corner_light(rgba, corner_light)
        rgba = self._apply_highlights_shadows(rgba, highlights, shadows)
        rgba = self._apply_color_controls(rgba, saturation, vibrance)

        alpha = rgba.getchannel("A")
        rgb = rgba.convert("RGB")

        # No hidden auto exposure. Brightness 0 means unchanged exposure.
        factor = float(np.clip(1.0 + float(brightness_boost) / 100.0, 0.75, 2.20))
        if abs(factor - 1.0) > 0.001:
            rgb = ImageEnhance.Brightness(rgb).enhance(factor)

        sharpness = float(p.get("sharpness", 1.0))
        if abs(sharpness - 1.0) > 0.001:
            rgb = ImageEnhance.Sharpness(rgb).enhance(sharpness)

        out = rgb.convert("RGBA")
        out.putalpha(alpha)
        return out

    def _adjust_full_image(
        self,
        image,
        mode,
        brightness_boost=0,
        highlights=0,
        shadows=0,
    ):
        """Neutral-by-default adjustment for non-extracted images."""
        rgba = image.convert("RGBA")
        rgba = self._apply_highlights_shadows(rgba, highlights, shadows)
        rgb = rgba.convert("RGB")

        factor = float(np.clip(1.0 + float(brightness_boost) / 100.0, 0.75, 2.20))
        if abs(factor - 1.0) > 0.001:
            rgb = ImageEnhance.Brightness(rgb).enhance(factor)

        sharpness = float(self.processing.get("sharpness", 1.0))
        if abs(sharpness - 1.0) > 0.001:
            rgb = ImageEnhance.Sharpness(rgb).enhance(sharpness)
        return rgb

    def _get_rembg_session(self, name):
        if name not in self._rembg_sessions:
            from rembg import new_session
            self._rembg_sessions[name] = new_session(name)
        return self._rembg_sessions[name]

    def _remove_background(self, image, mode, preview_only=False):
        from rembg import remove

        model = self.modes[mode].get("model", "u2netp")
        working = image.copy()

        if preview_only:
            mx = int(self.background_removal.get("preview_max_dimension", 1200))
            if max(working.size) > mx:
                working.thumbnail((mx, mx), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        working.convert("RGBA").save(buf, "PNG")

        out = remove(
            buf.getvalue(),
            session=self._get_rembg_session(model),
            post_process_mask=True,
            alpha_matting=False,
        )
        return Image.open(io.BytesIO(out)).convert("RGBA")

    def _preview_cutout(self, source, image, mode):
        stat = source.stat()
        model = self.modes[mode].get("model", "u2netp")
        key = (str(source.resolve()), stat.st_mtime_ns, stat.st_size, model)

        if key not in self._preview_cutout_cache:
            self._preview_cutout_cache[key] = self._remove_background(
                image, mode, True
            ).copy()

        return self._preview_cutout_cache[key].copy()

    def estimate_straighten_angle(self, capture, mode="balanced", remove_background=True):
        source, _ = self._resolve_source(capture)

        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()

        if remove_background:
            subject = self._preview_cutout(source, image, mode)
            alpha = np.asarray(subject.convert("RGBA").getchannel("A"), dtype=np.uint8)
            ys, xs = np.where(alpha >= 40)
        else:
            gray = np.asarray(image.convert("L"), dtype=np.uint8)
            threshold = np.percentile(gray, 65)
            ys, xs = np.where(gray <= threshold)

        if len(xs) < 100:
            return 0.0

        step = max(1, len(xs) // 12000)
        xs = xs[::step].astype(np.float64)
        ys = ys[::step].astype(np.float64)

        points = np.column_stack((xs, ys))
        points -= points.mean(axis=0)

        covariance = np.cov(points, rowvar=False)
        values, vectors = np.linalg.eigh(covariance)
        axis = vectors[:, int(np.argmax(values))]

        angle_from_x = np.degrees(np.arctan2(axis[1], axis[0]))

        while angle_from_x < 0:
            angle_from_x += 180
        while angle_from_x >= 180:
            angle_from_x -= 180

        correction = 90.0 - angle_from_x

        while correction > 90:
            correction -= 180
        while correction < -90:
            correction += 180

        if abs(correction) < 0.5:
            return 0.0

        return round(float(correction), 1)

    def _make_background(self, selected):
        p = self.processing
        size = (p["canvas_width"], p["canvas_height"])

        if selected:
            with Image.open(selected) as bg:
                return ImageOps.fit(
                    ImageOps.exif_transpose(bg).convert("RGB"),
                    size,
                    method=Image.Resampling.LANCZOS,
                )

        c = p["background_color"].lstrip("#")
        return Image.new(
            "RGB",
            size,
            tuple(int(c[i:i+2], 16) for i in (0, 2, 4)),
        )

    def _crop_subject(self, subject):
        subject = subject.convert("RGBA")
        alpha = subject.getchannel("A")
        bbox = alpha.point(lambda x: 255 if x >= 18 else 0).getbbox()

        if not bbox:
            return subject

        left, top, right, bottom = bbox
        width = max(1, right - left)
        height = max(1, bottom - top)
        pad = int(max(width, height) * self.processing.get("subject_padding_ratio", 0.06))

        return subject.crop(
            (
                max(0, left - pad),
                max(0, top - pad),
                min(subject.width, right + pad),
                min(subject.height, bottom + pad),
            )
        )

    def _create_shadow(self, subject):
        p = self.processing
        alpha = subject.getchannel("A")

        shadow = Image.new("RGBA", subject.size, (0, 0, 0, 0))
        opacity = int(p.get("shadow_opacity", 48))
        shadow.putalpha(alpha.point(lambda x: int(x * opacity / 255)))

        return shadow.filter(
            ImageFilter.GaussianBlur(int(p.get("shadow_blur_radius", 24)))
        )

    @staticmethod
    def _rotate_subject(subject, rotation_degrees):
        angle = float(rotation_degrees)
        if abs(angle) < 0.01:
            return subject

        return subject.rotate(
            angle,
            resample=Image.Resampling.BICUBIC,
            expand=True,
            fillcolor=(0, 0, 0, 0),
        )

    def _compose(
        self,
        image,
        background,
        extracted,
        scale_percent=100,
        vertical_percent=0,
        horizontal_percent=0,
        brightness_boost=0,
        lighting_balance=50,
        highlights=0,
        shadows=0,
        rotation_degrees=0,
        saturation=0,
        vibrance=0,
        corner_light=0,
        mode="balanced",
    ):
        p = self.processing
        canvas = self._make_background(background)

        scale_multiplier = max(0.60, min(1.20, scale_percent / 100))
        max_width = int(canvas.width * p["product_fill_ratio"] * scale_multiplier)
        max_height = int(canvas.height * p["product_fill_ratio"] * scale_multiplier)

        if extracted:
            subject = self._crop_subject(image)
            subject = self._adjust_subject(
                subject,
                mode,
                brightness_boost,
                lighting_balance,
                highlights,
                shadows,
                saturation,
                vibrance,
                corner_light,
            )
            subject = self._rotate_subject(subject, rotation_degrees)
            subject = self._crop_subject(subject)
            subject.thumbnail((max_width, max_height), Image.Resampling.LANCZOS)

            x = (canvas.width - subject.width) // 2
            x += int(canvas.width * (horizontal_percent / 100))
            y = (canvas.height - subject.height) // 2
            y += int(canvas.height * (vertical_percent / 100))

            composed = canvas.convert("RGBA")

            if p.get("shadow_enabled", True):
                composed.alpha_composite(
                    self._create_shadow(subject),
                    (x, y + int(p.get("shadow_offset_y", 28))),
                )

            composed.alpha_composite(subject, (x, y))
            return composed.convert("RGB")

        source = image.convert("RGBA")

        if abs(float(rotation_degrees)) >= 0.01:
            source = source.rotate(
                float(rotation_degrees),
                resample=Image.Resampling.BICUBIC,
                expand=True,
                fillcolor=(0, 0, 0, 0),
            )

        source = self._adjust_subject(
            source,
            mode,
            brightness_boost,
            lighting_balance,
            highlights,
            shadows,
            saturation,
            vibrance,
            corner_light,
        )

        fitted = ImageOps.contain(
            source,
            (max_width, max_height),
            Image.Resampling.LANCZOS,
        )

        x = (canvas.width - fitted.width) // 2
        x += int(canvas.width * (horizontal_percent / 100))
        y = (canvas.height - fitted.height) // 2
        y += int(canvas.height * (vertical_percent / 100))

        canvas.paste(fitted, (x, y), fitted.getchannel("A"))
        return canvas

    def _apply_optional_crop_resize(
        self,
        image,
        crop_enabled=False,
        crop_left=0,
        crop_right=0,
        crop_top=0,
        crop_bottom=0,
        resize_enabled=False,
        resize_width=1600,
        resize_height=2000,
        resize_mode="Fit",
    ):
        result = image.convert("RGB")

        if bool(crop_enabled):
            left_pct = max(0.0, min(95.0, float(crop_left)))
            right_pct = max(0.0, min(95.0, float(crop_right)))
            top_pct = max(0.0, min(95.0, float(crop_top)))
            bottom_pct = max(0.0, min(95.0, float(crop_bottom)))

            if left_pct + right_pct > 90.0:
                scale = 90.0 / max(left_pct + right_pct, 0.001)
                left_pct *= scale
                right_pct *= scale

            if top_pct + bottom_pct > 90.0:
                scale = 90.0 / max(top_pct + bottom_pct, 0.001)
                top_pct *= scale
                bottom_pct *= scale

            left = int(round(result.width * left_pct / 100.0))
            right = int(round(result.width * (1.0 - right_pct / 100.0)))
            top = int(round(result.height * top_pct / 100.0))
            bottom = int(round(result.height * (1.0 - bottom_pct / 100.0)))

            if right > left and bottom > top:
                result = result.crop((left, top, right, bottom))

        if bool(resize_enabled):
            try:
                target_width = int(float(resize_width))
                target_height = int(float(resize_height))
            except Exception:
                target_width = result.width
                target_height = result.height

            target_width = max(100, min(8000, target_width))
            target_height = max(100, min(8000, target_height))

            mode = str(resize_mode or "Fit").strip().lower()

            if mode == "fill":
                result = ImageOps.fit(
                    result,
                    (target_width, target_height),
                    method=Image.Resampling.LANCZOS,
                    centering=(0.5, 0.5),
                )
            else:
                corners = [
                    result.getpixel((0, 0)),
                    result.getpixel((result.width - 1, 0)),
                    result.getpixel((0, result.height - 1)),
                    result.getpixel((result.width - 1, result.height - 1)),
                ]
                fill = tuple(
                    int(round(sum(pixel[channel] for pixel in corners) / len(corners)))
                    for channel in range(3)
                )
                result = ImageOps.pad(
                    result,
                    (target_width, target_height),
                    method=Image.Resampling.LANCZOS,
                    color=fill,
                    centering=(0.5, 0.5),
                )

        return result

    def _apply_eraser(self, image, background, eraser_enabled=False, eraser_strokes=None):
        if not eraser_enabled or not eraser_strokes:
            return image

        result = image.convert("RGB")
        clean_background = self._make_background(background).convert("RGB")
        if clean_background.size != result.size:
            clean_background = ImageOps.fit(
                clean_background, result.size, method=Image.Resampling.LANCZOS
            )

        mask = Image.new("L", result.size, 0)
        draw = ImageDraw.Draw(mask)
        effect = "erase"

        def composite(current, current_mask, current_effect):
            bounds = current_mask.getbbox()
            if not bounds:
                return current
            if current_effect == "erase":
                current.paste(clean_background.crop(bounds), bounds, current_mask.crop(bounds))
            else:
                radius = max(3, round(current.width * 0.018))
                x0, y0, x1, y1 = bounds
                pad = radius * 4
                region = (max(0, x0-pad), max(0, y0-pad), min(current.width, x1+pad), min(current.height, y1+pad))
                blurred = current.crop(region).filter(ImageFilter.GaussianBlur(radius))
                current.paste(blurred, region, current_mask.crop(region))
            return current

        for stroke in eraser_strokes:
            if not isinstance(stroke, dict):
                continue
            points = stroke.get("points", [])
            if not points:
                continue
            width = max(2, int(round(float(stroke.get("size", 4.0)) * result.width / 100.0)))
            pixels = [
                (
                    int(max(0.0, min(1.0, float(point[0]))) * (result.width - 1)),
                    int(max(0.0, min(1.0, float(point[1]))) * (result.height - 1)),
                )
                for point in points if isinstance(point, (list, tuple)) and len(point) >= 2
            ]
            if not pixels:
                continue
            stroke_effect = "blur" if stroke.get("effect") == "blur" else "erase"
            if stroke_effect != effect:
                result = composite(result, mask, effect)
                mask = Image.new("L", result.size, 0)
                draw = ImageDraw.Draw(mask)
                effect = stroke_effect
            if len(pixels) > 1:
                draw.line(pixels, fill=255, width=width, joint="curve")
            radius = width // 2
            for x, y in (pixels[0], pixels[-1]):
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=255)

        return composite(result, mask, effect)

    @staticmethod
    def _save_under_limit(image, target, max_kb):
        target.parent.mkdir(parents=True, exist_ok=True)

        for quality in range(92, 64, -3):
            buf = io.BytesIO()
            image.convert("RGB").save(
                buf,
                "JPEG",
                quality=quality,
                optimize=True,
                progressive=True,
            )

            if buf.tell() <= max_kb * 1024 or quality <= 65:
                target.write_bytes(buf.getvalue())
                return buf.tell() / 1024

        raise RuntimeError("JPEG export failed")

    def _resolve_source(self, capture):
        if capture.preview:
            return capture.preview, capture.status

        if capture.raw_master:
            return self._native_raw_convert(capture.raw_master), "raw-native"

        raise RuntimeError("No usable source image")

    def make_preview(
        self,
        capture,
        background,
        remove_background,
        mode,
        scale_percent=100,
        vertical_percent=0,
        horizontal_percent=0,
        brightness_boost=0,
        lighting_balance=50,
        highlights=0,
        shadows=0,
        rotation_degrees=0,
        saturation=0,
        vibrance=0,
        corner_light=0,
        crop_enabled=False,
        crop_left=0,
        crop_right=0,
        crop_top=0,
        crop_bottom=0,
        resize_enabled=False,
        resize_width=1600,
        resize_height=2000,
        resize_mode="Fit",
        eraser_enabled=False,
        eraser_strokes=None,
    ):
        source, _ = self._resolve_source(capture)

        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()

        extracted = False

        if remove_background:
            image = self._preview_cutout(source, image, mode)
            extracted = True

        final = self._compose(
            image,
            background,
            extracted,
            scale_percent,
            vertical_percent,
            horizontal_percent,
            brightness_boost,
            lighting_balance,
            highlights,
            shadows,
            rotation_degrees,
            saturation,
            vibrance,
            corner_light,
            mode,
        )

        final = self._apply_eraser(
            final, background, eraser_enabled, eraser_strokes
        )

        final = self._apply_optional_crop_resize(
            final,
            crop_enabled,
            crop_left,
            crop_right,
            crop_top,
            crop_bottom,
            resize_enabled,
            resize_width,
            resize_height,
            resize_mode,
        )

        preview = final.copy()
        preview.thumbnail(
            (self.modes[mode]["preview_size"], self.modes[mode]["preview_size"]),
            Image.Resampling.LANCZOS,
        )
        return preview

    def _batch_state_path(self, folder: Path):
        state_dir = DATA / "sessions"
        state_dir.mkdir(parents=True, exist_ok=True)
        return state_dir / f"{self._shoot_key(folder)}_batch_state.json"

    @staticmethod
    def _shoot_key(folder):
        return hashlib.sha256(str(Path(folder).resolve()).encode()).hexdigest()[:16]

    def _load_batch_state(self, folder: Path):
        path = self._batch_state_path(folder)
        if not path.exists():
            return {"processed": {}}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {"processed": {}}

    def _save_batch_state(self, folder: Path, state):
        path = self._batch_state_path(folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    def _already_completed_output(self, photo_id):
        candidates = [
            DATA / "work/approved" / f"{photo_id}_processed.jpg",
            DATA / "work/processed" / f"{photo_id}_processed.jpg",
            DATA / "work/review" / f"{photo_id}_processed.jpg",
        ]
        for path in candidates:
            if path.exists():
                return path
        return None

    def _processing_signature(
        self,
        capture,
        background,
        remove_background,
        mode,
        settings,
    ):
        """
        Fingerprint everything that materially affects this image's output.

        Resume may skip an image only when this signature matches the signature
        stored after the previous successful processing run.
        """
        source_path = capture.preview or capture.raw_master
        source_info = None

        if source_path and Path(source_path).exists():
            source_path = Path(source_path)
            stat = source_path.stat()
            source_info = {
                "path": str(source_path.resolve()),
                "mtime_ns": stat.st_mtime_ns,
                "size": stat.st_size,
            }

        background_info = None
        if background:
            background_path = Path(background)
            if background_path.exists():
                stat = background_path.stat()
                background_info = {
                    "path": str(background_path.resolve()),
                    "mtime_ns": stat.st_mtime_ns,
                    "size": stat.st_size,
                }
            else:
                background_info = {
                    "path": str(background_path),
                }

        payload = {
            "photo_id": capture.photo_id,
            "source": source_info,
            "background": background_info,
            "remove_background": bool(remove_background),
            "mode": mode,
            "settings": settings,
            # Include config that can change rendering even when sliders do not.
            "processing": self.processing,
            "background_removal": self.background_removal,
            "mode_config": self.modes.get(mode, {}),
        }

        encoded = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")

        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _candidate_is_current(candidate, saved_mtime_ns):
        if not candidate or not candidate.exists():
            return False

        if not saved_mtime_ns:
            return True

        # A reviewed image may have been moved from Processed to Approved.
        # shutil.move preserves its modification time, so matching/newer mtime
        # identifies the same generation while excluding an older approved file.
        return candidate.stat().st_mtime_ns == int(saved_mtime_ns)

    def process_batch(
        self,
        folder,
        background,
        remove_background,
        mode="fast",
        progress=None,
        scale_percent=100,
        vertical_percent=0,
        horizontal_percent=0,
        brightness_boost=0,
        lighting_balance=50,
        highlights=0,
        shadows=0,
        rotation_degrees=0,
        saturation=0,
        vibrance=0,
        corner_light=0,
        crop_enabled=False,
        crop_left=0,
        crop_right=0,
        crop_top=0,
        crop_bottom=0,
        resize_enabled=False,
        resize_width=1600,
        resize_height=2000,
        resize_mode="Fit",
        eraser_enabled=False,
        eraser_strokes=None,
        per_image_settings=None,
        resume=True,
    ):
        captures = self.scan_folder(folder)
        results = []

        state = self._load_batch_state(folder)
        state.setdefault("processed", {})

        for index, capture in enumerate(captures, 1):
            source = None
            filename = f"{capture.photo_id}_{self._shoot_key(folder)}_processed.jpg"

            settings = {}
            if per_image_settings:
                settings = per_image_settings.get(
                    capture.photo_id,
                    {},
                )

            effective_settings = {
                "scale_percent": settings.get(
                    "scale_percent",
                    scale_percent,
                ),
                "vertical_percent": settings.get(
                    "vertical_percent",
                    vertical_percent,
                ),
                "horizontal_percent": settings.get(
                    "horizontal_percent",
                    horizontal_percent,
                ),
                "brightness_boost": settings.get(
                    "brightness_boost",
                    brightness_boost,
                ),
                "lighting_balance": settings.get(
                    "lighting_balance",
                    lighting_balance,
                ),
                "highlights": settings.get(
                    "highlights",
                    highlights,
                ),
                "shadows": settings.get(
                    "shadows",
                    shadows,
                ),
                "rotation_degrees": settings.get(
                    "rotation_degrees",
                    rotation_degrees,
                ),
                "saturation": settings.get(
                    "saturation",
                    saturation,
                ),
                "vibrance": settings.get(
                    "vibrance",
                    vibrance,
                ),
                "corner_light": settings.get(
                    "corner_light",
                    corner_light,
                ),
                "crop_enabled": settings.get("crop_enabled", crop_enabled),
                "crop_left": settings.get("crop_left", crop_left),
                "crop_right": settings.get("crop_right", crop_right),
                "crop_top": settings.get("crop_top", crop_top),
                "crop_bottom": settings.get("crop_bottom", crop_bottom),
                "resize_enabled": settings.get("resize_enabled", resize_enabled),
                "resize_width": settings.get("resize_width", resize_width),
                "resize_height": settings.get("resize_height", resize_height),
                "resize_mode": settings.get("resize_mode", resize_mode),
                "eraser_enabled": settings.get("eraser_enabled", eraser_enabled),
                "eraser_strokes": settings.get("eraser_strokes", eraser_strokes or []),
            }

            current_signature = self._processing_signature(
                capture,
                background,
                remove_background,
                mode,
                effective_settings,
            )

            previous = state["processed"].get(
                capture.photo_id,
                {},
            )

            if resume and previous.get("status") == "success" and previous.get("signature") == current_signature:
                saved_mtime_ns = previous.get(
                    "output_mtime_ns"
                )

                # Prefer the exact output recorded by the last run.
                candidates = []

                previous_output = previous.get("output")
                if previous_output:
                    candidates.append(Path(previous_output))

                # The review workflow may move the same output afterward.
                candidates.extend(
                    [
                        DATA / "work/approved" / filename,
                        DATA / "work/processed" / filename,
                        DATA / "work/review" / filename,
                    ]
                )

                existing = None
                seen = set()

                for candidate in candidates:
                    key = str(candidate)
                    if key in seen:
                        continue
                    seen.add(key)

                    if self._candidate_is_current(
                        candidate,
                        saved_mtime_ns,
                    ):
                        existing = candidate
                        break

                if existing is not None:
                    result = ProcessResult(
                        capture.photo_id,
                        capture.preview
                        or capture.raw_master
                        or Path(""),
                        existing,
                        existing.parent.name,
                        capture.status,
                        existing.stat().st_size / 1024,
                        "skipped",
                    )

                    results.append(result)

                    if progress:
                        progress(
                            index,
                            len(captures),
                            (
                                f"{capture.photo_id}: skipped "
                                "(settings unchanged)"
                            ),
                        )

                    continue

            # Either the image has never been processed, an old state record has
            # no signature, the source/background changed, or the user changed
            # this image's tuning. In all those cases we must reprocess.
            try:
                source, source_type = self._resolve_source(
                    capture
                )

                with Image.open(source) as opened:
                    image = ImageOps.exif_transpose(opened)
                    image.load()

                luma = self._luminance(image)
                extracted = False

                if remove_background:
                    image = self._remove_background(
                        image,
                        mode,
                        False,
                    )
                    extracted = True

                final = self._compose(
                    image,
                    background,
                    extracted,
                    effective_settings["scale_percent"],
                    effective_settings["vertical_percent"],
                    effective_settings["horizontal_percent"],
                    effective_settings["brightness_boost"],
                    effective_settings["lighting_balance"],
                    effective_settings["highlights"],
                    effective_settings["shadows"],
                    effective_settings["rotation_degrees"],
                    effective_settings["saturation"],
                    effective_settings["vibrance"],
                    effective_settings["corner_light"],
                    mode,
                )

                final = self._apply_eraser(
                    final,
                    background,
                    effective_settings["eraser_enabled"],
                    effective_settings["eraser_strokes"],
                )

                final = self._apply_optional_crop_resize(
                    final,
                    effective_settings["crop_enabled"],
                    effective_settings["crop_left"],
                    effective_settings["crop_right"],
                    effective_settings["crop_top"],
                    effective_settings["crop_bottom"],
                    effective_settings["resize_enabled"],
                    effective_settings["resize_width"],
                    effective_settings["resize_height"],
                    effective_settings["resize_mode"],
                )

                review = (
                    luma
                    < self.processing[
                        "manual_review_min_luminance"
                    ]
                    or luma
                    > self.processing[
                        "manual_review_max_luminance"
                    ]
                    or mode == "premium"
                )

                queue = (
                    "review"
                    if review
                    else "processed"
                )

                target = (
                    DATA
                    / "work"
                    / queue
                    / filename
                )

                size = self._save_under_limit(
                    final,
                    target,
                    self.processing["max_size_kb"],
                )

                result = ProcessResult(
                    capture.photo_id,
                    source,
                    target,
                    queue,
                    source_type,
                    size,
                    "success",
                )

                # We know the exact output for a successful run here; do not
                # depend on ProcessResult attribute naming for resume metadata.
                result_output = target
                result_error = None

            except Exception as exc:
                result = ProcessResult(
                    capture.photo_id,
                    source
                    or capture.raw_master
                    or Path(""),
                    None,
                    "review",
                    capture.status,
                    None,
                    "failed",
                    str(exc),
                )

                result_output = None
                result_error = str(exc)

            results.append(result)

            output_mtime_ns = None
            if (
                result_output is not None
                and Path(result_output).exists()
            ):
                output_mtime_ns = (
                    Path(result_output)
                    .stat()
                    .st_mtime_ns
                )

            state["processed"][capture.photo_id] = {
                "status": getattr(
                    result,
                    "status",
                    "unknown",
                ),
                "queue": getattr(
                    result,
                    "queue",
                    None,
                ),
                "output": (
                    str(result_output)
                    if result_output
                    else None
                ),
                "output_mtime_ns": output_mtime_ns,
                "error": result_error,
                # Save the signature only after this processing attempt.
                # Failed items will naturally be retried because no usable
                # output exists.
                "signature": current_signature,
            }

            self._save_batch_state(
                folder,
                state,
            )

            if progress:
                progress(
                    index,
                    len(captures),
                    f"{capture.photo_id}: {result.status}" + (f" — {result_error}" if result_error else ""),
                )

        return results

    def review_queue_files(self):
        files = []
        for folder_name in ("processed", "review"):
            folder = DATA / "work" / folder_name
            folder.mkdir(parents=True, exist_ok=True)
            files.extend(
                p for p in sorted(folder.iterdir())
                if p.is_file() and p.suffix.lower() in STANDARD_EXTS
            )
        return files

    def reject(self, image_path: Path):
        target = DATA / "work/rejected" / image_path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.unlink()
        shutil.move(str(image_path), str(target))
        return target

    def approve_move(self, image_path: Path):
        target = DATA / "work/approved" / image_path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            target.unlink()
        shutil.move(str(image_path), str(target))
        return target

    def send_to_review_move(self, image_path: Path):
        target = DATA / "work/review" / image_path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if image_path.parent.name == "review":
            return image_path
        if target.exists():
            target.unlink()
        shutil.move(str(image_path), str(target))
        return target

    def approve(self, path):
        target = DATA / "work/approved" / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        return target

    def send_to_review(self, path):
        target = DATA / "work/review" / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        return target

    def export_approved(self, progress=None):
        approved = DATA / "work/approved"
        images = [
            p for p in sorted(approved.iterdir())
            if p.is_file() and p.suffix.lower() in STANDARD_EXTS
        ]

        rows = []
        total = max(1, len(images) * len(self.exports))
        completed = 0

        for source in images:
            with Image.open(source) as opened:
                image = ImageOps.exif_transpose(opened).convert("RGB")

            for name, profile in self.exports.items():
                out = DATA / "exports" / name / f"{source.stem}_{name}.jpg"

                resized = ImageOps.fit(
                    image,
                    (profile["width"], profile["height"]),
                    method=Image.Resampling.LANCZOS,
                )

                size = self._save_under_limit(
                    resized,
                    out,
                    profile["max_size_kb"],
                )

                rows.append(
                    {
                        "source": str(source),
                        "profile": name,
                        "output": str(out),
                        "size_kb": f"{size:.1f}",
                    }
                )

                completed += 1

                if progress:
                    progress(
                        completed,
                        total,
                        f"{source.name} → {name}",
                    )

        return rows

from __future__ import annotations

import io
import json
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Callable

from PIL import Image, ImageEnhance, ImageFilter, ImageOps, ImageStat

from kade.core.paths import DATA, CONFIG, ensure_directories
from .models import Capture, ProcessResult

RAW_EXTS = {".nef", ".cr2", ".cr3", ".arw", ".dng", ".raf", ".orf", ".rw2"}
STANDARD_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"}
JPEG_EXTS = {".jpg", ".jpeg"}
ProgressFn = Callable[[int, int, str], None]


class ImageStudioEngine:
    def __init__(self):
        ensure_directories()
        cfg = json.loads((CONFIG / "image_profiles.json").read_text(encoding="utf-8"))
        self.processing = cfg["processing"]
        self.background_removal = cfg.get("background_removal", {})
        self.modes = cfg["modes"]
        self.exports = cfg["exports"]
        self.background_dir = CONFIG / "background_presets"
        self.background_dir.mkdir(parents=True, exist_ok=True)
        self._rembg_sessions = {}

    def available_backgrounds(self) -> list[Path]:
        return [
            p for p in sorted(self.background_dir.iterdir())
            if p.is_file() and p.suffix.lower() in STANDARD_EXTS
        ]

    def rembg_available(self) -> bool:
        try:
            import rembg  # noqa: F401
            return True
        except Exception:
            return False

    def scan_folder(self, folder: Path) -> list[Capture]:
        if not folder.exists() or not folder.is_dir():
            raise FileNotFoundError(f"Input folder not found: {folder}")

        groups = defaultdict(list)
        for path in sorted(folder.iterdir()):
            if path.is_file() and path.suffix.lower() in RAW_EXTS | STANDARD_EXTS:
                groups[path.stem.lower()].append(path)

        captures = []
        for stem, items in sorted(groups.items()):
            raws = [p for p in items if p.suffix.lower() in RAW_EXTS]
            standards = [p for p in items if p.suffix.lower() in STANDARD_EXTS]
            jpegs = [p for p in standards if p.suffix.lower() in JPEG_EXTS]

            if raws and jpegs:
                captures.append(Capture(stem, "raw+jpeg", raws[0], jpegs[0]))
            elif raws:
                captures.append(Capture(stem, "raw", raws[0], None))
            elif standards:
                captures.append(Capture(stem, "standard", None, standards[0]))
        return captures

    def _native_raw_convert(self, path: Path) -> Path:
        target = DATA / "work/raw_converted" / f"{path.stem}_raw.jpg"
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.exists() and target.stat().st_mtime >= path.stat().st_mtime:
            return target

        result = subprocess.run(
            [
                "sips",
                "-s", "format", "jpeg",
                "-s", "formatOptions", "best",
                str(path),
                "--out", str(target),
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not target.exists():
            raise RuntimeError(result.stderr.strip() or f"RAW conversion failed for {path.name}")
        return target

    @staticmethod
    def _luminance(image: Image.Image) -> float:
        sample = image.convert("RGB")
        sample.thumbnail((400, 400), Image.Resampling.LANCZOS)
        return float(ImageStat.Stat(sample.convert("L")).mean[0])

    def _adjust(self, image: Image.Image, mode: str) -> Image.Image:
        p = self.processing
        current = max(self._luminance(image), 1.0)
        strength = p["brightness_strength"] * self.modes[mode]["brightness_strength_multiplier"]
        factor = 1 + ((p["brightness_target"] / current) - 1) * strength
        factor = max(0.90, min(1.12, factor))

        image = ImageEnhance.Brightness(image).enhance(factor)
        image = ImageEnhance.Contrast(image).enhance(p["contrast"])
        return ImageEnhance.Sharpness(image).enhance(p["sharpness"])

    def _get_rembg_session(self, model_name: str):
        if model_name not in self._rembg_sessions:
            from rembg import new_session
            self._rembg_sessions[model_name] = new_session(model_name)
        return self._rembg_sessions[model_name]

    def _remove_background(self, image: Image.Image, mode: str) -> Image.Image:
        try:
            from rembg import remove
        except Exception as exc:
            raise RuntimeError(
                "Background removal is not installed. Run scripts/install_image_ai.sh."
            ) from exc

        model = self.modes.get(mode, {}).get(
            "model",
            self.background_removal.get("default_model", "u2net"),
        )
        session = self._get_rembg_session(model)

        buf = io.BytesIO()
        image.convert("RGBA").save(buf, "PNG")

        output = remove(
            buf.getvalue(),
            session=session,
            post_process_mask=bool(self.background_removal.get("post_process_mask", True)),
            alpha_matting=bool(self.background_removal.get("alpha_matting", False)),
        )
        return Image.open(io.BytesIO(output)).convert("RGBA")

    def _make_background(self, selected: Path | None) -> Image.Image:
        p = self.processing
        size = (p["canvas_width"], p["canvas_height"])

        if selected:
            with Image.open(selected) as bg:
                return ImageOps.fit(
                    ImageOps.exif_transpose(bg).convert("RGB"),
                    size,
                    method=Image.Resampling.LANCZOS,
                )

        color = p["background_color"].lstrip("#")
        rgb = tuple(int(color[i:i+2], 16) for i in (0, 2, 4))
        return Image.new("RGB", size, rgb)

    def _subject_bbox(self, subject: Image.Image):
        if subject.mode != "RGBA":
            subject = subject.convert("RGBA")

        alpha = subject.getchannel("A")

        # Ignore extremely faint AI-mask pixels so a stray soft halo does not
        # determine the crop.
        threshold = alpha.point(lambda x: 255 if x >= 18 else 0)
        return threshold.getbbox()

    def _crop_subject(self, subject: Image.Image) -> Image.Image:
        subject = subject.convert("RGBA")
        bbox = self._subject_bbox(subject)
        if not bbox:
            return subject

        left, top, right, bottom = bbox
        width = max(1, right - left)
        height = max(1, bottom - top)
        pad = int(max(width, height) * self.processing.get("subject_padding_ratio", 0.06))

        left = max(0, left - pad)
        top = max(0, top - pad)
        right = min(subject.width, right + pad)
        bottom = min(subject.height, bottom + pad)

        return subject.crop((left, top, right, bottom))

    def _create_shadow(self, subject: Image.Image) -> Image.Image:
        p = self.processing

        alpha = subject.getchannel("A")
        shadow = Image.new("RGBA", subject.size, (0, 0, 0, 0))

        opacity = int(p.get("shadow_opacity", 48))
        shadow_alpha = alpha.point(lambda x: int(x * opacity / 255))
        shadow.putalpha(shadow_alpha)

        blur = int(p.get("shadow_blur_radius", 24))
        if blur > 0:
            shadow = shadow.filter(ImageFilter.GaussianBlur(blur))

        return shadow

    def _compose(
        self,
        image: Image.Image,
        background: Path | None,
        extracted: bool,
    ) -> Image.Image:
        p = self.processing
        canvas = self._make_background(background)

        max_width = int(canvas.width * p["product_fill_ratio"])
        max_height = int(canvas.height * p["product_fill_ratio"])

        if extracted:
            subject = self._crop_subject(image)

            subject.thumbnail(
                (max_width, max_height),
                Image.Resampling.LANCZOS,
            )

            x = (canvas.width - subject.width) // 2

            vertical_offset = int(
                canvas.height * p.get("vertical_offset_ratio", 0)
            )
            y = (canvas.height - subject.height) // 2 + vertical_offset

            if p.get("shadow_enabled", True):
                shadow = self._create_shadow(subject)
                shadow_x = x
                shadow_y = y + int(p.get("shadow_offset_y", 28))
                canvas_rgba = canvas.convert("RGBA")
                canvas_rgba.alpha_composite(shadow, (shadow_x, shadow_y))
                canvas_rgba.alpha_composite(subject, (x, y))
                return canvas_rgba.convert("RGB")

            canvas_rgba = canvas.convert("RGBA")
            canvas_rgba.alpha_composite(subject, (x, y))
            return canvas_rgba.convert("RGB")

        # Without background removal, preserve the complete source frame.
        fitted = ImageOps.contain(
            image.convert("RGB"),
            (max_width, max_height),
            Image.Resampling.LANCZOS,
        )
        x = (canvas.width - fitted.width) // 2
        y = (canvas.height - fitted.height) // 2
        canvas.paste(fitted, (x, y))
        return canvas

    @staticmethod
    def _save_under_limit(image: Image.Image, target: Path, max_kb: int) -> float:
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

    def _resolve_source(self, capture: Capture):
        if capture.preview:
            return capture.preview, capture.status
        if capture.raw_master:
            return self._native_raw_convert(capture.raw_master), "raw-native"
        raise RuntimeError("No usable source image")

    def make_preview(self, capture, background, remove_background, mode):
        source, _ = self._resolve_source(capture)
        with Image.open(source) as opened:
            image = ImageOps.exif_transpose(opened)
            image.load()

        extracted = False
        if remove_background:
            image = self._remove_background(image, mode)
            extracted = True

        final = self._adjust(
            self._compose(image, background, extracted),
            mode,
        )

        preview = final.copy()
        preview.thumbnail(
            (
                self.modes[mode]["preview_size"],
                self.modes[mode]["preview_size"],
            ),
            Image.Resampling.LANCZOS,
        )
        return preview

    def process_batch(self, folder, background, remove_background, mode="fast", progress=None):
        captures = self.scan_folder(folder)
        results = []

        for i, capture in enumerate(captures, 1):
            source = None
            try:
                source, source_type = self._resolve_source(capture)

                with Image.open(source) as opened:
                    image = ImageOps.exif_transpose(opened)
                    image.load()

                source_luma = self._luminance(image)
                extracted = False

                if remove_background:
                    image = self._remove_background(image, mode)
                    extracted = True

                final = self._adjust(
                    self._compose(image, background, extracted),
                    mode,
                )

                needs_review = (
                    source_luma < self.processing["manual_review_min_luminance"]
                    or source_luma > self.processing["manual_review_max_luminance"]
                    or mode == "premium"
                )

                queue = "review" if needs_review else "processed"
                target = DATA / "work" / queue / f"{capture.photo_id}_processed.jpg"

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

            except Exception as exc:
                result = ProcessResult(
                    capture.photo_id,
                    source or capture.raw_master or Path(""),
                    None,
                    "review",
                    capture.status,
                    None,
                    "failed",
                    str(exc),
                )

            results.append(result)

            if progress:
                progress(
                    i,
                    len(captures),
                    f"{capture.photo_id}: {result.status}",
                )

        return results

    def approve(self, image_path: Path):
        target = DATA / "work/approved" / image_path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(image_path, target)
        return target

    def send_to_review(self, image_path: Path):
        target = DATA / "work/review" / image_path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(image_path, target)
        return target

    def export_approved(self, progress=None):
        approved = DATA / "work/approved"
        images = [
            p for p in sorted(approved.iterdir())
            if p.is_file() and p.suffix.lower() in STANDARD_EXTS
        ]

        rows = []
        total = max(1, len(images) * len(self.exports))
        done = 0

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

                rows.append({
                    "source": str(source),
                    "profile": name,
                    "output": str(out),
                    "size_kb": f"{size:.1f}",
                })

                done += 1
                if progress:
                    progress(
                        done,
                        total,
                        f"{source.name} → {name}",
                    )

        return rows

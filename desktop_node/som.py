"""Set-of-Mark (SoM) visual bounding-box annotator for desktop screenshots."""
from __future__ import annotations

import importlib.util
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile

_PALETTE_RGB = (
    (225, 29, 72),   # rose-600
    (37, 99, 235),   # blue-600
    (5, 150, 105),   # emerald-600
    (217, 119, 6),   # amber-600
    (124, 58, 237),  # violet-600
    (8, 145, 178),   # cyan-600
    (190, 24, 93),   # pink-700
    (22, 163, 74),   # green-600
)

_WINDOWS_SOM_PS = r"""
param(
    [Parameter(Mandatory=$true)][string]$InputPath,
    [Parameter(Mandatory=$true)][string]$BoxesPath,
    [Parameter(Mandatory=$true)][string]$OutputPath
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$boxes = Get-Content -Raw -Path $BoxesPath -Encoding UTF8 | ConvertFrom-Json
$srcBmp = [System.Drawing.Bitmap]::FromFile($InputPath)
try {
    $bmp = New-Object System.Drawing.Bitmap($srcBmp.Width, $srcBmp.Height, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
    try {
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit
        $g.DrawImage($srcBmp, 0, 0, $srcBmp.Width, $srcBmp.Height)
        $font = New-Object System.Drawing.Font('Segoe UI', 10, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
        $whiteBrush = New-Object System.Drawing.SolidBrush([System.Drawing.Color]::White)
        $whitePen = New-Object System.Drawing.Pen([System.Drawing.Color]::White, 1)
        $placed = New-Object System.Collections.Generic.List[System.Drawing.RectangleF]
        try {
            foreach ($item in $boxes) {
                $col = [System.Drawing.Color]::FromArgb(240, [int]$item.r, [int]$item.g, [int]$item.b)
                $pen = New-Object System.Drawing.Pen($col, 2)
                $brush = New-Object System.Drawing.SolidBrush($col)
                try {
                    $g.DrawRectangle($pen, [float]$item.left, [float]$item.top, [float]$item.width, [float]$item.height)
                    $label = [string]$item.idx
                    $sz = $g.MeasureString($label, $font)
                    $bw = [Math]::Max(18.0, [Math]::Ceiling($sz.Width) + 6.0)
                    $bh = [Math]::Max(16.0, [Math]::Ceiling($sz.Height) + 2.0)
                    $candX = [Math]::Max(1.0, [Math]::Min($srcBmp.Width - $bw - 1.0, [float]$item.left))
                    $candY = [Math]::Max(1.0, [float]$item.top - $bh + 2.0)
                    $badge = New-Object System.Drawing.RectangleF($candX, $candY, $bw, $bh)
                    foreach ($p in $placed) {
                        $inter = [System.Drawing.RectangleF]::Intersect($p, $badge)
                        if ($inter.Width -gt 6 -and $inter.Height -gt 6) {
                            $altY = [Math]::Min($srcBmp.Height - $bh - 1.0, [float]$item.top + 2.0)
                            $badge = New-Object System.Drawing.RectangleF($candX, $altY, $bw, $bh)
                            break
                        }
                    }
                    $placed.Add($badge) | Out-Null
                    $g.FillRectangle($brush, $badge)
                    $g.DrawRectangle($whitePen, $badge.X, $badge.Y, $badge.Width, $badge.Height)
                    $g.DrawString($label, $font, $whiteBrush, ($badge.X + ($bw - $sz.Width) / 2.0), ($badge.Y + ($bh - $sz.Height) / 2.0))
                } finally {
                    $pen.Dispose()
                    $brush.Dispose()
                }
            }
        } finally {
            $font.Dispose()
            $whiteBrush.Dispose()
            $whitePen.Dispose()
            $g.Dispose()
        }
        $jpegCodec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' } | Select-Object -First 1
        if ($jpegCodec) {
            $encParams = New-Object System.Drawing.Imaging.EncoderParameters(1)
            $encParams.Param[0] = New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality, [long]82)
            $bmp.Save($OutputPath, $jpegCodec, $encParams)
        } else {
            $bmp.Save($OutputPath, [System.Drawing.Imaging.ImageFormat]::Jpeg)
        }
    } finally {
        $bmp.Dispose()
    }
} finally {
    $srcBmp.Dispose()
}
"""



def build_som_boxes(
    elements: list[dict],
    *,
    image_width: int,
    image_height: int,
    screen_width: int,
    screen_height: int,
) -> list[dict]:
    """Convert raw UI elements into image-space Set-of-Mark boxes preserving exact element_index."""
    if not elements or image_width <= 0 or image_height <= 0:
        return []
    sx = (image_width / float(screen_width)) if screen_width > 0 else 1.0
    sy = (image_height / float(screen_height)) if screen_height > 0 else 1.0
    area_cap = float(image_width * image_height) * 0.72
    boxes: list[dict] = []
    for pos, elem in enumerate(elements):
        if not isinstance(elem, dict):
            continue
        try:
            idx = int(elem.get("index", pos))
            cx = float(elem["x"]) * sx
            cy = float(elem["y"]) * sy
            bw = float(elem.get("width") or 36.0) * sx
            bh = float(elem.get("height") or 24.0) * sy
        except (KeyError, TypeError, ValueError):
            continue
        if bw < 6.0 or bh < 6.0 or (bw * bh) > area_cap:
            continue
        left = max(1.0, cx - bw / 2.0)
        top = max(1.0, cy - bh / 2.0)
        right = min(float(image_width) - 1.0, cx + bw / 2.0)
        bottom = min(float(image_height) - 1.0, cy + bh / 2.0)
        if right - left < 4.0 or bottom - top < 4.0:
            continue
        r, g, b = _PALETTE_RGB[idx % len(_PALETTE_RGB)]
        boxes.append({
            "idx": idx,
            "left": round(left, 1),
            "top": round(top, 1),
            "width": round(right - left, 1),
            "height": round(bottom - top, 1),
            "r": r,
            "g": g,
            "b": b,
        })
    return boxes



def _load_pil_badge_font(image_font_mod):
    font_candidates = (
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/SFNS.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    )
    for path in font_candidates:
        if os.path.isfile(path):
            try:
                return image_font_mod.truetype(path, 13)
            except Exception:
                continue
    try:
        return image_font_mod.load_default(size=13)
    except TypeError:
        return image_font_mod.load_default()


def _annotate_pil(image_bytes: bytes, boxes: list[dict], *, pil_image=None) -> bytes | None:
    if importlib.util.find_spec("PIL") is None:
        return None
    from io import BytesIO
    from PIL import Image, ImageDraw, ImageFont

    if pil_image is not None:
        rgb = pil_image.copy() if pil_image.mode == "RGB" else pil_image.convert("RGB")
    else:
        with Image.open(BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
    draw = ImageDraw.Draw(rgb)
    font = _load_pil_badge_font(ImageFont)
    placed_badges: list[tuple[float, float, float, float]] = []

    def _overlaps(cand: tuple[float, float, float, float]) -> bool:
        cx0, cy0, cx1, cy1 = cand
        for px0, py0, px1, py1 in placed_badges:
            ix = min(cx1, px1) - max(cx0, px0)
            iy = min(cy1, py1) - max(cy0, py0)
            if ix > 6.0 and iy > 6.0:
                return True
        return False

    for item in boxes:
        col = (int(item["r"]), int(item["g"]), int(item["b"]))
        x0, y0 = float(item["left"]), float(item["top"])
        x1, y1 = x0 + float(item["width"]), y0 + float(item["height"])
        draw.rectangle([x0, y0, x1, y1], outline=col, width=2)
        label = str(item["idx"])
        try:
            tb = draw.textbbox((0, 0), label, font=font)
            tw, th = float(tb[2] - tb[0]), float(tb[3] - tb[1])
        except Exception:
            tw, th = float(len(label) * 8), 12.0
        bw = max(20.0, tw + 8.0)
        bh = max(17.0, th + 4.0)
        candidates = (
            (max(1.0, min(rgb.width - bw - 1.0, x0)), max(1.0, y0 - bh + 2.0)),
            (max(1.0, min(rgb.width - bw - 1.0, x1 - bw)), max(1.0, y0 - bh + 2.0)),
            (max(1.0, min(rgb.width - bw - 1.0, x0 + 2.0)), min(rgb.height - bh - 1.0, y0 + 2.0)),
            (max(1.0, min(rgb.width - bw - 1.0, x0)), min(rgb.height - bh - 1.0, y1 - 2.0)),
        )
        bx, by = candidates[0]
        for cand_x, cand_y in candidates:
            if not _overlaps((cand_x, cand_y, cand_x + bw, cand_y + bh)):
                bx, by = cand_x, cand_y
                break
        placed_badges.append((bx, by, bx + bw, by + bh))
        draw.rectangle([bx, by, bx + bw, by + bh], fill=col, outline=(255, 255, 255))
        draw.text((bx + (bw - tw) / 2.0, by + max(1.0, (bh - th) / 2.0 - 1.0)), label, fill=(255, 255, 255), font=font)
    buf = BytesIO()
    rgb.save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def _run_external_annotator(cmd_builder, image_bytes: bytes, boxes: list[dict]) -> bytes | None:
    tmp_dir = tempfile.mkdtemp(prefix="xiaodan-som-")
    try:
        in_path = os.path.join(tmp_dir, "in.jpg")
        boxes_path = os.path.join(tmp_dir, "boxes.json")
        out_path = os.path.join(tmp_dir, "out.jpg")
        with open(in_path, "wb") as f:
            f.write(image_bytes)
        with open(boxes_path, "w", encoding="utf-8") as f:
            json.dump(boxes, f, ensure_ascii=False)
        cmd = cmd_builder(in_path, boxes_path, out_path, tmp_dir)
        if not cmd:
            return None
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15)
        if res.returncode != 0 or not os.path.exists(out_path):
            return None
        with open(out_path, "rb") as f:
            data = f.read()
        return data or None
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def annotate_screenshot_som(
    image_bytes: bytes,
    elements: list[dict],
    *,
    image_width: int,
    image_height: int,
    screen_width: int,
    screen_height: int,
    pil_image=None,
) -> tuple[bytes, bool]:
    """Draw Set-of-Mark numbered bounding boxes matching ui_elements indices.

    Returns `(annotated_jpeg_bytes, True)` on success, or `(image_bytes, False)`
    if there are no drawable boxes or no local renderer is available.
    """
    if not image_bytes and pil_image is None:
        return image_bytes, False
    boxes = build_som_boxes(
        elements,
        image_width=image_width,
        image_height=image_height,
        screen_width=screen_width,
        screen_height=screen_height,
    )
    if not boxes:
        return image_bytes, False

    pil_out = _annotate_pil(image_bytes, boxes, pil_image=pil_image)
    if pil_out:
        return pil_out, True

    if sys.platform == "win32":
        def _win_cmd(i: str, b: str, o: str, tmp_dir: str) -> list[str]:
            ps_path = os.path.join(tmp_dir, "draw_som.ps1")
            with open(ps_path, "w", encoding="utf-8") as f:
                f.write(_WINDOWS_SOM_PS)
            return [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", ps_path,
                "-InputPath", i, "-BoxesPath", b, "-OutputPath", o,
            ]

        out = _run_external_annotator(_win_cmd, image_bytes, boxes)
        if out:
            return out, True

    return image_bytes, False


def redact_password_fields(
    image_bytes: bytes,
    password_rects: list[dict] | None,
    *,
    image_width: int,
    image_height: int,
    screen_width: int,
    screen_height: int,
    pil_image=None,
    quality: int = 65,
) -> tuple[bytes, int, object | None]:
    """Black out password input / privacy rectangles locally before frames leave the machine.

    Returns `(redacted_jpeg_bytes, count, updated_pil_image)`.
    Raises `RuntimeError` (fail-closed) when rects were detected but masking cannot be performed.
    """
    if not password_rects or (not image_bytes and pil_image is None):
        return image_bytes, 0, pil_image
    if image_width <= 0 or image_height <= 0:
        raise RuntimeError("privacy_mask_failed: invalid image dimensions for masking")

    sx = (image_width / float(screen_width)) if screen_width > 0 else 1.0
    sy = (image_height / float(screen_height)) if screen_height > 0 else 1.0
    rects: list[tuple[float, float, float, float]] = []
    expected_count = 0
    for item in password_rects:
        if not isinstance(item, dict):
            raise RuntimeError("privacy_mask_failed: invalid privacy/password target entry")
        expected_count += 1
        try:
            cx = float(item["x"]) * sx
            cy = float(item["y"]) * sy
            bw = float(item.get("width") or 120.0) * sx
            bh = float(item.get("height") or 28.0) * sy
        except (KeyError, TypeError, ValueError) as err:
            raise RuntimeError("privacy_mask_failed: malformed privacy/password target coordinates") from err
        if bw < 4.0 or bh < 4.0:
            raise RuntimeError("privacy_mask_failed: privacy/password target dimensions too small")
        pad = 3.0
        x0 = max(0.0, cx - bw / 2.0 - pad)
        y0 = max(0.0, cy - bh / 2.0 - pad)
        x1 = min(float(image_width), cx + bw / 2.0 + pad)
        y1 = min(float(image_height), cy + bh / 2.0 + pad)
        if x1 - x0 < 4.0 or y1 - y0 < 4.0:
            raise RuntimeError("privacy_mask_failed: privacy/password target falls outside capturable image bounds")
        rects.append((x0, y0, x1, y1))

    if not rects or len(rects) != expected_count:
        raise RuntimeError("privacy_mask_failed: incomplete privacy/password mask coverage")

    if importlib.util.find_spec("PIL") is None:
        raise RuntimeError("privacy_mask_failed: Pillow is required to redact privacy/password regions")

    from io import BytesIO
    from PIL import Image, ImageDraw

    if pil_image is not None:
        rgb = pil_image.copy() if pil_image.mode == "RGB" else pil_image.convert("RGB")
    else:
        with Image.open(BytesIO(image_bytes)) as img:
            rgb = img.convert("RGB")
    draw = ImageDraw.Draw(rgb)
    for x0, y0, x1, y1 in rects:
        draw.rectangle([x0, y0, x1, y1], fill=(0, 0, 0))
    buf = BytesIO()
    rgb.save(buf, format="JPEG", quality=max(40, min(int(quality), 95)))
    redacted_bytes = buf.getvalue()
    if not redacted_bytes:
        raise RuntimeError("privacy_mask_failed: empty JPEG output after redaction")
    return redacted_bytes, len(rects), rgb


# Default privacy window rules: password managers + banking/payment/auth windows only.
# Deliberately excludes chat/mail apps (WeChat, Feishu, DingTalk, Mail) so the assistant can still operate them.
_PRIVACY_WINDOW_APP_RE = re.compile(
    r"(?:1password|keychain|钥匙串|bitwarden|keepass|enpass|dashlane|lastpass|authenticator|\bpasswords?\b|密码)",
    re.I,
)
_PRIVACY_WINDOW_TITLE_RE = re.compile(
    r"(?:网上银行|手机银行|网银|收银台|确认支付|确认付款|银行卡|信用卡|安全验证|身份验证"
    r"|\bbanking\b|\bcheckout\b|\bpayment\b|password\s*manager|two[- ]factor|\b2fa\b)",
    re.I,
)


def is_privacy_window(app: str = "", title: str = "") -> bool:
    """Return True when a visible window should be blacked out before leaving the host."""
    clean_app = (app or "").strip()
    clean_title = (title or "").strip()
    if clean_app and _PRIVACY_WINDOW_APP_RE.search(clean_app):
        return True
    if clean_title and _PRIVACY_WINDOW_TITLE_RE.search(clean_title):
        return True
    return False


def filter_elements_outside_rects(elements: list[dict], masked_rects: list[dict] | None) -> list[dict]:
    """Drop UI elements whose center falls inside any masked screen rectangle."""
    if not elements or not masked_rects:
        return list(elements or [])
    bounds: list[tuple[float, float, float, float]] = []
    for r in masked_rects:
        if not isinstance(r, dict):
            continue
        try:
            cx = float(r["x"])
            cy = float(r["y"])
            bw = float(r["width"])
            bh = float(r["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if bw <= 0 or bh <= 0:
            continue
        bounds.append((cx - bw / 2.0, cy - bh / 2.0, cx + bw / 2.0, cy + bh / 2.0))
    if not bounds:
        return list(elements)
    kept: list[dict] = []
    for elem in elements:
        if not isinstance(elem, dict):
            continue
        try:
            ex = float(elem["x"])
            ey = float(elem["y"])
        except (KeyError, TypeError, ValueError):
            kept.append(elem)
            continue
        if any(x0 <= ex <= x1 and y0 <= ey <= y1 for x0, y0, x1, y1 in bounds):
            continue
        kept.append(elem)
    return kept


def generate_observation_id() -> str:
    """Generate a unique immutable observation identifier (`obs_<16hex>`)."""
    return f"obs_{secrets.token_hex(8)}"


def prepare_som_elements(
    raw_elements: list[dict] | None,
    *,
    masked_rects: list[dict] | None = None,
    max_elements: int = 70,
) -> list[dict]:
    """Single authoritative SoM element normalization & sequential indexing pipeline.

    Steps (executed ONCE on the desktop node before drawing SoM boxes):
    1. Clean invalid elements (must be dicts with valid numeric x/y).
    2. Filter out password inputs and any element overlapping masked privacy/password rects.
    3. Truncate to at most `max_elements` (capped at 70).
    4. Assign final sequential `index = 0..N-1` once.
    """
    if not raw_elements:
        return []
    cap = max(0, min(int(max_elements), 70))
    if cap == 0:
        return []

    cleaned: list[dict] = []
    for elem in raw_elements:
        if not isinstance(elem, dict):
            continue
        if elem.get("is_password"):
            continue
        try:
            cx = int(round(float(elem["x"])))
            cy = int(round(float(elem["y"])))
        except (KeyError, TypeError, ValueError):
            continue
        item: dict = {
            "role": str(elem.get("role") or "")[:32],
            "name": str(elem.get("name") or "")[:64],
            "value": str(elem.get("value") or "")[:60],
            "x": cx,
            "y": cy,
            "focused": bool(elem.get("focused")),
        }
        if elem.get("width") is not None and elem.get("height") is not None:
            try:
                w = int(round(float(elem["width"])))
                h = int(round(float(elem["height"])))
                if w > 0 and h > 0:
                    item["width"] = w
                    item["height"] = h
            except (TypeError, ValueError):
                pass
        cleaned.append(item)

    if masked_rects:
        cleaned = filter_elements_outside_rects(cleaned, masked_rects)

    truncated = cleaned[:cap]
    final_elements: list[dict] = []
    for idx, item in enumerate(truncated):
        entry = dict(item)
        entry["index"] = idx
        final_elements.append(entry)
    return final_elements

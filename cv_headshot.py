"""Extract a performer-approved headshot embedded in an uploaded PDF CV.

CVs frequently contain logos, show artwork and social-media icons as well as a
headshot. We therefore keep extraction deliberately conservative: image
candidates are selected by size, then a low-cost vision pass must identify a
clear single-person portrait before anything is saved.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any

from openai import OpenAI
from pypdf import PdfReader

from ai_safety import reserve_ai_request

HEADSHOT_MODEL = os.getenv("STAGEVIVA_HEADSHOT_MODEL", "gpt-4o-mini")
MAX_CANDIDATES = 6


def trim_document_margins(image):
    """Remove substantial near-white page padding without enlarging a photo.

    Keep a small breathing margin. This deterministic cleanup also works for
    saved extractions, without another vision request or changing originals.
    """
    from PIL import Image, ImageChops
    rgb = image.convert("RGB")
    difference = ImageChops.difference(rgb, Image.new("RGB", rgb.size, "white"))
    mask = difference.convert("L").point(lambda value: 255 if value > 28 else 0)
    box = mask.getbbox()
    if not box:
        return rgb
    left, top, right, bottom = box
    significant = (left > rgb.width * .08 or top > rgb.height * .08
                   or rgb.width - right > rgb.width * .08 or rgb.height - bottom > rgb.height * .08)
    if not significant or min(right-left, bottom-top) < 80:
        return rgb
    # Refuse tiny islands such as document text or logos in a mostly empty crop.
    if (right-left) * (bottom-top) < rgb.width * rgb.height * .35:
        return rgb
    pad = max(2, round(min(right-left, bottom-top) * .025))
    box = (max(0, left-pad), max(0, top-pad), min(rgb.width, right+pad), min(rgb.height, bottom+pad))
    return rgb.crop(box)


def extracted_headshot_preview(path):
    """Clean only the display copy; never modify a performer's saved original."""
    from PIL import Image
    with Image.open(path) as image:
        if image.width * image.height > 40_000_000:
            return None
        preview = trim_document_margins(image)
        preview.thumbnail((1000, 1400))
        output = io.BytesIO()
        preview.save(output, "JPEG", quality=90)
        return output.getvalue()


def _headshot_choice(response_text: str, candidate_count: int) -> int | None:
    """Read the intentionally tiny vision response without trusting prose."""
    matched = re.search(r"HEADSHOT\s*:\s*(\d+)", str(response_text or ""), re.IGNORECASE)
    if not matched:
        return None
    index = int(matched.group(1))
    return index if 1 <= index <= candidate_count else None


def _candidate_images(cv_path: str | Path) -> list[Any]:
    """Return only reasonably-sized, displayed PDF images likely to be photos."""
    from PIL import Image, ImageOps
    path = Path(cv_path)
    if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
        with Image.open(path) as image:
            if image.width * image.height > 40_000_000:
                return []
            page = ImageOps.exif_transpose(image).convert("RGB")
            page.info["stageviva_document"] = True
            return [page]
    if path.suffix.lower() == ".docx":
        candidates = []
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                if not item.filename.startswith("word/media/") or item.file_size > 10 * 1024 * 1024:
                    continue
                try:
                    with Image.open(io.BytesIO(archive.read(item))) as image:
                        if min(image.size) >= 120 and image.width * image.height <= 40_000_000:
                            candidates.append(ImageOps.exif_transpose(image).convert("RGB"))
                except (OSError, ValueError):
                    continue
        return sorted(candidates, key=lambda image: image.width * image.height, reverse=True)[:MAX_CANDIDATES]
    if path.suffix.lower() != ".pdf":
        return []  # Plain text cannot contain a headshot.
    reader = PdfReader(str(cv_path))
    candidates: list[Any] = []
    for page in reader.pages:
        try:
            for item in page.images:
                if not item.is_displayed or item.image is None:
                    continue
                image = item.image
                width, height = image.size
                if width * height > 40_000_000:
                    continue
                if min(width, height) < 120 or width * height < 25_000:
                    continue
                aspect_ratio = width / height if height else 0
                if not 0.45 <= aspect_ratio <= 1.8:
                    continue
                candidate = image.copy()
                candidate.info["stageviva_document"] = not bool((page.extract_text() or "").strip())
                candidates.append(candidate)
        except Exception:
            # A malformed image object must never fail the CV analysis itself.
            continue
    # Scanned pages and PDFs whose artwork is vector-only need rendered-page
    # fallback. The same vision call locates the portrait within the page.
    candidates = sorted(candidates, key=lambda image: image.size[0] * image.size[1], reverse=True)[:4]
    import pymupdf as fitz
    with fitz.open(path) as document:
        for page in list(document)[:2]:
            scale = min(1.5, 1800 / max(page.rect.width, page.rect.height))
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
            image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            image.info["stageviva_document"] = True
            candidates.append(image)
    return candidates[:MAX_CANDIDATES]


def _portrait_crop(response_text: str, candidates: list[Any]) -> Any | None:
    """Validate a normalised portrait box before cropping; never use a whole CV."""
    try:
        data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", str(response_text).strip(), flags=re.I))
        number, box = data["image"], data["box"]
        if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= len(candidates):
            return None
        if not isinstance(box, list) or len(box) != 4 or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in box):
            return None
        x1, y1, x2, y2 = box
        if not (0 <= x1 < x2 <= 1000 and 0 <= y1 < y2 <= 1000):
            return None
        image = candidates[number - 1]
        if image.info.get("stageviva_document") and (x2 - x1) * (y2 - y1) > 700_000:
            return None
        crop = image.crop((round(x1 * image.width / 1000), round(y1 * image.height / 1000), round(x2 * image.width / 1000), round(y2 * image.height / 1000)))
        if min(crop.size) < 80 or not 0.45 <= crop.width / crop.height <= 1.8:
            return None
        return trim_document_margins(crop)
    except (ValueError, TypeError, KeyError, IndexError):
        return None


def _request_portrait(candidates: list[Any], client: OpenAI, *, close_up: bool = False) -> str:
    if not candidates:
        return ''
    reserve_ai_request(HEADSHOT_MODEL, "headshot_selection")
    content: list[dict[str, Any]] = [{
        "type": "input_text",
        "text": (
            "These are images embedded in one performer's CV, numbered in order. "
            "Locate a clear headshot or upper-body portrait of one person, including "
            "a portrait embedded inside a screenshot, scanned CV page or document. "
            "Choose the ENTIRE photograph rectangle, not just a face or background patch. Include hair/head/shoulders with "
            "breathing space; exclude surrounding CV text and page margins. "
            "Do not select a logo, poster, "
            "production image, group photograph, illustration, or decorative graphic. "
            "Do not identify the person or infer personal attributes. " +
            ('This is a magnified region from the CV. Check the photograph edges carefully. '
             'Also locate the full visible face in face_box. The photo box must contain the entire face, hair and shoulders. '
             if close_up else '') +
            'Reply JSON only: {"image": N, "box": [left, top, right, bottom], "face_box": [left, top, right, bottom]}, '
            'coordinates from 0 to 1000 relative to that image. If no usable '
            'portrait exists reply {"image": 0, "box": []}. Never invent one.'
        ),
    }]
    for index, image in enumerate(candidates, start=1):
        encoded = io.BytesIO()
        preview = image.convert("RGB")
        preview.thumbnail((1800, 1800))
        preview.save(encoded, format="JPEG", quality=82)
        content.append({"type": "input_text", "text": f"Candidate {index}"})
        content.append({
            "type": "input_image",
            "image_url": f"data:image/jpeg;base64,{base64.b64encode(encoded.getvalue()).decode('ascii')}",
            "detail": "high",
        })
    response = client.responses.create(
        model=HEADSHOT_MODEL,
        max_output_tokens=180,
        input=[{"role": "user", "content": content}],
    )
    return response.output_text


def _choose_headshot(candidates: list[Any], client: OpenAI) -> Any | None:
    if not candidates:
        return None
    response = _request_portrait(candidates, client)
    portrait = _portrait_crop(response, candidates)
    if portrait is None:
        return None
    data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", response.strip(), flags=re.I))
    source = candidates[data['image'] - 1]
    if not source.info.get('stageviva_document'):
        return portrait
    # Page-scale coordinates are too coarse for small CV photos. Recheck a
    # larger local region rather than trusting a crop that may clip the face.
    x1, y1, x2, y2 = data['box']
    pad_x, pad_y = (x2-x1) * .5, (y2-y1) * .5
    region = source.crop((round(max(0, x1-pad_x)*source.width/1000),
                          round(max(0, y1-pad_y)*source.height/1000),
                          round(min(1000, x2+pad_x)*source.width/1000),
                          round(min(1000, y2+pad_y)*source.height/1000)))
    region.info['stageviva_document'] = True
    refined = _request_portrait([region], client, close_up=True)
    result = _portrait_crop(refined, [region])
    if result is None:
        return None
    try:
        checked = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", refined.strip(), flags=re.I))
        left, top, right, bottom = checked['box']
        face = checked['face_box']
        if (not isinstance(face, list) or len(face) != 4
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in face)):
            return None
        fx1, fy1, fx2, fy2 = face
        if not (left <= fx1 < fx2 <= right and top <= fy1 < fy2 <= bottom):
            return None
        # A sliver of face on an edge must never count as a successful portrait.
        if (fx2-fx1) < (right-left)*.15 or (fy2-fy1) < (bottom-top)*.15:
            return None
        return result
    except (ValueError, TypeError, KeyError):
        return None


def extract_cv_headshot(cv_path: str | Path, destination: str | Path, client: OpenAI | None = None) -> bool:
    """Save a confirmed headshot as JPEG and return whether a new one was found.

    Failure is non-fatal: a CV without a headshot remains usable, and an
    existing saved headshot is never removed by this function.
    """
    try:
        portrait = _choose_headshot(_candidate_images(cv_path), client or OpenAI(timeout=60, max_retries=0))
        if portrait is None:
            return False
        target = Path(destination)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_suffix(".tmp")
        portrait.convert("RGB").save(temporary, format="JPEG", quality=90, optimize=True)
        temporary.replace(target)
        return True
    except Exception:
        return False

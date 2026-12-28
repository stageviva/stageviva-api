"""Read every screenshot region locally within one bounded OCR time budget."""

import time
from pathlib import Path

from PIL import Image, ImageOps, ImageStat

from artist_intelligence import _extract_image_text as _primary_reader
from image_work import serial_image_work


class ScreenshotReadError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _reader_failure(error: Exception) -> str:
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if isinstance(error, (ImportError, FileNotFoundError)) or type(error).__name__ == "TesseractNotFoundError":
            return "screenshot_reader_unavailable"
        if "timeout" in (type(error).__name__ + str(error)).lower() or "time limit" in str(error).lower():
            return "screenshot_read_timeout"
        error = error.__cause__
    return "screenshot_reader_error"


def _raise_reader_failure(codes: list[str]) -> None:
    code = next((value for value in ("screenshot_reader_unavailable", "screenshot_read_timeout") if value in codes), "screenshot_reader_error")
    message = {
        "screenshot_reader_unavailable": "The server's screenshot reader is unavailable. Your screenshot is saved; uploading it again will not fix this server problem.",
        "screenshot_read_timeout": "The complete screenshot could not be read within the time limit. Your image is saved. Retry reading after the server is ready; this does not mean the image is blurry.",
        "screenshot_reader_error": "The server could not finish reading the complete screenshot. Your image is saved; the reading service needs checking.",
    }[code]
    raise ScreenshotReadError(code, message)


def screenshot_regions(width: int, height: int) -> list[tuple[int, int, int, int]]:
    # Three overlapping bands include the bottom even on very tall captions.
    step = (height + 2) // 3
    overlap = min(180, step // 5)
    return [(0, max(0, top - overlap), width, min(height, top + step + overlap))
            for top in range(0, height, step)]


@serial_image_work
def read_screenshot(path: Path, max_characters: int, *, timeout: int = 60) -> str:
    try:
        import pytesseract
    except ImportError as error:
        _raise_reader_failure([_reader_failure(error)])

    deadline = time.monotonic() + (timeout or 60)
    parts = []
    failures = []
    primary_at_limit = False
    primary_complete = False
    try:
        primary = _primary_reader(path, max_characters, timeout=max(1, min(18, timeout or 18)))
        primary_at_limit = len(primary) >= max_characters
        parts.append(primary)
        primary_complete = bool(primary.strip())
    except Exception as error:
        failures.append(_reader_failure(error))
        # The band passes may still read a screenshot with mixed photo/text.
        pass
    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert("L")
        regions = screenshot_regions(*image.size)
        completed_regions = 0
        for region in regions:
            remaining = deadline - time.monotonic()
            if remaining < 1:
                break
            band = image.crop(region)
            if ImageStat.Stat(band).median[0] < 128:
                band = ImageOps.invert(band)
            band = ImageOps.autocontrast(band)
            try:
                text = pytesseract.image_to_string(band, lang="eng", config="--psm 6", timeout=max(1, min(12, int(remaining))))
                completed_regions += 1
                if text.strip():
                    parts.append(text.strip())
            except Exception as error:
                failures.append(_reader_failure(error))
                continue
        if not primary_complete and completed_regions != len(regions):
            _raise_reader_failure(failures or ["screenshot_read_timeout"])
    # Preserve reading order inside each pass. Repeated lines from overlap need
    # not enlarge the prompt or make the same deadline look like two facts.
    seen, lines = set(), []
    for part in parts:
        for line in part.splitlines():
            line = line.strip()
            key = " ".join(line.casefold().split())
            if key and key not in seen:
                lines.append(line)
                seen.add(key)
    if not lines:
        raise ScreenshotReadError("screenshot_no_text", "No readable text was found in the screenshot. Add the announcement text or an image that shows the written details.")
    result = "\n".join(lines)
    if primary_at_limit or len(result) > max_characters:
        raise ScreenshotReadError("screenshot_too_much_text", "Screenshot text exceeds the supported input size. Split separate announcements into different opportunities.")
    return result

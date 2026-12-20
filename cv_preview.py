"""Private, bounded CV images for performer-selected headshots. No AI calls."""
import io
import hashlib
import zipfile
from pathlib import Path
from PIL import Image, ImageOps

MAX_PAGES = 20
MAX_PIXELS = 40_000_000


def version(path: Path) -> str:
    stat = path.stat()
    return hashlib.sha256(f'{stat.st_size}:{stat.st_mtime_ns}'.encode()).hexdigest()[:24]


def _word_photos(path):
    with zipfile.ZipFile(path) as archive:
        photos = []
        inspected = 0
        for item in sorted(archive.infolist(), key=lambda item: item.filename):
            if not item.filename.startswith('word/media/') or item.file_size > 10*1024*1024:
                continue
            inspected += 1
            if inspected > 100 or len(photos) >= MAX_PAGES:
                break
            try:
                with Image.open(io.BytesIO(archive.read(item))) as image:
                    if min(image.size) >= 120 and image.width*image.height <= MAX_PIXELS:
                        photos.append(item.filename)
            except (OSError, ValueError):
                continue
        return photos[:MAX_PAGES]


def metadata(path: Path) -> dict:
    kind = path.suffix.lower()
    if kind == '.pdf':
        import pymupdf
        with pymupdf.open(path) as document:
            count = min(len(document), MAX_PAGES)
    elif kind == '.docx':
        count = len(_word_photos(path))
    elif kind in {'.jpg', '.jpeg', '.png', '.webp'}:
        with Image.open(path) as image:
            if image.width*image.height > MAX_PIXELS:
                raise ValueError('This CV image is too large to preview. Upload a separate headshot instead.')
        count = 1
    else:
        count = 0
    return {'count': count, 'kind': 'photos' if kind == '.docx' else 'pages', 'version': version(path)}


def render(path: Path, index: int) -> bytes:
    info = metadata(path)
    if not 0 <= index < info['count']:
        raise ValueError('CV page not found.')
    if path.suffix.lower() == '.pdf':
        import pymupdf
        with pymupdf.open(path) as document:
            page = document[index]
            pix = page.get_pixmap(matrix=pymupdf.Matrix(1800/max(page.rect.width, page.rect.height), 1800/max(page.rect.width, page.rect.height)), alpha=False)
            image = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
    elif path.suffix.lower() == '.docx':
        with zipfile.ZipFile(path) as archive:
            with Image.open(io.BytesIO(archive.read(_word_photos(path)[index]))) as photo:
                image = ImageOps.exif_transpose(photo).convert('RGB')
    else:
        with Image.open(path) as photo:
            image = ImageOps.exif_transpose(photo).convert('RGB')
    image.thumbnail((1800, 1800))
    output = io.BytesIO()
    image.save(output, 'JPEG', quality=92)
    return output.getvalue()

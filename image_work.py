"""Keep memory-heavy OCR jobs serial in the single API process.

Network analysis stays concurrent. A reentrant lock lets the screenshot reader
reuse the CV reader without deadlocking or loading several large images at once.
"""
from functools import wraps
from threading import RLock

_image_work = RLock()


def serial_image_work(function):
    @wraps(function)
    def run(*args, **kwargs):
        with _image_work:
            return function(*args, **kwargs)
    return run

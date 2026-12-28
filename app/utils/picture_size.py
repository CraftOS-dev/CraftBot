"""The pixel size of a picture file, read from its header."""

from functools import lru_cache
from pathlib import Path
from typing import Tuple

_EXIF_ORIENTATION = 0x0112
# Orientation values that tell a viewer to show the picture turned on its
# side: a phone stores a portrait photo this way.
_TURNED = (5, 6, 7, 8)


@lru_cache(maxsize=2048)
def _read(path: str, modified_ns: int, byte_size: int) -> Tuple[int, int]:
    # Pillow is loaded on first use: most runs never attach a picture.
    from PIL import Image

    with Image.open(path) as image:
        width, height = image.size
        if image.getexif().get(_EXIF_ORIENTATION) in _TURNED:
            width, height = height, width
    return width, height


def picture_size(path: Path, mime_type: str) -> Tuple[int, int]:
    """Width and height, in pixels, of the picture at ``path`` as a browser
    shows it. ``(0, 0)`` when the file is not a picture or cannot be read.

    Only the file's header is read, and the answer is kept for each version
    of a file, so asking again costs one ``stat``.
    """
    if not mime_type.startswith("image/"):
        return 0, 0
    try:
        stat = path.stat()
        return _read(str(path), stat.st_mtime_ns, stat.st_size)
    except Exception:
        return 0, 0

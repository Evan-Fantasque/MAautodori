import logging
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote
from urllib.request import Request, urlopen

import cv2
import numpy as np
from maa.pipeline import JTemplateMatch

from .SongCatalog import catalog


logger = logging.getLogger(__name__)
COVER_CACHE = Path("cache/song_covers")
MAX_COVER_BYTES = 1024 * 1024
COVER_ROI = (706, 143, 275, 275)


def _cover_url(key, song_id):
    prefix = key.partition("_")[0]
    number = int(prefix) if prefix.isdecimal() else int(song_id)
    group = f"musicjacket{((number + 9) // 10) * 10:02d}"
    return (f"https://bestdori.com/assets/cn/musicjacket/{group}_rip/"
            f"assets-star-forassetbundle-startapp-musicjacket-{group}-{quote(key)}-jacket.png")


def _decode_cover(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) > MAX_COVER_BYTES:
        return None
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None or image.shape[0] != image.shape[1] or image.shape[0] < 64:
        return None
    return image


@lru_cache(maxsize=32)
def _cover_template(key, song_id):
    path = COVER_CACHE / f"{key}.png"
    try:
        with path.open("rb") as snapshot:
            image = _decode_cover(snapshot.read(MAX_COVER_BYTES + 1))
    except (OSError, cv2.error):
        image = None
    if image is None:
        request = Request(_cover_url(key, song_id), headers={"User-Agent": "MAautodori"})
        try:
            with urlopen(request, timeout=2) as response:
                data = response.read(MAX_COVER_BYTES + 1)
            image = _decode_cover(data)
        except (OSError, cv2.error):
            return None
        if image is None:
            return None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as pending:
                temporary = Path(pending.name)
            try:
                temporary.write_bytes(data)
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
        except OSError:
            logger.debug("无法缓存曲目 #%s 的封面", song_id)
    # The selected cover is 323 pixels wide in the 720p list. Ignore its frame and outer edges.
    resized = cv2.resize(image, (323, 323), interpolation=cv2.INTER_AREA)
    return np.ascontiguousarray(resized[32:-32, 32:-32])


def prepare_song_cover(context, song):
    songs = catalog()[0]
    # Bestdori metadata can use uppercase names even when the actual asset is lowercase.
    other_keys = {key.lower() for other in songs.values() if other.id != song.id for key in other.cover_keys}
    templates = []
    for key in dict.fromkeys(name.lower() for name in song.cover_keys):
        if key in other_keys:
            continue
        image = _cover_template(key, song.id)
        name = f"song_covers/{key}.png"
        if image is not None and context.override_image(name, image):
            templates.append(name)
    return templates


def matches_selected_cover(context, image, templates):
    if not templates or image.shape[:2] != (720, 1280):
        return False
    params = JTemplateMatch(template=templates, roi=COVER_ROI, threshold=[0.93] * len(templates))
    result = context.run_recognition_direct("TemplateMatch", params, image)
    return bool(result and result.hit)

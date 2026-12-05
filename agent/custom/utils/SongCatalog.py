import json
import logging
import re
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache

from fuzzywuzzy import fuzz, process

from .CatalogRefresh import BUNDLED_CATALOG, CACHED_CATALOG, validate_catalog


logger = logging.getLogger(__name__)

def title_key(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    value = value.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'}))
    return "".join(value.split())


@dataclass(frozen=True)
class Song:
    id: str
    titles: tuple[str, ...]
    band_names: tuple[str, ...]
    difficulties: dict[str, list[int]]
    closed_at: int
    cover_keys: tuple[str, ...] = ()

    @property
    def title(self):
        return self.titles[0]

    def available(self, difficulty=None):
        now = time.time()
        if self.closed_at and self.closed_at <= now:
            return False
        if difficulty:
            info = self.difficulties.get(difficulty.upper())
            return bool(info and info[1] <= now)
        return min(release for _, release in self.difficulties.values()) <= now

    def title_matches(self, value):
        return title_key(value) in map(title_key, self.titles)

    def band_matches(self, value):
        return title_key(value) in map(title_key, self.band_names)


@lru_cache(maxsize=1)
def catalog():
    bundled = json.loads(BUNDLED_CATALOG.read_bytes())
    rows = bundled
    if CACHED_CATALOG.is_file():
        try:
            rows = validate_catalog(json.loads(CACHED_CATALOG.read_bytes()), bundled)
        except (OSError, ValueError):
            logger.warning("无法读取缓存曲库，使用安装包自带的目录")
    bundled_covers = {row[0]: tuple(row[5]) for row in bundled if len(row) == 6}
    songs = {
        row[0]: Song(row[0], tuple(row[1]), tuple(row[2]), row[3], row[4],
                     tuple(row[5]) if len(row) == 6 else bundled_covers.get(row[0], ()))
        for row in rows
    }
    aliases = defaultdict(set)
    for song in songs.values():
        for title in song.titles:
            aliases[title_key(title)].add(song.id)
    return songs, aliases


def matching_songs(value):
    songs, aliases = catalog()
    return [songs[id_] for id_ in aliases.get(title_key(value), ()) if songs[id_].available()]


def song_request(value, difficulty=None):
    value = value.strip()
    if re.fullmatch(r"#[0-9]+", value):
        song = catalog()[0].get(value[1:])
    else:
        matches = matching_songs(value)
        if len(matches) > 1:
            choices = "、".join(f"#{song.id} {song.band_names[0] if song.band_names else song.title}"
                              for song in sorted(matches, key=lambda song: int(song.id)))
            raise RuntimeError(f"曲名 {value!r} 有多个版本，请填写曲目 ID（{choices}）")
        song = matches[0] if matches else None
    if not song or not song.available(difficulty):
        raise RuntimeError(f"国服目录找不到已开放的曲目或难度（{value} {difficulty or ''}）")
    return song


def match_ocr(value, *, band="", song_id=None):
    matches = matching_songs(value)
    if song_id and matches:
        return next((song for song in matches if song.id == song_id), None)
    if len(matches) > 1 and band:
        matches = [song for song in matches if song.band_matches(band)]
    if matches:
        return matches[0] if len(matches) == 1 else None
    # Conflicting exact titles may not be disambiguated by fuzzy matching.
    if title_key(value) in catalog()[1]:
        return None
    songs, aliases = catalog()
    key = title_key(value)
    if len(key) < 5:
        return None
    scores = {}
    for alias, score in process.extract(key, aliases.keys(), scorer=fuzz.ratio, processor=None, limit=8):
        if score < 85:
            break
        for id_ in aliases[alias]:
            if songs[id_].available() and (not band or songs[id_].band_matches(band)):
                scores[id_] = max(scores.get(id_, 0), score)
    ranked = sorted(scores, key=scores.__getitem__, reverse=True)
    if ranked and (len(ranked) == 1 or scores[ranked[0]] - scores[ranked[1]] >= 7):
        if not song_id or ranked[0] == song_id:
            return songs[ranked[0]]
    return None

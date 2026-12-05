import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen


API = "https://bestdori.com/api"
BUNDLED_CATALOG = Path(__file__).resolve().parents[2] / "data" / "songs_cn.json"
CACHED_CATALOG = Path("cache/songs_cn.json")
DIFFICULTY_NAMES = ("EASY", "NORMAL", "HARD", "EXPERT", "SPECIAL")
MAX_INDEX_BYTES = 8 * 1024 * 1024
CN = 3
COVER_KEY = re.compile(r"[a-zA-Z0-9_ -]{1,96}")


def read_index(endpoint, local, source_dir):
    if source_dir:
        return json.loads((source_dir / local).read_bytes())
    request = Request(f"{API}/{endpoint}", headers={
        "User-Agent": "MAautodori (+https://github.com/Evan-Fantasque/MAautodori)",
        "Accept": "application/json",
    })
    with urlopen(request, timeout=20) as response:
        data = response.read(MAX_INDEX_BYTES + 1)
    if len(data) > MAX_INDEX_BYTES:
        raise ValueError("Bestdori 索引超过预期大小")
    return json.loads(data)


def cn_value(record, field):
    slots = record.get(field) or []
    return slots[CN] if len(slots) > CN else None


def timestamp(value):
    return int(value) // 1000 if value else 0


def names(primary, names):
    return list(dict.fromkeys(name for name in (primary, *names) if name))


def build_catalog(songs, bands):
    rows = []
    for song_id, song in sorted(songs.items(), key=lambda pair: int(pair[0])):
        title = cn_value(song, "musicTitle")
        opened = timestamp(cn_value(song, "publishedAt"))
        if not title or not opened:
            continue
        band = bands.get(str(song["bandId"]), {})
        difficulties = {}
        for index, name in enumerate(DIFFICULTY_NAMES):
            info = song.get("difficulty", {}).get(str(index))
            if not info:
                continue
            release = timestamp(cn_value(info, "publishedAt")) if "publishedAt" in info else opened
            if release:
                difficulties[name] = [info["playLevel"], max(opened, release)]
        if difficulties:
            covers = song.get("jacketImage")
            covers = [key for key in covers if isinstance(key, str) and COVER_KEY.fullmatch(key)] if isinstance(covers, list) else []
            rows.append([song_id, names(title, song["musicTitle"]), names(cn_value(band, "bandName"), band.get("bandName", [])),
                         difficulties, timestamp(cn_value(song, "closedAt")), covers])
    return rows


def _text_list(value):
    return isinstance(value, list) and all(isinstance(text, str) and text.strip() for text in value)


def validate_catalog(rows, baseline=None):
    if not isinstance(rows, list):
        raise ValueError("国服曲库格式不正确")
    ids = set()
    for row in rows:
        if not isinstance(row, list) or len(row) not in (5, 6):
            raise ValueError("国服曲库记录格式不正确")
        song_id, titles, bands, difficulties, closed = row[:5]
        if not isinstance(song_id, str) or not song_id.isdecimal() or song_id in ids:
            raise ValueError("国服曲库含无效或重复的曲目 ID")
        if not titles or not _text_list(titles) or not _text_list(bands) or type(closed) is not int or closed < 0:
            raise ValueError(f"曲目 #{song_id} 的名称或关闭时间无效")
        if len(row) == 6 and (not _text_list(row[5]) or any(not COVER_KEY.fullmatch(key) for key in row[5])):
            raise ValueError(f"曲目 #{song_id} 的封面索引无效")
        if not isinstance(difficulties, dict) or not difficulties:
            raise ValueError(f"曲目 #{song_id} 缺少可用难度")
        for difficulty, info in difficulties.items():
            if (difficulty not in DIFFICULTY_NAMES or not isinstance(info, list) or len(info) != 2
                    or any(type(value) is not int or value <= 0 for value in info)):
                raise ValueError(f"曲目 #{song_id} 的谱面等级或开放时间无效")
        ids.add(song_id)
    if not {"306", "792"}.issubset(ids):
        raise ValueError("国服曲库源缺少基准曲目")
    if baseline is not None:
        prior = {row[0] for row in baseline}
        if len(ids & prior) < 0.95 * len(prior):
            raise ValueError("国服曲库源缺少过多已有曲目")
    return rows


def refresh_catalog(destination, *, source_dir=None, publish=True, should_stop=None):
    baseline = json.loads(BUNDLED_CATALOG.read_bytes()) if BUNDLED_CATALOG.is_file() else None
    songs = read_index("songs/all.7.json", "songs.json", source_dir)
    bands = read_index("bands/all.1.json", "bands.json", source_dir)
    if not isinstance(songs, dict) or not isinstance(bands, dict) or len(bands) < 8:
        raise ValueError("Bestdori 曲目或乐队索引不完整")
    rows = validate_catalog(build_catalog(songs, bands), baseline)
    if not publish:
        return rows
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, prefix=destination.stem, suffix=".tmp", delete=False) as pending:
        temporary = Path(pending.name)
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as output:
            output.write("[\n")
            output.write(",\n".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) for row in rows))
            output.write("\n]\n")
        if should_stop and should_stop():
            raise RuntimeError("任务已停止，曲库未替换")
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return rows

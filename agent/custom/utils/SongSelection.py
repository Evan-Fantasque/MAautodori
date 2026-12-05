import logging
import re
import time

import cv2
import numpy as np

from .MaaUI import capture, click, recognize
from .SongCatalog import catalog, match_ocr, matching_songs, title_key
from .SongCover import matches_selected_cover, prepare_song_cover


logger = logging.getLogger(__name__)
DIFFICULTIES = dict(zip(("EASY", "NORMAL", "HARD", "EXPERT", "SPECIAL"), (713, 825, 938, 1050, 1181)))
BAND_FILTERS = {
    title_key(name): point for name, point in (
        ("Poppin'Party", (875, 209)), ("Afterglow", (998, 209)), ("Pastel＊Palettes", (1121, 209)),
        ("Roselia", (752, 286)), ("Hello, Happy World!", (875, 286)),
        ("Morfonica", (998, 286)), ("RAISE A SUILEN", (1121, 286)), ("MyGO!!!!!", (752, 363)),
    )
}
ALL_BANDS = (752, 209)
LEVEL_BOUNDS = (5, 30)
LEVEL_TRACK = (772, 1151)


def _label(context, node, image):
    result = recognize(context, node, image)
    return result.text if result else ""


def verify_band(context, image, song, difficulty, *, unique=False):
    title = _label(context, "PlayBandSongTitle", image)
    if _label(context, "PlayBandDifficulty", image) != difficulty:
        return False
    if song.title_matches(title):
        return not unique or len(matching_songs(title)) == 1
    return match_ocr(title) == song


def selected_song(context, image, *, expected=None, cover_templates=()):
    if expected is not None and matches_selected_cover(context, image, cover_templates):
        return expected
    title = _label(context, "PlaySelectSongTitle", image)
    matches = matching_songs(title)
    if len(matches) > 1:
        return match_ocr(title, band=_label(context, "SongPickerSelectedBand", image))
    return matches[0] if matches else None


def chart_override(song):
    return {"SingleReadSong": {"custom_recognition_param": {"ocr_node": "PlayBandSongTitle", "song_id": song.id}}}


def select_difficulty(context, difficulty, *, list_node="FreeSongList"):
    x = DIFFICULTIES[difficulty]
    override = {
        "SongPickerDifficulty": {"roi": [x - 55, 558, 110, 30], "expected": f"^{difficulty}$"}
    }
    for attempt in range(4):
        image = capture(context)
        if not recognize(context, list_node, image) or not recognize(context, "SongPickerDifficulty", image, override):
            return False
        region = image[517:555, x - 19:x + 19]
        if np.count_nonzero(np.ptp(region, axis=2) > 45) >= 100:
            return True
        if attempt == 3 or not click(context, (x, 539)):
            return False
        time.sleep(0.5)
    return False


def _find_visible(context, image, song):
    # OCR keeps original spacing; normalize only for exact title comparison.
    result = context.run_recognition("SongPickerVisibleTitles", image)
    return [item.box for item in result.all_results if song.title_matches(item.text)] if result else []


def _swipe(context, start, end):
    # A screenshot can replace the Agent controller handle. Submit swipes through the host.
    action = context.run_action("SongPickerScroll", pipeline_override={
        "SongPickerScroll": {"begin": start, "end": end}
    })
    return bool(action and action.success)


def _search_list(context, song, list_node, *, timeout=150, cover_templates=()):
    deadline = time.monotonic() + timeout
    for direction in (-1, 1):
        previous = None
        stalls = 0
        while time.monotonic() < deadline:
            image = capture(context)
            if not recognize(context, list_node, image):
                return False
            if selected_song(context, image, expected=song, cover_templates=cover_templates) == song:
                return True
            found = _find_visible(context, image, song)
            # Clicking a row can center the list. Read current coordinates again after each click.
            for attempt in range(min(3, len(found) + 1)):
                if not found or not click(context, found[attempt % len(found)]):
                    break
                time.sleep(0.55)
                image = capture(context)
                if not recognize(context, list_node, image):
                    return False
                if selected_song(context, image, expected=song, cover_templates=cover_templates) == song:
                    return True
                found = _find_visible(context, image, song)
            if recognize(context, "SongPickerNoEntries", image):
                return False
            content = image[140:577, 216:550]
            if previous is not None and cv2.absdiff(content, previous).mean() < 0.4:
                stalls += 1
                if stalls >= 2:
                    break
            else:
                stalls = 0
            previous = content.copy()
            start, end = 350 + direction * 150, 350 - direction * 150
            if not _swipe(context, [390, start], [390, end]):
                return False
    return False


def _selected_radio(image, x, y):
    blue, green, red = np.moveaxis(image[y - 6:y + 7, x - 6:x + 7, :3], -1, 0)
    return np.count_nonzero((red > 210) & (green < 125) & (blue < 185)) >= 50


def select_filter_difficulty(context, image, difficulty):
    heading = recognize(context, "SongPickerFilterDifficulties", image)
    if not heading:
        return False
    _, top, _, height = heading.box
    row, column = divmod(list(DIFFICULTIES).index(difficulty), 3)
    x, y = (711, 892, 1072)[column], top + height // 2 + 44 + row * 46
    if not 103 <= y <= 580:
        return False
    label = {"SongPickerFilterDifficulty": {"roi": [x + 18, y - 16, 116, 35], "expected": f"^{difficulty}$"}}
    if not recognize(context, "SongPickerFilterDifficulty", image, label):
        return False
    if _selected_radio(image, x, y):
        return True
    if not click(context, (x, y)):
        return False
    time.sleep(0.35)
    return _selected_radio(capture(context), x, y)


def _level_slider(context, image):
    heading = recognize(context, "SongPickerLevelHeading", image)
    if not heading or image.shape[:2] != (720, 1280):
        return None
    _, top, _, height = heading.box
    y = top + height // 2 + 65
    if not 140 <= y <= 572:
        return None
    bounds = []
    for left in (695, 1186):
        node = "SongPickerLevelValue"
        label = recognize(context, node, image, {node: {"roi": [left, y - 19, 55, 39]}})
        if not label or not re.fullmatch(r"[0-9]{1,2}", label.text):
            return None
        bounds.append(int(label.text))
    if not LEVEL_BOUNDS[0] <= bounds[0] <= bounds[1] <= LEVEL_BOUNDS[1]:
        return None
    # The thumb outlines remain distinct from the colored track above its center line.
    # At equal bounds the two thumbs can share the same middle edge.
    strip = image[y - 19:y - 10, 744:1178, :3]
    edge_columns = np.count_nonzero(np.max(strip, axis=2) < 234, axis=0) >= 6
    edges = np.flatnonzero(np.diff(np.pad(edge_columns, (1, 1)))).reshape(-1, 2).mean(axis=1)
    knobs = [round(744 + (left + right) / 2) for left, right in zip(edges, edges[1:]) if 30 <= right - left <= 38]
    if len(knobs) != 2:
        return None
    return y, tuple(bounds), knobs


def _show_level_slider(context, image):
    slider = _level_slider(context, image)
    if slider is not None:
        return slider
    if _swipe(context, [1232, 550], [1232, 190]):
        return _level_slider(context, capture(context))
    return None


def _set_level_bounds(context, slider, target):
    if slider is None:
        return False
    low, high = LEVEL_BOUNDS
    left, right = LEVEL_TRACK
    step = (right - left) / (high - low)
    # Widen a constraining bound first, so neither thumb is blocked by the other.
    order = (1, 0) if target[0] > slider[1][1] else (0, 1)
    for index in order:
        for attempt in range(2):
            y, bounds, knobs = slider
            value = target[index]
            if bounds[index] == value:
                break
            if value in LEVEL_BOUNDS and target == LEVEL_BOUNDS:
                x = left - 20 if value == low else right + 20
            elif attempt == 0:
                x = round(left + (value - low) * step)
            else:
                x = round(knobs[index] + (value - bounds[index]) * step)
                x = max(left - 20, min(right + 20, x))
            if not _swipe(context, [knobs[index], y], [x, y]):
                return False
            slider = _level_slider(context, capture(context))
            if slider is None:
                return False
    return slider[1] == target


def reset_song_filter(context, image):
    if not recognize(context, "SongPickerFilterPanel", image):
        return None
    reset = recognize(context, "SongPickerResetFilter", image)
    if not reset or not click(context, reset.box):
        return None
    time.sleep(0.55)
    image = capture(context)
    return image if recognize(context, "SongPickerFilterPanel", image) else None


def _close_filter(context, image):
    close = recognize(context, "SongPickerCloseFilter", image)
    if not close or not click(context, close.box):
        return False
    time.sleep(0.55)
    return True


def _filter_songs(context, image, point, difficulty, level=None, *, broaden=False):
    button = recognize(context, "SongPickerOpenFilter", image)
    if image.shape[:2] != (720, 1280) or not button or not click(context, button.box):
        return False, False
    time.sleep(0.55)
    image = capture(context)
    if not recognize(context, "SongPickerFilterPanel", image):
        return False, False
    if broaden:
        reset = reset_song_filter(context, image)
        if reset is not None:
            return _close_filter(context, reset), False
    if not recognize(context, "SongPickerFilterBands", image) and _swipe(context, [1232, 160], [1232, 580]):
        image = capture(context)
    selected_band = False
    if recognize(context, "SongPickerFilterBands", image):
        selected_band = click(context, point)
        if selected_band:
            time.sleep(0.4)
            image = capture(context)
    selected_level = False
    attempted_level = False
    if selected_band and level is not None and LEVEL_BOUNDS[0] <= level <= LEVEL_BOUNDS[1]:
        if select_filter_difficulty(context, image, difficulty):
            slider = _show_level_slider(context, capture(context))
            attempted_level = slider is not None
            selected_level = _set_level_bounds(context, slider, (level, level))
    if broaden or not selected_level:
        slider = _show_level_slider(context, capture(context))
        restored = _set_level_bounds(context, slider, LEVEL_BOUNDS)
        if not restored and (broaden or attempted_level):
            image = capture(context)
            reset = recognize(context, "SongPickerResetFilter", image)
            if reset and click(context, reset.box):
                time.sleep(0.4)
                selected_band = point == ALL_BANDS
    image = capture(context)
    if not _close_filter(context, image):
        return False, False
    return selected_band, selected_level


def _filtered_search_timeout(difficulty, level, band=ALL_BANDS):
    candidates = 0
    for candidate in catalog()[0].values():
        if not candidate.available(difficulty) or (level is not None and candidate.difficulties[difficulty][0] != level):
            continue
        if band == ALL_BANDS or any(BAND_FILTERS.get(title_key(name)) == band for name in candidate.band_names):
            candidates += 1
    # Scanning a few dozen songs can outlast a short fixed timeout, even after narrowing the list.
    return min(85, max(18, 8 + candidates))


def select_song(context, song, difficulty, *, list_node="FreeSongList"):
    """Find a song in a compatible list and verify the requested difficulty on that song."""
    if not song.available(difficulty):
        return False
    cover_templates = prepare_song_cover(context, song) if list_node == "FreeSongList" else ()
    image = capture(context)
    if (recognize(context, "SongPickerFavoritesHeader", image)
            and selected_song(context, image, expected=song, cover_templates=cover_templates) != song
            and not _find_visible(context, image, song)):
        switch = recognize(context, "SongPickerListSwitch", image)
        if not switch or not click(context, switch.box):
            return False
        time.sleep(0.6)
        image = capture(context)
        if not recognize(context, list_node, image) or recognize(context, "SongPickerFavoritesHeader", image):
            return False
    # A difficulty filter can change which songs are visible.
    select_difficulty(context, difficulty, list_node=list_node)
    image = capture(context)
    level = song.difficulties[difficulty][0]
    point = ALL_BANDS
    band_filtered = level_filtered = False
    if (list_node == "FreeSongList"
            and selected_song(context, image, expected=song, cover_templates=cover_templates) != song
            and not _find_visible(context, image, song)):
        # A collaboration can be filed separately from its lead band's regular songs.
        band_keys = (title_key(name) for name in song.band_names)
        point = next((BAND_FILTERS[key] for key in band_keys if key in BAND_FILTERS), ALL_BANDS)
        band_filtered, level_filtered = _filter_songs(context, image, point, difficulty, level)
        band_filtered = band_filtered and point != ALL_BANDS
        if level_filtered:
            logger.info("已按 %s 等级 %d 筛选曲目 #%s", difficulty, level, song.id)
    narrowed = band_filtered or level_filtered
    timeout = _filtered_search_timeout(difficulty, level if level_filtered else None,
                                       point if band_filtered else ALL_BANDS) if narrowed else 150
    found = _search_list(context, song, list_node, timeout=timeout, cover_templates=cover_templates)
    if not found and band_filtered and level_filtered:
        image = capture(context)
        if not recognize(context, list_node, image):
            return False
        _, kept_level = _filter_songs(context, image, ALL_BANDS, difficulty, level)
        if kept_level:
            logger.info("改为全部乐队，继续按 %d 级查找曲目 #%s", level, song.id)
            found = _search_list(context, song, list_node, timeout=_filtered_search_timeout(difficulty, level),
                                 cover_templates=cover_templates)
    if not found:
        image = capture(context)
        if not recognize(context, list_node, image):
            return False
        if narrowed:
            logger.info("筛选结果中未找到曲目 #%s，扩大搜索范围", song.id)
            _filter_songs(context, image, ALL_BANDS, difficulty, broaden=True)
            image = capture(context)
            if not recognize(context, list_node, image):
                return False
        all_songs = recognize(context, "SongPickerAllSongs", image)
        if all_songs and click(context, all_songs.box):
            time.sleep(0.6)
        elif not narrowed:
            return False
        select_difficulty(context, difficulty, list_node=list_node)
        if not _search_list(context, song, list_node, cover_templates=cover_templates):
            return False
    return (select_difficulty(context, difficulty, list_node=list_node)
            and selected_song(context, capture(context), expected=song, cover_templates=cover_templates) == song)


def exact_title_pattern(title):
    return r"^\s*" + r"\s*".join(re.escape(part) for part in title.split()) + r"\s*$"

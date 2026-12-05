"""Mine un-FC'd CN free-live charts with bounded retries and zero flame."""

import logging
import time

import cv2
import numpy as np
from maa.custom_action import CustomAction

from ..recognition.PlayResultRecognition import read_play_result
from .DailyClear import _balance, _band, _play as _daily_play, _return_after_live, _select_page, _set_boost
from ..utils.MaaUI import capture, click, reached, recognize
from ..utils.SongCatalog import match_ocr, matching_songs
from ..utils.SongCover import prepare_song_cover
from ..utils.SongSelection import DIFFICULTIES, reset_song_filter, selected_song, select_difficulty, select_filter_difficulty


logger = logging.getLogger("FCMining")
MAX_PAGES = 512
MAX_PLAYS = 100
MAX_FILTER_SWIPES = 8


def _option_int(value, name, minimum, maximum):
    if type(value) is bool:
        raise RuntimeError(f"{name}设置无效")
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        raise RuntimeError(f"{name}须为 {minimum}～{maximum}")
    return value


def classify_fc_result(result):
    required = ("maxcombo", "perfect", "great", "good", "bad", "miss")
    if not isinstance(result, dict) or any(type(result.get(field)) is not int or result[field] < 0
                                           for field in required):
        return "unknown"
    maxcombo, perfect, great, good, bad, miss = (result[field] for field in required)
    if good or bad or miss:
        return "not_fc"
    if maxcombo > 0 and perfect + great == maxcombo:
        return "fc"
    return "unknown"


def _radio_is_selected(image, point):
    x, y = point
    if image.shape[:2] != (720, 1280) or x < 8 or y < 8:
        return False
    region = image[y - 8:y + 9, x - 8:x + 9].astype(np.int16)
    blue, green, red = (region[:, :, channel] for channel in range(3))
    pink = (red > 170) & (red > green * 1.35) & (red > blue * 1.15)
    return int(np.count_nonzero(pink)) >= 40


def _radio_point(label):
    if not label or not label.box or len(label.box) != 4:
        raise RuntimeError("筛选标签位置无法确认")
    x, y, width, height = (int(value) for value in label.box)
    point = (x - 23, y + height // 2)
    if not (680 <= point[0] <= 1240 and 80 <= point[1] <= 610 and width > 0 and height > 0):
        raise RuntimeError("筛选按钮位置超出乐曲筛选面板")
    return point


def _filter_scroll(context, toward_top):
    begin_y, end_y = (190, 555) if toward_top else (555, 190)
    result = context.run_action("FCMiningFilterScroll", pipeline_override={
        "FCMiningFilterScroll": {"begin": [1190, begin_y], "end": [1190, end_y]}
    })
    if not result or not result.success:
        raise RuntimeError("无法滚动乐曲筛选面板")
    time.sleep(0.25)
    return capture(context)


def _locate_filter_label(context, image, name, toward_top):
    for attempt in range(MAX_FILTER_SWIPES + 1):
        label = recognize(context, name, image)
        if label:
            return label, image
        if attempt < MAX_FILTER_SWIPES:
            image = _filter_scroll(context, toward_top)
    return None, image


def _set_filter_radio(context, image, label, label_name):
    point = _radio_point(label)
    if _radio_is_selected(image, point):
        return image
    if not click(context, point):
        raise RuntimeError("无法更改乐曲筛选")
    time.sleep(0.3)
    image = capture(context)
    refreshed_label = recognize(context, label_name, image)
    if refreshed_label:
        point = _radio_point(refreshed_label)
    if not _radio_is_selected(image, point):
        raise RuntimeError("乐曲筛选状态未确认")
    return image


def _ensure_fc_filter(context, difficulty, *, reset=False):
    image = capture(context)
    if not recognize(context, "FCMiningFilterPanel", image) and not recognize(context, "FreeSongList", image):
        if not _select_page(context):
            raise RuntimeError("无法进入自由演出选曲页")
        image = capture(context)

    if not recognize(context, "FCMiningFilterPanel", image):
        button = recognize(context, "SongPickerOpenFilter", image)
        if not button or not click(context, button.box):
            raise RuntimeError("无法打开乐曲筛选")
        time.sleep(0.5)
        image = capture(context)
        if not recognize(context, "FCMiningFilterPanel", image):
            raise RuntimeError("乐曲筛选窗口未打开")
    if reset:
        image = reset_song_filter(context, image)
        if image is None:
            raise RuntimeError("无法恢复默认筛选条件")

    for attempt in range(MAX_FILTER_SWIPES + 1):
        if select_filter_difficulty(context, image, difficulty):
            image = capture(context)
            break
        if attempt < MAX_FILTER_SWIPES:
            image = _filter_scroll(context, True)
    else:
        raise RuntimeError("无法确认筛选难度")

    no_fc_label, image = _locate_filter_label(context, image, "FCMiningFilterNoFC", toward_top=False)
    if not no_fc_label:
        raise RuntimeError("无法确认「未 FULL COMBO」筛选选项")
    image = _set_filter_radio(context, image, no_fc_label, "FCMiningFilterNoFC")
    if not recognize(context, "FCMiningFilterNoFC", image):
        raise RuntimeError("无法确认「未 FULL COMBO」筛选状态")
    close = recognize(context, "FCMiningFilterClose", image)
    if not close or not click(context, close.box):
        raise RuntimeError("无法关闭乐曲筛选窗口")
    time.sleep(0.5)
    image = capture(context)
    if not recognize(context, "FreeSongList", image):
        raise RuntimeError("关闭筛选后未返回选曲列表")
    return image


def _visible_titles(context, image):
    result = context.run_recognition("SongPickerVisibleTitles", image)
    items = list(result.all_results) if result else []
    return sorted((item for item in items if item.text and item.box and len(item.box) == 4),
                  key=lambda item: (item.box[1], item.box[0]))


def _signature(items):
    return tuple("".join(item.text.casefold().split()) for item in items)


def _eligible(song, difficulty, attempts, finished, max_attempts):
    if song is None or not song.available(difficulty) or song.id in finished:
        return False
    return attempts.get((song.id, difficulty), 0) < max_attempts


def _select_next_visible(context, image, difficulty, attempts, finished, max_attempts, unresolved):
    current = selected_song(context, image)
    if _eligible(current, difficulty, attempts, finished, max_attempts):
        return current, image

    titles = _visible_titles(context, image)
    visited_rows = set()
    for item in titles:
        row_key = (item.text, tuple(item.box))
        if row_key in visited_rows:
            continue
        visited_rows.add(row_key)
        possible = matching_songs(item.text)
        likely = match_ocr(item.text)
        if not possible and likely is None:
            unresolved.add(item.text)
            continue
        if possible and not any(_eligible(song, difficulty, attempts, finished, max_attempts) for song in possible):
            continue
        if not click(context, item.box):
            continue
        time.sleep(0.45)
        selected_image = capture(context)
        if not recognize(context, "FreeSongList", selected_image):
            raise RuntimeError("选择歌曲时离开了筛选列表")
        song = selected_song(context, selected_image)
        if _eligible(song, difficulty, attempts, finished, max_attempts):
            return song, selected_image
        if song is None:
            unresolved.add(item.text)
    return None, image


def _scroll(context, direction):
    start, end = 350 + direction * 150, 350 - direction * 150
    result = context.run_action("SongPickerScroll", pipeline_override={
        "SongPickerScroll": {"begin": [390, start], "end": [390, end]}
    })
    if not result or not result.success:
        raise RuntimeError("无法继续扫描未 Full Combo 曲目")
    return capture(context)


def _next_song(context, image, difficulty, attempts, finished, max_attempts, unresolved, scan_state):
    for _ in range(MAX_PAGES):
        if recognize(context, "SongPickerNoEntries", image):
            return None, image
        if not recognize(context, "FreeSongList", image):
            raise RuntimeError("扫描曲目时未处于自由演出选曲页")
        song, image = _select_next_visible(context, image, difficulty, attempts, finished, max_attempts,
                                           unresolved)
        if song:
            return song, image

        previous = _signature(_visible_titles(context, image))
        if not previous:
            raise RuntimeError("无法识别当前歌曲列表")
        next_image = _scroll(context, scan_state["direction"])
        next_signature = _signature(_visible_titles(context, next_image))
        if next_signature == previous:
            if scan_state["direction"] > 0:
                scan_state["direction"] = -1
                continue
            return None, next_image
        image = next_image
    raise RuntimeError("达到曲目列表扫描上限")


def _play(context, song, difficulty):
    _band(context, song, difficulty)
    balance = _balance(context)
    preview = _set_boost(context, balance, 0, False)
    if preview != (balance, balance):
        raise RuntimeError("无法确认 0 火预览，已停止以避免消耗火焰")
    image = _daily_play(context, song, difficulty, preview)
    return _settle_fc(context, image)


def _settle_fc(context, image):
    if not recognize(context, "DailyLiveStats", image):
        raise RuntimeError("演出结算页无法确认，已停止以避免重复演出")
    result = read_play_result(context, image)
    status = classify_fc_result(result)
    if status == "unknown":
        raise RuntimeError("无法可靠读取演出判定数与最大连击，已停止以避免重复演出")
    if not reached(context, "FCMiningSaveResult", "FCMiningSaveResult", {
        "FCMiningSaveResult": {"custom_action_param": {"succeed": True, "result": result}},
    }):
        raise RuntimeError("演出成绩无法保存，已停止挖矿")
    _return_after_live(context)
    return status, result


class FCMining(CustomAction):
    def run(self, context, argv):
        try:
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            if options.get("difficulty_queue") is True:
                difficulties = [difficulty for difficulty in DIFFICULTIES if options.get(f"fc_{difficulty}") is True]
            else:
                difficulties = [str(options.get("difficulty", "EXPERT")).upper()]
            max_attempts = _option_int(options.get("attempts_per_chart", 1), "单谱尝试次数", 1, 3)
            max_plays = _option_int(options.get("max_plays", 10), "最大演出次数", 1, MAX_PLAYS)
            if any(difficulty not in DIFFICULTIES for difficulty in difficulties):
                raise RuntimeError("请选择有效的演出难度")
            if not difficulties:
                logger.info("未选择挖矿难度，本次不演出")
                return self.RunResult(success=True)

            attempts = {}
            unresolved = set()
            played = 0
            full_combo = 0
            not_full_combo = 0

            for difficulty in difficulties:
                if played >= max_plays:
                    break
                image = _ensure_fc_filter(context, difficulty, reset=True)
                finished = set()
                scan_state = {"direction": 1}
                while played < max_plays:
                    song, image = _next_song(context, image, difficulty, attempts, finished, max_attempts,
                                             unresolved, scan_state)
                    if not song:
                        logger.info("已检查完 %s 难度下的未 FC 曲目", difficulty)
                        break
                    chart_key = (song.id, difficulty)
                    attempt = attempts.get(chart_key, 0) + 1
                    logger.info("FC 挖矿第 %d/%d 场：%s #%s %s（第 %d 次）",
                                played + 1, max_plays, song.title, song.id, difficulty, attempt)
                    if not select_difficulty(context, difficulty):
                        raise RuntimeError("无法确认当前筛选难度")
                    cover_templates = prepare_song_cover(context, song)
                    if selected_song(context, capture(context), expected=song, cover_templates=cover_templates) != song:
                        raise RuntimeError("选曲列表刷新后目标歌曲发生变化")
                    status, result = _play(context, song, difficulty)
                    scan_state["direction"] = 1
                    attempts[chart_key] = attempt
                    played += 1
                    if status == "fc":
                        full_combo += 1
                        finished.add(song.id)
                        logger.info("已确认 FC：%s #%s %s", song.title, song.id, difficulty)
                    else:
                        not_full_combo += 1
                        logger.info("未 FC：%s #%s %s（Miss %s，Bad %s，Good %s）",
                                    song.title, song.id, difficulty, result["miss"], result["bad"], result["good"])
                        if attempt >= max_attempts:
                            finished.add(song.id)
                    if played < max_plays:
                        image = _ensure_fc_filter(context, difficulty)

            logger.info("FC 挖矿结束：演出 %d 场，确认 FC %d 张，未 FC %d 场，未识别曲目行 %d 条。",
                        played, full_combo, not_full_combo, len(unresolved))
            if played >= max_plays:
                logger.info("已达到本次任务的最大演出次数 %d。", max_plays)
            if unresolved:
                logger.warning("曲库无法对应 %d 个可见的歌曲标题行，已跳过。", len(unresolved))
            return self.RunResult(success=True)
        except Exception:
            logger.exception("FC 挖矿流程停止")
            return self.RunResult(success=False)

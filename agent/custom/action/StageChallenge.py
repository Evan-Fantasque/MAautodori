import logging
import re
import time

import cv2
import numpy as np

from maa.custom_action import CustomAction

from .DailyClear import record_settlement
from ..utils.MaaUI import capture, click, navigate, reached, recognize
from ..utils.SongSelection import exact_title_pattern


logger = logging.getLogger(__name__)


def enter_stage(context, special):
    image = capture(context)
    if not any(recognize(context, node, image) for node in (
        "StartupHomeReady", "SoloModeMenu", "SoloStageCatalog", "SoloConfirmStage",
        "SoloStageReady", "StageAreaItemsPrompt", "StageRosterMismatch", "StageRecommendationDone",
    )) and not reached(context, "start_app", "StartupHomeReady"):
        raise RuntimeError("未进入舞台挑战或游戏主菜单")

    catalog = "SoloSpecialStageCatalog" if special else "SoloMainStageCatalog"
    switch = "SoloSwitchSpecialStage" if special else "SoloSwitchMainStage"
    choice = [catalog, f"[JumpBack]{switch}"]
    if not navigate(context, "StageChallengeSelect", "SoloStageReady", {
        "StageChallengeSelect": {"next": [
            "GameErrorDialog", "StageCancelAreaItems", "StageCloseRosterMismatch", "StageRecommendationDone",
            "SoloStageReady", "SoloConfirmStage",
            *choice, "SoloEnterStage", "SoloModeMenu", "SoloOpenLive",
        ]},
        "SoloModeMenu": {"next": ["GameErrorDialog", "SoloEnterStage"]},
        "SoloEnterStage": {"next": ["GameErrorDialog", *choice, "SoloEnterStage"]},
    }, reset_hits=(
        "SoloOpenLive", "SoloEnterStage", catalog, switch, "SoloConfirmStage",
        "StageCancelAreaItems", "StageCloseRosterMismatch", "StageRecommendationDone",
    )):
        raise RuntimeError("未进入舞台挑战编队页，请确认舞台已解锁")


def play_stage(context, change_area_items):
    image = capture(context)
    title = recognize(context, "PlayBandSongTitle", image)
    difficulty = recognize(context, "PlayBandDifficulty", image)
    if not (title and difficulty and recognize(context, "PlayAutoOff", image)):
        raise RuntimeError("无法确认曲名、难度或自动演出已关闭")
    logger.info("舞台挑战 %s (%s)", title.text, difficulty.text)
    override = {
        "PlayBandSongTitle": {"expected": exact_title_pattern(title.text)},
        "PlayBandDifficulty": {"expected": f"^{difficulty.text}$"},
        "SingleReadSong": {"next": ["StageStart"]},
        "playsongsingle": {"recognition": "And", "all_of": ["PlayPauseReady"], "pre_delay": 0, "post_delay": 0,
                           "custom_action_param": {"skip_late": True}},
    }
    if change_area_items:
        override["StageStart"] = {"next": [
            "GameErrorDialog", "StageRosterMismatch", "[JumpBack]StageConfirmAreaItems", "playsongsingle",
        ]}
    if not reached(context, "StagePrepareChart", "playsongsingle", override, reset_hits=("StageConfirmAreaItems",)):
        image = capture(context)
        if recognize(context, "PlayLoadInterrupted", image):
            raise RuntimeError("游戏载入舞台时连接中断，请确认游戏状态后重新运行")
        if recognize(context, "StageAreaItemsPrompt", image):
            raise RuntimeError("游戏要求更换区域道具。可启用「舞台区域道具」后重试，或手动处理")
        if recognize(context, "StageRosterMismatch", image):
            raise RuntimeError("当前乐队不符合舞台条件。可启用「舞台推荐编组」后重试，或手动调整编组")
        raise RuntimeError("舞台挑战未打完，请检查乐队编成要求和演出画面")


class StageChallenge(CustomAction):
    def run(self, context, argv):
        try:
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            enter_stage(context, options.get("special") is True)
            if options.get("recommend") is True and not reached(
                context, "StageRecommendRoster", "SoloStageReady", reset_hits=("StageRecommendationDone",),
            ):
                raise RuntimeError("游戏未能推荐符合要求的编组")
            play_stage(context, options.get("change_area_items") is True)
            if not reached(context, "StageSettle", "DailyLiveStats"):
                raise RuntimeError("未确认舞台挑战结算")
            record_settlement(context)
            if not reached(context, "StageReturn", "StageSettlementDone"):
                raise RuntimeError("舞台挑战已结算，但未能回到选关页或主页")
            return self.RunResult(success=True)
        except (RuntimeError, OSError):
            logger.exception("舞台挑战停止")
            return self.RunResult(success=False)


def stage_stars(image):
    """Read score stars from the detail panel, returning None for unclear pixels."""
    states = []
    for x in (373, 435, 498):
        sample = image[466:477, x - 5:x + 6].astype(np.int16)
        if sample.shape != (11, 11, 3):
            return None
        blue, green, red = np.moveaxis(sample, 2, 0)
        gold = (red > 180) & (green > 120) & (blue < 140) & (red - blue > 60)
        gray = (np.ptp(sample, axis=2) < 20) & (green > 120) & (green < 220)
        if np.mean(gold) >= 0.8:
            states.append(True)
        elif np.mean(gray) >= 0.9:
            states.append(False)
        else:
            return None
    if states != sorted(states, reverse=True):
        return None
    return sum(states)


def _all_results(context, node, image):
    result = context.run_recognition(node, image)
    return result.all_results if result and result.hit else []


def _run_action(context, name):
    result = context.run_action(name)
    if not result or not result.success:
        raise RuntimeError(f"无法操作舞台列表（{name}）")


def _selected_row(image, hit):
    y = hit.box[1] + hit.box[3] // 2
    strip = image[max(96, y - 30):min(560, y + 60), 20:30].astype(np.int16)
    if not strip.size:
        return False
    blue, green, red = np.moveaxis(strip, 2, 0)
    return np.mean((red > 200) & (green < 100) & (blue > 70)) > 0.25


def _level_rows(context, image):
    rows = {}
    for hit in _all_results(context, "StageLevelLabels", image):
        match = re.fullmatch(r"舞台\s*([0-9]+)", hit.text.strip())
        if not match:
            continue
        level = int(match.group(1))
        if level in rows:
            raise RuntimeError("舞台列表中存在重复编号")
        rows[level] = hit
    return rows


def _stage_locked(image, hit):
    y = hit.box[1] + hit.box[3] // 2
    if not 112 <= y <= 535:
        return None
    patch = image[y - 16:y + 17, 229:261]
    if patch.shape != (33, 32, 3):
        return None
    dark = np.mean(np.max(patch, axis=2) < 100)
    if dark > 0.30:
        return True
    if dark < 0.04:
        return False
    return None


def _row_has_full_stars(image, hit, selected):
    """Only accept three clear gold icons on a complete, OCR-anchored row."""
    x, top, width, height = map(int, hit.box)
    if not (48 <= x <= 58 and 50 <= width <= 110 and 24 <= height <= 40):
        return False
    y = top + height + 9
    if not 112 <= top + height // 2 <= 535 or y + 2 >= 545:
        return False
    offsets = (14, 45, 75) if selected else (15, 46, 77)
    for offset in offsets:
        cx = x + offset
        sample = image[y - 2:y + 3, cx - 2:cx + 3].astype(np.int16)
        if sample.shape != (5, 5, 3):
            return False
        blue, green, red = np.moveaxis(sample, 2, 0)
        gold = (red > 180) & (green > 120) & (blue < 140) & (red - blue > 60)
        if np.mean(gold) < 0.8:
            return False
    return True


def _stage_scroll_directions(rows):
    numbers = sorted(rows, key=lambda number: rows[number].box[1])
    asc = all(a < b for a, b in zip(numbers, numbers[1:]))
    desc = all(a > b for a, b in zip(numbers, numbers[1:]))
    if asc == desc:
        return None
    up, down = "StageScrollLevelsUp", "StageScrollLevelsDown"
    return (up, down) if asc else (down, up)


def _find_stage(context, target, attempted):
    # Some stage lists open in descending order after restoring the selected band.
    directions = None
    for _ in range(30):
        image = capture(context)
        rows = _level_rows(context, image)
        if not rows:
            raise RuntimeError("无法读取舞台编号")
        directions = _stage_scroll_directions(rows) or directions
        if 1 in rows:
            break
        if not directions:
            raise RuntimeError("无法确认舞台编号的排列方向")
        _run_action(context, directions[0])
    else:
        raise RuntimeError("无法找到舞台 1")

    inspected = set(attempted)
    stagnant = 0
    for _ in range(80):
        image = capture(context)
        rows = _level_rows(context, image)
        if not rows:
            raise RuntimeError("无法读取舞台列表")
        candidates = [level for level in sorted(rows) if level not in inspected]
        if not candidates:
            directions = _stage_scroll_directions(rows) or directions
            if not directions:
                raise RuntimeError("无法确认后续舞台的滚动方向")
            before = image[100:545, 35:275].copy()
            _run_action(context, directions[1])
            after = capture(context)
            stagnant = stagnant + 1 if cv2.absdiff(before, after[100:545, 35:275]).mean() < 1 else 0
            if stagnant >= 2:
                return None
            continue
        stagnant = 0
        level = candidates[0]
        hit = rows[level]
        locked = _stage_locked(image, hit)
        if locked is None:
            raise RuntimeError(f"无法确认舞台 {level} 是否解锁")
        inspected.add(level)
        if locked:
            continue
        selected = _selected_row(image, hit)
        if _row_has_full_stars(image, hit, selected):
            logger.info("舞台 %d 列表显示满星，跳过", level)
            continue
        if not selected:
            if not click(context, hit.box):
                raise RuntimeError(f"无法选择舞台 {level}")
            time.sleep(0.6)
            image = capture(context)
            rows = _level_rows(context, image)
            if level not in rows or not _selected_row(image, rows[level]):
                raise RuntimeError(f"无法确认已选择舞台 {level}")
        stars = stage_stars(image)
        if stars is None:
            raise RuntimeError(f"无法确认舞台 {level} 的星数")
        logger.info("舞台 %d 当前 %d 星", level, stars)
        if stars == 0 or (target == "not_full_stars" and stars < 3):
            return level
    raise RuntimeError("舞台列表扫描超过上限")


def _band_signature(image, y):
    # Highlighting can redraw a logo flush with the row's left edge at x=38.
    area = image[y - 26:y + 40, 38:165]
    if area.shape != (66, 127, 3):
        return None
    gray = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY)
    # The highlighted row can move and resize its logo. Match the logo
    # itself without the white padding around it.
    x, top, width, height = cv2.boundingRect((gray < 223).astype(np.uint8))
    if width < 22 or height < 6:
        return None
    logo = gray[top:top + height, x:x + width]
    return cv2.resize(logo, (32, 10), interpolation=cv2.INTER_AREA).astype(np.int16)


def _band_logos(context, image):
    # A catalogue row's logo can identify it even if OCR splits the progress into several fragments.
    result = context.run_recognition("StageBandProgress", image)
    rows = []
    for hit in result.all_results if result else ():
        if not hit.box or not re.fullmatch(r"[0-9O/\s]+", hit.text.strip()) or hit.box[0] > 333:
            continue
        y = hit.box[1] + hit.box[3] // 2
        if 205 <= y <= 680 and not any(abs(y - row[0]) <= 12 for row in rows):
            signature = _band_signature(image, y)
            if signature is not None:
                rows.append((y, signature))
    return rows


def _band_cards(context, image):
    cards = []
    for hit in _all_results(context, "StageBandProgress", image):
        match = re.fullmatch(r"([0-9]+)\s*/\s*([0-9]+)", hit.text.strip())
        y = hit.box[1] + hit.box[3] // 2
        if not match or not 205 <= y <= 680:
            continue
        current, maximum = map(int, match.groups())
        signature = _band_signature(image, y)
        if maximum and current <= maximum and signature is not None:
            cards.append((y, signature, current, maximum))
    return sorted(cards, key=lambda card: card[0])


def _catalog_rows_accounted(image, cards):
    """Require a numeric anchor for each fully visible catalog row."""
    if image.shape != (720, 1280, 3):
        return False
    strip = image[185:710, 200:250]
    white = np.mean(np.min(strip, axis=2) > 235, axis=1) > 0.9
    changes = np.flatnonzero(np.diff(np.r_[False, white, False].astype(np.int8)))
    rows = [(int(first + 185), int(last + 185))
            for first, last in zip(changes[::2], changes[1::2])
            if last - first >= 35 and first + 185 + 28 <= 680]
    if not rows:
        return False
    return (all(sum(first <= y < last for y, _ in cards) == 1 for first, last in rows)
            and all(sum(first <= y < last for first, last in rows) == 1 for y, _ in cards))


def _same_band(first, second):
    return np.mean(np.abs(first - second)) < 12


def _band_selected(image, y):
    # Check the left border, outside the logo and progress regions.
    blue, green, red = np.moveaxis(image[y - 30:y + 30, 20:30].astype(np.int16), 2, 0)
    return np.mean((red > 200) & (green < 100) & (blue > 70)) > 0.25


def _to_catalog(context, special):
    image = capture(context)
    if not any(recognize(context, node, image) for node in (
        "StartupHomeReady", "SoloModeMenu", "SoloStageCatalog", "SoloConfirmStage", "SoloStageReady",
    )) and not reached(context, "start_app", "StartupHomeReady"):
        raise RuntimeError("无法从当前页面进入舞台挑战")
    route = {
        "SoloOpenLive": {"next": ["GameErrorDialog", "SoloStageCatalog", "SoloModeMenu", "SoloOpenLive"]},
        "SoloModeMenu": {"next": ["GameErrorDialog", "SoloStageCatalog", "SoloEnterStage"], "timeout": 45000},
        "SoloEnterStage": {"next": ["GameErrorDialog", "SoloStageCatalog", "SoloEnterStage"]},
        "SoloConfirmStage": {"action": "DoNothing", "next": ["StageBackToCatalog"]},
    }
    reset = ("SoloOpenLive", "SoloEnterStage", "StageBackToCatalog", "StageBackToLevel")
    if not navigate(context, "StageTraverseCatalog", "SoloStageCatalog", route, reset_hits=reset):
        image = capture(context)
        if not recognize(context, "SoloModeMenu", image):
            raise RuntimeError("无法返回舞台挑战乐队列表")
        logger.info("舞台恢复仍在选择演出页，重试进入目录一次")
        if not navigate(context, "StageTraverseCatalog", "SoloStageCatalog", route, reset_hits=reset):
            raise RuntimeError("无法返回舞台挑战乐队列表")
    image = capture(context)
    expected = "SoloSpecialStageCatalog" if special else "SoloMainStageCatalog"
    if not recognize(context, expected, image):
        switch = "SoloSwitchSpecialStage" if special else "SoloSwitchMainStage"
        if not reached(context, switch, expected, {
            switch: {"next": [expected]}, expected: {"action": "DoNothing", "next": []},
        }, reset_hits=(switch,)):
            raise RuntimeError("无法切换到指定舞台类型")


def _catalog_top(context):
    stagnant = 0
    for _ in range(30):
        before = capture(context)[190:710, 20:350].copy()
        _run_action(context, "StageScrollBandsUp")
        after = capture(context)[190:710, 20:350]
        stagnant = stagnant + 1 if cv2.absdiff(before, after).mean() < 1 else 0
        if stagnant >= 2:
            return
    raise RuntimeError("无法回到舞台乐队列表顶部")


def _open_band(context, card, special):
    y, signature = card[:2]
    catalog = "SoloSpecialStageCatalog" if special else "SoloMainStageCatalog"
    image = capture(context)
    current_signature = _band_signature(image, y)
    if (not recognize(context, catalog, image) or current_signature is None
            or not _same_band(signature, current_signature)):
        raise RuntimeError("选择前舞台乐队列表发生变化")
    if not click(context, (180, y)):
        raise RuntimeError("无法选择乐队")
    # Selecting a row can move its logo and progress label. Re-locate the
    # target on fresh frames before confirming the selection.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        image = capture(context)
        if recognize(context, catalog, image):
            matches = [
                anchor for anchor, current in _band_logos(context, image)
                if _same_band(signature, current)
            ]
            if len(matches) == 1 and _band_selected(image, matches[0]):
                break
        time.sleep(0.25)
    else:
        raise RuntimeError("点击后无法在舞台列表中唯一确认已选中的目标乐队")
    if not reached(context, catalog, "SoloConfirmStage", {
        catalog: {"next": ["SoloConfirmStage"]},
        "SoloConfirmStage": {"action": "DoNothing", "next": []},
    }, reset_hits=(catalog, "SoloConfirmStage")):
        raise RuntimeError("无法打开所选乐队的舞台列表")


def _restore_band(context, signature, special):
    logger.info("结算后恢复原舞台乐队，先返回乐队目录")
    _to_catalog(context, special)
    image = capture(context)
    visible = [row for row in _band_logos(context, image) if _same_band(row[1], signature)]
    if len(visible) == 1:
        _open_band(context, visible[0], special)
        return
    _catalog_top(context)
    stagnant = 0
    for _ in range(40):
        image = capture(context)
        matches = [row for row in _band_logos(context, image) if _same_band(row[1], signature)]
        if len(matches) == 1:
            _open_band(context, matches[0], special)
            return
        before = image[190:710, 20:350].copy()
        _run_action(context, "StageScrollBands")
        after = capture(context)
        stagnant = stagnant + 1 if cv2.absdiff(before, after[190:710, 20:350]).mean() < 1 else 0
        if stagnant >= 2:
            break
    raise RuntimeError("结算后无法找回原来的舞台乐队")


class StageChallengeTraverse(CustomAction):
    def run(self, context, argv):
        try:
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            target = options.get("target", "uncleared")
            limit = int(options.get("max_rounds", 3))
            special = options.get("special") is True
            if target not in ("uncleared", "not_full_stars") or not 1 <= limit <= 999:
                raise RuntimeError("请选择有效的舞台目标和 1 至 999 的演出次数")
            finished = []
            completed = 0
            _to_catalog(context, special)
            _catalog_top(context)
            stagnant = 0
            for _ in range(100):
                image = capture(context)
                # Split progress can locate a logo. Skip a whole band only after two full-score reads.
                cards = sorted(_band_logos(context, image), key=lambda row: row[0])
                if not cards or not _catalog_rows_accounted(image, cards):
                    raise RuntimeError("乐队舞台列表未完整识别，停止扫描")
                full = [(signature, maximum) for _, signature, current, maximum in _band_cards(context, image)
                        if current == maximum and maximum % 3 == 0]
                if full:
                    for _, signature, current, maximum in _band_cards(context, capture(context)):
                        if (current == maximum and any(maximum == count and _same_band(signature, old) for old, count in full)
                                and not any(_same_band(signature, old) for old in finished)):
                            finished.append(signature)
                            logger.info("已确认整个乐队舞台满星（%d/%d），跳过", current, maximum)
                card = next((row for row in cards if
                             not any(_same_band(row[1], old) for old in finished)), None)
                if card is None:
                    before = image[190:710, 20:350].copy()
                    _run_action(context, "StageScrollBands")
                    after = capture(context)
                    stagnant = stagnant + 1 if cv2.absdiff(before, after[190:710, 20:350]).mean() < 1 else 0
                    if stagnant >= 2:
                        logger.info("连续舞台挑战完成，共 %d 场", completed)
                        return self.RunResult(success=True)
                    continue
                stagnant = 0
                _open_band(context, card, special)
                band = recognize(context, "StageBandName", capture(context))
                if not band or not band.text.strip():
                    raise RuntimeError("无法读取当前舞台的乐队名称")
                attempted = set()
                while completed < limit:
                    level = _find_stage(context, target, attempted)
                    if level is None:
                        break
                    attempted.add(level)
                    if not reached(context, "SoloConfirmStage", "SoloStageReady", reset_hits=("SoloConfirmStage",)):
                        raise RuntimeError("无法进入舞台编队页")
                    if options.get("recommend") is True and not reached(
                        context, "StageRecommendRoster", "SoloStageReady", reset_hits=("StageRecommendationDone",),
                    ):
                        raise RuntimeError("游戏未能推荐符合要求的编组")
                    play_stage(context, options.get("change_area_items") is True)
                    if not reached(context, "StageSettle", "DailyLiveStats", reset_hits=("StageRewardOK",)):
                        raise RuntimeError("未确认舞台挑战结算")
                    record_settlement(context)
                    if not reached(context, "StageReturn", "StageSettlementDone", reset_hits=(
                        "StageRewardOK", "DailyLiveStoryUnlockOK", "DailyLiveLargeRewardOK", "DailyLiveRewardOK",
                        "DailyLiveRewardList", "DailyLiveRewardNext", "DailyLiveRankUp", "DailyLiveStatsNext",
                        "DailyLiveExpNext", "DailyLivePointsOK", "StoryConfirmSkip", "StorySelectSkip", "StoryOpenMenu",
                    )):
                        raise RuntimeError("已结算，但无法返回舞台列表")
                    completed += 1
                    logger.info("已完成 %s 舞台 %d，本次共 %d 场", band.text, level, completed)
                    if completed >= limit:
                        return self.RunResult(success=True)
                    image = capture(context)
                    if not recognize(context, "SoloConfirmStage", image):
                        _restore_band(context, card[1], special)
                        image = capture(context)
                    next_band = recognize(context, "StageBandName", image)
                    if not next_band or next_band.text.strip() != band.text.strip():
                        raise RuntimeError("结算后舞台乐队发生变化")
                finished.append(card[1])
                _to_catalog(context, special)
            raise RuntimeError("乐队列表扫描超过上限")
        except (RuntimeError, OSError, ValueError):
            logger.exception("连续舞台挑战停止")
            return self.RunResult(success=False)

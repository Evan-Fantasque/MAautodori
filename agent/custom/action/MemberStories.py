"""Preview and read selected CN member stories."""

import logging
import re
import time
import unicodedata
from collections import Counter

import cv2
import numpy as np
from maa.custom_action import CustomAction

from ..utils.MaaUI import capture, click, recognize


logger = logging.getLogger(__name__)
STAR_X = (820, 661, 503, 344, 186)
RADIO_X = (187, 398, 609)
CARD_X = (344, 467, 590, 713, 836, 959, 1082)
STORY_NAMES = ("小故事", "回忆小故事")
BACK = (53, 51)


def _pink(area):
    blue, green, red = np.moveaxis(area.astype(np.int16), 2, 0)
    return (red > 190) & (red - green > 60) & (red - blue > 20)


def _light(area):
    return bool(np.mean(area.min(axis=2) >= 235) > 0.94)


def _checkbox(image, x, y):
    area = image[y - 9:y + 10, x - 9:x + 10]
    if area.shape != (19, 19, 3):
        return None
    if _pink(area).mean() > 0.35:
        return True
    gray = (area.min(axis=2) >= 125) & (area.max(axis=2) <= 234) & (np.ptp(area, axis=2) < 20)
    return False if gray.mean() > 0.55 else None


def _selected_radio(image, positions, y):
    matches = [i for i, x in enumerate(positions) if _pink(image[y - 6:y + 7, x - 6:x + 7]).mean() > 0.65]
    if len(matches) != 1 or not all(
        _light(image[y - 5:y + 6, x - 5:x + 6]) for i, x in enumerate(positions) if i != matches[0]
    ):
        return None
    return matches[0]


def _member_cards(image):
    # Portrait-band idea and seven fixed columns from MaaBanG (MIT),
    # agent/mining_policy.py at fc7d4c3326f1374155ec55d54fd5d9d70a026059.
    result = []
    for x in CARD_X:
        strip = image[185:666, x - 45:x + 46]
        occupied = (np.ptp(strip, axis=2) > 35).mean(axis=1) > 0.24
        occupied |= (strip.min(axis=2) < 235).mean(axis=1) > 0.67
        rows = np.flatnonzero(occupied)
        for part in np.split(rows, np.where(np.diff(rows) > 5)[0] + 1):
            if not part.size or not 96 <= part[-1] - part[0] <= 133 or part[-1] >= 479 or part[0] < 2:
                continue
            y = int(part[-1]) + 134
            patch = image[y - 33:y + 33, x - 38:x + 39]
            if patch.shape == (66, 77, 3) and np.std(patch, axis=(0, 1)).max() > 24:
                result.append(((x, y), patch.copy()))
    return sorted(result, key=lambda item: (round(item[0][1] / 20), item[0][0]))


def _same_portrait(patch, previous):
    template = previous[9:-9, 7:-7]
    scores = cv2.matchTemplate(patch, template, cv2.TM_SQDIFF)
    _, _, (x, y), _ = cv2.minMaxLoc(scores)
    region = patch[y:y + template.shape[0], x:x + template.shape[1]]
    diff = cv2.absdiff(region, template)
    return diff.mean() < 4 and np.percentile(diff, 95) < 18


def _unaccounted_panel(image, cards):
    remaining = image[185:666, 285:1140].copy()
    for (x, y), _ in cards:
        remaining[max(0, y - 80 - 185):y + 56 - 185, x - 62 - 285:x + 63 - 285] = 255
    return remaining


def _scroll_extent(image, cards):
    strip = image[185:666, 1151:1156]
    if not _light(image[190:660, 1144:1148]) or not _light(image[190:660, 1159:1162]):
        return None
    dark = (strip.max(axis=2) < 150).mean(axis=1) > 0.6
    rows = np.flatnonzero(dark)
    if len(rows) < 12 and not _light(strip):
        return None
    if _light(strip) or len(rows) > 475:
        # A short list must account for all visible card-sized content.
        remaining = _unaccounted_panel(image, cards)
        return (185, 665) if cards and (remaining.min(axis=2) < 233).mean() < 0.002 else None
    if np.any(np.diff(rows) > 1):
        return None
    return (int(rows[0]) + 185, int(rows[-1]) + 185)


def _story_marker(image, memory):
    dx = 246 if memory else 0
    lock = image[572:598, 116 + dx:143 + dx]
    dark = lock.max(axis=2) < 115
    badge = image[567:619, 312 + dx:359 + dx]
    blue, green, red = np.moveaxis(badge.astype(np.int16), 2, 0)
    blue_star = (blue > 170) & (blue - red > 26) & (blue - green > 5)
    pink_text = (red > 190) & (red - green > 45) & (red - blue > 8)
    if dark.mean() > 0.38 and np.mean(lock[8:18, 9:18].min(axis=2) > 210) > 0.25:
        return "locked"
    if dark.mean() > 0.035:
        return "unknown"
    if blue_star.sum() >= 18 and pink_text.sum() >= 12:
        return "unread"
    if blue_star.sum() < 6 and pink_text.sum() < 6:
        return "read"
    return "unknown"


def _one_green_shard(image):
    row = image[292:430, 358:921]
    left, item, right = row[:, :207], row[:, 207:354], row[:, 354:]
    blue, green, red = np.moveaxis(item.astype(np.int16), 2, 0)
    colored = (green >= 120) & (green - red > 30) & (green - blue > 45)
    return _light(left) and _light(right) and colored.mean() > 0.11


def _text(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value))


class _MemberStoryFlow:
    def __init__(self, context):
        self.context = context
        self.original = None
        self.filters_changed = False
        self.unlock_attempted = False

    def hit(self, name, image):
        return recognize(self.context, name, image)

    def box(self, name, image):
        result = self.context.run_recognition(name, image)
        if result and result.hit and result.box is not None:
            box = result.box
            return box.x, box.y, box.w, box.h
        return None

    def shot(self):
        image = capture(self.context)
        if image.shape != (720, 1280, 3):
            raise RuntimeError("成员小故事需要 1280×720 的标准游戏画面")
        return image

    def tap(self, target):
        if not click(self.context, target):
            raise RuntimeError("游戏点击失败")
        time.sleep(0.35)

    def move(self, node, x, start, end):
        if self.context.tasker.stopping:
            raise RuntimeError("任务已停止")
        result = self.context.run_action(node, pipeline_override={node: {"begin": [x, start], "end": [x, end]}})
        if not result or not result.success:
            raise RuntimeError("成员页面无法滚动")

    def wait(self, predicate, message, timeout=8):
        deadline = time.monotonic() + timeout
        previous = False
        while time.monotonic() < deadline:
            image = self.shot()
            current = bool(predicate(image))
            if current and previous:
                return image
            previous = current
            time.sleep(0.2)
        raise RuntimeError(message)

    def training(self, image):
        return _light(image[50:76, 278:308]) and self.hit("MemberStoryTraining", image)

    def member_list(self, image):
        return bool(self.training(image) and self.hit("MemberStoryListTab", image)
                    and _pink(image[195:236, 12:43]).mean() > 0.85)

    def detail(self, image):
        return bool(_light(image[54:75, 275:305]) and self.hit("MemberStoryDetail", image)
                    and not self.hit("MemberStoryLoading", image))

    def filter_panel(self, image):
        return bool(_light(image[40:90, 445:800]) and self.hit("MemberStoryFilterPanel", image))

    def enter(self):
        image = self.shot()
        if self.hit("MemberStoryDetail", image):
            self.wait(self.detail, "成员详情尚未就绪")
            self.tap(BACK)
            image = self.wait(self.training, "未返回培养页面")
        if self.hit("StartupHomeReady", image):
            entry = self.hit("MemberStoryBandEntry", image)
            if not entry:
                raise RuntimeError("未定位主页乐队入口")
            self.tap(entry.box)
            image = self.wait(lambda frame: self.hit("MemberStoryBandHome", frame), "无法进入乐队主页")
        if self.hit("MemberStoryBandHome", image) and _light(image[52:78, 280:310]):
            entry = self.hit("MemberStoryTrainingEntry", image)
            if not entry:
                raise RuntimeError("未定位培养入口")
            self.tap(entry.box)
            image = self.wait(self.training, "无法进入培养页面")
        if self.training(image) and not self.member_list(image):
            tab = self.hit("MemberStoryListTab", image)
            if not tab:
                raise RuntimeError("未定位成员一览")
            self.tap(tab.box)
        self.wait(self.member_list, "未确认成员一览已选中")

    def _find_filter(self, name, toward_top=False, label_bottom=548):
        for attempt in range(10):
            image = self.shot()
            if not self.filter_panel(image):
                raise RuntimeError("成员显示已关闭或被遮挡")
            control = self.hit(name, image)
            if control and control.box[1] + control.box[3] <= label_bottom:
                return image, control
            if attempt < 9:
                start, end = (154, 495) if toward_top else (499, 310)
                self.move("MemberStoryFilterScroll", 1117, start, end)
        raise RuntimeError(f"未定位成员筛选控件 {name}")

    @staticmethod
    def _row_y(label, dy=54):
        _, y, _, height = label.box
        center = y + height // 2 + dy
        if not 132 <= center <= 549:
            raise RuntimeError("成员筛选行未完整显示")
        return center

    def _section(self, image, label, expanded):
        y = self._row_y(label, 0)
        line = _pink(image[y - 6:y + 7, 1089:1094])
        if _pink(image[y - 3:y + 4, 1081:1099]).sum() < 10:
            raise RuntimeError("筛选区展开按钮未确认")
        collapsed = line[:4].sum() >= 8 and line[-4:].sum() >= 8
        if collapsed == expanded:
            self.tap((1091, y))

    def _open_filter(self):
        image = self.wait(self.member_list, "未确认成员一览")
        entry = self.hit("MemberStoryFilterEntry", image)
        if not entry:
            raise RuntimeError("未定位成员显示入口")
        self.tap(entry.box)
        self.wait(self.filter_panel, "成员显示未打开")

    def _filter(self, stars, radio, *, restore=False):
        self._open_filter()
        image, _ = self._find_filter("MemberStoryFilterType", toward_top=True)
        kind = self.hit("MemberStoryFilterType", image)
        rarity = self.hit("MemberStoryFilterRarity", image)
        if not rarity or not kind:
            raise RuntimeError("成员稀有度行未完整显示")
        if not restore and any(_checkbox(image, x, self._row_y(kind)) is not True for x in (185, 384, 582, 782)):
            raise RuntimeError("当前成员属性筛选已限制范围，请先全选属性")
        star_y = self._row_y(rarity)
        old_stars = tuple(_checkbox(image, x, star_y) for x in STAR_X)
        if None in old_stars:
            raise RuntimeError("当前星级勾选状态无法确认")
        for x, old, wanted in zip(STAR_X, old_stars, stars):
            if old != wanted:
                self.tap((x, star_y))
        image = self.shot()
        if not self.filter_panel(image) or tuple(_checkbox(image, x, star_y) for x in STAR_X) != stars:
            raise RuntimeError("星级筛选未确认")

        image, characters = self._find_filter("MemberStoryFilterCharacters")
        if not restore:
            self._section(image, characters, True)
            image, selected = self._find_filter("MemberStoryFilterAllCharacters")
            y = self._row_y(selected, 0)
            if _checkbox(image, int(selected.box[0]) - 28, y) is not True:
                raise RuntimeError("当前角色筛选已限制范围，请先全选角色")
            image, characters = self._find_filter("MemberStoryFilterCharacters", toward_top=True)
        self._section(image, characters, False)
        image, limits = self._find_filter("MemberStoryFilterLimits")
        self._section(image, limits, True)
        if not restore:
            image, skill = self._find_filter("MemberStoryFilterSkill", label_bottom=274)
            y = self._row_y(skill)
            if any(_checkbox(image, x, y + dy) is not True for x in (187, 584) for dy in (0, 77, 153, 230)):
                raise RuntimeError("当前成员技能筛选已限制范围，请先全选技能")

        image, story = self._find_filter("MemberStoryFilterStory", label_bottom=370)
        y = self._row_y(story)
        labels = (self.hit("MemberStoryFilterUnread", image), self.hit("MemberStoryFilterMemoryUnread", image))
        animation = self.hit("MemberStoryFilterAnimation", image)
        if (any(not label or abs(self._row_y(label, 0) - y) > 18 for label in labels)
                or not animation or _selected_radio(image, RADIO_X[:2], self._row_y(animation)) != 0):
            raise RuntimeError("未确认两项未读标签及动画筛选全部")
        old_radio = _selected_radio(image, RADIO_X, y)
        if old_radio is None:
            raise RuntimeError("当前小故事筛选无法确认")
        if self.original is None:
            self.original = (old_stars, old_radio)
        if old_radio != radio:
            self.tap((RADIO_X[radio], y))
        image = self.shot()
        if not self.filter_panel(image) or _selected_radio(image, RADIO_X, y) != radio:
            raise RuntimeError("未确认指定小故事筛选已经选中")

        apply = self.hit("MemberStoryFilterApply", image)
        if not apply:
            raise RuntimeError("未定位成员筛选确定按钮")
        self.filters_changed = True
        self.tap(apply.box)
        self.wait(self.member_list, "成员筛选应用后未返回成员一览")
        if restore:
            self.filters_changed = False
        elif not self.hit("MemberStoryFiltered", self.shot()):
            raise RuntimeError("未确认成员列表已应用筛选")

    def restore(self):
        image = self.shot()
        if self.filters_changed and self.detail(image):
            self.tap(BACK)
            image = self.wait(self.member_list, "成员详情返回后无法恢复筛选")
        if self.filter_panel(image):
            cancel = self.hit("MemberStoryFilterCancel", image)
            if not cancel:
                raise RuntimeError("未定位成员筛选取消按钮")
            self.tap(cancel.box)
            image = self.wait(self.member_list, "筛选取消后未返回成员一览")
        if self.filters_changed:
            if not self.member_list(image) or self.original is None:
                raise RuntimeError("当前画面无法安全恢复原成员筛选")
            self._filter(*self.original, restore=True)

    def _title(self, image, memory):
        x = 137 if not memory else 381
        result = recognize(self.context, "MemberStoryText", image, {"MemberStoryText": {"roi": [x, 617, 203, 30]}})
        return _text(result.text) if result else ""

    def _level(self, image):
        result = recognize(self.context, "MemberStoryText", image, {"MemberStoryText": {"roi": [651, 355, 162, 24]}})
        value = re.fullmatch(r"Lv\.?([0-9]{1,3})/([0-9]{1,3})", _text(result.text), re.I) if result else None
        return int(value[1]) if value and 1 <= int(value[1]) <= int(value[2]) <= 100 else None

    def _identity(self, image):
        result = self.context.run_recognition("MemberStoryText", image, {
            "MemberStoryText": {"roi": [291, 163, 277, 62]},
        })
        return tuple(_text(hit.text) for hit in sorted(result.all_results, key=lambda hit: hit.box[1])) if result and result.hit else ()

    def _unlock_terms(self, image, title, current):
        if not (self.hit("MemberStoryUnlockTitle", image) and self.hit("MemberStoryUnlockCost", image)):
            return None
        prompt = self.hit("MemberStoryUnlockPrompt", image)
        level = self.hit("MemberStoryUnlockLevel", image)
        count = self.hit("MemberStoryUnlockCount", image)
        submit = self.hit("MemberStoryUnlockSubmit", image)
        required = re.fullmatch(r"解锁等级([0-9]+)级以上", _text(level.text)) if level else None
        materials = re.fullmatch(r"([0-9]+)/([0-9]+)", _text(count.text)) if count else None
        request = _text(prompt.text) if prompt else ""
        if (title and request in (f"小故事「{title}」吗?", f"小故事『{title}』吗?")
                and required and current is not None and 1 <= int(required[1]) <= current
                and materials and count.score >= 0.90 and 1 <= int(materials[2]) <= min(10, int(materials[1]))
                and submit and _one_green_shard(image)):
            return (int(required[1]), int(materials[1]), int(materials[2])), submit.box
        return None

    def _unlock(self, image, title, current):
        observed = self._unlock_terms(image, title, current)
        image = self.shot()
        if not self.hit("MemberStoryUnlockTitle", image):
            raise RuntimeError("小故事解锁窗口在提交前发生变化")
        confirmed = self._unlock_terms(image, title, current) if observed else None
        if confirmed and confirmed[0] == observed[0]:
            self.unlock_attempted = True
            self.tap(confirmed[1])
            return True
        self._cancel_unlock(image)
        logger.info("故事「%s」未达到已验证的低成本解锁条件", title)
        return False

    def _cancel_unlock(self, image):
        cancel = self.hit("MemberStoryUnlockCancel", image)
        if not cancel or not self.hit("MemberStoryUnlockTitle", image):
            raise RuntimeError("未定位小故事解锁窗口的取消按钮")
        self.tap(cancel.box)
        self.wait(self.detail, "解锁弹窗取消未确认")

    def _read(self, image, memory, marker):
        identity = self._identity(image)
        title = self._title(image, memory)
        if not identity or not title:
            raise RuntimeError("无法确认故事所属成员和标题")
        point = (480 if memory else 225, 623)
        opening_unlocked = marker == "unread"
        submitted = False
        current = self._level(image) if not opening_unlocked else None
        self.tap(point)
        if not opening_unlocked:
            popup = self.wait(lambda frame: self.hit("MemberStoryUnlockTitle", frame), "小故事解锁窗口未确认")
            if not self._unlock(popup, title, current):
                return "locked"
            submitted = True

        transitions = {
            "MemberStoryVoice": None,
            "StoryConfirmSkip": None,
            "StorySelectSkip": (578, 60),
            "StoryOpenMenu": (1180, 61),
        }
        deadline = time.monotonic() + 50
        counts = Counter()
        handled = {}
        reward = None
        detail_since = None
        while time.monotonic() < deadline:
            frame = self.shot()
            if opening_unlocked and not submitted and self.hit("MemberStoryUnlockTitle", frame):
                self._cancel_unlock(frame)
                return "locked"
            reward_button = self.box("MemberStoryStatReward", frame) or self.box("MemberStoryReward", frame)
            if reward_button:
                panel = frame[117:582, 253:1030].copy()
                if reward is None or cv2.absdiff(panel, reward).mean() > 1.2:
                    counts["reward"] += 1
                    if counts["reward"] > 3:
                        raise RuntimeError("剧情奖励窗口次数异常")
                    self.tap(reward_button)
                    reward = panel
                detail_since = None
                time.sleep(0.25)
                continue
            for node, target in transitions.items():
                if counts[node] >= 2 or time.monotonic() - handled.get(node, -10) < 2:
                    continue
                control = self.box(node, frame)
                if control is not None:
                    counts[node] += 1
                    handled[node] = time.monotonic()
                    self.tap(target or control)
                    break
            else:
                if self.detail(frame):
                    if self._identity(frame) != identity:
                        raise RuntimeError("剧情返回到其他成员，停止操作")
                    marker = _story_marker(frame, memory)
                    if not opening_unlocked and not counts and marker == "unread":
                        opening_unlocked = True
                        self.tap(point)
                        continue
                    if reward is not None and marker == "read":
                        if detail_since is None:
                            detail_since = time.monotonic()
                        if time.monotonic() - detail_since >= 1.5:
                            return "reward"
                    else:
                        detail_since = None
                else:
                    detail_since = None
                time.sleep(0.25)
        raise RuntimeError(f"「{title}」阅读或奖励结果未确认，保留当前画面")

    def _inspect(self, memory, mode, unlock):
        image = self.wait(self.detail, "成员详情未稳定显示")
        if not self.hit("MemberStoryMemory" if memory else "MemberStorySmall", image):
            raise RuntimeError("成员详情的故事按钮布局未确认")
        marker = _story_marker(image, memory)
        logger.info("%s「%s」：%s", STORY_NAMES[memory], self._title(image, memory), {
            "read": "已读", "unknown": "未识别", "locked": "锁定", "unread": "已解锁未读",
        }[marker])
        allow_unlock = unlock and not memory and not self.unlock_attempted
        if mode == "read" and (marker == "unread" or (marker == "locked" and allow_unlock)):
            marker = self._read(image, memory, marker)
        self.wait(self.detail, "离开详情前无法重新确认成员详情")
        self.tap(BACK)
        self.wait(self.member_list, "从成员详情返回列表未确认")
        return marker

    def _scan(self, memory, mode, unlock, limit):
        seen = []
        totals = Counter()
        image = self.wait(self.member_list, "无法读取成员一览")
        for _ in range(16):
            if self.hit("MemberStoryEmpty", image) and not _member_cards(image):
                return totals, True
            extent = _scroll_extent(image, _member_cards(image))
            if extent is None:
                raise RuntimeError("无法确认成员列表的起始位置")
            if extent[0] <= 188:
                break
            self.move("MemberStoryListScroll", 1104, 286, 557)
            image = self.wait(self.member_list, "成员列表回顶后未确认")
        else:
            raise RuntimeError("成员列表回顶未确认")

        realignments = 0
        for _ in range(limit + 18):
            cards = _member_cards(image)
            if self.hit("MemberStoryEmpty", image) and not cards:
                return totals, True
            for point, patch in cards:
                if any(_same_portrait(patch, previous) for previous in seen):
                    continue
                current = self.shot()
                matches = [p for p, art in _member_cards(current)
                           if max(abs(a - b) for a, b in zip(point, p)) <= 5 and _same_portrait(art, patch)]
                if not self.member_list(current) or len(matches) != 1:
                    realignments += 1
                    if realignments > 3:
                        raise RuntimeError("成员位置在两次截图间变化，停止打开卡片")
                    # The unread filter can remove the card that just received a reward.
                    image = self.wait(self.member_list, "成员列表重新排列后未恢复")
                    break
                realignments = 0
                self.tap(matches[0])
                result = self._inspect(memory, mode, unlock)
                totals[result] += 1
                seen.append(patch)
                image = self.wait(self.member_list, "成员列表未恢复")
                if len(seen) >= limit:
                    return totals, False
                break
            else:
                before = _scroll_extent(image, cards)
                if before is None or not cards:
                    raise RuntimeError("成员列表未确认为空或到末端")
                if before[1] >= 662:
                    fresh = self.wait(self.member_list, "成员列表末端未确认")
                    fresh_cards = _member_cards(fresh)
                    if (_scroll_extent(fresh, fresh_cards) == before and fresh_cards
                            and all(any(_same_portrait(art, previous) for previous in seen) for _, art in fresh_cards)
                            and _light(_unaccounted_panel(fresh, fresh_cards)[428:])):
                        return totals, True
                    raise RuntimeError("成员列表末端仍有未确认的卡片")
                self.move("MemberStoryListScroll", 1104, 574, 351)
                image = self.wait(self.member_list, "滚动后的成员一览未确认")
                after_cards = _member_cards(image)
                after = _scroll_extent(image, after_cards)
                if (after is None or after[0] <= before[0]
                        or not any(_same_portrait(art, old_art) for _, art in after_cards for _, old_art in cards)):
                    raise RuntimeError("成员列表滚动未确认，停止本轮检查")
        raise RuntimeError("成员扫描保护上限已到，结果可能不完整")

    def run(self, mode, stories, memories, unlock, limit, stars):
        self.enter()
        try:
            for memory, enabled in enumerate((stories, memories)):
                if enabled:
                    self._filter(stars, memory + 1)
                    total, complete = self._scan(memory, mode, unlock, limit)
                    logger.info("%s%s，已检查 %d 张，已领 %d，未读 %d，锁定 %d，已读 %d，未识别 %d",
                                STORY_NAMES[memory], "检查完成" if complete else "达到本轮上限",
                                total.total(), total["reward"], total["unread"], total["locked"],
                                total["read"], total["unknown"])
        except RuntimeError:
            if not self.context.tasker.stopping:
                try:
                    self.restore()
                except RuntimeError as restore_error:
                    logger.warning("恢复成员筛选未完成：%s", restore_error)
            raise
        self.restore()
        self.tap(BACK)
        self.wait(lambda image: self.hit("MemberStoryBandHome", image), "未返回乐队主页")
        self.tap(BACK)
        self.wait(lambda image: self.hit("StartupHomeReady", image), "未返回游戏主页")


class MemberStories(CustomAction):
    def run(self, context, argv):
        try:
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            mode = options.get("mode", "preview")
            stories, memories, unlock = (options.get(key, default) for key, default in (
                ("stories", True), ("memories", True), ("unlock", False),
            ))
            limit = options.get("max_cards", 20)
            if type(limit) is str and re.fullmatch(r"[1-9][0-9]?", limit):
                limit = int(limit)
            stars = tuple((context.get_node_data(f"MemberStoryStar{i}") or {}).get("attach", {}).get("enabled", i <= 3)
                          for i in range(1, 6))
            if (mode not in ("preview", "read") or any(type(value) is not bool for value in (stories, memories, unlock, *stars))
                    or type(limit) is not int or not 1 <= limit <= 50):
                raise RuntimeError("成员小故事设置无效")
            if (stories or memories) and any(stars):
                _MemberStoryFlow(context).run(mode, stories, memories, unlock, limit, stars)
            else:
                logger.info("成员小故事未选择星级或剧情类型")
            return self.RunResult(success=True)
        except (RuntimeError, ValueError) as error:
            logger.warning("成员小故事已停止：%s", error)
            return self.RunResult(success=False)

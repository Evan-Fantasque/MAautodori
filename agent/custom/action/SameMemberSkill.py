"""Preview skill experience from explicitly marked lounge member cards."""

import logging
import re
import time
import unicodedata

import numpy as np
from maa.custom_action import CustomAction

from ..utils.MaaUI import capture, click, recognize
from .MemberStories import CARD_X, _light, _pink, _same_portrait


logger = logging.getLogger(__name__)
FILTER_BOX = (294, 130)
MATERIAL_COLUMNS = (715, 841, 968, 1094)
MATERIAL_ROWS = (274, 400, 527)
LOUNGE_WARNING = "已选择的休息室成员将会消失。确定进行技能练习吗?"


def _normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _skill_level(text):
    value = re.fullmatch(r"(?:Lv\.?)?([1-5])/5", _normalized(text), re.I)
    return int(value[1]) if value else None


def _checkbox(image, x, y):
    area = image[y - 7:y + 8, x - 7:x + 8]
    if area.shape != (15, 15, 3):
        return None
    if _pink(area).mean() > 0.30:
        return True
    gray = (area.min(axis=2) > 120) & (area.max(axis=2) < 225) & (np.ptp(area, axis=2) < 15)
    return False if gray.mean() > 0.60 else None


def _material_slots(hits):
    # Fixed lounge geometry observed in MaaBanG v0.7.15's MIT-licensed skill fixtures.
    slots = set()
    for hit in hits:
        if _normalized(hit.text) != "相同成员加成":
            continue
        x, y, width, height = hit.box
        cx, cy = x + width // 2, y + height // 2
        column = min(MATERIAL_COLUMNS, key=lambda value: abs(value - cx))
        row = min(MATERIAL_ROWS[:2], key=lambda value: abs(value - cy - 62))
        if abs(column - cx) <= 12 and abs(row - cy - 62) <= 8:
            slots.add((column, row))
    return slots


def _selected_cards(image):
    return {
        (x, y) for x in MATERIAL_COLUMNS for y in MATERIAL_ROWS
        if _checkbox(image, x - 34, y - 33) is True
    }


def _target_cards(image):
    cards = []
    for y in (259, 382, 505):
        for x in CARD_X:
            portrait = image[y - 32:y + 34, x - 38:x + 39]
            top_edge = image[y - 51:y - 47, x - 23:x + 24]
            bottom_edge = image[y + 48:y + 52, x - 23:x + 24]
            if (np.ptp(top_edge, axis=2).mean() > 40
                    and np.ptp(bottom_edge, axis=2).mean() > 40
                    and np.std(portrait, axis=(0, 1)).max() > 24):
                cards.append(((x, y), portrait.copy()))
    return cards


class _SameMemberSkillFlow:
    def __init__(self, context):
        self.context = context
        self.restore_filter = False
        self.submitted = False

    def shot(self):
        image = capture(self.context)
        if image.shape != (720, 1280, 3):
            raise RuntimeError("技能练习需要 1280×720 的标准游戏画面")
        return image

    def tap(self, target):
        if not click(self.context, target):
            raise RuntimeError("技能练习点击失败")
        time.sleep(0.35)

    def hit(self, node, image):
        return recognize(self.context, node, image)

    def _hits(self, node, image, roi=None):
        override = {node: {"roi": roi}} if roi else None
        result = self.context.run_recognition(node, image, override)
        return result.filtered_results if result and result.hit else ()

    def _unique(self, node, image):
        hits = self._hits(node, image)
        return hits[0] if len(hits) == 1 else None

    def stable(self, check, message, timeout=8):
        deadline = time.monotonic() + timeout
        previous = None
        while time.monotonic() < deadline:
            image = self.shot()
            value = check(image)
            if value is not None and value == previous:
                return image, value
            previous = value
            time.sleep(0.25)
        raise RuntimeError(message)

    def _page(self, image):
        return (_light(image[51:76, 280:306])
                and bool(self.hit("SameMemberSkillPage", image)))

    def _lounge(self, image):
        return (self._page(image) and _light(image[130:136, 680:720])
                and _pink(image[125:132, 768:826]).mean() > 0.75)

    def _list(self, image):
        return (_light(image[51:75, 280:306]) and _pink(image[464:523, 13:44]).mean() > 0.85
                and bool(self.hit("SameMemberSkillListFilter", image)))

    def _select_target(self, mode, wanted):
        image = self.shot()
        if self._lounge(image):
            return image
        if self._page(image):
            raise RuntimeError("当前停在技能练习券，请先切换到休息室")
        if mode == "apply" and not wanted:
            raise RuntimeError("请指定卡面名和角色名，或在休息室打开目标卡面后执行")
        if self.hit("StartupHomeReady", image):
            band = self.hit("MemberStoryBandEntry", image)
            if not band:
                raise RuntimeError("未定位主页的乐队入口")
            self.tap(band.box)
            image, _ = self.stable(lambda frame: True if self.hit("MemberStoryBandHome", frame) else None,
                                   "未确认进入乐队主页")
        if self.hit("MemberStoryBandHome", image) and _light(image[51:75, 280:306]):
            training = self.hit("MemberStoryTrainingEntry", image)
            if not training:
                raise RuntimeError("未定位培养入口")
            self.tap(training.box)
            image, _ = self.stable(lambda frame: True if self.hit("MemberStoryTraining", frame) else None,
                                   "未确认进入培养页面")
        if not self._list(image):
            tab = self.hit("SameMemberSkillTab", image)
            if not self.hit("MemberStoryTraining", image) or not _light(image[51:75, 280:306]) or not tab:
                raise RuntimeError("请从游戏主页或技能练习页面启动")
            self.tap(tab.box)
            image, _ = self.stable(lambda frame: True if self._list(frame) else None, "未确认技能练习已选中")

        checked = _checkbox(image, *FILTER_BOX)
        # Preserve the other user filters and restore this checkbox after the run.
        if checked is None:
            raise RuntimeError("同名成员筛选复选框状态无法确认")
        self.restore_filter = not checked
        if not checked:
            self.tap(FILTER_BOX)
        image, _ = self.stable(lambda frame: True if self._list(frame) and _checkbox(frame, *FILTER_BOX) is True else None,
                               "未确认同名成员筛选")
        cards = _target_cards(image)
        if not cards:
            if self.hit("SameMemberSkillEmptyList", image):
                self._restore_target_filter()
                logger.info("当前筛选范围没有可以进行技能练习的成员")
                return None
            raise RuntimeError("当前列表没有可稳定定位的完整目标卡")
        point, portrait = cards[0]
        image = self.shot()
        matches = [position for position, art in _target_cards(image) if _same_portrait(art, portrait)]
        if not self._list(image) or _checkbox(image, *FILTER_BOX) is not True or matches != [point]:
            raise RuntimeError("目标卡或技能练习列表发生变化")
        self.tap(matches[0])
        image, _ = self.stable(lambda frame: True if self._lounge(frame) else None,
                               "未确认目标成员的技能练习休息室")
        return image

    def _identity(self, image, roi=(292, 159, 288, 70)):
        hits = self._hits("SameMemberSkillText", image, list(roi))
        if len(hits) < 2:
            return None
        ordered = sorted(hits, key=lambda hit: (hit.box[1], hit.box[0]))
        return "".join(_normalized(hit.text) for hit in ordered[:-1]) + "/" + _normalized(ordered[-1].text)

    def _preview(self, image):
        if not self._lounge(image):
            return None
        current = self._unique("SameMemberSkillCurrent", image)
        amount = self._unique("SameMemberSkillExp", image)
        preview = sorted(self._hits("SameMemberSkillProposed", image), key=lambda hit: hit.box[0])
        level = _skill_level(current.text) if current else None
        proposed = _skill_level("".join(hit.text for hit in preview))
        arrow = _pink(image[428:458, 345:367]).mean() > 0.10
        if not level or not amount or arrow != (proposed is not None) or (proposed and proposed < level):
            return None
        return level, proposed or level, int(_normalized(amount.text))

    def _lounge_top(self, image):
        strip = image[186:575, 1162:1168]
        rows = np.flatnonzero((strip.max(axis=2) < 150).mean(axis=1) > 0.5)
        # A full-height/at-top thumb has its upper end within the grid's first pixels.
        return bool(len(rows) >= 6 and rows[0] <= 5)

    def _slots(self, image):
        return _material_slots(hit for x in MATERIAL_COLUMNS
                               for hit in self._hits("SameMemberSkillBonus", image, [x - 59, 188, 118, 254]))

    def _selection(self, image, identity, points):
        value = self._preview(image)
        if (value is None or not self._lounge_top(image) or self._identity(image) != identity
                or _selected_cards(image) != points):
            return None
        return value if not points or points <= self._slots(image) else None

    def _confirm_buttons(self, image):
        if (self._lounge(image) or not self.hit("SameMemberSkillConfirmTitle", image)
                or not _light(image[255:283, 427:840])):
            return None
        body = sorted(self._hits("SameMemberSkillConfirmBody", image), key=lambda hit: (hit.box[1], hit.box[0]))
        if _normalized("".join(hit.text for hit in body)) != LOUNGE_WARNING:
            return None
        cancel = self._unique("SameMemberSkillCancel", image)
        submit = self._unique("SameMemberSkillCommit", image)
        return (tuple(cancel.box), tuple(submit.box)) if cancel and submit else None

    def _restore_target_filter(self):
        if self.restore_filter:
            image = self.shot()
            if self._lounge(image):
                self.tap((53, 51))
                image, _ = self.stable(lambda frame: True if self._list(frame) else None,
                                       "未返回技能练习目标列表")
            if not self._list(image):
                raise RuntimeError("技能练习列表未确认")
            checked = _checkbox(image, *FILTER_BOX)
            if checked is None:
                raise RuntimeError("技能筛选状态未确认")
            if checked:
                self.tap(FILTER_BOX)
                self.stable(lambda frame: True if self._list(frame) and _checkbox(frame, *FILTER_BOX) is False else None,
                            "未确认恢复同名成员筛选")
            self.restore_filter = False

    def run(self, mode, limit, wanted):
        try:
            self._run(mode, limit, wanted)
        except RuntimeError:
            if self.restore_filter and not self.submitted and not self.context.tasker.stopping:
                try:
                    image = self.shot()
                    preview = self._preview(image)
                    if self._list(image) or (preview and preview[2] == 0 and not _selected_cards(image)):
                        self._restore_target_filter()
                except RuntimeError as error:
                    logger.warning("恢复技能练习筛选未完成：%s", error)
            raise

    def _run(self, mode, limit, wanted):
        image = self._select_target(mode, wanted)
        if image is None:
            return
        identity = self._identity(image)
        if not identity:
            raise RuntimeError("未确认技能练习卡面名称和角色名")
        if wanted and wanted != identity:
            raise RuntimeError(f"当前卡面为「{identity}」，请在技能练习休息室打开指定目标")
        value = self._preview(image)
        if not value or value[2] or _selected_cards(image):
            raise RuntimeError("当前休息室练习经验或已有素材选择无法确认")
        if value[0] == 5:
            logger.info("「%s」的技能已满级", identity)
            self._restore_target_filter()
            return
        if not self._lounge_top(image):
            raise RuntimeError("请将休息室素材列表移回顶部")

        selected = set()
        for _ in range(limit):
            candidates = self._slots(image) - selected
            if not candidates or value[1] == 5:
                break
            point = min(candidates, key=lambda point: (point[1], point[0]))
            x, y = point
            image = self.shot()
            if (self._selection(image, identity, selected) != value
                    or point not in self._slots(image)
                    or _checkbox(image, x - 34, y - 33) is not False):
                raise RuntimeError("素材不是稳定可见的同名未选中成员卡")
            self.tap(point)
            pending = selected | {point}
            previous = value

            def increased(frame):
                current = self._selection(frame, identity, pending)
                if current and current[0] == previous[0] and current[1] >= previous[1] and current[2] > previous[2]:
                    return current
                return None

            image, value = self.stable(increased, "素材勾选或经验增长未确认")
            selected = pending

        if not selected:
            logger.info("「%s」Lv.%d，休息室顶部没有已确认的完整同名素材卡", identity, value[0])
            self._restore_target_filter()
            return
        image, checked = self.stable(lambda frame: self._selection(frame, identity, selected),
                                     "提交前无法复核同名素材和技能经验")
        button = self._unique("SameMemberSkillOpenConfirm", image)
        if checked != value or not button or _pink(image[627:663, 977:1010]).mean() < 0.75:
            raise RuntimeError("提交前技能预览或确认按钮未确认")
        logger.info("「%s」预计消耗 %d 张同名休息室成员卡，Lv.%d → Lv.%d，经验 +%d",
                    identity, len(selected), *value)
        self.tap(button.box)
        _, (cancel, submit) = self.stable(self._confirm_buttons, "未确认休息室成员消耗弹窗")

        if mode == "preview":
            self.tap(cancel)
            image, _ = self.stable(lambda frame: True if self._lounge(frame) else None,
                                   "预览弹窗取消未确认")
            if self._selection(image, identity, selected) == value:
                reset = self._unique("SameMemberSkillReset", image)
                if not reset:
                    raise RuntimeError("未定位技能经验重置按钮")
                self.tap(reset.box)
            self.stable(lambda frame: True if self._selection(frame, identity, set()) == (value[0], value[0], 0) else None,
                        "预览结束后素材选择未清除")
            logger.info("已取消确认并清除预览选择")
        else:
            logger.info("提交一次休息室同名成员技能练习，卡面「%s」，%d 张", identity, len(selected))
            self.submitted = True
            self.tap(submit)

            def result_button(frame):
                if (self._lounge(frame) or not self.hit("SameMemberSkillResult", frame)
                        or self._identity(frame, (412, 93, 285, 72)) != identity):
                    return None
                result = self._unique("SameMemberSkillResultOK", frame)
                return tuple(result.box) if result else None

            _, button = self.stable(result_button, "技能练习结果未确认，保留当前界面", timeout=35)
            self.tap(button)
            self.stable(lambda frame: True if self._selection(frame, identity, set()) == (value[1], value[1], 0) else None,
                        "练习结果与预览等级不一致或未返回同一成员")
            logger.info("技能练习成功，已通过结果页及练习后的技能等级复核")
        self._restore_target_filter()


class SameMemberSkill(CustomAction):
    def run(self, context, argv):
        try:
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            mode, limit, wanted = options.get("mode", "preview"), options.get("max_cards", 1), options.get("target", "")
            if type(limit) is str and limit in ("1", "2", "3"):
                limit = int(limit)
            if mode not in ("preview", "apply") or type(limit) is not int or not 1 <= limit <= 3 or not isinstance(wanted, str):
                raise RuntimeError("同名成员技能练习选项无效")
            wanted = _normalized(wanted)
            if wanted and not re.fullmatch(r"[^/]+/[^/]+", wanted):
                raise RuntimeError("目标须写为「卡面名 / 角色名」")
            _SameMemberSkillFlow(context).run(mode, limit, wanted)
            return self.RunResult(success=True)
        except (RuntimeError, ValueError) as error:
            logger.warning("同名成员技能练习停止：%s", error)
            return self.RunResult(success=False)

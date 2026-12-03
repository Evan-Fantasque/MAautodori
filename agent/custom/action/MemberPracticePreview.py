"""Preview level practice for the manually selected member, then reset it."""

import logging
import re
import time
import unicodedata

from maa.custom_action import CustomAction

from ..utils.MaaUI import capture, click, recognize


logger = logging.getLogger(__name__)


def _normalize(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))


def _parse_level(value):
    match = re.fullmatch(r"(?:Lv\.?)?(\d+)[/](\d+)", _normalize(value), re.I)
    if not match:
        return None
    current, cap = map(int, match.groups())
    return (current, cap) if 1 <= current <= cap <= 100 else None


def _parse_count(values, *, optional_prefix=False):
    matches = []
    for value in values:
        value = _normalize(value).replace(",", "")
        pattern = r"[x×]?([0-9]+)" if optional_prefix else r"([0-9]+)"
        match = re.fullmatch(pattern, value, re.I)
        if match:
            matches.append(int(match[1]))
    return matches[0] if len(matches) == 1 else None


class _PracticePreviewFlow:
    def __init__(self, context):
        self.context = context

    def shot(self):
        image = capture(self.context)
        if image.shape != (720, 1280, 3):
            raise RuntimeError("成员练习预览需要 1280×720 的标准游戏画面")
        return image

    def hit(self, node, image):
        return recognize(self.context, node, image)

    def texts(self, image, roi):
        result = self.context.run_recognition("MemberPracticePreviewText", image, {
            "MemberPracticePreviewText": {"roi": list(roi)},
        })
        return [item.text for item in result.all_results] if result and result.hit else []

    def page(self, image):
        return bool(self.hit("MemberPracticePreviewPage", image))

    def identity(self, image):
        hits = self.context.run_recognition("MemberPracticePreviewIdentity", image)
        if not hits or not hits.hit:
            return None
        values = []
        for item in hits.all_results:
            value = _normalize(item.text)
            if value and value not in values:
                values.append(value)
        return " / ".join(values) if len(values) == 2 else None

    def current_level(self, image):
        result = self.hit("MemberPracticePreviewCurrentLevel", image)
        return _parse_level(result.text) if result else None

    def proposed_level(self, image):
        result = self.hit("MemberPracticePreviewProposedLevel", image)
        return _parse_level(result.text) if result else None

    def selected_exp(self, image):
        result = self.hit("MemberPracticePreviewSelectedExp", image)
        if not result:
            return None
        return _parse_count((result.text,))

    def exp_status(self, image):
        values = [_normalize(value) for value in self.texts(image, (452, 507, 150, 42))]
        if "MAX" in values:
            return "MAX"
        remainder = _parse_count(values)
        if remainder is not None and "剩余" in values:
            return f"剩余 {remainder}"
        return None

    def ticket_inventory(self, image):
        rows = (
            ("MemberPracticePreviewTicketSingle", (700, 218, 78, 40)),
            ("MemberPracticePreviewTicketDouble", (700, 375, 78, 40)),
            ("MemberPracticePreviewTicketTriple", (715, 541, 54, 25)),
        )
        inventory = []
        for node, roi in rows:
            if not self.hit(node, image):
                return None
            count = _parse_count(self.texts(image, roi), optional_prefix=True)
            if count is None:
                return None
            inventory.append(count)
        return tuple(inventory)

    def visible_selection(self, image):
        rows = ((901, 196, 75, 62), (901, 353, 75, 62), (901, 510, 75, 62))
        values = []
        for roi in rows:
            count = _parse_count(self.texts(image, roi))
            if count is None:
                return None
            values.append(count)
        return tuple(values)

    def snapshot(self, image):
        if not self.page(image):
            return None
        identity = self.identity(image)
        current = self.current_level(image)
        exp = self.selected_exp(image)
        exp_status = self.exp_status(image)
        inventory = self.ticket_inventory(image)
        visible_selection = self.visible_selection(image)
        if not identity or not current or exp is None or not exp_status or inventory is None or visible_selection is None:
            return None
        return {
            "identity": identity,
            "current": current,
            "proposed": self.proposed_level(image),
            "exp": exp,
            "exp_status": exp_status,
            "inventory": inventory,
            "visible_selection": visible_selection,
        }

    def wait_stable(self, predicate, message, timeout=8):
        deadline = time.monotonic() + timeout
        previous = None
        while time.monotonic() < deadline:
            image = self.shot()
            value = predicate(image)
            if value is not None and value == previous:
                return image, value
            previous = value
            time.sleep(0.25)
        raise RuntimeError(message)

    def tap(self, target):
        if not click(self.context, target):
            raise RuntimeError("练习页面点击失败")
        time.sleep(0.35)

    def _reset(self, identity, baseline):
        image = self.shot()
        if not self.page(image) or self.identity(image) != identity:
            raise RuntimeError("预览后成员或练习页面变化，未执行重置")
        reset = self.hit("MemberPracticePreviewReset", image)
        if not reset:
            raise RuntimeError("未确认练习页面的重置按钮")
        self.tap(reset.box)

        def reset_complete(frame):
            state = self.snapshot(frame)
            if not state or state["identity"] != identity:
                return None
            if (state["current"] != baseline["current"] or state["exp"] != 0
                    or state["exp_status"] != baseline["exp_status"]
                    or state["inventory"] != baseline["inventory"]
                    or state["visible_selection"] != (0, 0, 0)
                    or state["proposed"] not in (None, state["current"])):
                return None
            return state

        self.wait_stable(reset_complete, "重置后未确认经验归零或可见练习券数量恢复")

    def run(self):
        image, baseline = self.wait_stable(
            self.snapshot,
            "请手动打开目标成员的练习页面，并保持页面稳定",
        )
        identity = baseline["identity"]
        if baseline["exp"] != 0 or baseline["visible_selection"] != (0, 0, 0):
            raise RuntimeError("练习页面已有经验或可见券选择，未覆盖现有选择")
        current, cap = baseline["current"]
        if current >= cap:
            logger.info("「%s」已达到等级上限 Lv.%d/%d，无需预览练习", identity, current, cap)
            return
        if baseline["proposed"] not in (None, baseline["current"]):
            raise RuntimeError("练习页面已有等级预览，未覆盖现有选择")

        image = self.shot()
        latest = self.snapshot(image)
        if latest != baseline:
            raise RuntimeError("推荐前成员、经验或练习券信息发生变化")
        recommend = self.hit("MemberPracticePreviewRecommend", image)
        if not recommend:
            raise RuntimeError("未定位练习页面的推荐按钮")

        try:
            self.tap(recommend.box)

            def recommendation(frame):
                state = self.snapshot(frame)
                if (not state or state["identity"] != identity
                        or state["current"] != baseline["current"]
                        or state["inventory"] != baseline["inventory"]
                        or state["exp"] <= 0 or not state["proposed"]):
                    return None
                after, after_cap = state["proposed"]
                if after_cap != cap or after < current:
                    return None
                return state

            _, preview = self.wait_stable(recommendation, "推荐后未读到稳定的练习等级与经验预览")
        finally:
            if not self.context.tasker.stopping:
                self._reset(identity, baseline)

        after, _ = preview["proposed"]
        logger.info(
            "练习预览「%s」：初始 EXP 0，Lv.%d→%d（上限 %d），所选经验 %d；可见库存：单张 %d、双连张 %d、三连张 %d。已按“重置”清除预览选择。",
            identity, current, after, cap, preview["exp"], *preview["inventory"],
        )


class MemberPracticePreview(CustomAction):
    def run(self, context, argv):
        try:
            _PracticePreviewFlow(context).run()
            return self.RunResult(success=True)
        except (RuntimeError, ValueError) as error:
            logger.warning("成员练习预览停止：%s", error)
            return self.RunResult(success=False)

import logging
import re
import time
from typing import NamedTuple

import cv2
import numpy as np
from maa.custom_action import CustomAction

from ..utils.MaaUI import capture, click, reached, recognize


logger = logging.getLogger(__name__)


def _page_clear(context, node, image):
    if not recognize(context, node, image):
        return False
    # A dimmed page indicates an overlay, whose content must be identified separately.
    sample = image[55:67, 290:380]
    return sample.size and np.median(sample) > 230


def _results(context, node, image):
    result = context.run_recognition(node, image)
    return result.all_results if result and result.hit else []


def _move(context, node):
    result = context.run_action(node)
    if not result or not result.success:
        raise RuntimeError("任务分类列表无法滚动")


def _claim_button_enabled(image, hit):
    x, y, _, height = hit.box
    sample = image[y + 2:y + height - 2, max(0, x - 25):x - 7]
    if not sample.size:
        raise RuntimeError("无法判断领取按钮状态")
    return np.median(sample) > 220


def _finish_claim(context, page):
    deadline = time.monotonic() + 20
    confirmed = False
    dismissals = 0
    while time.monotonic() < deadline:
        image = capture(context)
        receipt = recognize(context, "RewardReceipt", image)
        if receipt:
            button = recognize(context, "RewardReceiptOK", image)
            if not button or dismissals >= 3 or not click(context, button.box):
                raise RuntimeError("已领取弹窗无法关闭")
            confirmed = True
            dismissals += 1
            time.sleep(0.6)
            continue
        if confirmed and _page_clear(context, page, image):
            return
        time.sleep(0.3)
    raise RuntimeError("领取结果未确认，已停止并保留当前页面")


def _open_page(context, page, entry):
    image = capture(context)
    if _page_clear(context, page, image):
        return
    if not recognize(context, "StartupHomeReady", image):
        if not reached(context, "start_app", "StartupHomeReady"):
            raise RuntimeError("无法回到游戏主页")
    if not reached(context, entry, page, reset_hits=(entry,)):
        raise RuntimeError("无法进入奖励页面")


def _return_home(context, page):
    if not _page_clear(context, page, capture(context)):
        raise RuntimeError("奖励页面有未识别的窗口")
    if not reached(context, "RewardBackHome", "StartupHomeReady", reset_hits=("RewardBackHome",)):
        raise RuntimeError("无法从奖励页面返回主页")


def _claim_gifts(context):
    page = "RewardGiftPage"
    _open_page(context, page, "RewardGiftEntry")
    image = capture(context)
    if not _page_clear(context, page, image):
        raise RuntimeError("礼物列表尚未就绪")
    # The active tab is white; explicitly select the unclaimed list if needed.
    if np.median(image[120:150, 120:180]) < 230:
        tab = recognize(context, "RewardGiftUnclaimed", image)
        if not tab or not click(context, tab.box):
            raise RuntimeError("无法选择未领取礼物")
        time.sleep(0.6)
    for _ in range(100):
        image = capture(context)
        if not _page_clear(context, page, image) or np.median(image[120:150, 120:180]) < 230:
            raise RuntimeError("礼物列表出现未识别窗口")
        if recognize(context, "RewardGiftEmpty", image):
            _return_home(context, page)
            return
        button = recognize(context, "RewardGiftClaim", image)
        if not button or not _claim_button_enabled(image, button):
            raise RuntimeError("无法确认可用的一键领取按钮")
        if not click(context, button.box):
            raise RuntimeError("礼物一键领取失败")
        _finish_claim(context, page)
        logger.info("礼物领取结果已确认")
    raise RuntimeError("礼物领取次数超过上限")


class MissionTab(NamedTuple):
    name: str
    point: tuple[int, int]
    selected: bool
    badge: bool | None


def _mission_badge(image, top):
    # The count overlays the upper right of each card, inside the selected pink border.
    badge = image[top + 1:top + 41, 234:273]
    blue, green, red = np.moveaxis(badge, 2, 0)
    pink = ((red >= 235) & (green <= 108) & (blue >= 78) & (blue <= 170)).astype(np.uint8)
    _, _, components, _ = cv2.connectedComponentsWithStats(pink)
    if any(24 <= w <= 35 and 24 <= h <= 35 and area >= 450 for _, _, w, h, area in components[1:]):
        return True
    # A white badge area is reliable; other markers such as NEW require inspection.
    center = badge[7:31, 7:31]
    if np.mean(center.min(axis=2) > 230) > 0.98:
        return False
    return None


def _mission_tabs(context, image):
    strip = image[90:710, 60:72]
    white = (strip.min(axis=2) > 235).mean(axis=1) > 0.8
    changes = np.flatnonzero(np.diff(np.r_[False, white, False]))
    hits = _results(context, "RewardMissionTabs", image)
    tabs = []
    for first, last in zip(changes[::2], changes[1::2]):
        top, bottom = int(first + 90), int(last + 90)
        if not 100 < top < bottom < 710 or not 65 <= bottom - top <= 100:
            continue
        words = sorted((hit for hit in hits if hit.text.strip() and top <= hit.box[1]
                        and hit.box[1] + hit.box[3] <= bottom), key=lambda hit: (hit.box[1], hit.box[0]))
        name = "".join(hit.text.strip() for hit in words)
        if not name:
            raise RuntimeError("无法识别任务分类名称")
        border = image[max(90, top - 7):min(710, bottom + 7), 20:30].astype(np.int16)
        blue, green, red = np.moveaxis(border, 2, 0)
        selected = np.mean((red > 200) & (green < 100) & (blue > 70)) > 0.25
        tabs.append(MissionTab(name, (150, (top + bottom) // 2), selected, _mission_badge(image, top)))
    if not tabs or len({tab.name for tab in tabs}) != len(tabs):
        raise RuntimeError("任务分类未能唯一识别")
    return tabs


def _mission_page(context, image):
    number = recognize(context, "RewardMissionPageNumber", image)
    if not number:
        for start in (900, 950):
            arrow = image[114:155, start:start + 36].astype(np.int16)
            blue, green, red = np.moveaxis(arrow, 2, 0)
            if np.mean((red > 200) & (green < 130) & (blue > 60)) > 0.03:
                raise RuntimeError("发现任务分页按钮，但无法读取页码")
        return None
    match = re.fullmatch(r"([0-9]+)\s*/\s*([0-9]+)", number.text.strip())
    if not match:
        raise RuntimeError("无法读取任务页码")
    current, total = map(int, match.groups())
    if not 1 <= current <= total <= 100:
        raise RuntimeError("任务页码无效")
    return current, total


def _turn_page(context, page, direction):
    current, total = page
    wanted = current + direction
    if wanted < 1 or wanted > total or not click(context, (955 if direction > 0 else 898, 142)):
        raise RuntimeError("任务翻页失败")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        image = capture(context)
        if _page_clear(context, "RewardMissionPage", image) and _mission_page(context, image) == (wanted, total):
            return wanted, total
        time.sleep(0.2)
    raise RuntimeError("未确认任务页码变化，已停止")


def _claim_mission_page(context):
    for _ in range(100):
        image = capture(context)
        if not _page_clear(context, "RewardMissionPage", image):
            raise RuntimeError("任务页面出现未识别窗口")
        button = recognize(context, "RewardMissionClaim", image)
        if not button:
            if recognize(context, "RewardMissionNoInvitation", image):
                return
            raise RuntimeError("当前分类缺少可识别的领取按钮")
        if not _claim_button_enabled(image, button):
            return
        if not click(context, button.box):
            raise RuntimeError("任务全部领取失败")
        _finish_claim(context, "RewardMissionPage")
        logger.info("任务奖励领取结果已确认")
    raise RuntimeError("任务奖励领取次数超过上限")


def _claim_mission_category(context):
    image = capture(context)
    if not _page_clear(context, "RewardMissionPage", image):
        raise RuntimeError("任务页面尚未就绪")
    if recognize(context, "RewardMissionNoInvitation", image):
        logger.info("邀请任务尚未建立关系，跳过当前分类")
        return
    page = _mission_page(context, image)
    while page and page[0] > 1:
        page = _turn_page(context, page, -1)
    for _ in range(100):
        _claim_mission_page(context)
        image = capture(context)
        if not _page_clear(context, "RewardMissionPage", image):
            raise RuntimeError("任务页面出现未识别窗口")
        actual = _mission_page(context, image)
        if actual != page:
            page = actual
            continue
        if page is None or page[0] == page[1]:
            return
        page = _turn_page(context, page, 1)
    raise RuntimeError("任务分页遍历超过上限")


def _select_mission_tab(context, pending, tabs):
    page = "RewardMissionPage"
    original = next((tab.name for tab in tabs if tab.selected), None)
    target = pending
    for _ in range(3):
        if not click(context, target.point):
            raise RuntimeError(f"无法选择任务分类 {pending.name}")
        deadline = time.monotonic() + 3
        active = None
        while time.monotonic() < deadline:
            time.sleep(0.25)
            image = capture(context)
            if not _page_clear(context, page, image):
                active = None
                continue
            try:
                tabs = _mission_tabs(context, image)
            except RuntimeError:
                active = None
                continue
            active = next((tab.name for tab in tabs if tab.selected), None)
            if active == pending.name:
                return
            if active and active != original:
                raise RuntimeError(f"切换到了非预期的任务分类 {active}")
        target = next((tab for tab in tabs if tab.name == pending.name), None)
        if not target or not active or active != original:
            break
    raise RuntimeError(f"无法确认已选择任务分类 {pending.name}")


def _claim_missions(context, complete):
    page = "RewardMissionPage"
    _open_page(context, page, "RewardMissionEntry")
    for _ in range(20):
        before = capture(context)
        if not _page_clear(context, page, before):
            raise RuntimeError("任务页面尚未就绪")
        _move(context, "RewardTabsUp")
        after = capture(context)
        if cv2.absdiff(before[100:710, 35:235], after[100:710, 35:235]).mean() < 1:
            break
    else:
        raise RuntimeError("无法回到任务分类顶部")

    visited = set()
    without_badge = set()
    for _ in range(100):
        image = capture(context)
        if not _page_clear(context, page, image):
            raise RuntimeError("任务页面出现未识别窗口")
        tabs = _mission_tabs(context, image)
        candidates = []
        for tab in tabs:
            if tab.name in visited:
                continue
            if not complete and tab.badge is False:
                button = recognize(context, "RewardMissionClaim", image) if tab.selected else None
                if not button or not _claim_button_enabled(image, button):
                    without_badge.add(tab.name)
                    continue
            candidates.append(tab)
        pending = min(candidates, key=lambda tab: tab.badge is not True, default=None)
        if pending:
            if not pending.selected:
                _select_mission_tab(context, pending, tabs)
            logger.info("检查任务分类 %s", pending.name)
            _claim_mission_category(context)
            visited.add(pending.name)
            continue
        before = image[100:710, 35:235].copy()
        _move(context, "RewardTabsDown")
        image = capture(context)
        if not _page_clear(context, page, image):
            raise RuntimeError("任务分类滚动后出现未识别窗口")
        if cv2.absdiff(before, image[100:710, 35:235]).mean() < 1:
            logger.info("已检查 %d 类任务，跳过 %d 个无标记分类", len(visited), len(without_badge - visited))
            _return_home(context, page)
            return
    raise RuntimeError("任务分类遍历超过上限")


class ClaimRewards(CustomAction):
    def run(self, context, argv):
        try:
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            kind = options.get("kind", "gifts")
            if kind == "gifts":
                _claim_gifts(context)
            elif kind == "missions":
                _claim_missions(context, options.get("complete") is True)
            else:
                raise RuntimeError("请选择礼物或任务奖励")
            return self.RunResult(success=True)
        except (RuntimeError, OSError, ValueError):
            logger.exception("奖励领取停止")
            return self.RunResult(success=False)

"""Preview one default costume, with a guarded one-item unlock path."""

import logging
import re
import time
import unicodedata

import numpy as np
from maa.custom_action import CustomAction

from ..utils.MaaUI import capture, click, recognize


logger = logging.getLogger(__name__)
CHARACTER_X = (460, 622, 783, 945, 1106)
OUTFIT_X = (717, 863, 1010, 1155)
OUTFIT_Y = (297, 443)
DEFAULT_COLORS = {"默认配色", "默认服装"}


def _normalize(value):
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).replace("戶", "户")
    # The CN OCR reads the music glyph immediately before a costume's role as 》.
    return re.sub(r"[♪♫♩》](?=\()", "", text)


def _options(data):
    options = (data or {}).get("attach") or {}
    character, costume = options.get("character"), options.get("costume")
    if (not isinstance(character, str) or not 1 <= len(_normalize(character)) <= 40
            or not isinstance(costume, str) or len(_normalize(costume)) > 60):
        raise ValueError("请指定单个角色，预览时服装名称可留空")
    allow = options.get("allow_unlock", False)
    kits, coins = options.get("max_kits", 0), options.get("max_coins", 0)
    if not isinstance(allow, bool):
        raise ValueError("解锁开关必须是布尔值")
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 0 for n in (kits, coins)):
        raise ValueError("消耗上限必须是非负整数")
    if allow and (not _normalize(costume) or not kits or not coins):
        raise ValueError("解锁时必须指定完整服装名称及裁缝套装、金币上限")
    return _normalize(character), _normalize(costume), allow, kits, coins


def _texts(context, image, roi, *, only_rec=False):
    result = context.run_recognition("CostumePreviewText", image, {
        "CostumePreviewText": {"roi": roi, "only_rec": only_rec},
    })
    return [hit for hit in result.filtered_results if hit.text.strip()] if result and result.hit else []


def _slot(context, image, character):
    if not recognize(context, "CostumeSelectCharacter", image):
        return None
    matches = []
    for x in CHARACTER_X:
        hits = _texts(context, image, [x - 65, 538, 130, 35])
        text = _normalize("".join(hit.text for hit in sorted(hits, key=lambda h: h.box[0])))
        if text == character:
            matches.append(x)
    if len(matches) > 1:
        raise RuntimeError("多个角色名称匹配，停止选择")
    return matches[0] if matches else None


def _wait(context, node, timeout=12, *, settled=False):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        image = capture(context)
        if recognize(context, node, image) and (not settled or not recognize(context, "MemberStoryLoading", image)):
            return image
        time.sleep(0.25)
    raise RuntimeError(f"未确认服装页面：{node}")


def _clothing_selected(context, image):
    if not recognize(context, "Costume3DClothingSelected", image):
        return False
    # Both selected tabs have a white background. The text itself can be pink.
    return all(np.mean(image[y:y + 12, x:x + 40].min(axis=2) >= 240) > 0.90
               for x, y in ((673, 123), (697, 181)))


def _locked_slots(context, image):
    for y in OUTFIT_Y:
        for x in OUTFIT_X:
            if recognize(context, "CostumeLockIcon", image, {
                "CostumeLockIcon": {"roi": [x - 45, y - 43, 90, 86]},
            }):
                yield x, y


def _detail(context, image, slot):
    if not _clothing_selected(context, image) or recognize(context, "MemberStoryLoading", image):
        return None
    x, y = slot
    frame = image[y - 72:y - 68, x - 44:x + 44].astype(np.int16)
    blue, green, red = np.moveaxis(frame, 2, 0)
    if np.mean((red >= 190) & (red - green >= 70) & (red - blue >= 35)) < 0.40:
        return None
    name = _normalize("".join(hit.text for hit in _texts(context, image, [756, 539, 435, 43])))
    color = _normalize("".join(hit.text for hit in _texts(context, image, [755, 607, 151, 42])))
    button = recognize(context, "CostumeOpenUnlock", image)
    return (name, tuple(button.box)) if name and color in DEFAULT_COLORS and button else None


def _select_outfit(context, image, costume):
    if not _clothing_selected(context, image):
        raise RuntimeError("无法确认当前选中 3D 服装标签")
    for slot in _locked_slots(context, image):
        if not click(context, slot):
            raise RuntimeError("无法选择锁定服装")
        deadline = time.monotonic() + 8
        previous = None
        while time.monotonic() < deadline:
            detail = _detail(context, capture(context), slot)
            if detail and detail == previous:
                if not costume or detail[0] == costume:
                    return detail
                break
            previous = detail
            time.sleep(0.25)
    raise RuntimeError("首屏没有找到名称与默认配色都匹配的锁定服装")


def _ratio(context, image, roi):
    text = _normalize("".join(hit.text for hit in _texts(context, image, roi, only_rec=True)))
    match = re.fullmatch(r"(\d+)/(\d+)", text)
    if not match:
        raise RuntimeError("无法确认解锁材料数量")
    available, required = map(int, match.groups())
    if required <= 0:
        raise RuntimeError("解锁材料消耗无效")
    return available, required


def _modal(context, image, costume):
    if not recognize(context, "CostumeConfirmTitle", image):
        raise RuntimeError("未确认解锁弹窗")
    if not recognize(context, "CostumeKitIcon", image):
        raise RuntimeError("解锁弹窗不是已识别的裁缝套装类型")
    if not all(np.mean(image[371:496, left:right].min(axis=2) >= 245) > 0.97
               for left, right in ((372, 561), (696, 908))):
        raise RuntimeError("解锁窗口还有其他材料，已停止")
    if not recognize(context, "CostumeCoinCost", image):
        raise RuntimeError("无法确认金币费用")
    kits = _ratio(context, image, [575, 459, 110, 28])
    coins = _ratio(context, image, [701, 526, 227, 36])
    lines = {_normalize(hit.text) for hit in _texts(context, image, [390, 250, 500, 62])}
    if costume not in lines or not DEFAULT_COLORS.intersection(lines):
        raise RuntimeError("解锁窗口中的服装名称或配色不符")
    return kits, coins


def _cancel(context):
    image = capture(context)
    if not recognize(context, "CostumeConfirmTitle", image):
        raise RuntimeError("解锁弹窗已变化，停止并保留画面")
    button = recognize(context, "CostumeCancelUnlock", image)
    if not button or not click(context, button.box):
        raise RuntimeError("无法确认取消解锁")
    _wait_after_modal(context, "CostumeConfirmTitle")


def _wait_after_modal(context, modal, timeout=12):
    deadline = time.monotonic() + timeout
    consecutive = 0
    while time.monotonic() < deadline:
        image = capture(context)
        if not recognize(context, modal, image) and recognize(context, "Costume3DTab", image):
            consecutive += 1
            if consecutive >= 2:
                return
        else:
            consecutive = 0
        time.sleep(0.25)
    raise RuntimeError("未确认弹窗已关闭，停止后续操作")


def _finish_unlock(context):
    image = _wait(context, "CostumeUnlockSuccess", timeout=30)
    button = recognize(context, "CostumeKeepOutfit", image)
    if not button or not click(context, button.box):
        raise RuntimeError("已解锁，但未确认不变更服装")
    _wait_after_modal(context, "CostumeUnlockSuccess")


class CostumeUnlock(CustomAction):
    def run(self, context, argv):
        try:
            character, costume, allow, max_kits, max_coins = _options(context.get_node_data(argv.node_name))
            image = capture(context)
            if recognize(context, "CostumeBandHome", image):
                entry = recognize(context, "CostumeBandEntry", image)
                if not entry or not click(context, entry.box):
                    raise RuntimeError("无法进入演出服装")
                image = _wait(context, "CostumeSelectCharacter")
            if not recognize(context, "CostumeSelectCharacter", image):
                raise RuntimeError("请从乐队主页或演出服装角色选择页开始")
            first = _slot(context, image, character)
            time.sleep(0.25)
            second = _slot(context, capture(context), character)
            if first is None or first != second:
                raise RuntimeError("当前乐队未唯一确认指定角色；请手动选择对应乐队")
            if not click(context, (first, 310)):
                raise RuntimeError("无法选择指定角色")
            image = _wait(context, "Costume3DTab")
            tab = recognize(context, "Costume3DTab", image)
            if not tab or not click(context, tab.box):
                raise RuntimeError("无法选择 3D 服装")
            image = _wait(context, "Costume3DClothingSelected", settled=True)
            selected, button = _select_outfit(context, image, costume)
            if not click(context, button):
                raise RuntimeError("无法打开解锁预览")
            image = _wait(context, "CostumeConfirmTitle")
            try:
                values = _modal(context, image, selected)
                time.sleep(0.25)
                image = capture(context)
                if _modal(context, image, selected) != values:
                    raise RuntimeError("解锁弹窗信息尚未稳定")
                kits, coins = values
                logger.info("服装预览：%s，裁缝套装 %d/%d，金币 %d/%d", selected, *kits, *coins)
                if not allow:
                    _cancel(context)
                    return self.RunResult(success=True)
                if kits[0] < kits[1] or coins[0] < coins[1] or kits[1] > max_kits or coins[1] > max_coins:
                    raise RuntimeError("余额不足或超出消耗上限，已取消并停止")
                confirm = recognize(context, "CostumeConfirmUnlock", image)
                if not confirm:
                    raise RuntimeError("未确认最终解锁按钮")
            except RuntimeError:
                _cancel(context)
                raise
            # Once submitted, never retry the spending action or cancel blindly.
            if not click(context, confirm.box):
                raise RuntimeError("解锁提交状态未知，请手动检查")
            _finish_unlock(context)
            return self.RunResult(success=True)
        except (RuntimeError, OSError, ValueError):
            logger.exception("服装预览停止")
            return self.RunResult(success=False)

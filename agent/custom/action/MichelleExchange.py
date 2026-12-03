"""One-item, preview-first Michelle sticker exchange."""

import json
import logging
import re
import time
import unicodedata
from pathlib import Path

import numpy as np
from maa.custom_action import CustomAction

from ..utils.MaaUI import capture, click, reached, recognize


logger = logging.getLogger(__name__)
CATEGORIES = ("成员", "表情", "服装", "背景", "其他")
CATEGORY_X = dict(zip(CATEGORIES, (574, 704, 834, 964, 1094)))
CATEGORY_COLUMN_X = (277, 519, 762, 1004)
FORBIDDEN_CURRENCY_WORDS = (
    "星石", "金币", "钻石", "招募券", "兑换券", "点券", "券", "票",
    "有偿", "付费", "消耗", "花费", "费用", "购买",
)


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))


def strict_integer(text, label):
    value = normalized(text)
    if not re.fullmatch(r"[0-9]+", value):
        raise RuntimeError(f"无法可靠读取{label}：{text!r}")
    return int(value)


def verify_exchange(quantity, before, after, cost):
    if quantity != 1:
        raise RuntimeError("当前只允许交换 1 件")
    if cost <= 0 or before < cost or after < 0 or before - after != cost:
        raise RuntimeError("贴纸费用与交换前后余额不一致")


class MichelleExchange(CustomAction):
    def _check_stop(self, context):
        if context.tasker.stopping:
            raise RuntimeError("米歇尔贴纸交换已停止")

    def _wait_page(self, context, node, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_stop(context)
            image = capture(context)
            if recognize(context, node, image):
                return image
            time.sleep(0.2)
        raise RuntimeError(f"未能确认页面：{node}")

    def _open_michelle(self, context):
        image = capture(context)
        if recognize(context, "MX_MichellePage", image):
            return image
        if not recognize(context, "StartupHomeReady", image):
            raise RuntimeError("请从游戏主页或米歇尔交换所页面启动")
        if not reached(context, "MX_OpenMichelle", "MX_MichellePage"):
            raise RuntimeError("无法确认进入米歇尔交换所")
        return self._wait_page(context, "MX_MichellePage")

    def _select_category(self, context, category):
        x = CATEGORY_X[category]
        image = capture(context)
        label = recognize(context, "MX_CategoryLabel", image, {
            "MX_CategoryLabel": {"roi": [x - 48, 157, 96, 62], "expected": f"^{re.escape(category)}$"}
        })
        if not label:
            raise RuntimeError(f"米歇尔交换所中未能精确识别分类“{category}”")
        if not click(context, (x, 190)):
            raise RuntimeError(f"无法选择贴纸交换分类“{category}”")
        time.sleep(0.35)
        image = capture(context)
        if not recognize(context, "MX_MichellePage", image):
            raise RuntimeError("切换交换分类后页面发生变化")
        selected = image[177:205, x - 46:x - 27]
        if not selected.size or float(np.median(selected)) < 225:
            raise RuntimeError(f"未确认选中贴纸交换分类“{category}”")
        return image

    @staticmethod
    def _all_hits(context, node, image):
        result = context.run_recognition(node, image)
        if not result or not result.hit:
            return []
        hits = list(getattr(result, "all_results", ()) or ())
        if not hits and getattr(result, "best_result", None):
            hits = [result.best_result]
        return hits

    def _find_item_button(self, context, image, item_text):
        buttons = [hit for hit in self._all_hits(context, "MX_ExchangeButtons", image)
                   if normalized(getattr(hit, "text", "")) == "交换"
                   and hit.box[1] + hit.box[3] // 2 >= 312]
        if not buttons:
            return None
        if not item_text:
            return min(buttons, key=lambda hit: (hit.box[1], hit.box[0]))

        wanted = normalized(item_text)
        names = [hit for hit in self._all_hits(context, "MX_ItemNames", image)
                 if normalized(getattr(hit, "text", "")) == wanted]
        if len(names) != 1:
            raise RuntimeError(f"当前分类中未能唯一识别指定项目“{item_text}”")
        name = names[0]
        name_x = name.box[0] + name.box[2] // 2
        name_y = name.box[1] + name.box[3] // 2
        column = min(CATEGORY_COLUMN_X, key=lambda candidate: abs(candidate - name_x))
        nearby = [hit for hit in buttons
                  if abs((hit.box[0] + hit.box[2] // 2) - column) <= 90
                  and name_y < hit.box[1] + hit.box[3] // 2 <= name_y + 220]
        if len(nearby) != 1:
            raise RuntimeError(f"项目“{item_text}”与交换按钮无法唯一对应")
        return nearby[0]

    def _read_int(self, context, node, page_node, roi=None):
        previous = None
        for _ in range(4):
            image = capture(context)
            if not recognize(context, page_node, image):
                raise RuntimeError(f"读取{node}时确认页发生变化")
            override = {node: {"roi": roi}} if roi else None
            hit = recognize(context, node, image, override)
            if not hit:
                raise RuntimeError(f"无法识别{node}")
            value = strict_integer(hit.text, node)
            if value == previous:
                return value
            previous = value
            time.sleep(0.15)
        raise RuntimeError(f"{node}读数未稳定")

    def _read_text(self, context, node, image):
        hit = recognize(context, node, image)
        if not hit:
            return ""
        return normalized(hit.text)

    def _verify_currency(self, context, image):
        currency = [normalized(hit.text) for hit in self._all_hits(context, "MX_CurrencyText", image)
                    if normalized(getattr(hit, "text", ""))]
        if currency != ["米歇尔贴纸"] and not recognize(context, "MX_CurrencyIcon", image):
            raise RuntimeError("无法确认此页只使用米歇尔贴纸，未提交")
        other = [normalized(hit.text) for hit in self._all_hits(context, "MX_CurrencyAreaText", image)]
        if any(word in text for text in other for word in FORBIDDEN_CURRENCY_WORDS):
            raise RuntimeError("兑换页面还识别到其他货币或招募券，未提交")

    def _wait_state(self, context, node, timeout=10):
        return self._wait_page(context, node, timeout)

    def _cancel(self, context, cancel_node):
        image = capture(context)
        cancel = recognize(context, cancel_node, image)
        if not cancel or not click(context, cancel.box):
            raise RuntimeError("未能识别安全取消按钮；请检查当前交换窗口")

    def _cancel_to_list(self, context, current_page, cancel_node):
        self._cancel(context, cancel_node)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self._check_stop(context)
            image = capture(context)
            if recognize(context, "MX_MichellePage", image):
                return image
            if current_page == "MX_ReviewPage" and recognize(context, "MX_QuantityPage", image):
                self._cancel(context, "MX_QuantityCancel")
                deadline = time.monotonic() + 10
            time.sleep(0.2)
        raise RuntimeError("已取消交换预览，但未能确认返回项目列表")

    def _verify_dialog(self, context, page_node, *, item_node, quantity_node, before_node, after_node,
                       expected_name, cost):
        image = self._wait_state(context, page_node)
        name = self._read_text(context, item_node, image)
        if not name:
            raise RuntimeError("无法读取交换项目名称")
        if expected_name and name != normalized(expected_name):
            raise RuntimeError(f"项目名称不符：识别到“{name}”，预期“{expected_name}”")
        self._verify_currency(context, image)
        quantity = self._read_int(context, quantity_node, page_node)
        before = self._read_int(context, before_node, page_node)
        after = self._read_int(context, after_node, page_node)
        verify_exchange(quantity, before, after, cost)
        return {"name": name, "quantity": quantity, "before": before, "after": after, "cost": cost}

    def _write_report(self, report):
        output = Path("debug/michelle_exchange")
        output.mkdir(parents=True, exist_ok=True)
        (output / "last.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def run(self, context, argv):
        report = {"status": "running", "mode": "preview", "exchanges": []}
        try:
            options = (context.get_node_data("MX_ExchangeOptions") or {}).get("attach") or {}
            category = options.get("category", "成员")
            item_text = str(options.get("item_text", "")).strip()
            execute = options.get("execute", False)
            max_items = options.get("max_items", 1)
            if category not in CATEGORIES:
                raise RuntimeError("请选择一个有效的贴纸交换分类")
            if not isinstance(execute, bool):
                raise RuntimeError("贴纸交换执行选项必须为布尔值")
            if isinstance(max_items, bool) or max_items != 1:
                raise RuntimeError("当前任务每次最多处理 1 件")
            if execute and not item_text:
                raise RuntimeError("执行交换前请填写与游戏显示完全一致的项目名称")
            report.update(mode="execute" if execute else "preview", category=category,
                          requested_item=item_text or None, max_items=1)

            image = self._open_michelle(context)
            image = self._select_category(context, category)
            button = self._find_item_button(context, image, item_text)
            if button is None:
                report["status"] = "no_exchangeable_item"
                logger.info("分类“%s”没有识别到可交换项目", category)
                self._write_report(report)
                return self.RunResult(success=True)

            x = button.box[0] + button.box[2] // 2
            y = button.box[1] + button.box[3] // 2
            column = min(CATEGORY_COLUMN_X, key=lambda candidate: abs(candidate - x))
            cost = self._read_int(context, "MX_ExchangeCost", "MX_MichellePage",
                                  [column + 5, y - 65, 69, 33])
            if cost <= 0:
                raise RuntimeError("交换费用必须大于零")
            row = {"category": category, "button_box": list(map(int, button.box)),
                   "cost": cost, "status": "previewing"}
            report["exchanges"].append(row)
            if not click(context, button.box):
                raise RuntimeError("无法打开所选项目的交换预览")

            final_submission_started = False
            try:
                first = self._verify_dialog(
                    context, "MX_QuantityPage", item_node="MX_QuantityItemName",
                    quantity_node="MX_QuantityAmount", before_node="MX_QuantityBefore",
                    after_node="MX_QuantityAfter", expected_name=item_text, cost=cost)
                row["first_confirmation"] = first
                current = capture(context)
                if not recognize(context, "MX_QuantityPage", current):
                    raise RuntimeError("首次交换预览页在确认前发生变化")
                self._verify_currency(context, current)
                first_check = self._verify_dialog(
                    context, "MX_QuantityPage", item_node="MX_QuantityItemName",
                    quantity_node="MX_QuantityAmount", before_node="MX_QuantityBefore",
                    after_node="MX_QuantityAfter", expected_name=first["name"], cost=cost)
                if first_check != first:
                    raise RuntimeError("首次交换预览值在继续前发生变化")
                current = capture(context)
                continue_button = recognize(context, "MX_QuantityContinueButton", current)
                if not continue_button:
                    raise RuntimeError("交换预览页的继续按钮无法确认")
                if not click(context, continue_button.box):
                    raise RuntimeError("无法打开二次交换确认页")
                second = self._verify_dialog(
                    context, "MX_ReviewPage", item_node="MX_ReviewItemName",
                    quantity_node="MX_ReviewAmount", before_node="MX_ReviewBefore",
                    after_node="MX_ReviewAfter", expected_name=first["name"], cost=cost)
                if second != first:
                    raise RuntimeError("二次确认中的项目、数量或贴纸余额与首次预览不一致")
                row["second_confirmation"] = second
                if not execute:
                    row["status"] = "preview_only"
                    report["status"] = "preview_complete"
                    self._cancel_to_list(context, "MX_ReviewPage", "MX_ReviewCancel")
                    self._write_report(report)
                    logger.info("已预览“%s”交换：消耗 %d 张米歇尔贴纸；未提交", first["name"], cost)
                    return self.RunResult(success=True)

                second_check = self._verify_dialog(
                    context, "MX_ReviewPage", item_node="MX_ReviewItemName",
                    quantity_node="MX_ReviewAmount", before_node="MX_ReviewBefore",
                    after_node="MX_ReviewAfter", expected_name=first["name"], cost=cost)
                if second_check != second:
                    raise RuntimeError("二次确认值在提交前发生变化")
                current = capture(context)
                if not recognize(context, "MX_ReviewPage", current):
                    raise RuntimeError("二次确认页在提交前发生变化")
                self._verify_currency(context, current)
                submit = recognize(context, "MX_ReviewSubmitButton", current)
                if not submit:
                    raise RuntimeError("二次确认页的最终交换按钮无法确认")
                row["status"] = "submitted"
                self._write_report(report)
                final_submission_started = True
                # This is the sole consuming action. Never repeat it on uncertainty.
                if not click(context, submit.box):
                    raise RuntimeError("已发送交换确认点击但结果不明；不会重试")
                success = self._wait_state(context, "MX_ExchangeSuccess", timeout=25)
                done = recognize(context, "MX_SuccessOK", success)
                if not done or not click(context, done.box):
                    raise RuntimeError("交换可能已完成，但结果页无法确认或关闭；不会重试")
                self._wait_state(context, "MX_MichellePage")
                row["status"] = "success_confirmed"
                report["status"] = "finished"
                self._write_report(report)
                logger.info("已确认交换“%s”，消耗 %d 张米歇尔贴纸", first["name"], cost)
                return self.RunResult(success=True)
            except Exception:
                if not final_submission_started:
                    image = capture(context)
                    if recognize(context, "MX_ReviewPage", image):
                        self._cancel_to_list(context, "MX_ReviewPage", "MX_ReviewCancel")
                    elif recognize(context, "MX_QuantityPage", image):
                        self._cancel_to_list(context, "MX_QuantityPage", "MX_QuantityCancel")
                raise
        except Exception as exc:
            report.update(status="error", error=str(exc))
            logger.exception("米歇尔贴纸交换停止")
            try:
                self._write_report(report)
            except OSError:
                logger.exception("米歇尔贴纸交换报告保存失败")
            return self.RunResult(success=False)

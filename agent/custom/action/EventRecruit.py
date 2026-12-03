"""Preview or collect only event recruit offers explicitly marked free."""

import json
import logging
import re
import time
import unicodedata
from pathlib import Path

import numpy as np
from maa.custom_action import CustomAction

from ..utils.MaaUI import capture, click, reached, recognize
from .DailyRecruit import finish_pull


logger = logging.getLogger(__name__)
FREE_MARKER_NODE = "ER_FreePrice"
CONFIRMATION_TIMEOUT = 12
MAX_POOLS = 60
MAX_TOP_SWIPES = 30
MAX_OFFERS_PER_POOL = 20


def normalized(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))


def verify_event_free_confirmation(text):
    """Accept only a clearly free draw with the explicit no-stones statement."""
    value = normalized(text)
    if not all(("免费" in value, "招募" in value, "进行招募" in value,
                "确认吗" in value, "不会消耗星石" in value)):
        raise RuntimeError("确认页未同时说明免费招募及不会消耗星石")

    remainder = value.replace("不会消耗星石", "")
    forbidden = (
        "消耗", "付费", "有偿", "收费", "花费", "费用", "星石", "金币", "钻石",
        "招募券", "抽奖券", "优惠券", "代币", "券", "票", "使用",
    )
    if any(word in remainder for word in forbidden):
        raise RuntimeError("确认页包含收费、货币或招募券信息")
    return value


def _all_hits(context, node, image):
    result = context.run_recognition(node, image)
    if not result or not result.hit:
        return []
    hits = list(getattr(result, "all_results", ()) or ())
    if not hits and getattr(result, "best_result", None):
        hits = [result.best_result]
    return hits


def _active_free_markers(context, image):
    """Use the exact cost word and reject dark disabled offer overlays."""
    markers = []
    for hit in _all_hits(context, FREE_MARKER_NODE, image):
        if normalized(getattr(hit, "text", "")) != "免费":
            continue
        x, y, width, height = map(int, hit.box)
        if x < 880 or x + width > 1255 or y < 652 or y + height > 694:
            continue
        area = image[max(652, y - 3):min(694, y + height + 3),
                     max(880, x - 8):min(1255, x + width + 8)]
        if area.size and float(np.median(area)) > 220:
            markers.append(hit)
    return sorted(markers, key=lambda hit: (hit.box[1], hit.box[0]))


class EventRecruit(CustomAction):
    def _check_stop(self, context):
        if context.tasker.stopping:
            raise RuntimeError("活动免费招募已停止")

    def _page(self, context, image=None):
        image = image if image is not None else capture(context)
        return recognize(context, "ER_RecruitPage", image)

    def _wait_page(self, context, timeout=12):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self._check_stop(context)
            image = capture(context)
            if self._page(context, image):
                return image
            time.sleep(0.25)
        raise RuntimeError("未能回到活动招募页面")

    def _read_confirmation(self, context, image):
        result = context.run_recognition("ER_ConfirmationText", image)
        if not result or not result.hit:
            return ""
        hits = list(getattr(result, "all_results", ()) or ())
        if not hits and getattr(result, "best_result", None):
            hits = [result.best_result]
        hits.sort(key=lambda hit: (hit.box[1], hit.box[0]))
        return "".join(getattr(hit, "text", "") for hit in hits)

    def _confirmation(self, context):
        deadline = time.monotonic() + CONFIRMATION_TIMEOUT
        while time.monotonic() < deadline:
            self._check_stop(context)
            image = capture(context)
            if recognize(context, "ER_ConfirmPage", image):
                cancel = recognize(context, "ER_ConfirmCancelButton", image)
                submit = recognize(context, "ER_ConfirmSubmitButton", image)
                body = self._read_confirmation(context, image)
                if not cancel or not submit or not body:
                    raise RuntimeError("活动招募确认页按钮或文字无法完整读取")
                return image, cancel, submit, body
            time.sleep(0.25)
        raise RuntimeError("未看到活动招募确认页；未提交招募")

    def _cancel_confirmation(self, context, cancel_hit):
        if not click(context, cancel_hit.box):
            raise RuntimeError("无法安全关闭活动招募确认页")
        return self._wait_page(context)

    def _scroll_to_top(self, context):
        image = capture(context)
        if not self._page(context, image):
            raise RuntimeError("当前不是招募详情页面")
        for _ in range(MAX_TOP_SWIPES):
            self._check_stop(context)
            before = image[100:565, 28:229].copy()
            action = context.run_action("ER_ScrollTabsTop")
            if not action or not action.success:
                raise RuntimeError("无法滚动招募卡池列表")
            time.sleep(0.75)
            image = capture(context)
            if not self._page(context, image):
                raise RuntimeError("滚动招募卡池后页面发生变化")
            if np.mean(np.abs(image[100:565, 28:229].astype(np.float32) -
                              before.astype(np.float32))) < 1:
                return image
        raise RuntimeError("招募卡池列表未能回到顶部")

    @staticmethod
    def _tab_sample(image):
        sample = image[180:255, 45:215]
        if sample.shape[:2] != (75, 170):
            raise RuntimeError("招募卡池标签超出画面")
        return sample.copy()

    @staticmethod
    def _can_advance(image):
        edge = image[285:345, 42:49]
        if edge.shape[:2] != (60, 7):
            return False
        # Match the observed blank-gutter cue used by the upstream pool scan.
        return float(np.mean(np.min(edge[:, :, :3], axis=2) > 235)) >= 0.9

    def _next_pool(self, context, previous):
        action = context.run_action("ER_NextPool")
        if not action or not action.success:
            return None
        time.sleep(0.6)
        image = capture(context)
        if not self._page(context, image):
            raise RuntimeError("切换卡池后未确认仍在招募详情页面")
        current = self._tab_sample(image)
        if np.mean(np.abs(current.astype(np.float32) - previous.astype(np.float32))) < 1:
            return None
        return image

    def _finish_scan(self, context, report):
        if not reached(context, "DailyBackToHome", "StartupHomeReady"):
            raise RuntimeError("活动招募扫描完成，但未能确认返回主页")
        report["status"] = "finished"
        report["returned_home"] = True

    def _open_recruit_page(self, context):
        image = capture(context)
        if self._page(context, image):
            return image
        if not reached(context, "ER_OpenRecruit", "ER_RecruitPage"):
            raise RuntimeError("请从游戏主页或招募详情页面启动活动免费招募")
        return self._wait_page(context)

    def _scan(self, context, execute, report):
        image = self._open_recruit_page(context)
        image = self._scroll_to_top(context)
        visited = []

        for pool_index in range(MAX_POOLS):
            self._check_stop(context)
            if not self._page(context, image):
                raise RuntimeError("招募卡池扫描遇到未知页面")
            sample = self._tab_sample(image)
            if any(np.mean(np.abs(sample.astype(np.float32) - old.astype(np.float32))) < 1
                   for old in visited):
                logger.info("活动招募卡池列表已回到已检查页面，停止扫描")
                self._finish_scan(context, report)
                return
            visited.append(sample)
            report["pools_checked"] += 1

            # Keep the existing daily free recruitment task as the only owner
            # of the dedicated daily banner.
            if recognize(context, "DailyRecruitBanner", image):
                logger.info("跳过每日演出免费招募卡池，由独立每日任务处理")
            else:
                seen_boxes = []
                seen_confirmations = set()
                for offer_index in range(MAX_OFFERS_PER_POOL):
                    markers = _active_free_markers(context, image)
                    marker = next((hit for hit in markers
                                   if not any(all(abs(a - b) <= 3 for a, b in zip(hit.box, old))
                                              for old in seen_boxes)), None)
                    if marker is None:
                        break
                    seen_boxes.append(tuple(map(int, marker.box)))
                    if not click(context, marker.box):
                        raise RuntimeError("无法打开已识别的免费活动招募确认页")
                    image, cancel, submit, body = self._confirmation(context)
                    try:
                        signature = verify_event_free_confirmation(body)
                    except RuntimeError:
                        self._cancel_confirmation(context, cancel)
                        raise

                    offer = {
                        "pool_index": pool_index,
                        "offer_index": offer_index,
                        "button_box": list(map(int, marker.box)),
                        "confirmation": signature,
                        "status": "preview_only",
                    }
                    report["offers"].append(offer)
                    if signature in seen_confirmations:
                        offer["status"] = "duplicate_confirmation_canceled"
                        logger.info("卡池 %d 的确认文字重复，已取消以防重复招募", pool_index + 1)
                        image = self._cancel_confirmation(context, cancel)
                        break
                    seen_confirmations.add(signature)
                    if not execute:
                        logger.info("预览到活动免费招募（卡池 %d）；已确认不消耗星石，取消确认页", pool_index + 1)
                        image = self._cancel_confirmation(context, cancel)
                    else:
                        offer["status"] = "submitted"
                        self._write_report(report)
                        # This is the only consuming click. Never retry it
                        # if the controller result or subsequent animation is uncertain.
                        if not click(context, submit.box):
                            raise RuntimeError("已发送招募确认点击但未确认提交状态；不会重试")
                        if not finish_pull(context, return_step="ER_EventRecruitBack",
                                           return_node="ER_RecruitPage"):
                            raise RuntimeError("已提交免费招募，但未能确认结果并返回卡池；不会重试")
                        image = self._wait_page(context)
                        offer["status"] = "success_confirmed"
                        report["draws"] += 1
                        logger.info("已确认完成活动免费招募（卡池 %d）", pool_index + 1)
                else:
                    raise RuntimeError(f"活动招募卡池 {pool_index + 1} 的免费项目超过扫描上限")

            if not self._can_advance(image):
                self._finish_scan(context, report)
                return
            next_image = self._next_pool(context, self._tab_sample(image))
            if next_image is None:
                self._finish_scan(context, report)
                return
            image = next_image
        raise RuntimeError("活动招募卡池扫描超过上限")

    @staticmethod
    def _write_report(report):
        path = Path("debug/event_recruit")
        path.mkdir(parents=True, exist_ok=True)
        report_path = path / "last.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    def run(self, context, argv):
        report = None
        try:
            options = (context.get_node_data("ER_ExecutionOptions") or {}).get("attach") or {}
            execute = options.get("execute", False)
            if not isinstance(execute, bool):
                raise RuntimeError("活动招募执行选项必须为布尔值")
            report = {
                "status": "running",
                "mode": "execute" if execute else "preview",
                "pools_checked": 0,
                "draws": 0,
                "offers": [],
            }
            self._scan(context, execute, report)
            self._write_report(report)
            logger.info("活动招募%s完成：检查 %d 个卡池，确认完成 %d 次",
                        "执行" if execute else "预览", report["pools_checked"], report["draws"])
            return self.RunResult(success=True)
        except Exception as exc:
            logger.exception("活动免费招募停止")
            if report is not None:
                report.update(status="error", error=str(exc))
                try:
                    self._write_report(report)
                except OSError:
                    logger.exception("活动招募报告保存失败")
            return self.RunResult(success=False)

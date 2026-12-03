import json
import logging
import time

from maa.custom_action import CustomAction

from .DailyClear import _balance, _boost_preview, _number, _play, _ready, _select_page, _set_boost
from ..utils.MaaUI import capture, click, reached, recognize
from ..utils.SongCatalog import match_ocr, song_request
from ..utils.SongSelection import verify_band


logger = logging.getLogger(__name__)


def _open_free_band(context):
    if recognize(context, "SoloFreeReady", capture(context)):
        return
    _ready(context)
    if not (_select_page(context) and reached(
        context, "DailyConfirmSong", "SoloFreeReady", reset_hits=("SoloConfirmFreeSong",),
    )):
        raise RuntimeError("未进入自由演出编队页")


def _ensure_auto_off(context):
    image = capture(context)
    if recognize(context, "PlayAutoOff", image):
        return
    button = recognize(context, "PresetLiveAutoOn", image)
    if not button or not click(context, button.box):
        raise RuntimeError("无法确认并关闭自动演出")
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        if recognize(context, "PlayAutoOff", capture(context)):
            return
        time.sleep(0.25)
    raise RuntimeError("自动演出未切换为关闭")


def _current_boost_preview(context, image):
    balance = _number(context, "DailyBoostBalance", image)
    choices = []
    for cost in (0, 1, 2, 3, 10):
        if cost > balance:
            continue
        after = balance - cost
        nodes = _boost_preview(balance, after, exact=True)
        if all(recognize(context, node, image, nodes) for node in nodes):
            choices.append((balance, after))
    if len(choices) != 1:
        raise RuntimeError("无法唯一确认当前用火预览，请检查编队画面")
    logger.info("指定谱面已核对用火预览 %d → %d", *choices[0])
    return choices[0]


class LivePreset(CustomAction):
    def run(self, context, argv):
        try:
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            tier = int(options.get("boost", 0))
            if tier not in (0, 1, 2, 3):
                raise RuntimeError("请选择 0 至 3 火的常规档位")
            _open_free_band(context)
            _ensure_auto_off(context)
            if not reached(context, "PlayPreparePresentation", "PlayPresentationOff", reset_hits=("PlayPresentationEnabled",)):
                raise RuntimeError("无法确认演奏模式为 OFF")
            balance = _balance(context)
            if tier > balance:
                raise RuntimeError("当前体力不足以验证所选档位")
            _set_boost(context, balance, tier, False)
            if not reached(context, "PresetBandBack", "StartupHomeReady", reset_hits=(
                "PresetBandBack", "PresetSongBack", "PresetModeBack",
            )):
                raise RuntimeError("演出设置已保存，但无法返回主页")
            return self.RunResult(success=True)
        except (RuntimeError, OSError, ValueError):
            logger.exception("演出预先设置停止")
            return self.RunResult(success=False)


class DirectFreeLive(CustomAction):
    def run(self, context, argv):
        try:
            image = capture(context)
            if not recognize(context, "SoloFreeReady", image) or not recognize(context, "PlayAutoOff", image):
                raise RuntimeError("请在普通自由演出编队页启动，并关闭自动演出")
            title = recognize(context, "PlayBandSongTitle", image)
            difficulty = recognize(context, "PlayBandDifficulty", image)
            if not title or not difficulty:
                raise RuntimeError("无法确认当前编队的曲名和难度")
            config = argv.custom_action_param
            config = config if isinstance(config, dict) else json.loads(config or "{}")
            wanted = config.get("title", "").strip()
            song = song_request(wanted, difficulty.text) if wanted else match_ocr(title.text)
            if not song or not song.available(difficulty.text) or not verify_band(
                context, image, song, difficulty.text, unique=True,
            ):
                raise RuntimeError("当前编队与指定谱面不一致")
            options = (context.get_node_data(argv.node_name) or {}).get("attach") or {}
            _play(context, song, difficulty.text, _current_boost_preview(context, image), playback=options)
            return self.RunResult(success=True)
        except (RuntimeError, OSError, ValueError):
            logger.exception("指定谱面演出停止")
            return self.RunResult(success=False)

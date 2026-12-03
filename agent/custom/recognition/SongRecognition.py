import json
import logging

from maa.context import Context
from maa.custom_recognition import CustomRecognition

from ..utils.StateCore import global_state
from ..utils.SongCatalog import match_ocr, matching_songs
from ..utils.MaaUI import recognize


logger = logging.getLogger("SongRecognition")


class SongRecognition(CustomRecognition):
    def analyze(self, context: Context, argv: CustomRecognition.AnalyzeArg):
        params = json.loads(argv.custom_recognition_param or "{}") or {}
        ocr_node = params.get("ocr_node", "PlaySongTitle")
        height, width = argv.image.shape[:2]
        roi = list(argv.roi) if argv.roi else None
        has_region = roi and roi[2] > 0 and roi[3] > 0 and roi != [0, 0, width, height]

        override = {}
        if has_region:
            override = {ocr_node: {"roi": roi}}
        elif ocr_node == "PlaySongTitle":
            if not global_state.roi:
                logger.warning("曲名识别缺少 ROI，请配置识别区域或指定 OCR 节点。")
                return None
            override = {ocr_node: {"roi": global_state.roi}}

        recognition = context.run_recognition(ocr_node, argv.image, override)
        if not recognition or not recognition.best_result:
            return None
        text = recognition.best_result.text
        mode = global_state.live_mode
        requested_id = params.get("song_id")
        if not requested_id and mode not in ("medley_single", "free_single") and text.casefold().startswith("[full]"):
            return None
        band = ""
        if not requested_id and ocr_node == "PlaySelectSongTitle" and len(matching_songs(text)) > 1:
            chosen_band = recognize(context, "SongPickerSelectedBand", argv.image)
            band = chosen_band.text if chosen_band else ""
        song = match_ocr(text, band=band, song_id=requested_id)
        if not song:
            logger.warning("无法唯一识别国服曲目 %r", text)
            return None
        name, song_id = song.title, song.id
        if mode == "full_auto":
            if global_state.song_attempt_count_dict.get(song_id, 0) >= global_state.max_attempt_count:
                logger.warning("歌曲 %r 已达尝试上限", name)
                return None
            if global_state.not_fc_count_dict.get(song_id, 0) >= global_state.max_continuous_not_fc_count:
                logger.warning("歌曲 %r 已达未 Full Combo 上限", name)
                global_state.not_fc_count_dict[song_id] = 0
                return None

        global_state.current_song_name = name
        global_state.current_song_id = song_id
        logger.info("曲名识别为 %r（#%s）", name, song_id)
        return self.AnalyzeResult(recognition.best_result.box, {"title": name, "song_id": song_id})

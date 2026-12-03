import logging

from maa.context import Context
from maa.custom_recognition import CustomRecognition


logger = logging.getLogger("PlayResultRecognition")
FIELDS = ("score", "maxcombo", "perfect", "great", "good", "bad", "miss", "fast", "slow")


def read_play_result(context, image):
    result = {}
    for field in FIELDS:
        recognition = context.run_recognition(f"PlayResult{field.capitalize()}", image)
        match = recognition.best_result if recognition and recognition.hit else None
        result[field] = int(match.text) if match and match.text.isdecimal() else -1
    return result


class PlayResultRecognition(CustomRecognition):
    def analyze(self, context: Context, argv: CustomRecognition.AnalyzeArg):
        result = read_play_result(context, argv.image)
        logger.debug("Play result: %s", result)
        return self.AnalyzeResult([0, 0, 0, 0], result)

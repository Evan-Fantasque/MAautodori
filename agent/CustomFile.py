from maa.agent.agent_server import AgentServer

from agent.custom.action.ChallengeLive import ChallengeLive
from agent.custom.action.ClaimRewards import ClaimRewards
from agent.custom.action.CostumeUnlock import CostumeUnlock
from agent.custom.action.DailyClear import DailyClear, DailyFreeRecruit, FreeSingle
from agent.custom.action.EventRecruit import EventRecruit
from agent.custom.action.FCMining import FCMining
from agent.custom.action.LiveOptions import DirectFreeLive, LivePreset
from agent.custom.action.MemberPracticePreview import MemberPracticePreview
from agent.custom.action.MemberStories import MemberStories
from agent.custom.action.MichelleExchange import MichelleExchange
from agent.custom.action.Play import Play
from agent.custom.action.RefreshSongCatalog import RefreshSongCatalog
from agent.custom.action.SameMemberSkill import SameMemberSkill
from agent.custom.action.SaveSong import SaveSong
from agent.custom.action.SavePlayResult import SavePlayResult
from agent.custom.action.Startup import EnsureGameForeground, PrepareSolo
from agent.custom.action.StageChallenge import StageChallenge, StageChallengeTraverse

from agent.custom.recognition.SongRecognition import SongRecognition
from agent.custom.recognition.PlayResultRecognition import PlayResultRecognition

AgentServer.custom_action("ChallengeLive")(ChallengeLive)
AgentServer.custom_action("ClaimRewards")(ClaimRewards)
AgentServer.custom_action("CostumeUnlock")(CostumeUnlock)
AgentServer.custom_action("DailyClear")(DailyClear)
AgentServer.custom_action("DailyFreeRecruit")(DailyFreeRecruit)
AgentServer.custom_action("EventRecruit")(EventRecruit)
AgentServer.custom_action("FreeSingle")(FreeSingle)
AgentServer.custom_action("FCMining")(FCMining)
AgentServer.custom_action("DirectFreeLive")(DirectFreeLive)
AgentServer.custom_action("LivePreset")(LivePreset)
AgentServer.custom_action("MemberPracticePreview")(MemberPracticePreview)
AgentServer.custom_action("MemberStories")(MemberStories)
AgentServer.custom_action("MichelleExchange")(MichelleExchange)
AgentServer.custom_action("RefreshSongCatalog")(RefreshSongCatalog)
AgentServer.custom_action("SameMemberSkill")(SameMemberSkill)
AgentServer.custom_action("EnsureGameForeground")(EnsureGameForeground)
AgentServer.custom_action("PrepareSolo")(PrepareSolo)
AgentServer.custom_action("StageChallenge")(StageChallenge)
AgentServer.custom_action("StageChallengeTraverse")(StageChallengeTraverse)

@AgentServer.custom_action("Play")
class PlayClass(Play):
    def __init__(self):
        super().__init__()
        print(f"{self.__class__.__name__} 初始化")

@AgentServer.custom_action("SaveSong")
class SaveSongClass(SaveSong):
    def __init__(self):
        super().__init__()
        print(f"{self.__class__.__name__} 初始化")

@AgentServer.custom_action("SavePlayResult")
class SavePlayResultClass(SavePlayResult):
    def __init__(self):
        super().__init__()
        print(f"{self.__class__.__name__} 初始化")

@AgentServer.custom_recognition("SongRecognition")
class SongRecognitionClass(SongRecognition):
    def __init__(self):
        super().__init__()
        print(f"{self.__class__.__name__} 初始化")

@AgentServer.custom_recognition("PlayResultRecognition")
class PlayResultRecognitionClass(PlayResultRecognition):
    def __init__(self):
        super().__init__()
        print(f"{self.__class__.__name__} 初始化")

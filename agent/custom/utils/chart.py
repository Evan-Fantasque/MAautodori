import logging
import random
import time
from collections import Counter
from pathlib import Path

import yaml
from minitouchpy import CommandBuilder
from peewee import *
from playhouse.sqlite_ext import JSONField
from requests.exceptions import RequestException

import agent.custom.utils.util as util
from agent.custom.utils.api import BestdoriAPI
from agent.custom.utils.bms import load_local_bms
import json
import datetime


_SAME_TIME_MS = 0.001
VARIATION_PROFILES = {"off": (0, 0), "precise": (3, 1), "small": (9, 3)}


class PlayRecord:
    _save_path = Path("data/play_records.jsonl")
    @classmethod
    def create(cls, **kwargs):
        """
        接收数据并将其作为新的一行追加到 .jsonl 文件中。
        参数 (**kwargs) 应该包含:
        play_time, play_offset, chart_id, difficulty, succeed, result
        """
        # 1. 确保数据目录存在
        cls._save_path.parent.mkdir(exist_ok=True)
        # 2. 准备要保存的数据字典
        # 我们直接使用传入的kwargs，并可以补充一些易读信息
        record = kwargs.copy()
        # 将Unix时间戳转换为人类可读的ISO格式字符串
        record['play_time_iso'] = datetime.datetime.fromtimestamp(record['play_time']).isoformat()
        try:
            # 3. 将字典转换为紧凑的JSON字符串
            # ensure_ascii=False 确保非英文字符能正确保存
            # separators 可以移除不必要的空格，让每行更紧凑
            json_line = json.dumps(record, ensure_ascii=False, separators=(',', ':'))
            # 4. 以追加模式打开文件，并将JSON字符串作为新行写入
            with open(cls._save_path, 'a', encoding='utf-8') as f:
                f.write(json_line + '\n')
        except Exception as e:
            logging.error(f"将演奏记录写入到 {cls._save_path} 时发生错误: {e}")


class Chart:
    def __init__(self, id_and_difficulty: tuple[str, str] = None, song_name=None):
        self._id_, self._difficulty = id_and_difficulty
        self._song_name = song_name
        self._chart_name = f"{self._id_}-{self._difficulty}"
        self._logger = logging.getLogger(self._chart_name)
        self._chart_data = load_local_bms(self._id_, self._difficulty)
        if self._chart_data is None:
            try:
                _, self._chart_data = BestdoriAPI.get_bms(self._id_, self._difficulty)
            except (RequestException, ValueError) as error:
                self._logger.warning("国服 BMS 获取或解析失败，改用 Bestdori JSON。%s", error)
                self._chart_data = BestdoriAPI.get_chart(self._id_, self._difficulty)
        self._bpms = []
        self.actions = []
        self._commands = []
        self._total = len(self._chart_data)
        self._process_time_chart()

        self.actions_to_cmd_index = 0
        self._a2c_offset = 0
        self._a2c_rounded_loss = 0.0

    def _beat_to_time(self, beat: float) -> float:
        if not self._bpms:
            return 0

        def _get_time_for_section(
                bpm: float, previous_bpm_beat: float, current_bpm_beat: float
        ) -> float:
            return (current_bpm_beat - previous_bpm_beat) * (60.0 / bpm) if bpm else 0

        time_ = 0.0

        previous_bpm_beat = 0.0
        current_bpm = 0.0

        for bpm, bpm_beat in self._bpms:
            if bpm_beat > beat:
                break
            time_ += _get_time_for_section(current_bpm, previous_bpm_beat, bpm_beat)
            previous_bpm_beat = bpm_beat
            current_bpm = bpm

        time_ += _get_time_for_section(current_bpm, previous_bpm_beat, beat)

        return time_ * 1000

    def _process_time_chart(self):
        checkpoint_index = -1
        note_index = -1

        def get_checkpoint_index():
            nonlocal checkpoint_index
            checkpoint_index += 1
            return checkpoint_index

        def get_note_index():
            nonlocal note_index
            note_index += 1
            return note_index

        for _, note in enumerate(self._chart_data):
            note_type = note["type"]

            if note_type == "BPM":
                bpm = note["bpm"]
                beat = note["beat"]
                self._bpms.append((bpm, beat))
            elif note_type in ["Single", "Directional"]:
                note["time"] = self._beat_to_time(note["beat"])
                note["checkpoint_index"] = get_checkpoint_index()
                note["index"] = get_note_index()
            elif note_type in ["Slide", "Long"]:
                note["index"] = get_note_index()
                for connection in note["connections"]:
                    connection["time"] = self._beat_to_time(connection["beat"])
                    if not connection.get("hidden", False):
                        connection["checkpoint_index"] = get_checkpoint_index()
            else:
                pass
        self._logger.debug(
            f"_chart_to_time_chart: Succeed: {len(self._chart_data)} notes"
        )

    def notes_to_actions(
            self,
            screen_resolution: tuple[int, int],
            default_move_slice_size,
            humanize: bool = True,
            variation: str = "off",
            avoid_full_combo: bool = False,
    ):
        self.screen_resolution = screen_resolution
        notes: list[dict] = self._chart_data
        timing, position = VARIATION_PROFILES[variation]
        offsets = {}
        first_time = 0
        omitted = None
        if timing or avoid_full_combo:
            fixed_times = {
                part["time"] for note in notes for part in note.get("connections", ())
            }
            fixed_times.update(
                note["time"] for note in notes
                if note["type"] == "Directional" or (note["type"] == "Single" and note.get("flick"))
            )
            singles = [note for note in notes if note["type"] == "Single" and not note.get("flick")]
            times = sorted(fixed_times | {note["time"] for note in singles})
            first_time = times[0] if times else 0
            if avoid_full_combo:
                counts = Counter(note["time"] for note in singles)
                omitted = max((note for note in singles if note["time"] > first_time
                               and counts[note["time"]] == 1 and note["time"] not in fixed_times),
                              key=lambda note: note["time"], default=None)
                if omitted is None:
                    raise ValueError("谱面没有可跳过且不影响首音定位的单键")
            if timing:
                for i, value in enumerate(times[1:], 1):
                    if value not in fixed_times:
                        # Keep close events in chart order and give chords a shared offset.
                        next_gap = times[i + 1] - value if i + 1 < len(times) else timing * 3
                        limit = min(timing, (value - times[i - 1]) / 3, next_gap / 3)
                        offsets[value] = max(-limit, min(limit, random.gauss(0, timing / 3)))

        def get_lane_position(lane: int) -> tuple[int, int]:
            lane_config = util.get_runtime_info(screen_resolution)["lane"]
            return (
                lane_config["start_x"] + (lane + 0.5) * lane_config["w"],
                lane_config["h"],
            )

        actions = []
        available_fingers = [
            {
                "id": i,
                "occupied_time": [],
            }
            for i in range(1, 6)
        ]

        def get_finger(from_time, to_time) -> int:
            selected = None
            for finger in available_fingers:
                occupied = finger["occupied_time"]
                if any(
                        to_time > occupied_from and from_time < occupied_to
                        for occupied_from, occupied_to in occupied
                ):
                    continue
                # Prefer a different contact when a slide tail and a tap land together.
                if any(
                        abs(to_time - occupied_from) <= _SAME_TIME_MS
                        or abs(from_time - occupied_to) <= _SAME_TIME_MS
                        for occupied_from, occupied_to in occupied
                ):
                    if selected is None:
                        selected = finger
                    continue
                selected = finger
                break
            if selected is None:
                raise ValueError(f"谱面在 {from_time:.3f} ms 超出可用触点数")
            selected["occupied_time"].append((from_time, to_time))
            return selected["id"]

        def add_tap(note_index, from_time, duration, pos):
            finger = get_finger(from_time, from_time + duration)
            actions.extend(
                [
                    {
                        "finger": finger,
                        "type": "down",
                        "time": from_time,
                        "pos": pos,
                        "note": note_index,
                    },
                    {
                        "finger": finger,
                        "type": "up",
                        "time": from_time + duration,
                        "note": note_index,
                    },
                ]
            )

        def split_number(num, part_size):
            cur = 0
            # A floating-point remainder must not schedule a move after the slide ends.
            while num - cur > part_size + _SAME_TIME_MS:
                yield cur, part_size
                cur += part_size
            yield cur, num - cur

        def add_smooth_move(
                note_index,
                finger,
                from_time,
                duration,
                from_,
                to,
                slice_size=default_move_slice_size,
                down=True,
                up=True,
        ):
            to_time = from_time + duration
            from_x, from_y = from_
            to_x, to_y = to
            slices = split_number(duration, slice_size)
            x_size = (to_x - from_x) / duration
            y_size = (to_y - from_y) / duration

            result = []
            if down:
                result.append(
                    {
                        "finger": finger,
                        "type": "down",
                        "time": from_time,
                        "pos": from_,
                        "note": note_index,
                    }
                )
            for i, (cur_slice_start, cur_slice_size) in enumerate(slices):
                result.append(
                    {
                        "finger": finger,
                        "type": "move",
                        "time": 0.00001 + from_time + cur_slice_start,
                        "to": (
                            from_x + x_size * (cur_slice_size + cur_slice_start),
                            from_y + y_size * (cur_slice_size + cur_slice_start),
                        ),
                        "note": note_index,
                    }
                )
            if up:
                result.append(
                    {
                        "finger": finger,
                        "type": "up",
                        "time": to_time,
                        "note": note_index,
                    },
                )
            actions.extend(result)

        for note in notes:
            if note is omitted:
                continue
            note_data = note
            note_type = note_data["type"]
            note_index = note_data.get("index", None)

            time_offset = 0
            if humanize and not timing:
                time_offset = random.gauss(0, 15)
                time_offset = max(-10.0, min(50.0, time_offset))

            if note_type == "Single":
                scheduled = note_data["time"]
                time_ = scheduled + offsets.get(scheduled, time_offset)
                from_lane = note_data["lane"]
                pos = get_lane_position(from_lane)
                if position and scheduled in offsets and not note_data.get("flick"):
                    dx = max(-position, min(position, random.gauss(0, position / 3)))
                    pos = (pos[0] + dx, pos[1])

                if note_data.get("flick"):
                    finger = get_finger(time_, time_ + 80)
                    add_smooth_move(
                        note_index, finger, time_, 80, pos, (pos[0], pos[1] - 300)
                    )
                else:
                    add_tap(note_index, time_, 50, pos)

            elif note_type == "Directional":
                time_ = note_data["time"]
                fromlane = note_data["lane"]
                width = note_data["width"]
                direction = note_data["direction"]
                if direction == "Right":
                    tolane = fromlane + width
                else:
                    tolane = fromlane - width
                finger = get_finger(time_, time_ + 80)

                add_smooth_move(
                    note_index,
                    finger,
                    time_,
                    80,
                    get_lane_position(fromlane),
                    get_lane_position(tolane),
                )
            elif note_type in ["Long", "Slide"]:
                from_lane = note_data["connections"][0]["lane"]
                from_pos = get_lane_position(from_lane)
                from_time = note_data["connections"][0]["time"]
                if len(note_data["connections"]) == 1:
                    add_tap(note_index, from_time, 50, from_pos)
                    continue
                to_time = note_data["connections"][-1]["time"]

                end_flick = note_data["connections"][-1].get("flick")
                if end_flick:
                    finger_end_time = to_time + 80
                else:
                    finger_end_time = to_time
                finger = get_finger(
                    from_time,
                    finger_end_time,
                )
                actions.append(
                    {
                        "finger": finger,
                        "type": "down",
                        "time": from_time,
                        "pos": from_pos,
                        "note": note_index,
                    }
                )

                end_pos = None

                for i, connection in enumerate(note_data["connections"]):
                    if i != len(note_data["connections"]) - 1:
                        next_connection = note_data["connections"][i + 1]
                        if connection["lane"] != next_connection["lane"]:
                            add_smooth_move(
                                note_index,
                                finger,
                                connection["time"],
                                next_connection["time"] - connection["time"],
                                get_lane_position(connection["lane"]),
                                get_lane_position(next_connection["lane"]),
                                down=False,
                                up=False,
                            )
                    else:
                        end_pos = get_lane_position(connection["lane"])

                if end_flick:
                    add_smooth_move(
                        note_index,
                        finger,
                        to_time,
                        80,
                        end_pos,
                        (end_pos[0], end_pos[1] - 300),
                        down=False,
                        up=False,
                    )
                actions.append(
                    {
                        "finger": finger,
                        "type": "up",
                        "time": finger_end_time,
                        "note": note_index,
                    }
                )
            else:
                logging.debug(f"notes_to_actions: Unknown type: {note_type}")

        actions.sort(key=lambda x: (x["time"], x["type"] != "up"))
        actions: list[dict]

        actions_with_wait: list[dict] = []
        for i, action in enumerate(actions):
            actions_with_wait.append(action)
            if i != len(actions) - 1:
                current_time = action["time"]
                next_time = actions[i + 1]["time"]

                if next_time - current_time > _SAME_TIME_MS:
                    actions_with_wait.append(
                        {
                            "type": "wait",
                            "time": current_time,
                            "length": next_time - current_time,
                        }
                    )
            else:
                pass

        [
            action.setdefault("index", index)
            for index, action in enumerate(actions_with_wait)
        ]
        self.actions = actions_with_wait

    def actions_to_MNTcmd(self, resolution, orientation, offset_info, size=50):
        self.command_builder = CommandBuilder()
        builder = self.command_builder
        actions = self.actions[
            self.actions_to_cmd_index: self.actions_to_cmd_index + size
        ]
        commands = self._commands
        pending_contacts = set()

        up_offset = offset_info.get("up", 0)
        down_offset = offset_info.get("down", 0)
        move_offset = offset_info.get("move", 0)
        wait_offset = offset_info.get("wait", 0)
        interval_offset = offset_info.get("interval", 0)

        def append(command_to_append, action=None):
            commands.append(
                {
                    "command": command_to_append,
                    "action": action,
                }
            )

        def round_tuple(target):
            return tuple(round(x) for x in target)

        def commit():
            append(builder.commit())
            pending_contacts.clear()

        for action in actions:
            action_type = action["type"]
            action_index = action["index"]

            self._a2c_offset += interval_offset

            if action_type != "wait":
                finger = action["finger"]
                # EvATive7 accepts only one operation per contact in each commit.
                if finger in pending_contacts:
                    commit()
                pending_contacts.add(finger)

            if action_type == "down":
                self._a2c_offset += down_offset
                append(
                    builder.down(
                        finger,
                        *util.androidxy_to_MNTxy(
                            round_tuple(action["pos"]), resolution, orientation
                        ),
                        1,
                    ),
                    action_index,
                )
            elif action_type == "move":
                self._a2c_offset += move_offset
                append(
                    builder.move(
                        finger,
                        *util.androidxy_to_MNTxy(
                            round_tuple(action["to"]), resolution, orientation
                        ),
                        1,
                    ),
                    action_index,
                )

            elif action_type == "up":
                self._a2c_offset += up_offset
                append(builder.up(finger), action_index)

            elif action_type == "wait":
                self._a2c_offset += wait_offset
                wait_for = action["length"]

                OFFSET_LIMIT = 1
                offset_adjust = min(
                    wait_for,
                    min(OFFSET_LIMIT, max(-OFFSET_LIMIT, self._a2c_offset)),
                )
                # self._logger.debug(
                #    f"self._a2c_offset: {self._a2c_offset}, wait_for: {wait_for}, adjust: {offset_adjust}"
                # )
                wait_for -= offset_adjust
                self._a2c_offset -= offset_adjust

                LOSS_LIMIT = 2
                rounded_loss_adjust = min(
                    wait_for,
                    min(LOSS_LIMIT, max(-LOSS_LIMIT, self._a2c_rounded_loss)),
                )
                wait_for -= rounded_loss_adjust
                self._a2c_rounded_loss -= rounded_loss_adjust

                rounded_waitfor = round(wait_for)
                self._a2c_rounded_loss -= wait_for - rounded_waitfor
                if rounded_waitfor > 0.01:
                    commit()
                    append(builder.wait(rounded_waitfor))

        self.actions_to_cmd_index += size

    def dump_debug_config(self):
        dump_path = Path("debug/dump")
        dump_path.mkdir(parents=True, exist_ok=True)
        (
                dump_path / f"{self._song_name}-{self._difficulty}-{time.time()}.yml"
        ).write_text(
            yaml.safe_dump(
                {
                    "song_name": self._song_name,
                    "song_id": self._id_,
                    "chart": self._chart_data,
                    "actions": self.actions,
                    "commands": self._commands,
                },
                sort_keys=False,
                allow_unicode=True,
                indent=2,
            ),
            "utf-8",
        )

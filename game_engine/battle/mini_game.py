import random
import time
import uuid

from game_engine.core.constants import (
    BATTLE_RESULT_DISPLAY_SECONDS,
    BUTTON_A,
    BUTTON_B,
    BUTTON_C,
)


class MiniGame:
    """호스트가 판정하는 배틀 전 네 버튼 입력 대결."""

    timeout_seconds = 10

    def __init__(self, battle_id: str, player_ids: tuple[str, str]):
        self.battle_id = battle_id
        self.mini_game_id = uuid.uuid4().hex
        self.sequence = random.choices((BUTTON_A, BUTTON_B, BUTTON_C), k=4)
        self.next_index = dict.fromkeys(player_ids, 0)
        self.deadline = time.time() + self.timeout_seconds
        self._deadline_mono = time.monotonic() + self.timeout_seconds
        self.winner_player_id = None
        self.reason = None
        self._result_until = None
        self._replies = {}

    def check_timeout(self) -> bool:
        if self.reason is not None or time.monotonic() < self._deadline_mono:
            return False
        self._finish(None, "timeout")
        return True

    def press(self, player_id: str, input_index: int, button: str, message_id=None) -> dict:
        key = (player_id, message_id)
        if message_id is not None and (previous := self._replies.get(key)) is not None:
            return {"status": "duplicate"} if previous["status"] == "accepted" else previous

        self.check_timeout()
        index = self.next_index.get(player_id)
        if self.reason is not None:
            result = {"status": "error", "code": "INVALID_STATE", "message": "Mini-game has ended"}
        elif index is None:
            result = {"status": "error", "code": "NOT_AUTHORIZED", "message": "Unknown player"}
        elif type(input_index) is not int or input_index != index:
            result = {"status": "error", "code": "INVALID_PAYLOAD", "message": "Unexpected input index"}
        elif button != self.sequence[index]:
            result = {"status": "error", "code": "INVALID_PAYLOAD", "message": "Wrong button. Try again."}
        else:
            self.next_index[player_id] += 1
            if self.next_index[player_id] == len(self.sequence):
                self._finish(player_id, "completed")
            result = {"status": "accepted"}

        if message_id is not None:
            self._replies[key] = result
        return result

    def _finish(self, winner_player_id, reason):
        self.winner_player_id = winner_player_id
        self.reason = reason
        self._result_until = time.monotonic() + BATTLE_RESULT_DISPLAY_SECONDS

    def result_display_finished(self) -> bool:
        return self._result_until is not None and time.monotonic() >= self._result_until

    def to_dict(self) -> dict:
        state = {
            "battle_id": self.battle_id,
            "mini_game_id": self.mini_game_id,
            "phase": "start" if self.reason is None else "result",
            "sequence": list(self.sequence),
            "timeout_seconds": self.timeout_seconds,
            "deadline": self.deadline,
            "players": [
                {"player_id": player_id, "next_input_index": index}
                for player_id, index in self.next_index.items()
            ],
        }
        if self.reason is not None:
            state.update(winner_player_id=self.winner_player_id, reason=self.reason)
        return state

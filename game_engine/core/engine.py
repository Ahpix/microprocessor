from __future__ import annotations
import time
import threading
from typing import Dict, Any, Optional, Callable, TYPE_CHECKING
from game_engine.core.tamagotchi import Tamagotchi
from game_engine.core.constants import (
    MODE_HOME,
    MODE_SLEEP,
    MODE_MINI_GAME,
    MODE_BATTLE,
    VALID_MODES,
    MENU_FEED,
    MENU_PLAY,
    MENU_SLEEP,
    MENU_BATTLE,
    HOME_MENU_SEQUENCE,
    BUTTON_A,
    BUTTON_B,
    BUTTON_C,
    LED_THRESHOLD,
    LED_BLINK_PERIOD_MS,
    MOVE_ATTACK,
    MOVE_DEFEND,
    MOVE_SKILL,
    BATTLE_PHASE_RESULT,
    BATTLE_PHASE_ENDED,
    END_REASON_DISCONNECT,
)

if TYPE_CHECKING:
    from game_engine.battle.battle_manager import BattleManager


class GameEngine:
    """
    게임 엔진 코어 컨트롤러 (protocol.md 4~7절 및 9절 준수)
    - 캐릭터 상태 및 생명주기 관리
    - 모드 FSM (home, sleep, mini_game, battle)
    - 버튼 입력 A/B/C 처리 및 디스패치
    - state 스냅샷 및 state_version 단조 증가 관리
    - led_command 생성
    - 스레드 안전성(threading.Lock) 보장
    """

    def __init__(
        self,
        tamagotchi: Optional[Tamagotchi] = None,
        device_id: str = "pi01",
        on_state_change: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_led_command: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_guest_battle_input: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ):
        self.lock = threading.RLock()
        self.device_id = device_id
        self.tamagotchi = tamagotchi if tamagotchi is not None else Tamagotchi("Tama", pet_id="pet01")

        # UI 모드 및 선택 메뉴 (protocol.md 4절)
        # 불변조건: mode가 home일 때만 selected_menu가 문자열, 그 외에는 None
        self.mode = MODE_SLEEP if self.tamagotchi.is_sleeping else MODE_HOME
        self.selected_menu = None if self.mode == MODE_SLEEP else MENU_FEED
        self._last_care_action: Optional[Dict[str, Any]] = None

        # 배틀 매니저 (호스트일 때 사용) 및 게스트 배틀 상태 (게스트일 때 사용)
        self.battle_manager: Optional[BattleManager] = None
        self.guest_battle_state: Optional[Dict[str, Any]] = None
        self._guest_pending_move: Optional[str] = None
        self._guest_pending_turn: Optional[int] = None

        # 상태 버전 (클라이언트에 보이는 상태가 변경될 때마다 증가)
        self.state_version = 1
        self._published_care_state = self._visible_care_state()

        # 연결 상태 (Heartbeat 기준)
        self.is_connected = True

        # 최근 처리한 message_id 캐시 (중복 방지: protocol.md 9절 최소 60초)
        self._processed_message_ids: Dict[str, tuple[float, Optional[Dict[str, Any]]]] = {}
        # 보상 중복 적용 방지 (battle_id 기준 1회)
        self._rewarded_battle_ids: set[str] = set()
        self.last_battle_end_payload: Optional[Dict[str, Any]] = None

        # 이벤트 콜백
        self.on_state_change = on_state_change
        self.on_led_command = on_led_command
        self.on_guest_battle_input = on_guest_battle_input

    def _mark_state_changed(self):
        """상태 변경 플래그: state_version 증가 및 등록된 콜백 실행"""
        self.state_version += 1

        if self.on_state_change:
            try:
                self.on_state_change(self._get_state_unlocked())
            except Exception:
                pass

        self._published_care_state = self._visible_care_state()

        if self.on_led_command:
            try:
                self.on_led_command(self._generate_led_command_unlocked())
            except Exception:
                pass

    def _visible_care_state(self):
        pet = self.tamagotchi
        return (round(pet.satiety), round(pet.happiness), round(pet.energy), pet.is_alive, pet.is_sleeping)

    def _get_state_unlocked(self) -> Dict[str, Any]:
        pet = self.tamagotchi.to_pet_dict()
        # 수면 중이면서 수면 시간이 종료되었는지 검사하여 모드 자동 동기화
        if self.mode == MODE_SLEEP and not pet["is_sleeping"]:
            self.mode = MODE_HOME
            self.selected_menu = MENU_FEED

        if self.battle_manager is not None:
            battle_data = self.battle_manager.to_dict()
        else:
            battle_data = self.guest_battle_state

        ui = {
            "mode": self.mode,
            "selected_menu": self.selected_menu if self.mode == MODE_HOME else None,
        }
        if self._last_care_action is not None:
            ui["last_care_action"] = self._last_care_action.copy()

        return {
            "state_version": self.state_version,
            "pet": pet,
            "ui": ui,
            "battle": battle_data,
        }

    def get_state(self) -> Dict[str, Any]:
        """protocol.md 4절 전체 게임 상태 (state) 반환"""
        with self.lock:
            return self._get_state_unlocked()

    def _generate_led_command_unlocked(self) -> Dict[str, Any]:
        pet = self.tamagotchi.to_pet_dict()

        def _get_stat_led(val: int) -> Dict[str, Any]:
            if not pet["is_alive"]:
                return {"mode": "off"}
            if val > LED_THRESHOLD:
                return {"mode": "on"}
            return {"mode": "blink", "period_ms": LED_BLINK_PERIOD_MS}

        conn_led = (
            {"mode": "on"}
            if self.is_connected
            else {"mode": "blink", "period_ms": LED_BLINK_PERIOD_MS}
        )

        return {
            "leds": {
                "satiety": _get_stat_led(pet["satiety"]),
                "happiness": _get_stat_led(pet["happiness"]),
                "energy": _get_stat_led(pet["energy"]),
                "connection": conn_led,
            }
        }

    def generate_led_command(self) -> Dict[str, Any]:
        """protocol.md 7절 LED 출력 명령 생성"""
        with self.lock:
            return self._generate_led_command_unlocked()

    def set_connection_status(self, is_connected: bool):
        """연결 상태 변경 (연결 LED 갱신)"""
        with self.lock:
            if self.is_connected != is_connected:
                self.is_connected = is_connected
                self._mark_state_changed()

    def update_tick(self):
        """
        주기적 엔진 틱 (1초 주기 호출 권장)
        - 시간 경과 감쇄 반영
        - 수면 자동 기상 확인
        - 배틀 선택 마감 및 결과 표시 종료 처리
        """
        with self.lock:
            pet = self.tamagotchi
            pet._update_stats()
            if self.mode in (MODE_HOME, MODE_SLEEP):
                if self.mode == MODE_SLEEP and not pet.is_sleeping:
                    self.mode = MODE_HOME
                    self.selected_menu = MENU_FEED
                if self._visible_care_state() != self._published_care_state:
                    self._mark_state_changed()
                return

            battle = self.battle_manager
            if battle is None:
                return

            if self.mode == MODE_MINI_GAME:
                if battle.mini_game.check_timeout():
                    self._mark_state_changed()
                elif battle.mini_game.result_display_finished():
                    battle.finish_mini_game()
                    self.mode = MODE_BATTLE
                    self._mark_state_changed()
                return

            if self.mode != MODE_BATTLE:
                return

            if battle.check_timeout():
                self._mark_state_changed()
            elif battle.result_display_finished():
                if battle.phase == BATTLE_PHASE_RESULT:
                    battle.next_turn()
                    self._mark_state_changed()
                elif battle.phase == BATTLE_PHASE_ENDED:
                    self.end_battle()

    def handle_button_event(self, button: str, event: str = "press", message_id: Optional[str] = None) -> Dict[str, Any]:
        """
        버튼 입력 처리 (protocol.md 5절 및 9절 중복 방지)
        반환: {"status": "accepted" | "duplicate" | "error", "error_code": Optional[str], "message": Optional[str]}
        """
        if event != "press":
            return {"status": "error", "code": "INVALID_PAYLOAD", "message": "Only 'press' event is supported in v1"}

        if button not in (BUTTON_A, BUTTON_B, BUTTON_C):
            return {"status": "error", "code": "INVALID_PAYLOAD", "message": "Button must be A, B, or C"}

        with self.lock:
            # 중복 message_id 검사 (최근 60초)
            now = time.monotonic()
            if message_id:
                # 60초 초과된 과거 캐시 정리
                self._processed_message_ids = {
                    mid: entry for mid, entry in self._processed_message_ids.items() if now - entry[0] < 60.0
                }
                previous = self._processed_message_ids.get(message_id)
                if previous is not None:
                    return previous[1] or {"status": "duplicate", "message": "Duplicate request"}
                self._processed_message_ids[message_id] = (now, None)

            # 사망 캐릭터 가드 (protocol.md 4절: 사망한 캐릭터의 일반 육성·배틀 입력 거절)
            if not self.tamagotchi.is_alive:
                return {"status": "error", "code": "INVALID_STATE", "message": "Pet is not alive"}

            if self.mode == MODE_MINI_GAME:
                if self.battle_manager is not None:
                    mini_game = self.battle_manager.mini_game
                    result = self._apply_mini_game_input(
                        mini_game, self.battle_manager.host_player_id,
                        mini_game.next_index[self.battle_manager.host_player_id], button,
                    )
                    if message_id and result["status"] == "error":
                        self._processed_message_ids[message_id] = (now, result)
                    return result
                elif self.guest_battle_state is not None:
                    return self._forward_guest_mini_game_input(button)
                return {"status": "error", "code": "INVALID_STATE", "message": "No active mini-game"}

            # 모드별 입력 처리
            changed = False
            if self.mode == MODE_HOME:
                changed = self._handle_button_home(button)
            elif self.mode == MODE_SLEEP:
                changed = self._handle_button_sleep(button)
            elif self.mode == MODE_BATTLE:
                if self.battle_manager is not None:
                    changed = self._handle_button_battle(button)
                elif self.guest_battle_state is not None:
                    return self._forward_guest_battle_choice(button)
                else:
                    return {"status": "error", "code": "INVALID_STATE", "message": "No active battle"}

            if changed:
                self._mark_state_changed()

            return {"status": "accepted"}

    def _handle_button_home(self, button: str) -> bool:
        """홈 모드 입력 처리: protocol.md 5절 표 기준"""
        if button == BUTTON_A:
            # A: 다음 메뉴 (feed -> play -> sleep -> battle -> feed)
            idx = HOME_MENU_SEQUENCE.index(self.selected_menu) if self.selected_menu in HOME_MENU_SEQUENCE else 0
            self.selected_menu = HOME_MENU_SEQUENCE[(idx + 1) % len(HOME_MENU_SEQUENCE)]
            return True

        elif button == BUTTON_B:
            # B: 선택 / 확인
            if self.selected_menu in (MENU_FEED, MENU_PLAY):
                action = self.tamagotchi.feed if self.selected_menu == MENU_FEED else self.tamagotchi.play
                if not action():
                    return False
                self._last_care_action = {"type": self.selected_menu, "version": self.state_version + 1}
                return True

            elif self.selected_menu == MENU_SLEEP:
                if self.tamagotchi.sleep():
                    self.mode = MODE_SLEEP
                    self.selected_menu = None
                    return True
                return False

            elif self.selected_menu == MENU_BATTLE:
                # 배틀 모드 진입 요청 (호스트 또는 대기 상태)
                return False

        elif button == BUTTON_C:
            # C: 취소 / 상태 보기 -> feed로 되돌리고 상태 리프레시
            self.selected_menu = MENU_FEED
            return True

        return False

    def _handle_button_sleep(self, button: str) -> bool:
        """수면 모드 입력 처리: protocol.md 5절 (B로 깨우기, A/C 동작 없음)"""
        if button == BUTTON_B:
            if self.tamagotchi.wake():
                self.mode = MODE_HOME
                self.selected_menu = MENU_FEED
                return True
        return False

    def _handle_button_battle(self, button: str) -> bool:
        """배틀 모드 입력 처리: protocol.md 5절 (A=attack, B=defend, C=skill)"""
        if not self.battle_manager:
            return False

        move_map = {
            BUTTON_A: MOVE_ATTACK,
            BUTTON_B: MOVE_DEFEND,
            BUTTON_C: MOVE_SKILL,
        }
        move = move_map.get(button)
        if not move:
            return False

        res = self.battle_manager.choose(
            player_id=self.tamagotchi.pet_id,
            move=move,
            turn=self.battle_manager.turn,
        )
        return res.get("success", False)

    # ===== 배틀 생명주기 관리 =====

    def handle_mini_game_input(self, battle_id, mini_game_id, player_id, input_index, button, message_id):
        """게스트 입력을 GPIO 입력과 동일한 미니게임에 적용한다."""
        with self.lock:
            battle = self.battle_manager
            if (self.mode != MODE_MINI_GAME or battle is None or battle.battle_id != battle_id
                    or battle.mini_game.mini_game_id != mini_game_id):
                return {"status": "error", "code": "STALE_TURN", "message": "No matching mini-game"}
            return self._apply_mini_game_input(battle.mini_game, player_id, input_index, button, message_id)

    def _apply_mini_game_input(self, mini_game, player_id, input_index, button, message_id=None):
        previous_reason = mini_game.reason
        result = mini_game.press(player_id, input_index, button, message_id)
        if result["status"] == "accepted" or mini_game.reason != previous_reason:
            self._mark_state_changed()
        return result

    def handle_battle_choice(self, battle_id, player_id, move, turn):
        with self.lock:
            battle = self.battle_manager
            if battle is None or battle.battle_id != battle_id:
                return {"success": False, "error_code": "INVALID_STATE", "message": "No active battle"}
            result = battle.choose(player_id, move, turn)
            if result["success"]:
                self._mark_state_changed()
            return result

    def start_battle(self, battle_manager: BattleManager):
        """배틀 시작 및 모드 전환"""
        with self.lock:
            self.battle_manager = battle_manager
            self.mode = MODE_MINI_GAME if battle_manager.mini_game is not None else MODE_BATTLE
            self.selected_menu = None
            self._mark_state_changed()

    def end_battle(self):
        """배틀 종료 후 보상 적용 및 홈 모드로 복귀 (protocol.md 10.6절)"""
        with self.lock:
            battle = self.battle_manager
            if battle is not None and battle.phase == BATTLE_PHASE_ENDED:
                end_payload = battle.get_battle_end_payload()
                if (
                    battle.end_reason != END_REASON_DISCONNECT
                    and battle.battle_id not in self._rewarded_battle_ids
                ):
                    for p in end_payload.get("players", []):
                        if p.get("player_id") == self.tamagotchi.pet_id:
                            delta = int(p.get("happiness_delta", 0))
                            self.tamagotchi.happiness = self.tamagotchi._clamp(
                                self.tamagotchi.happiness + delta
                            )
                            break
                    self._rewarded_battle_ids.add(battle.battle_id)
                self.last_battle_end_payload = end_payload

            self.battle_manager = None
            self.mode = MODE_HOME
            self.selected_menu = MENU_FEED
            self._mark_state_changed()

    def abort_battle(self, reason: str = END_REASON_DISCONNECT) -> Optional[Dict[str, Any]]:
        """게스트 연결 끊김 등으로 진행 중인 배틀을 무효 종료하고 홈으로 복귀한다."""
        with self.lock:
            battle = self.battle_manager
            if battle is None:
                return None

            battle.phase = BATTLE_PHASE_ENDED
            battle.deadline = None
            battle.winner_player_id = None
            battle.end_reason = reason
            end_payload = battle.get_battle_end_payload()
            self.last_battle_end_payload = end_payload

            self.battle_manager = None
            self.mode = MODE_HOME
            self.selected_menu = MENU_FEED
            self._mark_state_changed()
            return end_payload

    # ===== 게스트(Peer Client) 배틀 동기화 및 입력 포워딩 =====

    @property
    def is_guest_battle(self) -> bool:
        with self.lock:
            return self.guest_battle_state is not None and self.battle_manager is None

    def _forward_guest_mini_game_input(self, button: str) -> Dict[str, Any]:
        battle = self.guest_battle_state or {}
        mini_game = battle.get("mini_game")
        if not mini_game or mini_game.get("phase") != "start":
            return {"status": "error", "code": "INVALID_STATE", "message": "Mini-game is not accepting input"}

        input_index = 0
        for p in mini_game.get("players", []):
            if p.get("player_id") == self.tamagotchi.pet_id:
                input_index = int(p.get("next_input_index", 0))
                break

        payload = {
            "battle_id": battle.get("battle_id"),
            "mini_game_id": mini_game.get("mini_game_id"),
            "player_id": self.tamagotchi.pet_id,
            "input_index": input_index,
            "button": button,
        }
        if self.on_guest_battle_input:
            self.on_guest_battle_input("mini_game_input", payload)
        return {"status": "accepted"}

    def _forward_guest_battle_choice(self, button: str) -> Dict[str, Any]:
        battle = self.guest_battle_state or {}
        if battle.get("phase") != "choosing":
            return {"status": "error", "code": "INVALID_STATE", "message": "Not in choosing phase"}

        move_map = {
            BUTTON_A: MOVE_ATTACK,
            BUTTON_B: MOVE_DEFEND,
            BUTTON_C: MOVE_SKILL,
        }
        move = move_map.get(button)
        if not move:
            return {"status": "error", "code": "INVALID_PAYLOAD", "message": "Invalid button"}

        turn = battle.get("turn", 1)
        for p in battle.get("players", []):
            if p.get("player_id") == self.tamagotchi.pet_id:
                if p.get("has_chosen") or (self._guest_pending_turn == turn and self._guest_pending_move is not None):
                    return {"status": "error", "code": "INVALID_STATE", "message": "Move already chosen for this turn"}
                if move == MOVE_SKILL and not p.get("skill_available", True):
                    return {"status": "error", "code": "SKILL_COOLDOWN", "message": "Skill is on cooldown"}
                break

        self._guest_pending_turn = turn
        self._guest_pending_move = move
        payload = {
            "battle_id": battle.get("battle_id"),
            "turn": turn,
            "player_id": self.tamagotchi.pet_id,
            "move": move,
        }
        if self.on_guest_battle_input:
            self.on_guest_battle_input("choose", payload)
        return {"status": "accepted"}

    def sync_guest_battle(self, battle_state: Optional[Dict[str, Any]]):
        """호스트로부터 수신한 battle 상태를 게스트 엔진에 동기화한다."""
        with self.lock:
            if self.battle_manager is not None:
                return

            if battle_state is None:
                if self.guest_battle_state is not None:
                    self.guest_battle_state = None
                    self._guest_pending_move = None
                    self._guest_pending_turn = None
                    self.mode = MODE_HOME
                    self.selected_menu = MENU_FEED
                    self._mark_state_changed()
                return

            self.guest_battle_state = battle_state
            if battle_state.get("phase") != "choosing" or battle_state.get("turn") != self._guest_pending_turn:
                self._guest_pending_move = None
                self._guest_pending_turn = None

            mini_game = battle_state.get("mini_game")
            if mini_game is not None or battle_state.get("phase") == "mini_game":
                self.mode = MODE_MINI_GAME
            else:
                self.mode = MODE_BATTLE
            self.selected_menu = None
            self._mark_state_changed()

    def apply_guest_battle_end(self, end_payload: Dict[str, Any]):
        """호스트로부터 수신한 battle_end 결과를 게스트 캐릭터에 반영하고 홈으로 복귀한다."""
        with self.lock:
            battle_id = end_payload.get("battle_id")
            reason = end_payload.get("reason")
            if (
                battle_id
                and reason != END_REASON_DISCONNECT
                and battle_id not in self._rewarded_battle_ids
            ):
                for p in end_payload.get("players", []):
                    if p.get("player_id") == self.tamagotchi.pet_id:
                        delta = int(p.get("happiness_delta", 0))
                        self.tamagotchi.happiness = self.tamagotchi._clamp(
                            self.tamagotchi.happiness + delta
                        )
                        break
                self._rewarded_battle_ids.add(battle_id)

            self.last_battle_end_payload = end_payload
            self.guest_battle_state = None
            self._guest_pending_move = None
            self._guest_pending_turn = None
            self.mode = MODE_HOME
            self.selected_menu = MENU_FEED
            self._mark_state_changed()

    def abort_guest_battle(self, reason: str = END_REASON_DISCONNECT) -> Optional[Dict[str, Any]]:
        """호스트 연결 끊김 등으로 게스트 배틀을 무효 종료한다."""
        with self.lock:
            if self.guest_battle_state is None:
                return None

            battle = self.guest_battle_state
            end_payload = {
                "battle_id": battle.get("battle_id"),
                "winner_player_id": None,
                "reason": reason,
                "players": [
                    {
                        "player_id": p.get("player_id"),
                        "final_hp": p.get("hp", 0),
                        "happiness_delta": 0,
                    }
                    for p in battle.get("players", [])
                ],
            }
            self.last_battle_end_payload = end_payload
            self.guest_battle_state = None
            self._guest_pending_move = None
            self._guest_pending_turn = None
            self.mode = MODE_HOME
            self.selected_menu = MENU_FEED
            self._mark_state_changed()
            return end_payload

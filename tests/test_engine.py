import time
from types import SimpleNamespace

import pytest
from game_engine.core.tamagotchi import Tamagotchi
from game_engine.core.engine import GameEngine
from game_engine.core.constants import (
    MODE_HOME,
    MODE_SLEEP,
    MODE_BATTLE,
    MENU_FEED,
    MENU_PLAY,
    MENU_SLEEP,
    MENU_BATTLE,
    BUTTON_A,
    BUTTON_B,
    BUTTON_C,
    BATTLE_PHASE_CHOOSING,
    BATTLE_PHASE_ENDED,
    BATTLE_PHASE_RESULT,
    MOVE_DEFEND,
    MOVE_SKILL,
)
from game_engine.battle.battle_manager import BattleManager


def test_initial_state():
    engine = GameEngine()
    state = engine.get_state()

    assert state["state_version"] == 1
    assert state["ui"]["mode"] == MODE_HOME
    assert state["ui"]["selected_menu"] == MENU_FEED
    assert state["battle"] is None
    assert state["pet"]["pet_id"] == "pet01"


def test_care_action_versions_track_successful_inputs():
    updates = []
    engine = GameEngine(on_state_change=updates.append)
    assert "last_care_action" not in engine.get_state()["ui"]

    engine.handle_button_event(BUTTON_B, message_id="feed")
    feed = updates[-1]
    assert feed["pet"]["satiety"] == 100
    assert feed["ui"]["last_care_action"] == {"type": MENU_FEED, "version": feed["state_version"]}
    engine.handle_button_event(BUTTON_B, message_id="feed")
    assert len(updates) == 1

    engine.handle_button_event(BUTTON_A)
    assert updates[-1]["ui"]["last_care_action"] == feed["ui"]["last_care_action"]
    engine.handle_button_event(BUTTON_B)
    play = updates[-1]
    assert play["ui"]["last_care_action"] == {"type": MENU_PLAY, "version": play["state_version"]}

    engine.tamagotchi.energy = 0
    engine.handle_button_event(BUTTON_B)
    assert updates[-1] == play


def test_care_tick_broadcasts_visible_changes_once():
    updates = []
    engine = GameEngine(on_state_change=updates.append)
    engine.update_tick()
    assert updates == []

    engine.tamagotchi.last_update = time.time() - 3600
    current = engine.get_state()
    assert current["pet"]["satiety"] < 100
    engine.update_tick()
    assert updates[-1]["pet"]["satiety"] == current["pet"]["satiety"]
    assert updates[-1]["state_version"] == current["state_version"] + 1
    engine.update_tick()
    assert len(updates) == 1


def test_loaded_sleep_accepts_wake_button():
    pet = Tamagotchi("Tama", pet_id="pet01")
    assert pet.sleep()
    engine = GameEngine(tamagotchi=pet)

    assert engine.get_state()["ui"]["mode"] == MODE_SLEEP
    engine.handle_button_event(BUTTON_B)
    assert engine.get_state()["ui"]["mode"] == MODE_HOME
    assert not pet.is_sleeping


def test_home_menu_navigation():
    engine = GameEngine()

    # A 누르면 메뉴 순환: feed -> play -> sleep -> battle -> feed
    engine.handle_button_event(BUTTON_A)
    assert engine.selected_menu == MENU_PLAY

    engine.handle_button_event(BUTTON_A)
    assert engine.selected_menu == MENU_SLEEP

    engine.handle_button_event(BUTTON_A)
    assert engine.selected_menu == MENU_BATTLE

    engine.handle_button_event(BUTTON_A)
    assert engine.selected_menu == MENU_FEED

    # C 누르면 feed로 초기화
    engine.handle_button_event(BUTTON_A)
    assert engine.selected_menu == MENU_PLAY
    engine.handle_button_event(BUTTON_C)
    assert engine.selected_menu == MENU_FEED


def test_sleep_mode_and_wake():
    engine = GameEngine()

    # Sleep 메뉴로 이동 후 선택
    engine.handle_button_event(BUTTON_A)  # play
    engine.handle_button_event(BUTTON_A)  # sleep
    engine.handle_button_event(BUTTON_B)  # 선택 -> 수면 돌입

    assert engine.mode == MODE_SLEEP
    assert engine.selected_menu is None
    assert engine.tamagotchi.is_sleeping is True

    # 수면 중 A, C는 무시됨
    engine.handle_button_event(BUTTON_A)
    assert engine.mode == MODE_SLEEP
    engine.handle_button_event(BUTTON_C)
    assert engine.mode == MODE_SLEEP

    # B 누르면 깨우기 동작 -> 홈 복귀
    engine.handle_button_event(BUTTON_B)
    assert engine.mode == MODE_HOME
    assert engine.selected_menu == MENU_FEED
    assert engine.tamagotchi.is_sleeping is False


def test_led_command_generation():
    engine = GameEngine()
    led_cmd = engine.generate_led_command()

    # 기본 상태: satiety 100, happiness 50, energy 100 -> 전부 ON (> 30)
    assert led_cmd["leds"]["satiety"]["mode"] == "on"
    assert led_cmd["leds"]["happiness"]["mode"] == "on"
    assert led_cmd["leds"]["energy"]["mode"] == "on"
    assert led_cmd["leds"]["connection"]["mode"] == "on"

    # 스탯 30 이하 시 blink 확인
    engine.tamagotchi.satiety = 20
    led_cmd = engine.generate_led_command()
    assert led_cmd["leds"]["satiety"]["mode"] == "blink"
    assert led_cmd["leds"]["satiety"]["period_ms"] == 1000

    # 연결 해제 시 connection blink 확인
    engine.set_connection_status(False)
    led_cmd = engine.generate_led_command()
    assert led_cmd["leds"]["connection"]["mode"] == "blink"

    # 사망 시 캐릭터 LED는 off
    engine.tamagotchi.is_alive = False
    led_cmd = engine.generate_led_command()
    assert led_cmd["leds"]["satiety"]["mode"] == "off"
    assert led_cmd["leds"]["happiness"]["mode"] == "off"
    assert led_cmd["leds"]["energy"]["mode"] == "off"


def test_duplicate_message_id_rejection():
    engine = GameEngine()
    msg_id = "test-msg-001"

    res1 = engine.handle_button_event(BUTTON_A, message_id=msg_id)
    assert res1["status"] == "accepted"

    # 같은 message_id로 재전송 시 duplicate 반환 및 중복 적용 차단
    res2 = engine.handle_button_event(BUTTON_A, message_id=msg_id)
    assert res2["status"] == "duplicate"


@pytest.fixture
def battle_clock(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(
        "game_engine.battle.battle_manager.time",
        SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now),
    )
    return clock


@pytest.fixture
def battle(battle_clock):
    return BattleManager("b01", "pi01", "pet01", "Tama", "pet02", "Mochi")


@pytest.mark.parametrize("use_timeout", [False, True])
def test_battle_advances_after_showing_turn_result(battle, battle_clock, use_timeout):
    updates = []
    engine = GameEngine(on_state_change=updates.append)
    engine.start_battle(battle)

    if use_timeout:
        engine.handle_button_event(BUTTON_A)
        battle_clock.now = battle.deadline_mono
        engine.update_tick()
        assert battle.last_turn_result["players"][1]["auto_selected"] is True
    else:
        assert battle.choose("pet02", MOVE_SKILL, turn=1)["success"] is True
        engine.handle_button_event(BUTTON_A)

    assert updates[-1]["battle"]["phase"] == BATTLE_PHASE_RESULT
    assert updates[-1]["battle"]["turn"] == 1

    result_deadline = battle_clock.now + 3
    battle_clock.now = result_deadline - 0.5
    engine.update_tick()
    assert engine.get_state()["battle"]["phase"] == BATTLE_PHASE_RESULT

    battle_clock.now = result_deadline
    engine.update_tick()
    state = updates[-1]["battle"]
    assert state["phase"] == BATTLE_PHASE_CHOOSING
    assert state["turn"] == 2
    assert state["deadline"] == battle_clock.now + battle.selection_timeout_seconds
    assert all(not player["has_chosen"] for player in state["players"])

    engine.handle_button_event(BUTTON_B)
    assert battle.players["pet01"].current_move == MOVE_DEFEND


def test_battle_returns_home_after_showing_final_result(battle, battle_clock):
    battle.players["pet02"].hp = 20
    updates = []
    engine = GameEngine(on_state_change=updates.append)
    engine.start_battle(battle)
    assert battle.choose("pet02", MOVE_SKILL, turn=1)["success"] is True
    engine.handle_button_event(BUTTON_A)

    state = updates[-1]
    assert state["ui"]["mode"] == MODE_BATTLE
    assert state["battle"]["phase"] == BATTLE_PHASE_ENDED
    assert state["battle"]["winner_player_id"] == "pet01"

    result_deadline = battle_clock.now + 3
    battle_clock.now = result_deadline - 0.5
    engine.update_tick()
    assert engine.get_state()["battle"]["phase"] == BATTLE_PHASE_ENDED

    battle_clock.now = result_deadline
    engine.update_tick()
    assert updates[-1]["ui"] == {"mode": MODE_HOME, "selected_menu": MENU_FEED}
    assert updates[-1]["battle"] is None
    # 호스트 승리 보상(행복도 +20) 1회 적용 검증 (기본 50 -> 70)
    assert updates[-1]["pet"]["happiness"] == 70

    # 동일 battle_id로 end_battle() 재호출 시 보상 중복 적용 안 됨
    engine.battle_manager = battle
    engine.end_battle()
    assert int(round(engine.tamagotchi.happiness)) == 70


def test_abort_battle_on_disconnect_gives_no_reward(battle):
    updates = []
    engine = GameEngine(on_state_change=updates.append)
    engine.start_battle(battle)
    initial_happiness = int(round(engine.tamagotchi.happiness))

    end_payload = engine.abort_battle()
    assert end_payload is not None
    assert end_payload["reason"] == "disconnect"
    assert end_payload["winner_player_id"] is None
    assert updates[-1]["ui"] == {"mode": MODE_HOME, "selected_menu": MENU_FEED}
    assert updates[-1]["battle"] is None
    assert int(round(engine.tamagotchi.happiness)) == initial_happiness

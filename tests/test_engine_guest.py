from types import SimpleNamespace

from game_engine.core.constants import (
    BUTTON_A,
    BUTTON_B,
    BUTTON_C,
    END_REASON_DISCONNECT,
    END_REASON_HP_ZERO,
    MENU_FEED,
    MODE_BATTLE,
    MODE_HOME,
    MODE_MINI_GAME,
    MOVE_ATTACK,
    MOVE_DEFEND,
    MOVE_SKILL,
)
from game_engine.core.engine import GameEngine
from game_engine.core.tamagotchi import Tamagotchi


def test_guest_battle_sync_and_input_forwarding():
    forwarded = []
    tama = Tamagotchi("Mochi", pet_id="pet02")
    engine = GameEngine(
        tamagotchi=tama,
        device_id="pi02",
        on_guest_battle_input=lambda kind, payload: forwarded.append((kind, payload)),
    )

    # 1. 미니게임 상태 동기화
    engine.sync_guest_battle({
        "battle_id": "b-1",
        "host_device_id": "pi01",
        "phase": "mini_game",
        "turn": 1,
        "max_turns": 10,
        "selection_timeout_seconds": 5,
        "deadline": None,
        "players": [
            {"player_id": "pet01", "name": "Tama", "hp": 100, "max_hp": 100, "skill_available": True, "has_chosen": False},
            {"player_id": "pet02", "name": "Mochi", "hp": 100, "max_hp": 100, "skill_available": True, "has_chosen": False},
        ],
        "mini_game": {
            "battle_id": "b-1",
            "mini_game_id": "mg-1",
            "phase": "start",
            "sequence": ["A", "C", "B", "A"],
            "players": [
                {"player_id": "pet01", "next_input_index": 0},
                {"player_id": "pet02", "next_input_index": 2},
            ],
        },
        "winner_player_id": None,
        "end_reason": None,
    })

    state = engine.get_state()
    assert state["ui"]["mode"] == MODE_MINI_GAME
    assert state["ui"]["selected_menu"] is None
    assert state["battle"]["battle_id"] == "b-1"

    res = engine.handle_button_event(BUTTON_B)
    assert res["status"] == "accepted"
    assert forwarded[-1] == (
        "mini_game_input",
        {
            "battle_id": "b-1",
            "mini_game_id": "mg-1",
            "player_id": "pet02",
            "input_index": 2,
            "button": "B",
        },
    )

    # 2. 배틀 선택 단계 동기화 및 A/B/C -> attack/defend/skill 변환
    engine.sync_guest_battle({
        "battle_id": "b-1",
        "host_device_id": "pi01",
        "phase": "choosing",
        "turn": 1,
        "max_turns": 10,
        "selection_timeout_seconds": 5,
        "deadline": 9999999999.0,
        "players": [
            {"player_id": "pet01", "name": "Tama", "hp": 100, "max_hp": 100, "skill_available": True, "has_chosen": False},
            {"player_id": "pet02", "name": "Mochi", "hp": 100, "max_hp": 100, "skill_available": True, "has_chosen": False},
        ],
        "winner_player_id": None,
        "end_reason": None,
    })
    assert engine.get_state()["ui"]["mode"] == MODE_BATTLE

    assert engine.handle_button_event(BUTTON_C)["status"] == "accepted"
    assert forwarded[-1] == (
        "choose",
        {"battle_id": "b-1", "turn": 1, "player_id": "pet02", "move": MOVE_SKILL},
    )

    # 같은 턴 중복 선택 차단
    dup_choice = engine.handle_button_event(BUTTON_A)
    assert dup_choice["status"] == "error"
    assert dup_choice["code"] == "INVALID_STATE"


def test_guest_battle_end_reward_and_abort(monkeypatch):
    monkeypatch.setattr("game_engine.core.tamagotchi.time", SimpleNamespace(time=lambda: 1_000_000.0))
    tama = Tamagotchi("Mochi", pet_id="pet02")
    tama.happiness = 50
    engine = GameEngine(tamagotchi=tama, device_id="pi02")

    engine.sync_guest_battle({
        "battle_id": "b-win",
        "host_device_id": "pi01",
        "phase": "choosing",
        "turn": 1,
        "max_turns": 10,
        "selection_timeout_seconds": 5,
        "deadline": 9999999999.0,
        "players": [
            {"player_id": "pet01", "name": "Tama", "hp": 0, "max_hp": 100, "skill_available": True, "has_chosen": True},
            {"player_id": "pet02", "name": "Mochi", "hp": 80, "max_hp": 100, "skill_available": True, "has_chosen": True},
        ],
        "winner_player_id": "pet02",
        "end_reason": END_REASON_HP_ZERO,
    })

    end_payload = {
        "battle_id": "b-win",
        "winner_player_id": "pet02",
        "reason": END_REASON_HP_ZERO,
        "players": [
            {"player_id": "pet01", "final_hp": 0, "happiness_delta": -5},
            {"player_id": "pet02", "final_hp": 80, "happiness_delta": 20},
        ],
    }
    engine.apply_guest_battle_end(end_payload)
    assert engine.tamagotchi.happiness == 70
    assert engine.get_state()["ui"]["mode"] == MODE_HOME
    assert engine.get_state()["ui"]["selected_menu"] == MENU_FEED
    assert engine.get_state()["battle"] is None

    # 동일 battle_id 재적용 시 중복 보상 방지
    engine.apply_guest_battle_end(end_payload)
    assert engine.tamagotchi.happiness == 70

    # disconnect 무효 종료 시 보상 미적용
    engine.sync_guest_battle({
        "battle_id": "b-disc",
        "host_device_id": "pi01",
        "phase": "choosing",
        "turn": 1,
        "max_turns": 10,
        "selection_timeout_seconds": 5,
        "deadline": None,
        "players": [
            {"player_id": "pet01", "name": "Tama", "hp": 100, "max_hp": 100, "skill_available": True, "has_chosen": False},
            {"player_id": "pet02", "name": "Mochi", "hp": 100, "max_hp": 100, "skill_available": True, "has_chosen": False},
        ],
        "winner_player_id": None,
        "end_reason": None,
    })
    aborted = engine.abort_guest_battle(END_REASON_DISCONNECT)
    assert aborted["reason"] == END_REASON_DISCONNECT
    assert engine.tamagotchi.happiness == 70
    assert engine.get_state()["ui"]["mode"] == MODE_HOME

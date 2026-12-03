from types import SimpleNamespace

import pytest

from game_engine.battle.battle_manager import BattleManager
from game_engine.core.engine import GameEngine


@pytest.fixture
def game(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    fake_time = SimpleNamespace(time=lambda: clock.now, monotonic=lambda: clock.now)
    monkeypatch.setattr("game_engine.battle.mini_game.time", fake_time)
    monkeypatch.setattr("game_engine.battle.battle_manager.time", fake_time)
    engine = GameEngine()
    battle = BattleManager("b1", "pi01", "pet01", "Tama", "pet02", "Mochi", with_mini_game=True)
    engine.start_battle(battle)
    battle.mini_game.sequence = ["A", "C", "B", "A"]
    return engine, battle, clock


def submit(engine, battle, index, button, message_id):
    return engine.handle_mini_game_input(
        battle.battle_id, battle.mini_game.mini_game_id, "pet02", index, button, message_id,
    )


def test_mini_game_retries_and_opens_a_fresh_first_turn(game):
    engine, battle, clock = game
    assert engine.get_state()["ui"]["mode"] == "mini_game"
    assert battle.deadline is None
    assert engine.handle_button_event("B", message_id="wrong")["status"] == "error"
    assert engine.handle_button_event("A", message_id="wrong")["status"] == "error"
    assert submit(engine, battle, 1, "C", "bad-index")["status"] == "error"
    assert submit(engine, battle, 0, "B", "bad-button")["status"] == "error"
    assert battle.mini_game.next_index == {"pet01": 0, "pet02": 0}

    assert engine.handle_button_event("A", message_id="first")["status"] == "accepted"
    assert submit(engine, battle, 0, "A", "first")["status"] == "accepted"
    assert submit(engine, battle, 0, "A", "first")["status"] == "duplicate"
    assert battle.mini_game.next_index == {"pet01": 1, "pet02": 1}

    clock.now += 8
    for index, key in enumerate(battle.mini_game.sequence[1:], start=1):
        assert submit(engine, battle, index, key, f"input-{index}")["status"] == "accepted"
    result = engine.get_state()["battle"]["mini_game"]
    assert result["reason"] == "completed"
    assert result["winner_player_id"] == "pet02"
    assert submit(engine, battle, 1, "C", "late")["status"] == "error"

    clock.now += 2.5
    engine.update_tick()
    assert engine.get_state()["ui"]["mode"] == "mini_game"
    assert battle.deadline is None
    clock.now += 0.5
    engine.update_tick()
    assert engine.get_state()["ui"]["mode"] == "battle"
    assert battle.phase == "choosing" and battle.turn == 1
    assert battle.deadline == clock.now + 5
    assert all(player.hp == 100 and player.skill_available for player in battle.players.values())
    assert engine.handle_button_event("A", message_id="first")["status"] == "duplicate"
    assert not battle.players["pet01"].has_chosen


@pytest.mark.parametrize("late_press", [False, True])
def test_mini_game_times_out_without_a_winner(game, late_press):
    engine, battle, clock = game
    clock.now += 10
    if late_press:
        assert submit(engine, battle, 0, "A", "late")["status"] == "error"
    else:
        engine.update_tick()
    result = engine.get_state()["battle"]["mini_game"]
    assert result["reason"] == "timeout"
    assert result["winner_player_id"] is None
    assert result["players"][1]["next_input_index"] == 0

    clock.now += 3
    engine.update_tick()
    assert engine.get_state()["ui"]["mode"] == "battle"
    assert battle.deadline == clock.now + 5

import asyncio
import json
import uuid
import time
from types import SimpleNamespace

import pytest
import websockets

from backend.src.server import TamagotchiServer
from storage.save_manager import load_game


async def _wait_until(predicate, timeout=5.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    raise AssertionError("Condition timed out")


async def _run_peer_battle_e2e(tmp_path, with_mini_game):
    host_save = str(tmp_path / "host_save.json")
    guest_save = str(tmp_path / "guest_save.json")

    host = TamagotchiServer(
        enable_hardware=False,
        host="127.0.0.1",
        port=0,
        device_id="pi01",
        pet_name="Tama",
        pet_id="pet01",
        save_path=host_save,
    )
    guest = TamagotchiServer(
        enable_hardware=False,
        host="127.0.0.1",
        port=0,
        device_id="pi02",
        pet_name="Mochi",
        pet_id="pet02",
        save_path=guest_save,
    )

    host.loop = asyncio.get_running_loop()
    guest.loop = asyncio.get_running_loop()
    host.peer_client.loop = host.loop
    guest.peer_client.loop = guest.loop

    host_ws_srv = await websockets.serve(host.client_handler, "127.0.0.1", 0)
    guest_ws_srv = await websockets.serve(guest.client_handler, "127.0.0.1", 0)
    host._ws_server = host_ws_srv
    guest._ws_server = guest_ws_srv

    host_port = host_ws_srv.sockets[0].getsockname()[1]
    guest_port = guest_ws_srv.sockets[0].getsockname()[1]
    host_url = f"ws://127.0.0.1:{host_port}"
    guest_url = f"ws://127.0.0.1:{guest_port}"

    host_unity_states = []
    guest_unity_states = []
    guest_unity_battle_ends = []

    async def unity_listener(ws, state_list, end_list=None):
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if msg.get("type") == "state":
                    state_list.append(msg["payload"])
                elif msg.get("type") == "battle_end" and end_list is not None:
                    end_list.append(msg["payload"])
        except websockets.exceptions.ConnectionClosed:
            pass

    async with websockets.connect(host_url) as unity_a, websockets.connect(guest_url) as unity_b:
        task_a = asyncio.create_task(unity_listener(unity_a, host_unity_states))
        task_b = asyncio.create_task(unity_listener(unity_b, guest_unity_states, guest_unity_battle_ends))

        # 1. 게스트 Unity B가 자기 파이 B에게 호스트 파이 A로 배틀 요청
        payload = {"host_url": host_url}
        if not with_mini_game:
            payload["with_mini_game"] = False
        await unity_b.send(json.dumps({
            "protocol_version": 1,
            "type": "peer_battle_request",
            "message_id": f"u-b-{uuid.uuid4().hex[:6]}",
            "device_id": "unity-b",
            "timestamp": time.time(),
            "payload": payload,
        }))

        if with_mini_game:
            await _wait_until(
                lambda: host.engine.get_state()["ui"]["mode"] == "mini_game"
                and guest.engine.get_state()["ui"]["mode"] == "mini_game"
            )
            for button in host.engine.battle_manager.mini_game.sequence:
                host._on_hardware_button_event({
                    "payload": {"button": button, "event": "press"},
                    "message_id": uuid.uuid4().hex,
                })
                await asyncio.sleep(0.01)
            await _wait_until(lambda: host.engine.battle_manager.mini_game.reason == "completed")
            with host.engine.lock:
                host.engine.battle_manager.finish_mini_game()
                host.engine.mode = "battle"
                host.engine._mark_state_changed()

        await _wait_until(
            lambda: host.engine.get_state()["ui"]["mode"] == "battle"
            and guest.engine.get_state()["ui"]["mode"] == "battle"
        )

        assert host.engine.battle_manager.turn == 1
        assert host.engine.battle_manager.mini_game is None
        assert guest.engine.get_state()["battle"].get("mini_game") is None

        # 터치 테스트에서는 양쪽 Unity가 연결된 자기 파이에 같은 포맷으로 전송한다.
        for pi, unity, button in ((host, unity_a, "A"), (guest, unity_b, "C")):
            event = {
                "protocol_version": 1,
                "type": "button_event",
                "message_id": uuid.uuid4().hex,
                "payload": {"button": button, "event": "press"},
            }
            if with_mini_game:
                pi._on_hardware_button_event(event)
            else:
                await unity.send(json.dumps(event))

        await _wait_until(
            lambda: guest.engine.get_state()["battle"] is not None
            and guest.engine.get_state()["battle"]["players"][1]["hp"] == 80
        )

        # 호스트/게스트 Unity 모두 동일한 HP를 받았는지 확인
        await _wait_until(lambda: all(
            states and states[-1].get("battle") and states[-1]["battle"]["players"][1]["hp"] == 80
            for states in (host_unity_states, guest_unity_states)
        ))
        assert host_unity_states[-1]["battle"]["players"][1]["hp"] == 80
        assert guest_unity_states[-1]["battle"]["players"][1]["hp"] == 80

        # 3. 게스트 HP를 20으로 낮추고 마지막 턴 진행하여 배틀 종료(hp_zero) 확인
        host.engine.battle_manager.next_turn()
        host.engine.battle_manager.players["pet02"].hp = 20
        with host.engine.lock:
            host.engine._mark_state_changed()

        await _wait_until(lambda: guest.engine.get_state()["battle"]["turn"] == 2)

        host._on_hardware_button_event({"payload": {"button": "A", "event": "press"}, "message_id": uuid.uuid4().hex})
        guest._on_hardware_button_event({"payload": {"button": "B", "event": "press"}, "message_id": uuid.uuid4().hex})
        # A(attack) vs B(defend) -> B 승리 (호스트 -15HP). 다시 한번 A vs C로 종료시키기 위해 3턴 진행
        await _wait_until(lambda: host.engine.battle_manager.phase == "result")

        host.engine.battle_manager.next_turn()
        with host.engine.lock:
            host.engine._mark_state_changed()
        await _wait_until(lambda: guest.engine.get_state()["battle"]["turn"] == 3)

        # 호스트 C(skill) vs 게스트 B(defend) -> skill > defend 로 게스트 30 데미지 -> HP 0 종료!
        host._on_hardware_button_event({"payload": {"button": "C", "event": "press"}, "message_id": uuid.uuid4().hex})
        guest._on_hardware_button_event({"payload": {"button": "B", "event": "press"}, "message_id": uuid.uuid4().hex})

        await _wait_until(lambda: host.engine.battle_manager.phase == "ended")
        host.engine.end_battle()

        await _wait_until(
            lambda: host.engine.get_state()["ui"]["mode"] == "home"
            and guest.engine.get_state()["ui"]["mode"] == "home"
        )

        # 각자의 행복도(+20 / -5)와 save.json 독립 저장 확인 (실시간 감쇄 오차 허용)
        assert int(round(host.engine.tamagotchi.happiness)) == 70
        assert int(round(guest.engine.tamagotchi.happiness)) == 45

        await _wait_until(lambda: bool(guest_unity_battle_ends))
        loaded_host = load_game(host_save)
        loaded_guest = load_game(guest_save)
        assert int(round(loaded_host.happiness)) == 70
        assert int(round(loaded_guest.happiness)) == 45
        assert len(guest_unity_battle_ends) >= 1

        task_a.cancel()
        task_b.cancel()

    await host.stop()
    await guest.stop()


@pytest.mark.parametrize("with_mini_game", [True, False], ids=["legacy", "direct-battle"])
def test_peer_to_peer_battle_e2e(tmp_path, monkeypatch, with_mini_game):
    monkeypatch.setattr("game_engine.core.tamagotchi.time", SimpleNamespace(time=lambda: 1_000_000.0))
    asyncio.run(_run_peer_battle_e2e(tmp_path, with_mini_game))

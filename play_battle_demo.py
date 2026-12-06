#!/usr/bin/env python3
"""
PC용 다마고치 2인 Pi-to-Pi 배틀 체험기 (play_battle_demo.py)
라즈베리파이 하드웨어 없이도 cmd/터미널에서 호스트 파이(A)와 게스트 파이(B)의
육성, LED 상태, 미니게임, 1:1 턴제 배틀, 보상 저장을 직접 체험할 수 있습니다.

실행 방법:
  1) 터미널 1개에서 양쪽 모두 직접 조종하기 (올인원 체험 모드):
     python play_battle_demo.py

  2) 터미널 2개 열어서 실제 통신처럼 따로 조종하기:
     [창 1 - 호스트] python play_battle_demo.py host
     [창 2 - 게스트] python play_battle_demo.py guest ws://127.0.0.1:18765
"""

import asyncio
import os
import sys
import tempfile
import uuid

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.src.server import TamagotchiServer


def _fmt_leds(engine) -> str:
    leds = engine.generate_led_command()["leds"]
    parts = []
    for k in ("satiety", "happiness", "energy", "connection"):
        mode = leds[k]["mode"]
        icon = "ON" if mode == "on" else ("BLINK" if mode == "blink" else "OFF")
        parts.append(f"{k}:{icon}")
    return " | ".join(parts)


def _print_status(label: str, server: TamagotchiServer):
    st = server.engine.get_state()
    pet = st["pet"]
    ui = st["ui"]
    battle = st["battle"]

    print(f"\n[{label}] {pet['name']} ({pet['pet_id']}) | mode={ui['mode']} | menu={ui['selected_menu']}")
    print(f"  스탯: 포만감={pet['satiety']}  행복도={pet['happiness']}  에너지={pet['energy']}  생존={pet['is_alive']}  수면={pet['is_sleeping']}")
    print(f"  LED : {_fmt_leds(server.engine)}")

    if battle:
        mg = battle.get("mini_game")
        if mg:
            prog = ", ".join(f"{p['player_id']}:{p['next_input_index']}/4" for p in mg["players"])
            print(f"  🎮 미니게임({mg['phase']}): 순서={mg['sequence']} | 진행=[{prog}]")
            if mg.get("reason"):
                print(f"     결과: reason={mg['reason']}, winner={mg['winner_player_id']}")
        else:
            hps = ", ".join(
                f"{p['name']}({p['hp']}HP, chosen={p['has_chosen']}, skill={p['skill_available']})"
                for p in battle["players"]
            )
            print(f"  ⚔️ 배틀({battle['phase']}, Turn {battle['turn']}/{battle['max_turns']}): {hps}")
            if battle.get("winner_player_id") or battle.get("end_reason"):
                print(f"     종료: winner={battle['winner_player_id']}, reason={battle['end_reason']}")


async def run_all_in_one():
    tmp_dir = tempfile.mkdtemp(prefix="tama_demo_")
    host = TamagotchiServer(
        enable_hardware=False,
        host="127.0.0.1",
        port=0,
        device_id="pi01",
        pet_name="Tama(호스트)",
        pet_id="pet01",
        save_path=os.path.join(tmp_dir, "host_save.json"),
    )
    guest = TamagotchiServer(
        enable_hardware=False,
        host="127.0.0.1",
        port=0,
        device_id="pi02",
        pet_name="Mochi(게스트)",
        pet_id="pet02",
        save_path=os.path.join(tmp_dir, "guest_save.json"),
    )

    import websockets

    loop = asyncio.get_running_loop()
    host.loop = guest.loop = loop
    host.peer_client.loop = guest.peer_client.loop = loop

    host_ws = await websockets.serve(host.client_handler, "127.0.0.1", 0)
    guest_ws = await websockets.serve(guest.client_handler, "127.0.0.1", 0)
    host._ws_server = host_ws
    guest._ws_server = guest_ws

    host_port = host_ws.sockets[0].getsockname()[1]
    host_url = f"ws://127.0.0.1:{host_port}"

    tick_task_h = asyncio.create_task(host.tick_loop())
    tick_task_g = asyncio.create_task(guest.tick_loop())

    print("=" * 68)
    print(" 🐣 다마고치 Pi-to-Pi 배틀 PC 체험기 (올인원 모드)")
    print("=" * 68)
    print(f"  호스트 서버: {host_url}")
    print("  명령어:")
    print("    1a / 1b / 1c : 호스트 파이(Tama) 버튼 A / B / C 누르기")
    print("    2a / 2b / 2c : 게스트 파이(Mochi) 버튼 A / B / C 누르기")
    print("    battle       : 게스트 파이가 호스트 파이에 배틀 신청")
    print("    status       : 양쪽 현재 상태 보기")
    print("    quit         : 종료")
    print("=" * 68)

    _print_status("호스트 A", host)
    _print_status("게스트 B", guest)

    try:
        while True:
            cmd = (await asyncio.to_thread(input, "\n👉 입력 > ")).strip().lower()
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd in ("1a", "1b", "1c"):
                btn = cmd[1].upper()
                host._on_hardware_button_event({"payload": {"button": btn, "event": "press"}, "message_id": uuid.uuid4().hex})
                await asyncio.sleep(0.1)
            elif cmd in ("2a", "2b", "2c"):
                btn = cmd[1].upper()
                guest._on_hardware_button_event({"payload": {"button": btn, "event": "press"}, "message_id": uuid.uuid4().hex})
                await asyncio.sleep(0.1)
            elif cmd == "battle":
                res = await guest.start_peer_battle(host_url)
                print(f"📡 배틀 신청 결과: {res}")
                await asyncio.sleep(0.2)
            elif cmd == "status":
                pass
            else:
                print("❓ 알 수 없는 명령입니다. (1a/1b/1c, 2a/2b/2c, battle, status, quit)")
                continue

            _print_status("호스트 A", host)
            _print_status("게스트 B", guest)
    finally:
        tick_task_h.cancel()
        tick_task_g.cancel()
        await host.stop()
        await guest.stop()


async def run_single(role: str, target_url: str = ""):
    import websockets

    tmp_dir = tempfile.mkdtemp(prefix=f"tama_{role}_")
    port = 18765 if role == "host" else 18766
    srv = TamagotchiServer(
        enable_hardware=False,
        host="127.0.0.1",
        port=port,
        device_id="pi01" if role == "host" else "pi02",
        pet_name="Tama(호스트)" if role == "host" else "Mochi(게스트)",
        pet_id="pet01" if role == "host" else "pet02",
        save_path=os.path.join(tmp_dir, f"{role}_save.json"),
    )
    loop = asyncio.get_running_loop()
    srv.loop = loop
    srv.peer_client.loop = loop
    srv._ws_server = await websockets.serve(srv.client_handler, "127.0.0.1", port)
    tick_task = asyncio.create_task(srv.tick_loop())

    print(f"=== [{role.upper()}] 실행 중 (ws://127.0.0.1:{port}) ===")
    if role == "guest" and target_url:
        await srv.start_peer_battle(target_url)

    print("명령어: a / b / c (버튼), status, quit")
    try:
        while True:
            cmd = (await asyncio.to_thread(input, f"\n[{role}] 입력 > ")).strip().lower()
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd in ("a", "b", "c"):
                srv._on_hardware_button_event({"payload": {"button": cmd.upper(), "event": "press"}, "message_id": uuid.uuid4().hex})
                await asyncio.sleep(0.1)
            elif cmd == "status":
                pass
            _print_status(role.upper(), srv)
    finally:
        tick_task.cancel()
        await srv.stop()


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        asyncio.run(run_all_in_one())
    elif args[0] == "host":
        asyncio.run(run_single("host"))
    elif args[0] == "guest" and len(args) >= 2:
        asyncio.run(run_single("guest", args[1]))
    else:
        print("사용법: python play_battle_demo.py [host | guest ws://127.0.0.1:18765]")

"""
가상 Unity 클라이언트 테스트 스크립트 (mock_client.py)
실제 스마트폰 Unity 앱이 없어도 라즈베리파이 백엔드 WebSocket 서버와 연결하여
ping 전송, state 수신, 가상 버튼 입력 전송을 테스트할 수 있는 검증 도구입니다.

실행 방법:
  python3 -m backend.tests.mock_client
  또는
  python3 -m backend.tests.mock_client ws://<라즈베리파이IP>:8765
"""

import asyncio
import json
import time
import sys
import uuid

try:
    import websockets
except ImportError:
    print("[오류] websockets 라이브러리가 필요합니다: pip install websockets")
    sys.exit(1)


SERVER_URI = "ws://localhost:8765"
GUEST_PLAYER_ID = "pet02_mock"
GUEST_NAME = "MockGuest"


class MockClientState:
    def __init__(self):
        self.mode = "home"
        self.battle = None
        self.guest_battle_id = None

    @property
    def is_guest_in_battle(self) -> bool:
        return (
            self.battle is not None
            and self.guest_battle_id is not None
            and self.battle.get("battle_id") == self.guest_battle_id
        )

    def get_my_mini_game_index(self) -> int:
        mini = (self.battle or {}).get("mini_game") or {}
        for p in mini.get("players", []):
            if p.get("player_id") == GUEST_PLAYER_ID:
                return int(p.get("next_input_index", 0))
        return 0


def _make_packet(msg_type: str, payload: dict) -> str:
    return json.dumps({
        "protocol_version": 1,
        "type": msg_type,
        "message_id": f"phone-{msg_type}-{uuid.uuid4().hex[:6]}",
        "device_id": "phone01",
        "timestamp": time.time(),
        "payload": payload,
    })


async def heartbeat_loop(websocket):
    """1초마다 서버로 ping 전송"""
    while True:
        try:
            ping_msg = {
                "protocol_version": 1,
                "type": "ping",
                "message_id": f"phone-ping-{uuid.uuid4().hex[:6]}",
                "device_id": "phone01",
                "timestamp": time.time(),
                "payload": {}
            }
            await websocket.send(json.dumps(ping_msg))
            await asyncio.sleep(1.0)
        except asyncio.CancelledError:
            break
        except Exception:
            break


async def listen_loop(websocket, client_state: MockClientState):
    """서버로부터 오는 메시지 수신 및 화면 출력"""
    while True:
        try:
            message = await websocket.recv()
            data = json.loads(message)
            msg_type = data.get("type")
            payload = data.get("payload", {})

            if msg_type == "pong":
                pass
            elif msg_type == "accept":
                if payload.get("guest_player_id") == GUEST_PLAYER_ID:
                    client_state.guest_battle_id = payload.get("battle_id")
                print(f"\n⚔️ [배틀 수락] battle_id={payload.get('battle_id')}")
                print("👉 입력 > ", end="", flush=True)
            elif msg_type == "mini_game":
                phase = payload.get("phase")
                if phase == "start":
                    seq = " -> ".join(payload.get("sequence", []))
                    print(f"\n⚡ [미니게임 시작!] 순서: [ {seq} ] (제한 {payload.get('timeout_seconds')}초)")
                elif phase == "result":
                    print(f"\n🏁 [미니게임 종료] 승자: {payload.get('winner_player_id')} ({payload.get('reason')})")
                print("👉 입력 (a/b/c) > ", end="", flush=True)
            elif msg_type == "battle_end":
                print(f"\n🏆 [배틀 최종 종료] 승자: {payload.get('winner_player_id')} | 사유: {payload.get('reason')}")
                print(f"   결과: {payload.get('players')}")
                client_state.guest_battle_id = None
                print("👉 조작 키 입력 (a/b/c/battle) > ", end="", flush=True)
            elif msg_type == "state":
                pet = payload.get("pet", {})
                ui = payload.get("ui", {})
                battle = payload.get("battle")
                client_state.mode = ui.get("mode", "home")
                client_state.battle = battle
                if battle is None:
                    client_state.guest_battle_id = None

                print(f"\n📩 [서버 브로드캐스트: STATE 수신]")
                print(f"   ❤️ 다마고치 '{pet.get('name')}' 상태: 포만감 {pet.get('satiety')}% | 행복도 {pet.get('happiness')}% | 에너지 {pet.get('energy')}%")
                print(f"   - 현재 모드: [{ui.get('mode')}] | 선택 메뉴: [{ui.get('selected_menu')}]")
                if battle:
                    players_str = " | ".join(f"{p.get('name')}: {p.get('hp')}HP" for p in battle.get("players", []))
                    print(f"   ⚔️ 배틀 [{battle.get('phase')}] Turn {battle.get('turn')} ({players_str})")
                    mini = battle.get("mini_game")
                    if mini and mini.get("phase") == "start":
                        seq = " -> ".join(mini.get("sequence", []))
                        prog = ", ".join(f"{p.get('player_id')}:{p.get('next_input_index')}/4" for p in mini.get("players", []))
                        print(f"   ⚡ 미니게임 순서: [{seq}] | 진행도: {prog}")
                print("👉 조작 키 입력 (a/b/c/battle) > ", end="", flush=True)
            elif msg_type == "ack":
                print(f"\n✅ [서버 ACK] 요청 처리 완료: {payload}")
                print("👉 조작 키 입력 > ", end="", flush=True)
            elif msg_type == "error":
                print(f"\n❌ [서버 ERROR] 오류 응답: {payload}")
                print("👉 조작 키 입력 > ", end="", flush=True)
            else:
                print(f"\n📩 [수신: {msg_type}] {payload}")
                print("👉 조작 키 입력 > ", end="", flush=True)

        except asyncio.CancelledError:
            break
        except websockets.exceptions.ConnectionClosed:
            print("\n[알림] 서버와의 연결이 종료되었습니다.")
            break


async def interactive_input_loop(websocket, client_state: MockClientState):
    """사용자가 터미널에서 a, b, c 또는 battle 명령을 입력하면 서버로 전송"""
    loop = asyncio.get_running_loop()
    print("\n" + "=" * 65)
    print(" 📱 가상 스마트폰 조작 인터페이스 활성화")
    print("   [a / b / c + Enter] : 홈 메뉴 조작 / 미니게임 A·B·C / 배틀 공격·방어·스킬")
    print("   [battle + Enter]    : 게스트로 배틀 신청 (battle_invite)")
    print("   [p2p <호스트URL>]   : 연결된 파이가 상대 파이로 P2P 배틀 걸기 (peer_battle_request)")
    print("   [q + Enter]         : 클라이언트 종료")
    print("=" * 65 + "\n")

    while True:
        try:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            raw_cmd = line.strip()
            cmd = raw_cmd.lower()

            if cmd == "q":
                print("[종료] 클라이언트를 종료합니다.")
                await websocket.close()
                break

            if cmd.startswith("p2p "):
                host_url = raw_cmd[4:].strip()
                await websocket.send(_make_packet("peer_battle_request", {
                    "host_url": host_url,
                }))
                print(f"📤 [P2P 배틀 연결 요청] target_host={host_url}")
                continue

            if cmd == "battle":
                await websocket.send(_make_packet("battle_invite", {
                    "player_id": GUEST_PLAYER_ID,
                    "name": GUEST_NAME,
                }))
                print(f"📤 [배틀 신청 전송] {GUEST_NAME} ({GUEST_PLAYER_ID})")
                continue

            button_map = {"a": "A", "b": "B", "c": "C"}
            if cmd in button_map:
                target_btn = button_map[cmd]
                if client_state.is_guest_in_battle:
                    mini = (client_state.battle or {}).get("mini_game")
                    if mini and mini.get("phase") == "start":
                        idx = client_state.get_my_mini_game_index()
                        await websocket.send(_make_packet("mini_game_input", {
                            "battle_id": client_state.battle["battle_id"],
                            "mini_game_id": mini["mini_game_id"],
                            "player_id": GUEST_PLAYER_ID,
                            "input_index": idx,
                            "button": target_btn,
                        }))
                        print(f"📤 [게스트 미니게임 입력] idx={idx}, button={target_btn}")
                        continue

                    if client_state.battle.get("phase") == "choosing":
                        move_map = {"A": "attack", "B": "defend", "C": "skill"}
                        move = move_map[target_btn]
                        await websocket.send(_make_packet("choose", {
                            "battle_id": client_state.battle["battle_id"],
                            "turn": client_state.battle["turn"],
                            "player_id": GUEST_PLAYER_ID,
                            "move": move,
                        }))
                        print(f"📤 [게스트 배틀 선택] turn={client_state.battle['turn']}, move={move}")
                        continue

                await websocket.send(_make_packet("button_event", {
                    "button": target_btn,
                    "event": "press",
                }))
                print(f"📤 [스마트폰 화면 버튼 누름 전송] >> Button {target_btn}")
            else:
                print("알 수 없는 명령어입니다. (a, b, c, battle, q 중 하나를 입력하세요)")

        except asyncio.CancelledError:
            break
        except Exception:
            break


async def run_client(uri: str = SERVER_URI):
    print(f"[{uri}] 백엔드 서버에 연결을 시도합니다...")
    try:
        async with websockets.connect(uri) as websocket:
            print("[성공] WebSocket 서버에 성공적으로 연결되었습니다!")

            # 1. 최초 접속 직후 전체 상태 요청 (state_request)
            req_msg = {
                "protocol_version": 1,
                "type": "state_request",
                "message_id": f"phone-req-{uuid.uuid4().hex[:6]}",
                "device_id": "phone01",
                "timestamp": time.time(),
                "payload": {}
            }
            await websocket.send(json.dumps(req_msg))

            # 2. 백그라운드 태스크 시작 (수신, 하트비트, 사용자 입력)
            client_state = MockClientState()
            listener_task = asyncio.create_task(listen_loop(websocket, client_state))
            heartbeat_task = asyncio.create_task(heartbeat_loop(websocket))
            input_task = asyncio.create_task(interactive_input_loop(websocket, client_state))

            done, pending = await asyncio.wait(
                [listener_task, heartbeat_task, input_task],
                return_when=asyncio.FIRST_COMPLETED
            )
            for t in pending:
                t.cancel()

    except ConnectionRefusedError:
        print(f"[오류] 서버({uri})에 연결할 수 없습니다. 백엔드 서버가 켜져 있는지 확인하세요.")
    except Exception as e:
        print(f"[오류 발생] {e}")


if __name__ == "__main__":
    target_uri = sys.argv[1] if len(sys.argv) > 1 else SERVER_URI
    try:
        asyncio.run(run_client(target_uri))
    except KeyboardInterrupt:
        print("\n[종료] 가상 클라이언트를 종료합니다.")

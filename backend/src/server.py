"""
백엔드 통합 WebSocket 서버 (server.py)
스마트폰(Unity 클라이언트) 및 라즈베리파이 물리 조작기(버튼 3개 + LED 4개)를
게임 엔진과 한 몸으로 묶어 실시간 양방향 통신을 제공하는 통합 서버입니다.
또한 Pi-to-Pi 1:1 배틀 시 호스트 서버 또는 게스트 클라이언트 역할을 수행합니다.
"""

import os
import sys

# 1. 라즈베리파이 OS (Debian Bookworm) lgpio 알림 파이프 권한 오류 방지
os.environ.setdefault('LG_WD', '/tmp')

# 2. 프로젝트 루트 경로 보정
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import argparse
import asyncio
import json
import time
import uuid
import threading
from typing import Set, Dict, Any, Optional

import websockets

from backend.src.config import SERVER_HOST, SERVER_PORT, PROTOCOL_VERSION, HEARTBEAT_TIMEOUT_SEC
from backend.src.peer_client import PeerBattleClient
from game_engine.core.engine import GameEngine
from game_engine.core.tamagotchi import Tamagotchi
from game_engine.battle.battle_manager import BattleManager
from storage.save_manager import save_game, load_game
from hardware.src.hardware_manager import HardwareManager


class TamagotchiServer:
    def __init__(
        self,
        enable_hardware: bool = True,
        host: str = SERVER_HOST,
        port: int = SERVER_PORT,
        device_id: str = "pi01",
        pet_name: str = "Tama",
        pet_id: Optional[str] = None,
        save_path: Optional[str] = None,
    ):
        self.enable_hardware = enable_hardware
        self.host = host
        self.port = port
        self.save_path = save_path
        self.running: bool = True
        self.loop: Optional[asyncio.AbstractEventLoop] = None

        # 1. 저장 데이터 불러오기 또는 신규 다마고치 생성
        pet = load_game(self.save_path)
        if pet is None:
            pet = Tamagotchi(name=pet_name, pet_id=pet_id or "pet01")
        elif pet_id is not None:
            pet.pet_id = pet_id

        # 2. 게임 엔진 초기화 (상태 변화, LED 명령, 게스트 배틀 입력 포워딩 콜백 등록)
        self.engine = GameEngine(
            tamagotchi=pet,
            device_id=device_id,
            on_state_change=self._on_engine_state_change,
            on_led_command=self._on_engine_led_command,
            on_guest_battle_input=self._on_guest_battle_input,
        )

        # 3. 게스트용 Pi-to-Pi 클라이언트
        self.peer_client = PeerBattleClient(
            engine=self.engine,
            on_save=lambda: save_game(self.engine.tamagotchi, self.save_path),
        )

        # 4. 하드웨어 조작기(버튼 3개 + LED 4개) 초기화
        self.hw: Optional[HardwareManager] = None
        if self.enable_hardware:
            self.hw = HardwareManager(
                device_id=device_id,
                on_send_event=self._on_hardware_button_event
            )
            # 초기 LED 상태 적용
            initial_leds = self.engine.generate_led_command()
            self.hw.handle_led_command(initial_leds)

        # 5. 접속된 웹소켓 클라이언트(스마트폰 및 게스트 파이) 집합
        self.clients: Set[websockets.WebSocketServerProtocol] = set()
        self.last_ping_time: float = time.time()
        self._last_guest_activity: float = time.time()
        self.clients_lock = threading.Lock()
        self._broadcast_lock = asyncio.Lock()
        self._invite_lock = asyncio.Lock()
        self._guest_connection = None
        self._guest_player_id = None
        self._last_mini_game_event = None
        self._last_turn_result_key = None
        self._last_battle_end_id = None
        self._last_saved_battle_id = None
        self._ws_server = None

    def _on_hardware_button_event(self, event_dict: Dict[str, Any]):
        """라즈베리파이 물리 버튼이 눌렸을 때 호출 (하드웨어 인터럽트 스레드)"""
        payload = event_dict.get("payload", {})
        button = payload.get("button")
        event = payload.get("event", "press")
        msg_id = event_dict.get("message_id")

        if button:
            print(f"🔘 [물리 버튼 입력 감지] >> Button {button}")
            self.engine.handle_button_event(button=button, event=event, message_id=msg_id)

    def _on_guest_battle_input(self, msg_type: str, payload: Dict[str, Any]):
        """게스트 배틀 중 물리/로컬 버튼 입력을 호스트 파이로 전달"""
        self.peer_client.send_packet_threadsafe(msg_type, payload)

    def _on_engine_state_change(self, state: Dict[str, Any]):
        """엔진 상태가 변경되었을 때 배틀 종료 저장 및 스마트폰 클라이언트들에 브로드캐스트"""
        if state.get("battle") is None and self.engine.last_battle_end_payload is not None:
            b_id = self.engine.last_battle_end_payload.get("battle_id")
            if b_id != self._last_saved_battle_id:
                self._last_saved_battle_id = b_id
                save_game(self.engine.tamagotchi, self.save_path)
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(self.broadcast_state(state), self.loop)

    def _on_engine_led_command(self, led_cmd: Dict[str, Any]):
        """엔진에서 LED 명령이 생성되면 물리 하드웨어 LED에 반영"""
        if self.hw:
            self.hw.handle_led_command(led_cmd)

    def _message(self, kind, payload):
        return json.dumps({
            "protocol_version": PROTOCOL_VERSION,
            "type": kind,
            "message_id": f"server-{kind}-{uuid.uuid4().hex}",
            "device_id": self.engine.device_id,
            "timestamp": time.time(),
            "payload": payload,
        })

    async def _broadcast(self, clients, kind, payload):
        message = self._message(kind, payload)
        await asyncio.gather(
            *(client.send(message) for client in clients), return_exceptions=True,
        )

    async def start_peer_battle(self, host_url: str, *, with_mini_game: bool = True):
        """게스트 파이로서 지정된 호스트 파이 URL에 배틀 연결을 시작한다."""
        if self.engine.battle_manager is not None or self.peer_client.is_connected:
            return {"status": "error", "code": "INVALID_STATE", "message": "Already in a battle"}
        if not self.engine.tamagotchi.is_alive or self.engine.tamagotchi.is_sleeping:
            return {"status": "error", "code": "INVALID_STATE", "message": "Pet cannot battle right now"}
        loop = self.loop or asyncio.get_running_loop()
        try:
            self.peer_client.start(host_url, loop=loop, with_mini_game=with_mini_game)
        except RuntimeError:
            return {"status": "error", "code": "INVALID_STATE", "message": "Already connecting to a host"}
        return {"status": "accepted"}

    async def broadcast_state(self, state):
        """엔진에서 캡처한 상태와 미니게임/턴결과/배틀종료 이벤트를 순서대로 전송한다."""
        async with self._broadcast_lock:
            with self.clients_lock:
                clients = list(self.clients)
            if not clients:
                return

            battle = state.get("battle")
            mini_game = (battle or {}).get("mini_game")
            if mini_game is not None:
                phase = mini_game["phase"]
                event_key = mini_game["mini_game_id"], phase
                if event_key != self._last_mini_game_event:
                    fields = ("sequence", "timeout_seconds") if phase == "start" else ("winner_player_id", "reason")
                    payload = {key: mini_game[key] for key in ("battle_id", "mini_game_id", "phase", *fields)}
                    self._last_mini_game_event = event_key
                    await self._broadcast(clients, "mini_game", payload)

            # 호스트인 경우 턴 확정 결과(result) 브로드캐스트
            bm = self.engine.battle_manager
            if bm is not None and bm.last_turn_result is not None:
                res_key = (bm.battle_id, bm.last_turn_result.get("turn"))
                if res_key != self._last_turn_result_key:
                    self._last_turn_result_key = res_key
                    await self._broadcast(clients, "result", bm.last_turn_result)

            if battle is None and self.engine.battle_manager is None:
                self._guest_connection = None
                self._guest_player_id = None
                end_payload = self.engine.last_battle_end_payload
                if end_payload is not None:
                    b_id = end_payload.get("battle_id")
                    if b_id != self._last_battle_end_id:
                        self._last_battle_end_id = b_id
                        await self._broadcast(clients, "battle_end", end_payload)
                    if b_id != self._last_saved_battle_id:
                        self._last_saved_battle_id = b_id
                        save_game(self.engine.tamagotchi, self.save_path)

            await self._broadcast(clients, "state", state)

            if battle is not None and battle.get("phase") == "ended" and bm is not None:
                if bm.battle_id == battle.get("battle_id") and bm.battle_id != self._last_battle_end_id:
                    self._last_battle_end_id = bm.battle_id
                    await self._broadcast(clients, "battle_end", bm.get_battle_end_payload())

    async def _error(self, websocket, message_id, code, message):
        await websocket.send(self._message("error", {
            "reply_to": message_id, "code": code, "message": message,
        }))

    async def handle_message(self, websocket: websockets.WebSocketServerProtocol, message_str: str):
        """클라이언트(스마트폰 또는 게스트 파이)로부터 수신된 JSON 패킷 파싱 및 처리"""
        try:
            data = json.loads(message_str)
        except Exception:
            err = {"protocol_version": PROTOCOL_VERSION, "type": "error", "payload": {"code": "INVALID_JSON"}}
            await websocket.send(json.dumps(err))
            return

        if not isinstance(data, dict) or not isinstance(data.get("payload", {}), dict):
            await self._error(websocket, None, "INVALID_PAYLOAD", "Expected JSON objects")
            return

        msg_type = data.get("type")
        msg_id = data.get("message_id", f"msg-{uuid.uuid4().hex[:6]}")
        payload = data.get("payload", {})
        if not isinstance(msg_id, str) or not msg_id:
            await self._error(websocket, None, "INVALID_PAYLOAD", "Expected a message ID")
            return
        if data.get("protocol_version") != PROTOCOL_VERSION:
            await self._error(
                websocket,
                msg_id,
                "UNSUPPORTED_VERSION",
                f"Expected protocol_version {PROTOCOL_VERSION}",
            )
            return

        if websocket is self._guest_connection:
            self._last_guest_activity = time.time()

        # 1. Ping / Pong (Heartbeat)
        if msg_type == "ping":
            if websocket is not self._guest_connection:
                self.last_ping_time = time.time()
                self.engine.set_connection_status(True)
            pong_msg = {
                "protocol_version": PROTOCOL_VERSION,
                "type": "pong",
                "message_id": f"server-pong-{uuid.uuid4().hex[:6]}",
                "device_id": self.engine.device_id,
                "timestamp": time.time(),
                "payload": {
                    "reply_to": msg_id,
                    "battery": {"available": False, "percentage": None}
                }
            }
            await websocket.send(json.dumps(pong_msg))

        elif msg_type == "pong":
            # 게스트 파이의 응답 확인 (이미 _last_guest_activity 갱신됨)
            pass

        # 2. 전체 상태 요청 (state_request)
        elif msg_type == "state_request":
            print(f"📥 [요청: state_request] 클라이언트에 전체 상태 전송")
            state_msg = {
                "protocol_version": PROTOCOL_VERSION,
                "type": "state",
                "message_id": f"server-state-{uuid.uuid4().hex[:8]}",
                "device_id": self.engine.device_id,
                "timestamp": time.time(),
                "payload": self.engine.get_state()
            }
            await websocket.send(json.dumps(state_msg))

        # 3. 화면 가상 버튼 터치 (button_event)
        elif msg_type == "button_event":
            if websocket is self._guest_connection and self.engine.battle_manager is not None:
                await self._error(websocket, msg_id, "NOT_AUTHORIZED", "Use guest battle input messages")
                return
            btn = payload.get("button")
            evt = payload.get("event", "press")
            print(f"📱 [스마트폰 화면 입력] >> Button {btn}")
            res = self.engine.handle_button_event(button=btn, event=evt, message_id=msg_id)
            ack_msg = {
                "protocol_version": PROTOCOL_VERSION,
                "type": "ack" if res.get("status") == "accepted" else "error",
                "message_id": f"server-ack-{uuid.uuid4().hex[:6]}",
                "device_id": self.engine.device_id,
                "timestamp": time.time(),
                "payload": {"reply_to": msg_id, **res}
            }
            await websocket.send(json.dumps(ack_msg))

        # 3-1. 로컬 Unity가 자기 파이에게 상대 호스트 파이로 배틀 접속 요청 (peer_battle_request)
        elif msg_type == "peer_battle_request":
            host_url = payload.get("host_url")
            if not isinstance(host_url, str) or not (host_url.startswith("ws://") or host_url.startswith("wss://")):
                await self._error(websocket, msg_id, "INVALID_PAYLOAD", "Expected valid ws:// host_url")
                return
            with_mini_game = payload.get("with_mini_game", True)
            if not isinstance(with_mini_game, bool):
                await self._error(websocket, msg_id, "INVALID_PAYLOAD", "Expected a boolean with_mini_game")
                return
            res = await self.start_peer_battle(host_url, with_mini_game=with_mini_game)
            if res["status"] == "accepted":
                await websocket.send(self._message("ack", {"reply_to": msg_id, "status": "accepted"}))
            else:
                await self._error(websocket, msg_id, res["code"], res["message"])

        # 4. 배틀 신청 수신 (battle_invite - 게스트 파이 ➔ 호스트 파이)
        elif msg_type == "battle_invite":
            async with self._invite_lock:
                host = self.engine.tamagotchi
                guest_id = payload.get("player_id")
                guest_name = payload.get("name")
                with_mini_game = payload.get("with_mini_game", True)
                if not isinstance(with_mini_game, bool):
                    await self._error(websocket, msg_id, "INVALID_PAYLOAD", "Expected a boolean with_mini_game")
                    return
                if (not isinstance(guest_id, str) or not guest_id or guest_id == host.pet_id
                        or not isinstance(guest_name, str) or not guest_name):
                    await self._error(websocket, msg_id, "INVALID_PAYLOAD", "Expected a distinct guest player ID and name")
                    return
                if (self.engine.battle_manager is not None or self.engine.is_guest_battle
                        or not host.is_alive or host.is_sleeping):
                    await self._error(websocket, msg_id, "INVALID_STATE", "Host pet cannot battle right now")
                    return

                battle_id = f"battle-{uuid.uuid4().hex}"
                await websocket.send(self._message("accept", {
                    "reply_to": msg_id,
                    "battle_id": battle_id,
                    "host_player_id": host.pet_id,
                    "guest_player_id": guest_id,
                }))
                self._guest_connection = websocket
                self._guest_player_id = guest_id
                self._last_guest_activity = time.time()
                self.engine.start_battle(BattleManager(
                    battle_id, self.engine.device_id, host.pet_id, host.name,
                    guest_id, guest_name, with_mini_game=with_mini_game,
                ))

        elif msg_type == "mini_game_input":
            if websocket is not self._guest_connection or payload.get("player_id") != self._guest_player_id:
                await self._error(websocket, msg_id, "NOT_AUTHORIZED", "Only the invited guest can send this input")
                return
            result = self.engine.handle_mini_game_input(
                payload.get("battle_id"), payload.get("mini_game_id"), self._guest_player_id,
                payload.get("input_index"), payload.get("button"), msg_id,
            )
            if result["status"] == "error":
                await self._error(websocket, msg_id, result["code"], result["message"])
            else:
                await websocket.send(self._message("ack", {"reply_to": msg_id, "status": result["status"]}))

        # 5. 배틀 선택 (choose - protocol.md 10.4)
        elif msg_type == "choose":
            if websocket is not self._guest_connection or payload.get("player_id") != self._guest_player_id:
                await self._error(websocket, msg_id, "NOT_AUTHORIZED", "Only the invited guest can choose")
                return
            move = payload.get("move")
            if not isinstance(move, str):
                await self._error(websocket, msg_id, "INVALID_PAYLOAD", "Expected a battle move")
                return
            res = self.engine.handle_battle_choice(
                payload.get("battle_id"), self._guest_player_id, move, payload.get("turn"),
            )
            if res["success"]:
                await websocket.send(self._message("ack", {"reply_to": msg_id, "status": "accepted", **res}))
            else:
                await self._error(websocket, msg_id, res["error_code"], res["message"])

        else:
            await self._error(websocket, msg_id, "UNKNOWN_TYPE", f"Unsupported message type: {msg_type}")

    async def client_handler(self, websocket: websockets.WebSocketServerProtocol):
        """개별 WebSocket 클라이언트(스마트폰 또는 게스트 파이) 연결 관리"""
        with self.clients_lock:
            self.clients.add(websocket)
        print(f"\n🎉 [접속 성공] 클라이언트 연결됨! (IP: {websocket.remote_address})")
        self.engine.set_connection_status(True)

        try:
            async for message in websocket:
                await self.handle_message(websocket, message)
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            with self.clients_lock:
                self.clients.discard(websocket)
            print(f"\n⚠️ [연결 해제] 클라이언트 종료됨 (IP: {websocket.remote_address})")
            if websocket is self._guest_connection:
                self._guest_connection = None
                self._guest_player_id = None
                bm = self.engine.battle_manager
                if bm is not None and bm.phase != "ended":
                    print("⚠️ [배틀 중단] 게스트 연결 해제로 진행 중인 배틀을 무효 종료합니다.")
                    self.engine.abort_battle()
            with self.clients_lock:
                has_local_clients = any(c is not self._guest_connection for c in self.clients)
            if not has_local_clients:
                self.engine.set_connection_status(False)

    async def heartbeat_watcher(self):
        """1초 주기로 ping/pong을 검사하여 Unity 및 게스트 파이 연결 끊김 감지"""
        while self.running:
            await asyncio.sleep(1.0)
            with self.clients_lock:
                local_clients = [c for c in self.clients if c is not self._guest_connection]
                guest_ws = self._guest_connection

            if local_clients and (time.time() - self.last_ping_time > HEARTBEAT_TIMEOUT_SEC):
                self.engine.set_connection_status(False)

            bm = self.engine.battle_manager
            if guest_ws is not None and bm is not None and bm.phase != "ended":
                try:
                    await guest_ws.send(self._message("ping", {}))
                except Exception:
                    pass
                if time.time() - self._last_guest_activity > HEARTBEAT_TIMEOUT_SEC:
                    print("⚠️ [배틀 중단] 게스트 파이 응답 시간 초과로 배틀을 무효 종료합니다.")
                    self._guest_connection = None
                    self._guest_player_id = None
                    self.engine.abort_battle()

    async def tick_loop(self):
        """엔진 시간 경과 주기적 틱 및 15초 자동 세이브"""
        save_counter = 0
        while self.running:
            await asyncio.sleep(1.0)
            self.engine.update_tick()

            save_counter += 1
            if save_counter >= 15:
                save_counter = 0
                save_game(self.engine.tamagotchi, self.save_path)

    async def start(self):
        """통합 WebSocket 서버 시작"""
        self.loop = asyncio.get_running_loop()
        self.peer_client.loop = self.loop

        print("=" * 65)
        print(" 🐣 라즈베리파이 다마고치 통합 WebSocket 서버 가동")
        print("=" * 65)
        print(f"  - WebSocket 주소 : ws://{self.host}:{self.port}")
        print(f"  - 하드웨어 조작기: {'연결 활성화 (버튼/LED)' if self.hw else '비활성화'}")
        print(f"  - 캐릭터 이름    : {self.engine.tamagotchi.name} ({self.engine.tamagotchi.pet_id})")
        print("=" * 65)
        print("  스마트폰(Unity 앱) 또는 상대 라즈베리파이 접속을 기다리는 중입니다...\n")

        self._ws_server = await websockets.serve(self.client_handler, self.host, self.port)
        watcher_task = asyncio.create_task(self.heartbeat_watcher())
        tick_task = asyncio.create_task(self.tick_loop())

        try:
            await asyncio.Future()  # 무한 실행 대기
        except asyncio.CancelledError:
            pass
        finally:
            self.running = False
            watcher_task.cancel()
            tick_task.cancel()
            await self.peer_client.stop()
            self._ws_server.close()
            await self._ws_server.wait_closed()
            save_game(self.engine.tamagotchi, self.save_path)
            if self.hw:
                self.hw.cleanup()
            print("[INFO] 서버와 하드웨어가 안전하게 정리되었습니다.")

    async def stop(self):
        """테스트 및 데모 환경에서 서버를 안전하게 종료"""
        self.running = False
        await self.peer_client.stop()
        if self._ws_server is not None:
            self._ws_server.close()
            await self._ws_server.wait_closed()
        if self.hw:
            self.hw.cleanup()


def parse_server_args(argv=None):
    parser = argparse.ArgumentParser(description="라즈베리파이 다마고치 통합 WebSocket 서버")
    parser.add_argument("--device-id", default="pi01", help="기기 식별자 (기본: pi01)")
    parser.add_argument("--pet-id", help="저장 캐릭터에 사용할 고유 ID (새 캐릭터 기본: pet01)")
    parser.add_argument("--pet-name", default="Tama", help="다마고치 이름 (기본: Tama)")
    parser.add_argument("--host", default=SERVER_HOST, help=f"바인드 호스트 (기본: {SERVER_HOST})")
    parser.add_argument("--port", type=int, default=SERVER_PORT, help=f"포트 번호 (기본: {SERVER_PORT})")
    parser.add_argument("--save-path", default=None, help="세이브 파일 경로 (기본: data/save.json)")
    parser.add_argument("--no-hw", action="store_true", help="하드웨어 GPIO 비활성화 (PC 테스트용)")
    return parser.parse_args(argv)


def run_server(argv=None):
    args = parse_server_args(argv)
    server = TamagotchiServer(
        enable_hardware=not args.no_hw,
        host=args.host,
        port=args.port,
        device_id=args.device_id,
        pet_name=args.pet_name,
        pet_id=args.pet_id,
        save_path=args.save_path,
    )
    try:
        asyncio.run(server.start())
    except KeyboardInterrupt:
        print("\n\n[INFO] 사용자에 의해 서버를 종료합니다.")


if __name__ == "__main__":
    run_server()

"""
백엔드 통합 WebSocket 서버 (server.py)
스마트폰(Unity 클라이언트) 및 라즈베리파이 물리 조작기(버튼 3개 + LED 4개)를
게임 엔진과 한 몸으로 묶어 실시간 양방향 통신을 제공하는 통합 서버입니다.
"""

import os
import sys

# 1. 라즈베리파이 OS (Debian Bookworm) lgpio 알림 파이프 권한 오류 방지
os.environ.setdefault('LG_WD', '/tmp')

# 2. 프로젝트 루트 경로 보정
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import asyncio
import json
import time
import uuid
import threading
from typing import Set, Dict, Any, Optional

import websockets

from backend.src.config import SERVER_HOST, SERVER_PORT, PROTOCOL_VERSION, HEARTBEAT_TIMEOUT_SEC
from game_engine.core.engine import GameEngine
from game_engine.core.tamagotchi import Tamagotchi
from game_engine.battle.battle_manager import BattleManager
from storage.save_manager import save_game, load_game
from hardware.src.hardware_manager import HardwareManager


class TamagotchiServer:
    def __init__(self, enable_hardware: bool = True):
        self.enable_hardware = enable_hardware
        self.running: bool = True
        self.loop: Optional[asyncio.AbstractEventLoop] = None

        # 1. 저장 데이터 불러오기 또는 신규 다마고치 생성
        pet = load_game() or Tamagotchi(name="Tama", pet_id="pet01")

        # 2. 게임 엔진 초기화 (상태 변화 및 LED 명령 콜백 등록)
        self.engine = GameEngine(
            tamagotchi=pet,
            device_id="pi01",
            on_state_change=self._on_engine_state_change,
            on_led_command=self._on_engine_led_command
        )

        # 3. 하드웨어 조작기(버튼 3개 + LED 4개) 초기화
        self.hw: Optional[HardwareManager] = None
        if self.enable_hardware:
            self.hw = HardwareManager(
                device_id="pi01",
                on_send_event=self._on_hardware_button_event
            )
            # 초기 LED 상태 적용
            initial_leds = self.engine.generate_led_command()
            self.hw.handle_led_command(initial_leds)

        # 4. 접속된 웹소켓 클라이언트(스마트폰 등) 집합
        self.clients: Set[websockets.WebSocketServerProtocol] = set()
        self.last_ping_time: float = time.time()
        self.clients_lock = threading.Lock()
        self._broadcast_lock = asyncio.Lock()
        self._invite_lock = asyncio.Lock()
        self._guest_connection = None
        self._guest_player_id = None
        self._last_mini_game_event = None
        self._last_battle_end_id = None

    def _on_hardware_button_event(self, event_dict: Dict[str, Any]):
        """라즈베리파이 물리 버튼이 눌렸을 때 호출 (하드웨어 인터럽트 스레드)"""
        payload = event_dict.get("payload", {})
        button = payload.get("button")
        event = payload.get("event", "press")
        msg_id = event_dict.get("message_id")

        if button:
            print(f"🔘 [물리 버튼 입력 감지] >> Button {button}")
            # 게임 엔진에 버튼 입력 전달
            res = self.engine.handle_button_event(button=button, event=event, message_id=msg_id)
            # 상태 변경 브로드캐스트는 on_state_change 콜백에 의해 비동기로 자동 전송됨

    def _on_engine_state_change(self, state: Dict[str, Any]):
        """엔진 상태가 변경되었을 때 스마트폰 클라이언트들에 브로드캐스트"""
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

    async def broadcast_state(self, state):
        """엔진에서 캡처한 상태와 미니게임 이벤트를 생성 순서대로 전송한다."""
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

            if battle is None:
                self._guest_connection = None
                self._guest_player_id = None
                end_payload = self.engine.last_battle_end_payload
                if end_payload is not None and end_payload.get("battle_id") != self._last_battle_end_id:
                    self._last_battle_end_id = end_payload.get("battle_id")
                    await self._broadcast(clients, "battle_end", end_payload)

            await self._broadcast(clients, "state", state)

            if battle is not None and battle.get("phase") == "ended":
                bm = self.engine.battle_manager
                if bm is not None and bm.battle_id == battle.get("battle_id") and bm.battle_id != self._last_battle_end_id:
                    self._last_battle_end_id = bm.battle_id
                    await self._broadcast(clients, "battle_end", bm.get_battle_end_payload())

    async def _error(self, websocket, message_id, code, message):
        await websocket.send(self._message("error", {
            "reply_to": message_id, "code": code, "message": message,
        }))

    async def handle_message(self, websocket: websockets.WebSocketServerProtocol, message_str: str):
        """스마트폰 클라이언트로부터 수신된 JSON 패킷 파싱 및 처리"""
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

        # 1. Ping / Pong (Heartbeat)
        if msg_type == "ping":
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

        # 4. 배틀 신청 수신 (battle_invite - 게스트 ➔ 호스트)
        elif msg_type == "battle_invite":
            async with self._invite_lock:
                host = self.engine.tamagotchi
                guest_id = payload.get("player_id")
                guest_name = payload.get("name")
                if (not isinstance(guest_id, str) or not guest_id or guest_id == host.pet_id
                        or not isinstance(guest_name, str) or not guest_name):
                    await self._error(websocket, msg_id, "INVALID_PAYLOAD", "Expected a distinct guest player ID and name")
                    return
                if self.engine.battle_manager is not None or not host.is_alive or host.is_sleeping:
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
                self.engine.start_battle(BattleManager(
                    battle_id, self.engine.device_id, host.pet_id, host.name,
                    guest_id, guest_name, with_mini_game=True,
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
                await websocket.send(self._message("error", {"reply_to": msg_id, "code": res["error_code"], **res}))

    async def client_handler(self, websocket: websockets.WebSocketServerProtocol):
        """개별 스마트폰 클라이언트 연결 관리"""
        with self.clients_lock:
            self.clients.add(websocket)
        print(f"\n🎉 [접속 성공] 스마트폰 클라이언트 연결됨! (IP: {websocket.remote_address})")
        self.engine.set_connection_status(True)

        try:
            async for message in websocket:
                await self.handle_message(websocket, message)
        except websockets.exceptions.ConnectionClosed:
            pass
        finally:
            with self.clients_lock:
                self.clients.discard(websocket)
            print(f"\n⚠️ [연결 해제] 스마트폰 클라이언트 종료됨 (IP: {websocket.remote_address})")
            if websocket is self._guest_connection:
                self._guest_connection = None
                self._guest_player_id = None
                if self.engine.battle_manager is not None:
                    print("⚠️ [배틀 중단] 게스트 연결 해제로 진행 중인 배틀을 무효 종료합니다.")
                    self.engine.abort_battle()
            if not self.clients:
                self.engine.set_connection_status(False)

    async def heartbeat_watcher(self):
        """1초 주기로 ping 수신 여부를 검사하여 연결 끊김 감지"""
        while self.running:
            await asyncio.sleep(1.0)
            if self.clients:
                if time.time() - self.last_ping_time > HEARTBEAT_TIMEOUT_SEC:
                    # 3초 이상 ping 무응답 시 연결 끊김 처리 ➔ 물리 LED 깜빡임 전환
                    self.engine.set_connection_status(False)

    async def tick_loop(self):
        """엔진 시간 경과 주기적 틱 및 15초 자동 세이브"""
        save_counter = 0
        while self.running:
            await asyncio.sleep(1.0)
            self.engine.update_tick()

            save_counter += 1
            if save_counter >= 15:
                save_counter = 0
                save_game(self.engine.tamagotchi)

    async def start(self):
        """통합 WebSocket 서버 시작"""
        self.loop = asyncio.get_running_loop()

        print("=" * 65)
        print(" 🐣 라즈베리파이 다마고치 통합 WebSocket 서버 가동")
        print("=" * 65)
        print(f"  - WebSocket 주소 : ws://{SERVER_HOST}:{SERVER_PORT}")
        print(f"  - 하드웨어 조작기: {'연결 활성화 (버튼/LED)' if self.hw else '비활성화'}")
        print(f"  - 캐릭터 이름    : {self.engine.tamagotchi.name}")
        print("=" * 65)
        print("  스마트폰(Unity 앱) 또는 가상 클라이언트 접속을 기다리는 중입니다...\n")

        server = await websockets.serve(self.client_handler, SERVER_HOST, SERVER_PORT)
        watcher_task = asyncio.create_task(self.heartbeat_watcher())
        tick_task = asyncio.create_task(self.tick_loop())

        try:
            await asyncio.Future()  # 무한 실행 대기
        except asyncio.CancelledError:
            pass
        finally:
            self.running = False
            server.close()
            await server.wait_closed()
            save_game(self.engine.tamagotchi)
            if self.hw:
                self.hw.cleanup()
            print("[INFO] 서버와 하드웨어가 안전하게 정리되었습니다.")


def run_server():
    server = TamagotchiServer(enable_hardware=True)
    try:
        asyncio.run(server.start())
    except KeyboardInterrupt:
        print("\n\n[INFO] 사용자에 의해 서버를 종료합니다.")


if __name__ == "__main__":
    run_server()

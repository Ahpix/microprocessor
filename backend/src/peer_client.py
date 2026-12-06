"""
Pi-to-Pi 게스트 배틀 WebSocket 클라이언트 (peer_client.py)
게스트 라즈베리파이가 호스트 라즈베리파이 서버(ws://<host_ip>:<port>)에 접속하여
배틀 신청(battle_invite), 호스트 상태(state) 수신 동기화, 입력(mini_game_input / choose) 전달,
종료 보상(battle_end) 반영을 수행합니다.
"""

import asyncio
import json
import time
import uuid
from typing import Any, Callable, Dict, Optional

import websockets

from backend.src.config import PROTOCOL_VERSION, HEARTBEAT_INTERVAL_SEC
from game_engine.core.engine import GameEngine


class PeerBattleClient:
    def __init__(
        self,
        engine: GameEngine,
        loop: Optional[asyncio.AbstractEventLoop] = None,
        on_save: Optional[Callable[[], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ):
        self.engine = engine
        self.loop = loop
        self.on_save = on_save
        self.on_log = on_log

        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.battle_id: Optional[str] = None
        self.host_url: Optional[str] = None
        self._task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._running = False
        self._received_battle_end = False

    def _log(self, msg: str):
        if self.on_log:
            self.on_log(msg)
        else:
            print(msg)

    @property
    def is_connected(self) -> bool:
        return self._running and self.ws is not None

    def _make_packet(self, msg_type: str, payload: Dict[str, Any]) -> str:
        return json.dumps({
            "protocol_version": PROTOCOL_VERSION,
            "type": msg_type,
            "message_id": f"{self.engine.device_id}-{msg_type}-{uuid.uuid4().hex[:8]}",
            "device_id": self.engine.device_id,
            "timestamp": time.time(),
            "payload": payload,
        })

    async def send_packet(self, msg_type: str, payload: Dict[str, Any]) -> bool:
        if self.ws is None:
            return False
        try:
            await self.ws.send(self._make_packet(msg_type, payload))
            return True
        except Exception as exc:
            self._log(f"⚠️ [PeerClient] 전송 실패 ({msg_type}): {exc}")
            return False

    def send_packet_threadsafe(self, msg_type: str, payload: Dict[str, Any]):
        """하드웨어 인터럽트 등 외부 스레드에서 안전하게 호스트로 패킷 전송"""
        loop = self.loop
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(self.send_packet(msg_type, payload), loop)

    def start(self, host_url: str, loop: Optional[asyncio.AbstractEventLoop] = None, *, with_mini_game: bool = True):
        """백그라운드 비동기 태스크로 호스트에 접속 및 배틀 시작"""
        if loop is not None:
            self.loop = loop
        if self._task and not self._task.done():
            raise RuntimeError("Peer battle is already active")
        self._running = True
        self._received_battle_end = False
        self.host_url = host_url
        target_loop = self.loop or asyncio.get_running_loop()
        self.loop = target_loop
        self._task = target_loop.create_task(self._run(host_url, with_mini_game))
        return self._task

    async def stop(self):
        """게스트 배틀 연결 종료"""
        self._running = False
        if self._heartbeat_task and not self._heartbeat_task.done():
            self._heartbeat_task.cancel()
        if self.ws is not None:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None
        if self._task and not self._task.done() and asyncio.current_task() is not self._task:
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _heartbeat_loop(self):
        while self._running and self.ws is not None:
            try:
                await asyncio.sleep(HEARTBEAT_INTERVAL_SEC)
                if self.ws is not None:
                    await self.send_packet("ping", {})
            except asyncio.CancelledError:
                break
            except Exception:
                break

    async def _run(self, host_url: str, with_mini_game: bool):
        try:
            async with websockets.connect(host_url, open_timeout=5) as ws:
                self.ws = ws
                self._log(f"🔗 [PeerClient] 호스트({host_url}) 연결 성공! 배틀 신청 전송...")

                # 본인 파이의 캐릭터 정보로 battle_invite 전송
                await self.send_packet("battle_invite", {
                    "player_id": self.engine.tamagotchi.pet_id,
                    "name": self.engine.tamagotchi.name,
                    "with_mini_game": with_mini_game,
                })

                self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())

                async for raw in ws:
                    if not self._running:
                        break
                    await self._handle_message(raw)

        except asyncio.CancelledError:
            pass
        except Exception as exc:
            self._log(f"⚠️ [PeerClient] 호스트 연결 오류: {exc}")
        finally:
            self._running = False
            if self._heartbeat_task and not self._heartbeat_task.done():
                self._heartbeat_task.cancel()
            self.ws = None
            self.battle_id = None
            # battle_end 없이 끊어진 경우 무효 종료 처리
            if not self._received_battle_end and self.engine.is_guest_battle:
                self.engine.abort_guest_battle()
                self._log("⚠️ [PeerClient] 호스트와의 연결이 끊어져 배틀을 무효 종료했습니다.")

    async def _handle_message(self, raw: str):
        try:
            data = json.loads(raw)
        except Exception:
            return

        msg_type = data.get("type")
        msg_id = data.get("message_id")
        payload = data.get("payload", {})

        if msg_type == "ping":
            await self.send_packet("pong", {
                "reply_to": msg_id,
                "battery": {"available": False, "percentage": None},
            })
        elif msg_type == "accept":
            self.battle_id = payload.get("battle_id")
            self._log(f"⚔️ [PeerClient] 호스트 배틀 수락! battle_id={self.battle_id}")
        elif msg_type == "state":
            battle = payload.get("battle")
            if not self._received_battle_end:
                self.engine.sync_guest_battle(battle)
        elif msg_type == "battle_end":
            self._received_battle_end = True
            self.engine.apply_guest_battle_end(payload)
            if self.on_save:
                self.on_save()
            self._log(
                f"🏁 [PeerClient] 배틀 종료! winner={payload.get('winner_player_id')}, reason={payload.get('reason')}"
            )
            self._running = False
            if self.ws is not None:
                await self.ws.close()
        elif msg_type == "error":
            code = payload.get("code")
            msg = payload.get("message")
            self._log(f"❌ [PeerClient] 호스트 오류 ({code}): {msg}")
            # 선택 거절 시 게스트의 대기 상태 초기화
            with self.engine.lock:
                self.engine._guest_pending_move = None
                self.engine._guest_pending_turn = None
            if code == "INVALID_STATE" and self.battle_id is None:
                self._running = False
                if self.ws is not None:
                    await self.ws.close()

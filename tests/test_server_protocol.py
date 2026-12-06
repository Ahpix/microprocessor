import asyncio
import json

from backend.src.server import TamagotchiServer, parse_server_args


class _FakeWebSocket:
    def __init__(self):
        self.sent = []

    async def send(self, msg: str):
        self.sent.append(json.loads(msg))


def test_parse_server_args_custom_pi_options():
    args = parse_server_args([
        "--device-id", "pi02",
        "--pet-id", "pet02",
        "--pet-name", "Mochi",
        "--port", "8766",
        "--no-hw",
    ])
    assert args.device_id == "pi02"
    assert args.pet_id == "pet02"
    assert args.pet_name == "Mochi"
    assert args.port == 8766
    assert args.no_hw is True


def test_server_rejects_unsupported_version_and_unknown_type(tmp_path):
    server = TamagotchiServer(
        enable_hardware=False,
        save_path=str(tmp_path / "save.json"),
    )
    ws = _FakeWebSocket()

    async def _run():
        await server.handle_message(ws, json.dumps({
            "protocol_version": 99,
            "type": "ping",
            "message_id": "m-ver",
            "payload": {},
        }))
        await server.handle_message(ws, json.dumps({
            "protocol_version": 1,
            "type": "non_existent_type",
            "message_id": "m-type",
            "payload": {},
        }))

    asyncio.run(_run())
    assert len(ws.sent) == 2
    assert ws.sent[0]["type"] == "error"
    assert ws.sent[0]["payload"]["code"] == "UNSUPPORTED_VERSION"
    assert ws.sent[1]["type"] == "error"
    assert ws.sent[1]["payload"]["code"] == "UNKNOWN_TYPE"

import asyncio
import json

from backend.src.server import TamagotchiServer, parse_server_args
from game_engine.core.tamagotchi import Tamagotchi
from storage.save_manager import save_game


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


def test_explicit_pet_id_keeps_the_saved_character(tmp_path):
    path = str(tmp_path / "save.json")
    pet = Tamagotchi(name="Mochi", pet_id="old-id")
    pet.happiness = 65
    save_game(pet, path)

    restored = TamagotchiServer(enable_hardware=False, save_path=path)
    guest = TamagotchiServer(enable_hardware=False, save_path=path, pet_id="pet02")

    assert restored.engine.tamagotchi.pet_id == "old-id"
    assert guest.engine.tamagotchi.pet_id == "pet02"
    assert guest.engine.tamagotchi.name == "Mochi"
    assert round(guest.engine.tamagotchi.happiness) == 65


def test_hardware_manager_applies_engine_led_command():
    from game_engine.core.engine import GameEngine
    from hardware.src.hardware_manager import HardwareManager

    engine = GameEngine()
    hw = HardwareManager(device_id="pi01")
    try:
        hw.handle_led_command(engine.generate_led_command())
        assert hw.led_controller._states["satiety"]["mode"] == "on"
        assert hw.led_controller._states["connection"]["mode"] == "on"

        engine.set_connection_status(False)
        hw.handle_led_command(engine.generate_led_command())
        assert hw.led_controller._states["connection"]["mode"] == "blink"
    finally:
        hw.cleanup()

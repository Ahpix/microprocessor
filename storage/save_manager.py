import json
import os
from typing import Optional

from game_engine.core.tamagotchi import Tamagotchi


SAVE_PATH = "data/save.json"


def has_save(save_path: Optional[str] = None) -> bool:
    """저장 파일 존재 여부 확인"""
    path = save_path or SAVE_PATH
    return os.path.exists(path)


def save_game(tamagotchi: Tamagotchi, save_path: Optional[str] = None) -> None:
    """다마고치 상태를 JSON 파일로 저장"""
    path = save_path or SAVE_PATH
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)

    data = tamagotchi.to_dict()

    with open(path, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=4)


def load_game(save_path: Optional[str] = None) -> Optional[Tamagotchi]:
    """JSON 파일에서 다마고치 상태 불러오기"""
    path = save_path or SAVE_PATH
    if not has_save(path):
        return None

    try:
        with open(path, "r", encoding="utf-8") as file:
            data = json.load(file)
        return Tamagotchi.from_dict(data)
    except Exception:
        return None

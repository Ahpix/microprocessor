#!/usr/bin/env python3
"""
🚀 다마고치 통합 WebSocket 서버 실행 진입점 (run_server.py)
물리 버튼/LED 하드웨어 조작기와 스마트폰 WebSocket 통신을 동시에 처리합니다.

실행 방법:
  python3 run_server.py
"""

from backend.src.server import run_server

if __name__ == "__main__":
    run_server()

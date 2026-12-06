# Unity에서 라즈베리파이로 턴제 배틀 실행

1. 라즈베리파이 두 대와 스마트폰 두 대를 같은 네트워크에 연결한다. 각 파이에서 저장소의 하드웨어 의존성을 설치한다.

   `python3 -m pip install -r hardware/requirements.txt`

2. 저장소 루트에서 각 파이의 서버를 실행한다. 두 파이의 캐릭터 ID는 서로 달라야 한다.

   - 호스트 파이 A · `python3 run_server.py --device-id pi01 --pet-id pet01`
   - 게스트 파이 B · `python3 run_server.py --device-id pi02 --pet-id pet02 --pet-name Mochi`

   `--pet-id`를 지정하면 기존 저장 캐릭터의 상태를 불러오고 참가자 ID를 지정한 값으로 맞춘다.

3. Unity 6000.6.0f1의 `frontend` 프로젝트에서 `SampleScene`을 사용한다. 스마트폰 A는 파이 A, 스마트폰 B는 파이 B의 `ws://<자기 파이 IP>:8765`에 접속한다.
4. 양쪽 화면의 **Input: Pi buttons** 상태에서 호스트는 대기한다. 게스트는 **Battle setup**을 열고 호스트 파이 A의 `ws://<호스트 파이 IP>:8765`를 입력하고 **Challenge host Pi**를 누른다.
5. 배틀 1턴이 시작하면 양쪽에서 각자의 파이 버튼으로 **A 공격 / B 방어 / C 스킬**을 선택한다. 두 스마트폰은 각자 자기 파이에서 같은 경기 결과를 받는다.

평소에는 같은 씬에서 포만감·행복도·에너지와 선택된 육성 메뉴를 확인할 수 있다. 홈에서는 **A 다음 메뉴 / B 실행 / C 먹이 메뉴**, 수면 중에는 **B 깨우기**를 사용한다. 대전이 끝나면 양쪽 모두 자동으로 육성 화면으로 돌아온다.

홈 화면에서 서버의 `ui.selected_menu`에 해당하는 **Feed → Play → Sleep → Battle setup** 항목에 빨간 테두리가 표시된다. A로 다음 항목으로 이동하고 마지막 항목에서는 Feed로 순환한다. B는 선택한 육성 동작을 실행한다. Battle setup에서는 게스트가 화면에서 **Challenge host Pi**를 눌러 대전을 요청한다. C로 Feed에 돌아오면 테두리도 함께 이동하고, Battle setup에서 돌아올 때는 대전 설정 패널도 닫힌다. 수면·배틀·미니게임·연결 해제 중에는 홈 메뉴 테두리를 숨기며, 재접속 시 자기 파이에서 받은 선택 상태로 복구한다. 두 스마트폰은 각각 연결된 파이의 선택 위치를 표시한다. 터치 테스트 여부와 관계없이 테두리가 보이며, 테두리 자체는 터치 입력을 가로채지 않는다.

`SampleScene`의 Canvas에 있는 `MiniGameScreen` 컴포넌트에는 Feed Menu / Play Menu / Sleep Menu 참조가 연결되어 있다. 씬을 새로 구성할 때도 각 항목의 Button을 연결한다. Battle setup 테두리는 코드에서 만든 버튼에 자동으로 연결된다. 대전의 A 공격 / B 방어 / C 스킬, 미니게임의 A/B/C 입력 규칙은 그대로 사용한다.

에디터에서 화면 버튼을 시험할 때도 각 Unity 화면을 자기 파이 서버에 연결한다. 대전 신청 전에 **Input: Touch test**를 고르고 4단계와 같은 방식으로 대전을 신청한다. 화면의 A/B/C는 양쪽 모두 연결된 파이에 `button_event`로 전달한다. 게스트 파이가 해당 입력을 턴 선택 메시지로 변환해 호스트 파이에 보낸다.

# 0.001% Creature Agent

「0.001% : 아직 이름 없는 것들」의 생물 제작 도구입니다. 컨셉 협의에서 모델 검수, 부위 편집, 무늬 4종, 리깅·제자리 유영·공간 이동, Unreal 전달 ZIP까지 이어집니다.

이 폴더의 **미리보기는 누구나 모델 없이 볼 수 있습니다.** 실제 제작에는 자신의 FBX·텍스처와 로컬 Blender가 필요합니다. AI 대화·이미지 생성은 별도 계정과 사용 권한이 필요합니다.

## Agent 폴더만 받기

언리얼 에셋 전체를 받지 않으려면 Git의 부분 체크아웃을 사용하세요. 다음은 macOS 터미널 기준입니다. GitHub 저장소가 비공개이면 접근 권한이 있는 계정으로 인증해야 합니다.

```sh
GIT_LFS_SKIP_SMUDGE=1 git clone --filter=blob:none --sparse --branch eunsung_background https://github.com/hyeongjunyoo-hub/CapstoneDesignProject1.git CapstoneDesignProject1-agent
cd CapstoneDesignProject1-agent
git sparse-checkout set Agent_AI
```

아래 명령은 저장소 폴더 안에서 시작합니다. 이미 `Agent_AI` 안에 있다면 `cd Agent_AI`를 반복하지 마세요.

## 먼저 둘러보기

Python 3.11 이상에서 저장소의 `Agent_AI` 폴더로 이동해 실행합니다. 이 경로는 Python 표준 라이브러리만 사용하며 API 키가 필요하지 않습니다.

```sh
cd Agent_AI
python3 -B launch.py --preview
```

Windows에서는 `python3` 대신 `py`를 사용할 수 있습니다. 브라우저가 열리고 9종 각각의 무늬 4종, 부위 구분, 제자리 동작과 공간 이동을 선택할 수 있습니다. 종료는 터미널에서 `Ctrl+C`입니다.

HTML 파일 하나만 복사하면 연결된 이미지가 빠집니다. `preview/` 전체를 함께 보관하세요. `file://`로 열면 브라우저가 JSON 읽기를 막을 수 있어 위 명령으로 여는 것을 권장합니다.

## 제작 환경 설치

현재 제작 프로그램은 **macOS에서 Python 3.13과 Blender로 검증**했습니다. 파일 잠금·키체인·JPEG 준비 등 macOS 의존 부분이 있어 Windows에서 제작 Agent 전체가 실행된다고 보장하지 않습니다. Windows에서는 미리보기를 사용하고 Unreal 전달물을 가져올 수 있습니다. Windows Unreal에서의 최종 컴파일·화면 검증은 별도입니다.

```sh
cd Agent_AI
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -B launch.py --check
```

Blender를 별도로 설치하세요. macOS의 기본 설치 위치 또는 `PATH`의 `blender`를 찾습니다. Python 패키지 설치만으로 Blender나 Unreal Engine이 설치되지는 않습니다.

## 연습 모델로 시작하기

외부 에셋과 전시 원본 모델은 포함하지 않습니다. 아래 명령은 간단한 몸통·양쪽 막·눈이 있는 연습 FBX와 색상 텍스처를 로컬 Blender로 만듭니다. 유료 호출이나 로그인이 없고, 기존 폴더를 덮어쓰지 않습니다.

```sh
python -B launch.py --sample
python -B launch.py --confirmed
```

`sample_creature`를 선택한 다음 메뉴의 **1 다음 단계**로 진행하세요. 하나의 메시 안에 `body`, `fins`, `eyes` 슬롯이 있습니다. 세 슬롯은 같은 `sample_basecolor.png`를 읽습니다. 맵 연결 후보를 직접 확인하세요. 연습용 형상이며 전시용 생물 품질을 보장하는 예제가 아닙니다.

## 내 모델의 부위·무늬·유영 제작

아래 구조로 **FBX 한 개와 그 모델의 PNG 맵**을 넣으면 목록에 나타납니다. 실제 등록·설정은 프로그램이 생성하므로 다른 사람의 `등록.json`이나 승인 기록을 복사하지 마세요.

```text
Agent_AI/
  확정생물/
    my_creature/
      원본/
        my_creature.fbx
        Textures/
          my_creature_basecolor.png
          my_creature_roughness.png
```

```sh
python -B launch.py --confirmed
```

진행 순서는 다음과 같습니다.

1. 사용할 메시 선택. FBX 한 파일 안에 메시가 여러 개일 수 있습니다.
2. 슬롯별 색상·발광·불투명도·거칠기·금속성 맵 연결 확인.
3. localhost 부위 편집기에서 몸통·부속지·발광 기관·원본 유지 영역을 확인하고 수정.
4. 생물별 무늬 4종을 비교하고 수정·채택.
5. 방향 그림을 보고 앞과 등을 정하고, 형태별 유영 또는 기존 애니메이션 재사용 선택.
6. 제자리 동작과 공간 경로를 직접 확인·채택.
7. 비교 이미지·HTML 안내·실사용 맵·FBX·언리얼 코드가 포함된 전달 ZIP 생성.

부위 편집 HTML은 `tools/region_editor.html`에 있고 Agent가 모델·맵을 준비한 뒤 localhost로 엽니다. HTML만 따로 열면 모델과 저장 연결이 없으므로 실제 편집을 완료할 수 없습니다. **‘터미널로 보내기’ 후 터미널의 확인 단계까지 진행**해야 저장됩니다.

`preview/`는 제작 결과를 보는 예시 갤러리입니다. 이 갤러리에서 실제 모델의 무늬나 뼈대가 수정되지는 않습니다. 수정은 위 제작 메뉴에서 진행합니다.

## 컨셉부터 새로 제작하기

```sh
python -B launch.py --agent
```

프로그램 안에서 구독 로그인·컨셉 협의·이미지 생성·선택·Meshy 요청문 준비를 진행합니다. 이미지 API는 구독과 별도 과금입니다. 개인 키를 코드에 쓰거나 GitHub에 올리지 마세요. 구독 모델·이미지 모델의 이용 가능 여부는 각 사용자의 계정과 서비스 정책에 따라 달라집니다. 이 저장소 배포 과정에서는 유료 생성이나 새로운 로그인 시험을 하지 않았습니다.

3D 생성 사이트는 별도 서비스입니다. 일반 흐름에서는 모델을 받아 `원본`에 넣습니다. 웹사이트의 샘플만 보고 실제 생성·리깅이 자동으로 완료됐다고 판단하지 마세요.

## Unreal 팀에 전달하기

Agent가 만든 ZIP의 `먼저읽기.html`과 사용법을 따라 가져옵니다. `unreal_templates/`에는 재질·유영 준비 스크립트와 `CreatureExhibitMotion` C++ 플러그인 템플릿이 있습니다. 속도·범위·경로 등은 전달물에 따라 에디터에서 조정합니다. 기존 손전등 BP 연결과 실제 재생은 팀 프로젝트에서 확인해야 합니다.

Unreal 프로젝트 본체는 이 저장소의 `eunsung_background` 브랜치 상위 폴더에 있습니다. Agent 코드와 기존 프로젝트 에셋의 배포·이용 조건은 서로 다를 수 있습니다.

## 폴더 구성

| 경로 | 역할 |
| --- | --- |
| `agent.py`, `launch.py` | 제작 프로그램과 공유용 실행 메뉴 |
| `tools/` | 단계 진행, 부위 편집 HTML, 무늬·유영·ZIP 관리 |
| `blender_tools/` | 모델 검사, 부위 준비, 리깅·동작·렌더 작업 |
| `unreal_templates/` | Unreal 준비 코드·이동 플러그인 템플릿 |
| `preview/` | 이미지·애니메이션이 함께 들어 있는 9종 미리보기 |
| `examples/` | 직접 생성하는 연습 모델 스크립트 |
| `tests/` | 외부 계정 없이 실행하는 자동 검사 |
| `양식/` | 새 작업에 쓰는 빈 기록 양식 |

계정 설정, 로그인 이력, API 사용 기록, 개인 작업 상태, 원본 모델, `.venv`, 캐시, ZIP과 동영상은 제외했습니다. 각 사용자가 실행하면 자기 컴퓨터에 새 설정과 작업 기록이 만들어집니다. 자동 용량 정리는 코드가 식별한 이전 자동 출력에 한정되며 원본과 수동 수정본을 임의 삭제하지 않습니다.

## 검사

의존성을 설치한 환경에서 실행합니다. 유료 API·로그인·실제 전시 에셋을 사용하지 않는 시험입니다.

```sh
python -B -m unittest discover -s tests
```

실제 유영의 자연스러움, UV 경계, 맵 역할, Windows Unreal 컴파일·전시 품질은 별도 사용자 확인이 필요합니다. 원래 전시의 유료 에셋이나 모델을 재배포하지 마세요. 저장소가 공개되더라도 포함된 모든 자료의 자유로운 재배포 허가를 뜻하지 않습니다.

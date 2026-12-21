"""Shareable entry point. Preview needs only Python; production stays in agent.py."""
import argparse
import importlib.util
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import sys
import webbrowser

ROOT = Path(__file__).resolve().parent


def blender_executable():
    for item in (shutil.which('blender'), '/Applications/Blender.app/Contents/MacOS/Blender',
                 str(Path.home() / 'Applications/Blender.app/Contents/MacOS/Blender')):
        if item and Path(item).is_file():
            return str(item)
    return None


def check():
    print('Python:', sys.version.split()[0])
    print('미리보기: Python 표준 라이브러리만 사용합니다.')
    present = True
    for module in ('jwt', 'certifi', 'ufbx'):
        ready = importlib.util.find_spec(module) is not None
        present = present and ready
        print(module + ':', '설치됨' if ready else '설치 필요')
    print('Blender:', '찾음' if blender_executable() else '설치 또는 실행 경로 지정 필요')
    print('제작 Agent:', 'macOS 제작 환경' if sys.platform == 'darwin' else
          '현재 제작 코드는 macOS용입니다. 이 환경에서는 --preview를 사용할 수 있습니다.')
    print('계정, 키, 로그인 저장소는 조회하지 않았습니다.')
    return 0 if present and sys.version_info >= (3, 11) else 1


def preview(port=0, browser=True):
    directory = ROOT / 'preview'
    if not (directory / 'index.html').is_file():
        raise ValueError('preview/index.html이 없습니다. Agent_AI 전체 폴더를 받으세요.')
    handler = partial(SimpleHTTPRequestHandler, directory=str(directory))
    with ThreadingHTTPServer(('127.0.0.1', port), handler) as server:
        url = f'http://127.0.0.1:{server.server_port}/'
        print('생물 미리보기:', url, flush=True)
        print('9종의 무늬·부위·움직임을 보는 화면입니다. 수정은 제작 Agent에서 진행합니다.', flush=True)
        print('이 컴퓨터에서만 접속할 수 있습니다. 종료: Ctrl+C', flush=True)
        if browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print('\n미리보기를 종료했습니다.')
    return 0


def main():
    parser = argparse.ArgumentParser(description='0.001% 생물 제작 Agent와 공유용 미리보기')
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--preview', action='store_true', help='키 없이 9종 무늬·부위·유영 보기')
    modes.add_argument('--check', action='store_true', help='실행 환경만 확인. 인증이나 생성 없음')
    modes.add_argument('--sample', action='store_true', help='Blender로 연습 모델 생성. 원본 덮어쓰기 없음')
    modes.add_argument('--confirmed', action='store_true', help='내 FBX의 부위·무늬·유영 제작')
    modes.add_argument('--agent', action='store_true', help='컨셉 협의부터 시작. 별도 구독 로그인 필요')
    modes.add_argument('--blender', action='store_true', help='로컬 Blender 검사·정리 메뉴')
    parser.add_argument('--no-browser', action='store_true', help='미리보기 브라우저 자동 열기 생략')
    parser.add_argument('--port', type=int, default=0, help='미리보기 포트. 기본값은 빈 포트 자동 선택')
    args = parser.parse_args()
    if args.check:
        return check()
    if args.preview:
        return preview(args.port, not args.no_browser)
    if args.sample:
        executable = blender_executable()
        if not executable:
            parser.error('Blender를 설치하거나 blender 실행 파일을 PATH에 추가하세요.')
        return subprocess.call([executable, '-b', '--factory-startup', '--disable-autoexec',
                                '--python-exit-code', '1', '-P', str(ROOT / 'examples/create_sample.py')])
    if sys.platform != 'darwin':
        parser.error('제작 Agent는 현재 macOS용입니다. Windows에서는 --preview와 전달된 UE 코드를 사용하세요.')
    for name in ('작업', '확정생물', '생물레퍼런스이미지'):
        (ROOT / name).mkdir(exist_ok=True)
    option = ['--confirmed'] if args.confirmed else ['--blender'] if args.blender else []
    return subprocess.call([sys.executable, '-B', str(ROOT / 'agent.py'), *option], cwd=ROOT)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as error:
        print('실행하지 못했습니다:', error, file=sys.stderr)
        raise SystemExit(1)

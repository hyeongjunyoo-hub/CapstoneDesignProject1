"""UTF-8 줄 편집. Enter 전 편집/삭제 내용은 저장하거나 전송하지 않는다."""

import builtins
import unicodedata


def enable_editing():
    try:
        import readline
    except ImportError:
        return False
    # 키/경로/대화를 공용 입력 히스토리에 넣지 않는다. 디스크 히스토리도 쓰지 않는다.
    readline.set_auto_history(False)
    readline.clear_history()
    backend = getattr(readline, 'backend', '')
    if backend == 'editline' or 'libedit' in (readline.__doc__ or ''):
        readline.parse_and_bind('bind -e')
        readline.parse_and_bind('bind ^U em-kill-line')
    else:
        readline.parse_and_bind('set editing-mode emacs')
        readline.parse_and_bind('"\\C-u": unix-line-discard')
    return True


def clean_line(value):
    # 화면 이동/삭제 제어 바이트가 입력값에 남으면 전송하지 않고 다시 입력받는다.
    if any(unicodedata.category(c) == 'Cc' and c != '\t' for c in value):
        raise ValueError('입력에 줄바꿈 또는 삭제 제어문자가 남아 있습니다. 한 줄씩 다시 입력하세요. Ctrl+U로 현재 줄을 지울 수 있습니다.')
    return unicodedata.normalize('NFC', value)


def read_line(question=''):
    return clean_line(builtins.input(question))

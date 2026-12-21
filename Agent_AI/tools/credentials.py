"""API 키는 메모리에 두고, 사용자가 선택하면 OS 키체인에도 보관한다. 통신은 하지 않는다."""

import getpass
import os
import warnings


class Credentials:
    def __init__(self, environment=None):
        self._key = None
        self.source = None
        self.verified = False
        environment = os.environ if environment is None else environment
        value = environment.get("OPENAI_API_KEY", "")
        if value:
            self.set_key(value, source="환경 변수")

    def __repr__(self):
        return f"Credentials(registered={self.registered})"

    @property
    def registered(self):
        return self._key is not None

    def set_key(self, value, source="이번 실행에서 입력"):
        value = value.strip()
        if not value or not value.isascii() or any(character.isspace() or not character.isprintable()
                                                   for character in value):
            raise ValueError("키가 비어 있거나 입력 형식이 올바르지 않습니다. 기존 설정을 유지합니다.")
        self._key = value
        self.source = source
        self.verified = False

    def clear(self):
        self._key = None
        self.source = None
        self.verified = False

    def load_saved(self, store):
        if self.registered:
            return False  # 명시적으로 제공한 환경 변수·현재 키를 덮어쓰지 않는다.
        value = store.get()
        if value is None:
            return False
        self.set_key(value, source="Mac 키체인에서 불러옴")
        return True

    def remember(self, store):
        store.set(self.api_key())
        self.source = "Mac 키체인에 저장"

    def api_key(self):
        if not self.registered:
            raise ValueError("먼저 API 설정에서 키를 입력하세요.")
        return self._key


def read_hidden_key(prompt):
    # 입력 숨김을 지원하지 않는 창에서는 일반 입력으로 전환하지 않는다.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(prompt)
    except getpass.GetPassWarning:
        raise RuntimeError("이 창은 키 숨김 입력을 지원하지 않습니다. VS Code의 터미널에서 실행하세요.") from None

"""macOS Keychain Services 연결. 키를 파일·명령행 인수·로그로 내보내지 않는다."""

from contextlib import contextmanager
import ctypes as C
import platform


SERVICE = "kr.cau.capstone.creature-agent.openai-image-api"
ACCOUNT = "default"
NOT_FOUND = -25300


class KeychainError(RuntimeError):
    pass


class _KeyCallbacks(C.Structure):
    _fields_ = [("version", C.c_long), ("retain", C.c_void_p), ("release", C.c_void_p),
                ("copy_description", C.c_void_p), ("equal", C.c_void_p), ("hash", C.c_void_p)]


class _ValueCallbacks(C.Structure):
    _fields_ = [("version", C.c_long), ("retain", C.c_void_p), ("release", C.c_void_p),
                ("copy_description", C.c_void_p), ("equal", C.c_void_p)]


class _SecurityAPI:
    """표준 ctypes로 Apple의 동기 API를 호출한다. 생성 자체는 키체인을 읽지 않는다."""

    def __init__(self):
        if platform.system() != "Darwin":
            raise KeychainError("이 저장 방식은 macOS 전용입니다.")
        self.sec = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
        self.cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        signatures = {
            "CFStringCreateWithCString": (C.c_void_p, [C.c_void_p, C.c_char_p, C.c_uint32]),
            "CFDataCreate": (C.c_void_p, [C.c_void_p, C.c_void_p, C.c_long]),
            "CFDictionaryCreate": (C.c_void_p, [C.c_void_p, C.POINTER(C.c_void_p), C.POINTER(C.c_void_p), C.c_long, C.c_void_p, C.c_void_p]),
            "CFDataGetLength": (C.c_long, [C.c_void_p]), "CFDataGetBytePtr": (C.c_void_p, [C.c_void_p]),
            "CFGetTypeID": (C.c_ulong, [C.c_void_p]), "CFDataGetTypeID": (C.c_ulong, []),
            "CFRelease": (None, [C.c_void_p]),
        }
        for name, (restype, argtypes) in signatures.items():
            function = getattr(self.cf, name)
            function.restype, function.argtypes = restype, argtypes
        for name, arguments in {
            "SecItemCopyMatching": [C.c_void_p, C.POINTER(C.c_void_p)],
            "SecItemAdd": [C.c_void_p, C.c_void_p], "SecItemUpdate": [C.c_void_p, C.c_void_p],
            "SecItemDelete": [C.c_void_p],
        }.items():
            function = getattr(self.sec, name)
            function.restype, function.argtypes = C.c_int32, arguments
        self.keys = _KeyCallbacks.in_dll(self.cf, "kCFTypeDictionaryKeyCallBacks")
        self.values = _ValueCallbacks.in_dll(self.cf, "kCFTypeDictionaryValueCallBacks")

    def constant(self, name):
        library = self.cf if name.startswith("kCF") else self.sec
        return C.c_void_p.in_dll(library, name).value

    @contextmanager
    def objects(self):
        owned = []
        try:
            def keep(pointer):
                if not pointer:
                    raise KeychainError("키체인 요청을 준비하지 못했습니다. 저장 상태를 확인하세요.")
                owned.append(pointer)
                return pointer

            def string(value):
                return keep(self.cf.CFStringCreateWithCString(None, value.encode("utf-8"), 0x08000100))

            def data(value):
                buffer = C.create_string_buffer(value)
                return keep(self.cf.CFDataCreate(None, buffer, len(value)))

            def dictionary(items):
                keys = (C.c_void_p * len(items))(*(self.constant(name) for name, _ in items))
                values = (C.c_void_p * len(items))(*(value for _, value in items))
                return keep(self.cf.CFDictionaryCreate(None, keys, values, len(items), C.byref(self.keys), C.byref(self.values)))

            yield string, data, dictionary
        finally:
            for pointer in reversed(owned):
                self.cf.CFRelease(pointer)

    def query(self, service, account, string):
        return [("kSecClass", self.constant("kSecClassGenericPassword")),
                ("kSecAttrService", string(service)), ("kSecAttrAccount", string(account))]

    def copy(self, service, account):
        with self.objects() as (string, _, dictionary):
            query = self.query(service, account, string) + [
                ("kSecReturnData", self.constant("kCFBooleanTrue")), ("kSecMatchLimit", self.constant("kSecMatchLimitOne"))]
            found = C.c_void_p()
            status = self.sec.SecItemCopyMatching(dictionary(query), C.byref(found))
            try:
                if status != 0:
                    return status, None
                if not found.value or self.cf.CFGetTypeID(found) != self.cf.CFDataGetTypeID():
                    return -26275, None
                size = self.cf.CFDataGetLength(found)
                if not 1 <= size <= 8192:
                    return -26275, None
                return 0, C.string_at(self.cf.CFDataGetBytePtr(found), size)
            finally:
                if found.value:
                    self.cf.CFRelease(found)

    def update(self, service, account, value):
        with self.objects() as (string, data, dictionary):
            query = dictionary(self.query(service, account, string))
            attributes = dictionary([("kSecValueData", data(value))])
            return self.sec.SecItemUpdate(query, attributes)

    def add(self, service, account, value):
        with self.objects() as (string, data, dictionary):
            attributes = self.query(service, account, string) + [
                ("kSecValueData", data(value)), ("kSecAttrLabel", string("Creature Agent — 이미지 API 키"))]
            return self.sec.SecItemAdd(dictionary(attributes), None)

    def delete(self, service, account):
        with self.objects() as (string, _, dictionary):
            return self.sec.SecItemDelete(dictionary(self.query(service, account, string)))


class MacKeychain:
    def __init__(self, api=None):
        try:
            self.api = _SecurityAPI() if api is None else api
        except (OSError, ValueError, AttributeError):
            raise KeychainError("Mac 키체인 연결을 준비하지 못했습니다. 이번 실행의 숨김 입력은 계속 사용할 수 있습니다.") from None

    @staticmethod
    def check(status):
        if status == 0:
            return
        if status in {-128, -25293, -25308, -25291}:
            raise KeychainError("Mac 키체인 접근이 취소·거부됐거나 잠겨 있습니다. 이번 실행의 키는 유지합니다.")
        raise KeychainError(f"Mac 키체인 작업을 완료하지 못했습니다(OSStatus {int(status)}). 키 값은 출력하지 않습니다.")

    def get(self):
        status, value = self.api.copy(SERVICE, ACCOUNT)
        if status == NOT_FOUND:
            return None
        self.check(status)
        try:
            return value.decode("ascii")
        except (AttributeError, UnicodeError):
            raise KeychainError("저장된 API 키 형식을 읽지 못했습니다. API 설정에서 교체하세요.") from None

    def set(self, value):
        if not isinstance(value, str) or not 1 <= len(value) <= 8192 or not value.isascii() or any(c.isspace() or not c.isprintable() for c in value):
            raise ValueError("저장할 키의 입력 형식을 확인하세요.")
        encoded = value.encode("ascii")
        status = self.api.update(SERVICE, ACCOUNT, encoded)
        if status == NOT_FOUND:
            status = self.api.add(SERVICE, ACCOUNT, encoded)
        self.check(status)

    def delete(self):
        status = self.api.delete(SERVICE, ACCOUNT)
        if status != NOT_FOUND:
            self.check(status)


def system_keychain():
    """앱 실행 진입점에서만 호출한다. 테스트·모듈 import는 실제 키를 조회하지 않는다."""
    return MacKeychain() if platform.system() == "Darwin" else None

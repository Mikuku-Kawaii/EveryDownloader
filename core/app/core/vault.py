"""通用本地凭证保险库：Windows 下使用 DPAPI 加密，其他平台显式标记降级。"""

import base64
import binascii
import ctypes
import logging
import sys
from ctypes import wintypes

logger = logging.getLogger(__name__)

PERSISTENT = sys.platform == "win32"
_DPAPI_PREFIX = "dpapi:v1:"
_FALLBACK_PREFIX = "plain:v1:"
_WARNED_FALLBACK = False


class VaultError(RuntimeError):
    """本地凭证加解密失败。"""


class _Blob(ctypes.Structure):
    """Windows DATA_BLOB 的长度与字节指针。"""

    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def crypt_bytes(data: bytes, *, decrypt: bool = False) -> bytes:
    """使用当前 Windows 登录用户的 DPAPI 加解密原始字节。"""
    if not PERSISTENT:
        raise VaultError("当前操作系统不支持 Windows DPAPI")
    if not data:
        return b""
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, result = _Blob(len(data), buffer), _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    transform = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    transform.argtypes = [
        ctypes.POINTER(_Blob),
        ctypes.c_void_p,
        ctypes.POINTER(_Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_Blob),
    ]
    transform.restype = wintypes.BOOL
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = ctypes.c_void_p
    try:
        return ctypes.string_at(result.data, result.length)
    finally:
        free(result.data)


def _valid_b64_payload(value: str, prefix: str) -> bool:
    """校验加密/降级前缀后的载荷是否为非空合法 Base64。"""
    payload = value[len(prefix):]
    if not payload:
        return False
    try:
        base64.b64decode(payload.encode("ascii"), validate=True)
        return True
    except (binascii.Error, ValueError):
        return False


def is_protected(value: str) -> bool:
    """判断字符串是否为当前用户 DPAPI 可解密的合法密文格式。"""
    if not (value.startswith(_DPAPI_PREFIX) and _valid_b64_payload(value, _DPAPI_PREFIX)):
        return False
    if not PERSISTENT:
        return True
    try:
        payload = base64.b64decode(value[len(_DPAPI_PREFIX):].encode("ascii"), validate=True)
        crypt_bytes(payload, decrypt=True).decode("utf-8")
        return True
    except (binascii.Error, ValueError, OSError, UnicodeError):
        return False


def needs_migration(value: str) -> bool:
    """判断非空凭证在当前平台是否需要迁移为 DPAPI 密文。"""
    return bool(value) and PERSISTENT and not is_protected(value)


def encrypt_secret(plaintext: str) -> str:
    """将非空明文凭证加密为可安全落盘的标记字符串；空串保持空串。"""
    global _WARNED_FALLBACK
    if not plaintext:
        return ""
    if is_protected(plaintext):
        return plaintext
    raw = plaintext.encode("utf-8")
    if PERSISTENT:
        encrypted = crypt_bytes(raw, decrypt=False)
        return _DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")
    if not _WARNED_FALLBACK:
        logger.warning("非 Windows 平台不支持 DPAPI，凭证将以显式降级标记形式保存")
        _WARNED_FALLBACK = True
    return _FALLBACK_PREFIX + base64.b64encode(raw).decode("ascii")


def decrypt_secret(stored: str) -> str:
    """解密存储凭证，自动兼容旧版未加密明文与非 Windows 降级标记。"""
    if not stored:
        return ""
    if stored.startswith(_DPAPI_PREFIX):
        if not PERSISTENT:
            raise VaultError("当前平台无法解密 Windows DPAPI 凭证")
        try:
            payload = base64.b64decode(stored[len(_DPAPI_PREFIX):].encode("ascii"), validate=True)
            return crypt_bytes(payload, decrypt=True).decode("utf-8")
        except (binascii.Error, ValueError, OSError, UnicodeError) as exc:
            raise VaultError("无法使用当前用户 DPAPI 解密本地凭证") from exc
    if stored.startswith(_FALLBACK_PREFIX):
        try:
            payload = base64.b64decode(stored[len(_FALLBACK_PREFIX):].encode("ascii"), validate=True)
            return payload.decode("utf-8")
        except (binascii.Error, ValueError, UnicodeError) as exc:
            raise VaultError("无法解码本地降级凭证载荷") from exc
    return stored

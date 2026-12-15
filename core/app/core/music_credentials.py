"""使用 Windows 当前用户的 DPAPI 保存音乐账号会话。"""

import ctypes
from ctypes import wintypes
import sys

PERSISTENT = sys.platform == "win32"


class _Blob(ctypes.Structure):
    """Windows DATA_BLOB 的长度与字节指针。"""

    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def crypt_session(data: bytes, *, decrypt: bool = False) -> bytes:
    """在当前用户范围内加解密，释放系统分配的返回缓冲区。"""
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, result = _Blob(len(data), buffer), _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    transform = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
    transform.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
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

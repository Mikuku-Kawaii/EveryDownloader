"""用 Windows CNG 生成部分网盘账号接口要求的 AES 报文。"""

import ctypes
import sys

from app.providers.cloud.transport import CloudError


def aes(data: bytes, key: bytes, *, iv: bytes = b"", decrypt: bool = False) -> bytes:
    """按上游协议使用 AES-ECB 或 AES-CBC，并由系统处理块填充。"""
    if sys.platform != "win32":
        raise CloudError("该网盘账号的连接检测需要 Windows 加密组件。")
    try:
        bcrypt = ctypes.WinDLL("bcrypt.dll")
    except OSError:
        raise CloudError("Windows 加密组件无法加载，请检查系统环境。") from None

    def check(status: int) -> None:
        """将 Windows 状态转换为网盘账号的可读错误。"""
        if status != 0:
            raise CloudError("无法处理网盘账号的加密报文，请重新获取网页凭证。")

    algorithm, handle = ctypes.c_void_p(), ctypes.c_void_p()
    check(bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(algorithm), ctypes.c_wchar_p("AES"), None, 0))
    try:
        mode = ctypes.create_unicode_buffer("ChainingModeCBC" if iv else "ChainingModeECB")
        check(bcrypt.BCryptSetProperty(algorithm, ctypes.c_wchar_p("ChainingMode"), mode, ctypes.sizeof(mode), 0))
        check(bcrypt.BCryptGenerateSymmetricKey(algorithm, ctypes.byref(handle), None, 0, key, len(key), 0))
        nonce = ctypes.create_string_buffer(iv, len(iv)) if iv else None
        output, size = ctypes.create_string_buffer(len(data) + 16), ctypes.c_ulong()
        process = bcrypt.BCryptDecrypt if decrypt else bcrypt.BCryptEncrypt
        check(process(handle, data, len(data), None, nonce, len(iv), output, len(output), ctypes.byref(size), 1))
        return output.raw[:size.value]
    finally:
        if handle.value:
            bcrypt.BCryptDestroyKey(handle)
        bcrypt.BCryptCloseAlgorithmProvider(algorithm, 0)

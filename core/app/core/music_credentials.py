"""使用 Windows 当前用户的 DPAPI 保存音乐账号会话。"""

from app.core.vault import PERSISTENT, crypt_bytes


def crypt_session(data: bytes, *, decrypt: bool = False) -> bytes:
    """在当前用户范围内加解密，释放系统分配的返回缓冲区。"""
    return crypt_bytes(data, decrypt=decrypt)


__all__ = ["PERSISTENT", "crypt_session"]

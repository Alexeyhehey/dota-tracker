"""Токен устройства на диске под защитой Windows DPAPI: прочитать его может только тот же пользователь Windows.
Только ctypes и crypt32, без сторонних пакетов."""
import ctypes
import os
import sys
from ctypes import wintypes

ENTROPY = b"dota-tracker device token v1"  # привязка к назначению: чужой блоб DPAPI как токен не подойдёт
UI_FORBIDDEN = 0x1


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _blob(raw):
    buf = ctypes.create_string_buffer(raw, len(raw))
    return _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf  # buf держит память живой


def _crypt(name, raw):
    if sys.platform != "win32":
        raise OSError("DPAPI есть только в Windows")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    fn = getattr(crypt32, name)
    fn.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
                   wintypes.DWORD, ctypes.POINTER(_Blob)]
    fn.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    (src, _keep1), (entropy, _keep2), out = _blob(raw), _blob(ENTROPY), _Blob()
    if not fn(ctypes.byref(src), None, ctypes.byref(entropy), None, None, UI_FORBIDDEN, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), "DPAPI: " + name)
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel32.LocalFree(out.data)


def protect(raw):
    return _crypt("CryptProtectData", bytes(raw))


def unprotect(blob):
    return _crypt("CryptUnprotectData", bytes(blob))


def save_token(path, token):
    """Пишет токен (строку) в файл в защищённом виде, атомарно."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        f.write(protect(token.encode()))
    os.replace(path + ".tmp", path)


def load_token(path):
    """Токен или None: файла нет, он испорчен или записан другим пользователем Windows."""
    try:
        with open(path, "rb") as f:
            return unprotect(f.read()).decode()
    except (OSError, ValueError):
        return None

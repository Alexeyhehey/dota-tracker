"""Тесты установленного клиента: оверлей, окно, съёмка драфта, GSI, обновления, сборка.

Клиент живёт только в Windows и берёт язык интерфейса у системы. Чтобы тесты давали один результат на любой машине
(ПК разработчика, Linux и Windows в CI), пакет закрепляет две вещи: язык системы — русский, а вне Windows шифрование
DPAPI заменено обратимой заглушкой (сам DPAPI проверяет test_dpapi.py, только в Windows)."""
import sys

from tracker import dpapi, i18n

_system_lang = i18n.system_lang


def _pinned_system_lang(windows_id=None):
    return "ru" if windows_id is None else _system_lang(windows_id)


i18n.system_lang = _pinned_system_lang

if sys.platform != "win32":
    dpapi.protect = lambda raw: b"enc:" + bytes(raw)[::-1]
    dpapi.unprotect = lambda blob: bytes(blob)[4:][::-1]

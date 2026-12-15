"""Тесты установленного клиента: оверлей, окно, съёмка драфта, GSI, обновления, сборка.

Клиент живёт только в Windows и берёт язык интерфейса у системы. Чтобы тесты давали один результат на любой машине
(ПК разработчика, Linux и Windows в CI), пакет закрепляет две вещи: язык системы — русский, а вне Windows шифрование
DPAPI заменено обратимой заглушкой (сам DPAPI проверяет test_dpapi.py, только в Windows)."""
import sys

from tracker import account, i18n

_system_lang = i18n.system_lang


def _pinned_system_lang(windows_id=None):
    return "ru" if windows_id is None else _system_lang(windows_id)


i18n.system_lang = _pinned_system_lang

if sys.platform != "win32":
    # Клиент импортирует соседние модули по короткому имени (`import dpapi`), поэтому заглушка ставится на тот
    # модуль, которым пользуется account.py; tracker.dpapi остаётся настоящим — его ошибку вне Windows ждёт test_dpapi.
    account.dpapi.protect = lambda raw: b"enc:" + bytes(raw)[::-1]
    account.dpapi.unprotect = lambda blob: bytes(blob)[4:][::-1]

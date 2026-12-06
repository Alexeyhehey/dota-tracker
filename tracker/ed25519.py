"""Проверка подписи Ed25519 (RFC 8032, §5.1.7) на чистом Python: ею клиент проверяет манифест обновления.
Только проверка: работает с публичными данными, поэтому скорость и побочные каналы не важны."""
import hashlib

P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493  # порядок базовой точки
D = -121665 * pow(121666, P - 2, P) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)


def _add(a, b):
    """Сложение точек в расширенных координатах (X, Y, Z, T)."""
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    e, f = (y1 - x1) * (y2 - x2) % P, (y1 + x1) * (y2 + x2) % P
    g, h = 2 * t1 * t2 * D % P, 2 * z1 * z2 % P
    return ((f - e) * (h - g) % P, (h + g) * (f + e) % P, (h - g) * (h + g) % P, (f - e) * (f + e) % P)


def _mul(k, point):
    out = (0, 1, 1, 0)  # нейтральный элемент
    while k:
        if k & 1:
            out = _add(out, point)
        point = _add(point, point)
        k >>= 1
    return out


def _decode(raw):
    """Точка из 32 байт или None: y вне поля, x не существует, «минус ноль»."""
    y = int.from_bytes(raw, "little")
    sign, y = y >> 255, y & (2 ** 255 - 1)
    if y >= P:
        return None
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * SQRT_M1 % P
    if (x * x - x2) % P or (x == 0 and sign):
        return None
    if x & 1 != sign:
        x = P - x
    return (x, y, 1, x * y % P)


def _equal(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % P == 0 and (a[1] * b[2] - b[1] * a[2]) % P == 0


G = _decode((4 * pow(5, P - 2, P) % P).to_bytes(32, "little"))


def verify(public_key, message, signature):
    """True, только если signature (64 байта) — подпись message ключом public_key (32 байта). Не бросает исключений."""
    if not (isinstance(public_key, (bytes, bytearray)) and isinstance(signature, (bytes, bytearray))
            and isinstance(message, (bytes, bytearray)) and len(public_key) == 32 and len(signature) == 64):
        return False
    a, r = _decode(bytes(public_key)), _decode(bytes(signature[:32]))
    s = int.from_bytes(signature[32:], "little")
    if a is None or r is None or s >= L:
        return False
    h = int.from_bytes(hashlib.sha512(bytes(signature[:32]) + bytes(public_key) + bytes(message)).digest(), "little") % L
    return _equal(_mul(s, G), _add(r, _mul(h, a)))

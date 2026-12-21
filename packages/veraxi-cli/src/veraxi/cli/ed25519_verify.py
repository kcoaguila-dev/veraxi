"""Pure-Python RFC 8032 Ed25519 signature verification (zero external dependencies).

Used by the ``vx`` CLI so offline ``vxlic.*`` license tokens can be verified
cryptographically on any Python 3.10+ environment (Linux, macOS, Windows,
Termux) without requiring ``cryptography`` or C extensions.
"""

from __future__ import annotations

import base64
import hashlib

_P = (1 << 255) - 19
_L = (1 << 252) + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, -1, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)
_ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")

Point = tuple[int, int, int, int]
_IDENTITY: Point = (0, 1, 1, 0)


def _recover_x(y: int, sign: int) -> int | None:
    if y >= _P:
        return None
    x2 = ((y * y - 1) * pow((_D * y * y + 1) % _P, -1, _P)) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = (x * _I) % _P
    if (x * x - x2) % _P != 0:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


def _point_decompress(encoded: bytes) -> Point | None:
    if len(encoded) != 32:
        return None
    y = int.from_bytes(encoded, "little")
    sign = y >> 255
    y &= (1 << 255) - 1
    x = _recover_x(y, sign)
    if x is None:
        return None
    return (x, y, 1, (x * y) % _P)


def _point_add(p1: Point, p2: Point) -> Point:
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (2 * t1 * t2 * _D) % _P
    d = (2 * z1 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    return ((e * f) % _P, (g * h) % _P, (f * g) % _P, (e * h) % _P)


def _point_mul(scalar: int, point: Point) -> Point:
    acc = _IDENTITY
    addend = point
    k = scalar
    while k > 0:
        if k & 1:
            acc = _point_add(acc, addend)
        addend = _point_add(addend, addend)
        k >>= 1
    return acc


def _points_equal(p1: Point, p2: Point) -> bool:
    x1, y1, z1, _ = p1
    x2, y2, z2, _ = p2
    return ((x1 * z2 - x2 * z1) % _P == 0) and ((y1 * z2 - y2 * z1) % _P == 0)


_BY = (4 * pow(5, -1, _P)) % _P
_BX = _recover_x(_BY, 0)
assert _BX is not None
_BASE_POINT: Point = (_BX, _BY, 1, (_BX * _BY) % _P)


def parse_ed25519_public_key_pem(pem: bytes) -> bytes:
    """Extract the raw 32-byte Ed25519 public key from a SubjectPublicKeyInfo PEM."""
    lines = [
        line.strip()
        for line in pem.decode("ascii").splitlines()
        if line.strip() and not line.strip().startswith("-----")
    ]
    der = base64.b64decode("".join(lines))
    if len(der) != 44 or not der.startswith(_ED25519_SPKI_PREFIX):
        raise ValueError("Invalid Ed25519 SubjectPublicKeyInfo PEM.")
    return der[12:]


def verify_ed25519(
    public_key_32: bytes, message: bytes, signature_64: bytes
) -> bool:
    """Verify an RFC 8032 Ed25519 signature. Returns True iff valid."""
    if len(public_key_32) != 32 or len(signature_64) != 64:
        return False
    a_point = _point_decompress(public_key_32)
    if a_point is None:
        return False
    r_bytes = signature_64[:32]
    r_point = _point_decompress(r_bytes)
    if r_point is None:
        return False
    s = int.from_bytes(signature_64[32:], "little")
    if s >= _L:
        return False
    h_digest = hashlib.sha512(r_bytes + public_key_32 + message).digest()
    h = int.from_bytes(h_digest, "little") % _L
    lhs = _point_mul(s, _BASE_POINT)
    rhs = _point_add(r_point, _point_mul(h, a_point))
    return _points_equal(lhs, rhs)

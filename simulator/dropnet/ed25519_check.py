# SPDX-License-Identifier: GPL-3.0-or-later
"""Ed25519 public-key validity check (pure Python, validation only, never used for signing).

`cryptography` (OpenSSL) accepts any 32 bytes as an Ed25519 public key and has no public API
for a subgroup check, so this mirrors Bouncy Castle `Ed25519.validatePublicKeyFull` used by
the Kotlin side:

1. decode the point as in RFC 8032 section 5.1.3: y must be canonical (y < p), x must exist
   (the point is on the curve), and the encoding x = 0 with sign bit 1 is rejected;
2. reject the neutral element (0, 1);
3. require [L]P == neutral, with L the prime group order. Small-order points (order 1, 2, 4,
   8) and mixed-order points (P + small-order torsion) fail because L is odd (L = 5 mod 8).

Variable time: inputs are public keys, so timing leaks nothing secret. UNAUDITED.
"""

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = (-121665 * pow(121666, P - 2, P)) % P
SQRT_M1 = pow(2, (P - 1) // 4, P)


def _decode(key):
    """RFC 8032 5.1.3 point decoding; returns extended coordinates or None."""
    if len(key) != 32:
        return None
    y = int.from_bytes(key, 'little')
    sign = y >> 255
    y &= (1 << 255) - 1
    if y >= P:
        return None  # non-canonical y
    u = (y * y - 1) % P
    v = (D * y * y + 1) % P
    x = (u * pow(v, 3, P) * pow(u * pow(v, 7, P), (P - 5) // 8, P)) % P
    vx2 = (v * x * x) % P
    if vx2 == u:
        pass
    elif vx2 == (-u) % P:
        x = (x * SQRT_M1) % P
    else:
        return None  # not on the curve
    if x == 0 and sign:
        return None  # non-canonical encoding of x = 0
    if x & 1 != sign:
        x = P - x
    return (x, y, 1, (x * y) % P)


def _add(a, b):
    """Extended twisted Edwards addition (RFC 8032 5.1.4), complete for a = -1."""
    x1, y1, z1, t1 = a
    x2, y2, z2, t2 = b
    aa = (y1 - x1) * (y2 - x2) % P
    bb = (y1 + x1) * (y2 + x2) % P
    cc = 2 * t1 * t2 * D % P
    dd = 2 * z1 * z2 % P
    e, f, g, h = bb - aa, dd - cc, dd + cc, bb + aa
    return (e * f % P, g * h % P, f * g % P, e * h % P)


def _mul(k, point):
    result = (0, 1, 1, 0)
    while k:
        if k & 1:
            result = _add(result, point)
        point = _add(point, point)
        k >>= 1
    return result


def _is_neutral(point):
    x, y, z, _ = point
    return x % P == 0 and (y - z) % P == 0


def valid_public_key(key):
    """True iff `key` encodes a canonical point of prime order L (not small or mixed order)."""
    point = _decode(bytes(key))
    if point is None or _is_neutral(point):
        return False
    return _is_neutral(_mul(L, point))

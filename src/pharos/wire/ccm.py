"""AES-128 and CCM authenticated encryption (FIPS 197, RFC 3610), standard library only.

The network protects its frames with CCM using a 13 byte nonce and a 4 byte tag.
"""
from functools import lru_cache

_BLOCK = 16


def _tables():
    exp, log = [0] * 255, [0] * 256
    x = 1
    for i in range(255):
        exp[i], log[x] = x, i
        doubled = ((x << 1) ^ 0x1B) & 0xFF if x & 0x80 else x << 1
        x = doubled ^ x                                  # multiply by the generator 3
    sbox = []
    for value in range(256):
        inv = exp[(255 - log[value]) % 255] if value else 0
        s = inv
        for shift in (1, 2, 3, 4):
            s ^= ((inv << shift) | (inv >> (8 - shift))) & 0xFF
        sbox.append(s ^ 0x63)
    t0 = []
    for s in sbox:
        s2 = ((s << 1) ^ 0x1B) & 0xFF if s & 0x80 else s << 1
        t0.append((s2 << 24) | (s << 16) | (s << 8) | (s2 ^ s))
    rot = lambda w, n: ((w >> n) | (w << (32 - n))) & 0xFFFFFFFF
    return (tuple(sbox), tuple(t0), tuple(rot(w, 8) for w in t0), tuple(rot(w, 16) for w in t0),
            tuple(rot(w, 24) for w in t0))


_S, _T0, _T1, _T2, _T3 = _tables()


class Aes128:
    """Encrypt-only AES-128 (CCM needs no decryption direction)."""

    def __init__(self, key):
        key = bytes(key)
        if len(key) != 16:
            raise ValueError("key must be 16 bytes")
        words = [int.from_bytes(key[i:i + 4], "big") for i in range(0, 16, 4)]
        rcon = 1
        for i in range(4, 44):
            w = words[i - 1]
            if i % 4 == 0:
                w = ((w << 8) | (w >> 24)) & 0xFFFFFFFF
                w = (_S[w >> 24] << 24) | (_S[(w >> 16) & 255] << 16) | (_S[(w >> 8) & 255] << 8) | _S[w & 255]
                w ^= rcon << 24
                rcon = ((rcon << 1) ^ 0x1B) & 0xFF if rcon & 0x80 else rcon << 1
            words.append(words[i - 4] ^ w)
        self._round_keys = tuple(words)

    def encrypt(self, block):
        k = self._round_keys
        a, b, c, d = (int.from_bytes(block[i:i + 4], "big") ^ k[i // 4] for i in range(0, 16, 4))
        for r in range(4, 40, 4):
            a, b, c, d = (
                _T0[a >> 24] ^ _T1[(b >> 16) & 255] ^ _T2[(c >> 8) & 255] ^ _T3[d & 255] ^ k[r],
                _T0[b >> 24] ^ _T1[(c >> 16) & 255] ^ _T2[(d >> 8) & 255] ^ _T3[a & 255] ^ k[r + 1],
                _T0[c >> 24] ^ _T1[(d >> 16) & 255] ^ _T2[(a >> 8) & 255] ^ _T3[b & 255] ^ k[r + 2],
                _T0[d >> 24] ^ _T1[(a >> 16) & 255] ^ _T2[(b >> 8) & 255] ^ _T3[c & 255] ^ k[r + 3])
        out = bytearray(16)
        for i, (w, x, y, z) in enumerate(((a, b, c, d), (b, c, d, a), (c, d, a, b), (d, a, b, c))):
            word = (_S[w >> 24] << 24) | (_S[(x >> 16) & 255] << 16) | (_S[(y >> 8) & 255] << 8) | _S[z & 255]
            out[4 * i:4 * i + 4] = (word ^ k[40 + i]).to_bytes(4, "big")
        return bytes(out)


@lru_cache(maxsize=8)
def _cipher(key):
    return Aes128(key)


def _xor(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


def _pad(data):
    return data + bytes(-len(data) % _BLOCK)


def _tag(cipher, nonce, header, message, tag_len, length_size):
    flags = (0x40 if header else 0) | (((tag_len - 2) // 2) << 3) | (length_size - 1)
    state = cipher.encrypt(bytes([flags]) + nonce + len(message).to_bytes(length_size, "big"))
    stream = (_pad(len(header).to_bytes(2, "big") + header) if header else b"") + _pad(message)
    for i in range(0, len(stream), _BLOCK):
        state = cipher.encrypt(_xor(state, stream[i:i + _BLOCK]))
    return state[:tag_len]


def _keystream(cipher, nonce, length_size, count):
    lead = bytes([length_size - 1]) + nonce
    return [cipher.encrypt(lead + i.to_bytes(length_size, "big")) for i in range(count)]


def _crypt(blocks, data):
    return b"".join(_xor(data[i:i + _BLOCK], blocks[1 + i // _BLOCK]) for i in range(0, len(data), _BLOCK))


def seal(key, nonce, header, message, tag_len=4):
    """Encrypt ``message`` and append the tag; ``header`` is authenticated only."""
    cipher, nonce, header, message = _cipher(bytes(key)), bytes(nonce), bytes(header), bytes(message)
    size = 15 - len(nonce)
    blocks = _keystream(cipher, nonce, size, 1 + -(-len(message) // _BLOCK))
    tag = _tag(cipher, nonce, header, message, tag_len, size)
    return _crypt(blocks, message) + _xor(tag, blocks[0])


def unseal(key, nonce, header, sealed, tag_len=4):
    """Return the plaintext, or None when the tag does not match."""
    cipher, nonce, header, sealed = _cipher(bytes(key)), bytes(nonce), bytes(header), bytes(sealed)
    if len(sealed) < tag_len:
        return None
    size = 15 - len(nonce)
    body, received = sealed[:-tag_len], sealed[-tag_len:]
    blocks = _keystream(cipher, nonce, size, 1 + -(-len(body) // _BLOCK))
    message = _crypt(blocks, body)
    expected = _xor(_tag(cipher, nonce, header, message, tag_len, size), blocks[0])
    return message if expected == received else None

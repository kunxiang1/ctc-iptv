"""纯 Python DES / 3DES-EDE 实现（零外部依赖）。

为什么自己实现：
    电信 IPTV 的 Authenticator 用 3DES-EDE-ECB，但密钥常常是"退化密钥"
    （例如密码补零后 K2 == K3 == 全零），pycryptodome 会直接拒绝，
    OpenSSL 在部分平台上也没有 des-ede3 算法。自己实现最稳。

只实现 ECB 模式 + PKCS5 填充，够用且容易审计。
"""

from __future__ import annotations

# ---------------- DES 标准置换表 ----------------

_IP = [
    58, 50, 42, 34, 26, 18, 10, 2,
    60, 52, 44, 36, 28, 20, 12, 4,
    62, 54, 46, 38, 30, 22, 14, 6,
    64, 56, 48, 40, 32, 24, 16, 8,
    57, 49, 41, 33, 25, 17, 9, 1,
    59, 51, 43, 35, 27, 19, 11, 3,
    61, 53, 45, 37, 29, 21, 13, 5,
    63, 55, 47, 39, 31, 23, 15, 7,
]

_FP = [
    40, 8, 48, 16, 56, 24, 64, 32,
    39, 7, 47, 15, 55, 23, 63, 31,
    38, 6, 46, 14, 54, 22, 62, 30,
    37, 5, 45, 13, 53, 21, 61, 29,
    36, 4, 44, 12, 52, 20, 60, 28,
    35, 3, 43, 11, 51, 19, 59, 27,
    34, 2, 42, 10, 50, 18, 58, 26,
    33, 1, 41, 9, 49, 17, 57, 25,
]

_E = [
    32, 1, 2, 3, 4, 5,
    4, 5, 6, 7, 8, 9,
    8, 9, 10, 11, 12, 13,
    12, 13, 14, 15, 16, 17,
    16, 17, 18, 19, 20, 21,
    20, 21, 22, 23, 24, 25,
    24, 25, 26, 27, 28, 29,
    28, 29, 30, 31, 32, 1,
]

_P = [
    16, 7, 20, 21, 29, 12, 28, 17,
    1, 15, 23, 26, 5, 18, 31, 10,
    2, 8, 24, 14, 32, 27, 3, 9,
    19, 13, 30, 6, 22, 11, 4, 25,
]

_PC1 = [
    57, 49, 41, 33, 25, 17, 9,
    1, 58, 50, 42, 34, 26, 18,
    10, 2, 59, 51, 43, 35, 27,
    19, 11, 3, 60, 52, 44, 36,
    63, 55, 47, 39, 31, 23, 15,
    7, 62, 54, 46, 38, 30, 22,
    14, 6, 61, 53, 45, 37, 29,
    21, 13, 5, 28, 20, 12, 4,
]

_PC2 = [
    14, 17, 11, 24, 1, 5,
    3, 28, 15, 6, 21, 10,
    23, 19, 12, 4, 26, 8,
    16, 7, 27, 20, 13, 2,
    41, 52, 31, 37, 47, 55,
    30, 40, 51, 45, 33, 48,
    44, 49, 39, 56, 34, 53,
    46, 42, 50, 36, 29, 32,
]

_SHIFTS = [1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1]

_SBOX = [
    # S1
    [14, 4, 13, 1, 2, 15, 11, 8, 3, 10, 6, 12, 5, 9, 0, 7,
     0, 15, 7, 4, 14, 2, 13, 1, 10, 6, 12, 11, 9, 5, 3, 8,
     4, 1, 14, 8, 13, 6, 2, 11, 15, 12, 9, 7, 3, 10, 5, 0,
     15, 12, 8, 2, 4, 9, 1, 7, 5, 11, 3, 14, 10, 0, 6, 13],
    # S2
    [15, 1, 8, 14, 6, 11, 3, 4, 9, 7, 2, 13, 12, 0, 5, 10,
     3, 13, 4, 7, 15, 2, 8, 14, 12, 0, 1, 10, 6, 9, 11, 5,
     0, 14, 7, 11, 10, 4, 13, 1, 5, 8, 12, 6, 9, 3, 2, 15,
     13, 8, 10, 1, 3, 15, 4, 2, 11, 6, 7, 12, 0, 5, 14, 9],
    # S3
    [10, 0, 9, 14, 6, 3, 15, 5, 1, 13, 12, 7, 11, 4, 2, 8,
     13, 7, 0, 9, 3, 4, 6, 10, 2, 8, 5, 14, 12, 11, 15, 1,
     13, 6, 4, 9, 8, 15, 3, 0, 11, 1, 2, 12, 5, 10, 14, 7,
     1, 10, 13, 0, 6, 9, 8, 7, 4, 15, 14, 3, 11, 5, 2, 12],
    # S4
    [7, 13, 14, 3, 0, 6, 9, 10, 1, 2, 8, 5, 11, 12, 4, 15,
     13, 8, 11, 5, 6, 15, 0, 3, 4, 7, 2, 12, 1, 10, 14, 9,
     10, 6, 9, 0, 12, 11, 7, 13, 15, 1, 3, 14, 5, 2, 8, 4,
     3, 15, 0, 6, 10, 1, 13, 8, 9, 4, 5, 11, 12, 7, 2, 14],
    # S5
    [2, 12, 4, 1, 7, 10, 11, 6, 8, 5, 3, 15, 13, 0, 14, 9,
     14, 11, 2, 12, 4, 7, 13, 1, 5, 0, 15, 10, 3, 9, 8, 6,
     4, 2, 1, 11, 10, 13, 7, 8, 15, 9, 12, 5, 6, 3, 0, 14,
     11, 8, 12, 7, 1, 14, 2, 13, 6, 15, 0, 9, 10, 4, 5, 3],
    # S6
    [12, 1, 10, 15, 9, 2, 6, 8, 0, 13, 3, 4, 14, 7, 5, 11,
     10, 15, 4, 2, 7, 12, 9, 5, 6, 1, 13, 14, 0, 11, 3, 8,
     9, 14, 15, 5, 2, 8, 12, 3, 7, 0, 4, 10, 1, 13, 11, 6,
     4, 3, 2, 12, 9, 5, 15, 10, 11, 14, 1, 7, 6, 0, 8, 13],
    # S7
    [4, 11, 2, 14, 15, 0, 8, 13, 3, 12, 9, 7, 5, 10, 6, 1,
     13, 0, 11, 7, 4, 9, 1, 10, 14, 3, 5, 12, 2, 15, 8, 6,
     1, 4, 11, 13, 12, 3, 7, 14, 10, 15, 6, 8, 0, 5, 9, 2,
     6, 11, 13, 8, 1, 4, 10, 7, 9, 5, 0, 15, 14, 2, 3, 12],
    # S8
    [13, 2, 8, 4, 6, 15, 11, 1, 10, 9, 3, 14, 5, 0, 12, 7,
     1, 15, 13, 8, 10, 3, 7, 4, 12, 5, 6, 11, 0, 14, 9, 2,
     7, 11, 4, 1, 9, 12, 14, 2, 0, 6, 10, 13, 15, 3, 5, 8,
     2, 1, 14, 7, 4, 10, 8, 13, 15, 12, 9, 0, 3, 5, 6, 11],
]


def _permute(value: int, table: list[int], in_bits: int) -> int:
    """按 table（1-based，从高位算起）从 value 的 in_bits 位里取位，拼成新整数。"""
    out = 0
    for pos in table:
        out = (out << 1) | ((value >> (in_bits - pos)) & 1)
    return out


def _bytes_to_int(b: bytes) -> int:
    return int.from_bytes(b, "big")


def _int_to_bytes(v: int, n: int) -> bytes:
    return v.to_bytes(n, "big")


def _subkeys(key8: bytes) -> list[int]:
    """从 8 字节 DES key 生成 16 个 48-bit 子密钥。"""
    k = _permute(_bytes_to_int(key8), _PC1, 64)  # 56 bit
    c = (k >> 28) & 0x0FFFFFFF
    d = k & 0x0FFFFFFF
    keys = []
    for shift in _SHIFTS:
        c = ((c << shift) | (c >> (28 - shift))) & 0x0FFFFFFF
        d = ((d << shift) | (d >> (28 - shift))) & 0x0FFFFFFF
        keys.append(_permute((c << 28) | d, _PC2, 56))
    return keys


def _feistel(r: int, subkey: int) -> int:
    """32-bit R 与 48-bit 子密钥做 F 变换。"""
    x = _permute(r, _E, 32) ^ subkey           # 48 bit
    out = 0
    for i in range(8):
        # 取 6 bit（从高到低）
        six = (x >> (42 - i * 6)) & 0x3F
        row = ((six & 0x20) >> 4) | (six & 1)
        col = (six >> 1) & 0x0F
        out = (out << 4) | _SBOX[i][row * 16 + col]
    return _permute(out, _P, 32)


def des_encrypt_block(key8: bytes, block8: bytes) -> bytes:
    """单 DES 加密一个 8 字节块。"""
    if len(key8) != 8 or len(block8) != 8:
        raise ValueError("DES 要求 key 和 block 都是 8 字节")
    v = _permute(_bytes_to_int(block8), _IP, 64)
    left = (v >> 32) & 0xFFFFFFFF
    right = v & 0xFFFFFFFF
    for sk in _subkeys(key8):
        left, right = right, left ^ _feistel(right, sk)
    # 最后一轮后左右交换
    combined = (right << 32) | left
    return _int_to_bytes(_permute(combined, _FP, 64), 8)


def des_decrypt_block(key8: bytes, block8: bytes) -> bytes:
    """单 DES 解密一个 8 字节块（子密钥反向）。"""
    if len(key8) != 8 or len(block8) != 8:
        raise ValueError("DES 要求 key 和 block 都是 8 字节")
    v = _permute(_bytes_to_int(block8), _IP, 64)
    left = (v >> 32) & 0xFFFFFFFF
    right = v & 0xFFFFFFFF
    for sk in reversed(_subkeys(key8)):
        left, right = right, left ^ _feistel(right, sk)
    combined = (right << 32) | left
    return _int_to_bytes(_permute(combined, _FP, 64), 8)


# ---------------- 3DES-EDE ----------------

def tdes_key_from_password(password: str) -> bytes:
    """Java 的补零逻辑：password + '0' * (24 - len)，超出 24 字节截断。"""
    k = password + "0" * max(0, 24 - len(password))
    b = k.encode("utf-8")
    while len(b) < 24:
        b += b"0"
    return b[:24]


def pkcs5_pad(data: bytes, block: int = 8) -> bytes:
    n = block - (len(data) % block)
    return data + bytes([n]) * n


def pkcs5_unpad(data: bytes, block: int = 8) -> bytes:
    if not data or len(data) % block:
        raise ValueError("数据长度不是块大小整数倍")
    n = data[-1]
    if n < 1 or n > block or data[-n:] != bytes([n]) * n:
        raise ValueError("PKCS5 填充无效")
    return data[:-n]


def tdes_encrypt(key24: bytes, data: bytes) -> bytes:
    """3DES-EDE-ECB 加密（PKCS5 填充）。

    允许退化密钥（K1/K2/K3 任意相同），这是电信 IPTV 的常见情况。
    """
    if len(key24) != 24:
        raise ValueError("3DES key 必须是 24 字节")
    k1, k2, k3 = key24[:8], key24[8:16], key24[16:24]
    data = pkcs5_pad(data)
    out = bytearray()
    for i in range(0, len(data), 8):
        b = data[i:i + 8]
        b = des_encrypt_block(k1, b)
        b = des_decrypt_block(k2, b)
        b = des_encrypt_block(k3, b)
        out += b
    return bytes(out)


def tdes_decrypt(key24: bytes, data: bytes) -> bytes:
    """3DES-EDE-ECB 解密（PKCS5 去填充）。"""
    if len(key24) != 24:
        raise ValueError("3DES key 必须是 24 字节")
    if len(data) % 8:
        raise ValueError("密文长度必须是 8 的整数倍")
    k1, k2, k3 = key24[:8], key24[8:16], key24[16:24]
    out = bytearray()
    for i in range(0, len(data), 8):
        b = data[i:i + 8]
        b = des_decrypt_block(k3, b)
        b = des_encrypt_block(k2, b)
        b = des_decrypt_block(k1, b)
        out += b
    return pkcs5_unpad(bytes(out))


def tdes_encrypt_hex(password: str, plaintext: str) -> str:
    """电信 IPTV 用：密码 → 24 字节 key → 3DES → 大写 hex。"""
    enc = tdes_encrypt(tdes_key_from_password(password), plaintext.encode("utf-8"))
    return enc.hex().upper()

"""验证 _des.py 实现正确性。

三组测试：
  1. 标准 DES 向量（FIPS 公开值）
  2. 3DES 退化密钥（K2 == K3 == 全零，这是电信 IPTV 的常见情况）
  3. 端到端：用 3DES 解开一段 IPTV Authenticator 密文，再反向验证

第 3 组的数据是**虚构的**（账号/MAC/IP 都是假的），但格式和真实
Authenticator 完全一致，所以能验证整条链路。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ctc_iptv._des import (  # noqa: E402
    des_decrypt_block,
    des_encrypt_block,
    tdes_decrypt,
    tdes_encrypt,
    tdes_encrypt_hex,
    tdes_key_from_password,
)

# ---- 第 2 组：退化密钥 ----
DEGEN_KEY = b"testpass0000000000000000"

# ---- 第 3 组：虚构的 Authenticator（格式真实，数值全假）----
FAKE_PASSWORD = "testpass"
FAKE_PLAIN = (
    "1234$ABCDEF0123456789ABCDEF0123456789$1234567890123$"
    "00000000000000000000000000000001$10.0.0.1$00:11:22:33:44:55$other$CTC"
)
FAKE_AUTH_HEX = (
    "BF773317BD9E3FB14906FB06EE21CA912F41595672653B034906FB06EE21CA"
    "915944AEC6E24CCBF4A5C6248600794930F841E2AA9C109862E2C8D6440816"
    "3602E2C8D64408163602E2C8D644081636020F588AF89E638DC4BD94ADEEC0"
    "92D6877C2E6930CFEF81CF397B245505367846BAE2F0B728DB8FAA2E4E09E8"
    "ECE984BF"
)

fail = 0


def check(name, got, exp):
    global fail
    ok = got == exp
    print("  %-42s %s" % (name, "OK" if ok else "FAIL"))
    if not ok:
        print("      got: %r" % (got,))
        print("      exp: %r" % (exp,))
        fail += 1


def main() -> int:
    print("=" * 72)
    print("[1] 标准 DES 测试向量（FIPS）")
    print("=" * 72)
    k = bytes.fromhex("133457799BBCDFF1")
    p = bytes.fromhex("0123456789ABCDEF")
    c = des_encrypt_block(k, p)
    print("  key=%s  plain=%s" % (k.hex().upper(), p.hex().upper()))
    print("  cipher=%s" % c.hex().upper())
    check("DES 加密", c.hex().upper(), "85E813540F0AB405")
    check("DES 解密", des_decrypt_block(k, c).hex().upper(), p.hex().upper())

    print()
    print("=" * 72)
    print("[2] 3DES 退化密钥（K1=密码+0, K2=K3=全零）")
    print("=" * 72)
    print("  key = %r" % DEGEN_KEY)
    # 密码 → 24 字节 key 的补零规则
    check("密码补零到 24 字节",
          tdes_key_from_password("testpass"), DEGEN_KEY)
    got = tdes_encrypt(DEGEN_KEY, b"ABCDEFGH")
    print("  'ABCDEFGH' -> %s" % got.hex().upper())
    check("加密后长度（PKCS5 填充到 16）", len(got), 16)
    check("解密还原", tdes_decrypt(DEGEN_KEY, got), b"ABCDEFGH")

    print()
    print("=" * 72)
    print("[3] 端到端：解开 IPTV Authenticator 密文")
    print("=" * 72)
    print("  密文 %d 字节" % (len(FAKE_AUTH_HEX) // 2))
    pt = tdes_decrypt(tdes_key_from_password(FAKE_PASSWORD),
                      bytes.fromhex(FAKE_AUTH_HEX))
    print("  明文: %s" % pt.decode())
    check("解密结果", pt.decode(), FAKE_PLAIN)

    # 分字段校验
    parts = pt.decode().split("$")
    check("字段数", len(parts), 8)
    check("random 是数字", parts[0].isdigit(), True)
    check("结尾是 CTC", parts[-1], "CTC")

    print()
    print("=" * 72)
    print("[4] 反向：加密后与原密文一致")
    print("=" * 72)
    back = tdes_encrypt_hex(FAKE_PASSWORD, FAKE_PLAIN)
    check("重新加密 == 原密文", back, FAKE_AUTH_HEX)

    print()
    print("=" * 72)
    if fail == 0:
        print("全部通过")
    else:
        print("失败 %d 项" % fail)
    print("=" * 72)
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())

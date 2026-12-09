"""ctc-iptv —— 中国电信 IPTV 认证 / 频道 / EPG / 回放工具。

核心能力：
    - 全自动认证（3DES Authenticator，密钥就是 ITV 登录密码）
    - 拿频道列表（含 igmp 组播地址）
    - 节目单转 XMLTV
    - 回放地址生成（playseek）
    - 生成 M3U 播放列表
    - 保活（定时重新认证）

零第三方依赖，只用标准库。
"""

__version__ = "0.1.0"
__all__ = ["auth", "channels", "epg", "catchup", "m3u", "config"]

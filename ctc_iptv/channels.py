"""频道列表：拉取 + 解析。

接口：POST {base}/EPG/jsp/getchannellistHWCTC.jsp
      Cookie: JSESSIONID=<认证得到的>

响应里每个频道是一段 JS：
    CTCSetConfig('Channel','ChannelID="20000130",ChannelName="CCTV1-高清",
                  UserChannelID="1",ChannelURL="igmp://239.252.219.200:5140",
                  TimeShift="1",TimeShiftLength="3600",
                  ChannelSDP="rtsp://...",TimeShiftURL="...",...')
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import urlparse

from .auth import HttpClient
from .config import Config


class ChannelError(Exception):
    pass


@dataclass
class Channel:
    channel_id: str = ""
    name: str = ""
    user_channel_id: str = ""
    url: str = ""                     # ChannelURL（常是 igmp:// 或 rtsp://）
    sdp: str = ""                     # ChannelSDP
    time_shift: str = ""              # "1" = 支持时移
    time_shift_length: int = 0        # 秒
    time_shift_url: str = ""
    is_hd: str = ""
    channel_type: str = ""
    fcc_ip: str = ""
    fcc_port: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    # ---- 便利属性 ----
    @property
    def is_multicast(self) -> bool:
        return self.url.startswith("igmp://") or self.url.startswith("udp://")

    @property
    def multicast_addr(self) -> str:
        """igmp://239.252.219.200:5140 → 239.252.219.200:5140"""
        if not self.is_multicast:
            return ""
        return self.url.split("://", 1)[1].split("?", 1)[0]

    @property
    def supports_catchup(self) -> bool:
        return self.time_shift == "1" and self.time_shift_length > 0


_KV = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_CHANNEL = re.compile(r"CTCSetConfig\(\s*'Channel'\s*,\s*'(.*?)'\s*\)", re.S)


def parse_channels(html: str) -> list[Channel]:
    """从 getchannellistHWCTC 的响应里解析出频道列表。"""
    out: list[Channel] = []
    for m in _CHANNEL.finditer(html):
        body = m.group(1)
        kv = dict(_KV.findall(body))
        if not kv.get("ChannelName"):
            continue

        ch = Channel(
            channel_id=kv.get("ChannelID", ""),
            name=kv.get("ChannelName", ""),
            user_channel_id=kv.get("UserChannelID", ""),
            url=kv.get("ChannelURL", ""),
            sdp=kv.get("ChannelSDP", ""),
            time_shift=kv.get("TimeShift", ""),
            time_shift_url=kv.get("TimeShiftURL", ""),
            is_hd=kv.get("IsHDChannel", ""),
            channel_type=kv.get("ChannelType", ""),
            fcc_ip=kv.get("ChannelFCCIP", ""),
            fcc_port=kv.get("ChannelFCCPort", ""),
        )
        try:
            ch.time_shift_length = int(kv.get("TimeShiftLength") or 0)
        except ValueError:
            ch.time_shift_length = 0

        known = {
            "ChannelID", "ChannelName", "UserChannelID", "ChannelURL",
            "ChannelSDP", "TimeShift", "TimeShiftLength", "TimeShiftURL",
            "IsHDChannel", "ChannelType", "ChannelFCCIP", "ChannelFCCPort",
        }
        ch.extra = {k: v for k, v in kv.items() if k not in known}
        out.append(ch)
    return out


def sort_key(ch: Channel):
    """按 UserChannelID 数字排序，没有则排后面。"""
    try:
        return (0, int(ch.user_channel_id))
    except (ValueError, TypeError):
        return (1, 0)


def fetch_channels(cfg: Config, http: HttpClient, jsessionid: str,
                   encry_token: str, verbose: bool = False) -> list[Channel]:
    """拉取并解析频道列表。"""
    url = cfg.base_url + "/EPG/jsp/getchannellistHWCTC.jsp"
    data = {
        "conntype": "dhcp",
        "UserToken": encry_token,
        "tempKey": "",
        "stbid": cfg.device.stbid[-6:],
        "SupportHD": "1",
        "UserID": cfg.account.user_id,
        "Lang": "1",
    }
    resp = http.request(
        "POST", url, data=data,
        headers={
            "Cookie": "JSESSIONID=%s" % jsessionid,
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    if resp.status != 200:
        raise ChannelError("getchannellistHWCTC 返回 HTTP %d" % resp.status)

    channels = parse_channels(resp.text)
    if verbose:
        igmp = sum(1 for c in channels if c.is_multicast)
        print("  拿到 %d 个频道（组播 %d，单播 %d）"
              % (len(channels), igmp, len(channels) - igmp))

    if not channels:
        hint = ""
        if "SessionTimeOut" in resp.text or len(resp.body) < 2000:
            hint = "（会话可能已过期，重新认证一次）"
        raise ChannelError("解析出 0 个频道%s，原始响应 %d 字节"
                           % (hint, len(resp.body)))
    return channels


def save_json(channels: list[Channel], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump([asdict(c) for c in channels], f, ensure_ascii=False, indent=2)


def load_json(path: str) -> list[Channel]:
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    return [Channel(**{k: v for k, v in r.items() if k in Channel.__dataclass_fields__})
            for r in raw]


def save_tsv(channels: list[Channel], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write("index\tname\turl\ttime_shift_length\n")
        for c in channels:
            f.write("%s\t%s\t%s\t%d\n"
                    % (c.user_channel_id or "-", c.name, c.url,
                       c.time_shift_length))


def group_of(ch: Channel) -> str:
    """按频道名归类，用于 m3u 的 group-title。

    规则按优先级排列，前面命中就用前面的：
        1. CCTV / CGTN  → 央视（含 CCTV-少儿 这类央视子频道）
        2. 含「江西」     → 江西本地（优先于「卫视」，让江西卫视留在本地组）
        3. 含「卫视」     → 卫视
        4. 少儿/教育类    → 少儿/教育
        5. 体育类        → 体育
        6. 剧场/影院/电影 → 影视剧场
        7. 纪实/生活类    → 纪实/生活
        8. 其余          → 其他/专题
    """
    n = ch.name or ""
    if not n:
        return "其他/专题"

    # 1. 央视系
    if "CCTV" in n.upper() or "CGTN" in n.upper():
        return "央视/CGTN" if ("CGTN" in n.upper() or "欧洲" in n or "美洲" in n) else "央视"

    # 2. 江西本地（含地市台）
    if "江西" in n or "赣州" in n or "陶瓷" in n:
        return "江西本地"

    # 3. 卫视
    if "卫视" in n:
        return "卫视"

    # 4. 少儿 / 教育
    for kw in ("少儿", "卡通", "动画", "教育", "学生", "早教", "宝贝", "CETV"):
        hay = n.upper() if kw.isupper() else n
        if kw in hay:
            return "少儿/教育"

    # 5. 体育
    for kw in ("体育", "足球", "台球", "网球", "高尔夫", "武术", "汽摩", "垂钓"):
        if kw in n:
            return "体育"

    # 6. 影视剧场
    for kw in ("剧场", "影院", "电影", "影迷", "综艺", "大剧", "CHC"):
        hay = n.upper() if kw.isupper() else n
        if kw in hay:
            return "影视剧场"

    # 7. 纪实 / 生活
    for kw in ("纪实", "地理", "生活", "时尚", "音乐", "天气", "旅游", "环球",
               "书画", "文物", "国学", "梨园", "兵器", "军事", "解密", "鉴赏",
               "墨宝", "美妆", "美人", "戏曲", "精选", "光影", "星影"):
        if kw in n:
            return "纪实/生活"

    # 8. 其他
    return "其他/专题"

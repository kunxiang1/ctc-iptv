"""播放列表生成（M3U / M3U8）。

三种输出模式：

  proxy   把 igmp://239.x.x.x:port 换成 http://<msd_lite>:7088/udp/239.x.x.x:port
          适合电视盒子/手机 —— 它们不会组播，需要 HTTP 代理

  direct  保留 igmp://239.x.x.x:port
          适合本身支持组播的播放器（VLC、Kodi 等，且设备在 IPTV 专网内）

  rtsp    用频道里的单播 rtsp 地址（需要能访问 IPTV 专网）
"""

from __future__ import annotations

from urllib.parse import quote, urlparse

from .catchup import catchup_source_template
from .channels import Channel, group_of, sort_key

MODES = ("proxy", "direct", "rtsp")


def _addr_of(ch: Channel) -> str:
    if ch.is_multicast:
        return ch.multicast_addr
    return ""


def stream_url(ch: Channel, mode: str, proxy_base: str) -> str:
    """产出播放器实际请求的 URL。"""
    if mode == "proxy":
        addr = _addr_of(ch)
        if not addr:
            return ch.url            # 只有单播的频道，原样给
        base = proxy_base.rstrip("/")
        return "%s/udp/%s" % (base, addr)
    if mode == "direct":
        return ch.url
    if mode == "rtsp":
        if "|" in ch.sdp:
            return ch.sdp.split("|")[-1]
        return ch.time_shift_url or ch.url
    raise ValueError("未知模式: %s（可选 %s）" % (mode, ", ".join(MODES)))


def build_m3u(
    channels: list[Channel],
    *,
    mode: str = "proxy",
    proxy_base: str = "http://127.0.0.1:7088",
    epg_url: str = "",
    with_catchup: bool = True,
    sort: bool = True,
) -> str:
    """生成 M3U 内容。"""
    lines: list[str] = []

    header = "#EXTM3U"
    if epg_url:
        header += ' url-tvg="%s" x-tvg-url="%s"' % (epg_url, epg_url)
    lines.append(header)
    lines.append("")

    items = sorted(channels, key=sort_key) if sort else channels

    for ch in items:
        url = stream_url(ch, mode, proxy_base)
        if not url:
            continue

        attrs = []
        if ch.channel_id:
            attrs.append('tvg-id="%s"' % ch.channel_id)
        if ch.name:
            attrs.append('tvg-name="%s"' % ch.name)
        grp = group_of(ch)
        if grp:
            attrs.append('group-title="%s"' % grp)
        if ch.user_channel_id:
            attrs.append('tvg-chno="%s"' % ch.user_channel_id)
        if ch.is_hd == "1":
            attrs.append('tvg-logo=""')

        # 回看：catchup="append" + 模板
        if with_catchup and ch.supports_catchup:
            tpl = catchup_source_template(ch)
            if tpl:
                attrs.append('catchup="append"')
                attrs.append('catchup-source="%s"' % tpl)
                attrs.append('catchup-days="%d"'
                             % max(1, ch.time_shift_length // 86400))

        lines.append("#EXTINF:-1 %s,%s" % (" ".join(attrs), ch.name or "未知频道"))
        lines.append(url)

    return "\n".join(lines) + "\n"


def write_m3u(path: str, content: str) -> None:
    """原子写入（先写临时文件再改名），避免写一半留下坏文件。"""
    import os
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    if not content.strip().startswith("#EXTM3U"):
        os.remove(tmp)
        raise ValueError("生成的内容不是合法 M3U")
    os.replace(tmp, path)


def stats(channels: list[Channel]) -> str:
    total = len(channels)
    mc = sum(1 for c in channels if c.is_multicast)
    cu = sum(1 for c in channels if c.supports_catchup)
    groups: dict[str, int] = {}
    for c in channels:
        groups[group_of(c)] = groups.get(group_of(c), 0) + 1
    parts = ["共 %d 个频道（组播 %d / 单播 %d），支持时移 %d"
             % (total, mc, total - mc, cu)]
    for g, n in sorted(groups.items(), key=lambda kv: -kv[1]):
        parts.append("  %-12s %d" % (g, n))
    return "\n".join(parts)

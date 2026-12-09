"""回放（时移 / TVOD）。

电信 IPTV 的回放是「直播地址变形」：
    1. 路径 /PLTV/ → /TVOD/
    2. 加 servicetype=3
    3. 加 playseek=<开始>-<结束>（YYYYMMDDHHMMSS）
    4. 加 timezone=UTC

前提：
   - 频道 TimeShift="1"（支持时移）
   - TimeShiftLength 给出可回看的秒数（很多账号只有 3600 秒 = 1 小时）
   - 真正的「7 天回看」需要运营商开通 TVOD 业务；没开通时
     节目单里 isBack 全是 0，playseek 会被拒绝

用法：
    from ctc_iptv.catchup import build_catchup_url
    url = build_catchup_url(channel, start_dt, stop_dt)
"""

from __future__ import annotations

import datetime as dt
from urllib.parse import parse_qs, quote, urlencode, urlparse, urlunparse

from .channels import Channel


class CatchupError(Exception):
    pass


def base_play_url(ch: Channel) -> str:
    """取出可做回放的原始地址。

    优先 TimeShiftURL；没有则用 ChannelSDP 里 '|' 分隔的第二个（rtsp）。
    """
    for cand in (ch.time_shift_url,
                 ch.sdp.split("|")[-1] if "|" in ch.sdp else "",
                 ch.sdp):
        c = (cand or "").strip()
        if c.startswith(("rtsp://", "http://")):
            return c
    raise CatchupError(
        "频道 %s 没有可用的单播/时移地址（只有组播 %s）。"
        "回放需要 TimeShiftURL 或 ChannelSDP 里的 rtsp 地址。" % (ch.name, ch.url)
    )


def _seek(d: dt.datetime) -> str:
    return d.strftime("%Y%m%d%H%M%S")


def build_catchup_url(
    ch: Channel,
    start: dt.datetime,
    stop: dt.datetime,
    *,
    servicetype: str = "3",
    timezone: str = "UTC",
    use_tvod_path: bool = True,
) -> str:
    """生成回放地址。

    start/stop 用本地时间（北京时间，tz-aware 或 naive 都行）。
    """
    if stop <= start:
        raise CatchupError("结束时间必须晚于开始时间")
    dur = int((stop - start).total_seconds())
    if ch.time_shift_length and dur > ch.time_shift_length:
        # 不强制报错，但给出提示
        pass

    raw = base_play_url(ch)
    u = urlparse(raw)

    path = u.path
    if use_tvod_path and "/PLTV/" in path:
        path = path.replace("/PLTV/", "/TVOD/", 1)

    q = parse_qs(u.query, keep_blank_values=True)
    # 展平为单值
    flat = {k: v[0] if v else "" for k, v in q.items()}
    flat["playseek"] = "%s-%s" % (_seek(start), _seek(stop))
    flat["servicetype"] = servicetype
    flat["timezone"] = timezone

    # 用默认编码（把所有非保留字符都编码），避免原 URL 里 %2C 这类
    # 已编码内容被二次处理搞坏
    new_q = urlencode(flat, quote_via=quote)
    return urlunparse((u.scheme, u.netloc, path, u.params, new_q, u.fragment))


def catchup_source_template(ch: Channel) -> str:
    """给 m3u 的 catchup-source 模板（播放器替换 ${(b)...}）。"""
    try:
        raw = base_play_url(ch)
    except CatchupError:
        return ""
    u = urlparse(raw)
    path = u.path.replace("/PLTV/", "/TVOD/", 1)
    q = parse_qs(u.query, keep_blank_values=True)
    flat = {k: (v[0] if v else "") for k, v in q.items()}
    flat["servicetype"] = "3"
    flat["timezone"] = "UTC"

    # 手工拼 query：值要编码，但 playseek 的模板占位符必须原样保留
    parts = []
    for k, v in flat.items():
        parts.append("%s=%s" % (quote(k, safe=""), quote(v, safe="")))
    parts.append("playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}")
    return urlunparse((u.scheme, u.netloc, path, u.params,
                       "&".join(parts), u.fragment))


def window(ch: Channel, now: dt.datetime | None = None) -> tuple[dt.datetime, dt.datetime]:
    """返回当前账号在这个频道上可回看的时间窗口。"""
    now = now or dt.datetime.now()
    length = ch.time_shift_length or 0
    if length <= 0:
        raise CatchupError("频道 %s 不支持时移/回放" % ch.name)
    return now - dt.timedelta(seconds=length), now

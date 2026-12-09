"""节目单：拉取 + 转 XMLTV。

接口：GET {base}/EPG/jsp/.../hwdata/prevueAndTvodPrevueList.jsp
      ?channelID=<ChannelID>&curdate=YYYYMMDD&pageSize=500

响应（JSON）：
    {"channelName":"CCTV1-高清",
     "channelPrevueList":[
        {"isBack":"0", "prevueName":"...", "isLive":"1",
         "prevueID":"...", "startTime":"00:00:00", "endTime":"00:10:00",
         "currDate":"2026-12-05", "channelID":"20000130", "isFuture":"0"}
     ]}

注意：
  - 时间只有时分秒，日期靠 currDate 拼
  - isBack="1" 表示该节目支持回看
"""

from __future__ import annotations

import datetime as dt
import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

from .auth import HttpClient
from .config import Config


class EpgError(Exception):
    pass


@dataclass
class Programme:
    channel_id: str = ""
    title: str = ""
    start: dt.datetime | None = None
    stop: dt.datetime | None = None
    is_back: bool = False        # 支持回看
    is_live: bool = False
    prevue_id: str = ""
    desc: str = ""

    @property
    def duration_sec(self) -> int:
        if self.start and self.stop:
            return int((self.stop - self.start).total_seconds())
        return 0


@dataclass
class ChannelGuide:
    channel_id: str = ""
    channel_name: str = ""
    programmes: list[Programme] = field(default_factory=list)


_HW_PATH = "/EPG/jsp/%s/en/JX_CTCC/jsp/hwdata/prevueAndTvodPrevueList.jsp"
# 有些部署没有 en/JX_CTCC 这一段，退回到通用路径
_HW_PATH_ALT = "/EPG/jsp/%s/jsp/hwdata/prevueAndTvodPrevueList.jsp"


def _build_time(date_str: str, time_str: str) -> dt.datetime | None:
    """currDate=2026-12-05 + startTime=00:10:00 → datetime"""
    if not date_str or not time_str:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d %H:%M:%S"):
        try:
            return dt.datetime.strptime("%s %s" % (date_str, time_str), fmt)
        except ValueError:
            continue
    return None


def _to_json(text: str) -> dict:
    """响应可能是纯 JSON，也可能被包在 JS 里，做个容错。"""
    text = text.strip()
    if not text:
        raise EpgError("节目单响应为空")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 尝试从里到外找第一个 {...}
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            pass
    raise EpgError("节目单不是合法 JSON（%d 字节）: %r" % (len(text), text[:120]))


def parse_guide(raw: dict, fallback_channel_id: str = "") -> ChannelGuide:
    """解析单个频道的节目单 JSON。

    注意：响应顶层通常只有 channelName，channelID 藏在每条节目里，
    所以需要从节目里回填（或用调用方传入的 fallback）。
    """
    g = ChannelGuide(
        channel_id=str(raw.get("channelID") or fallback_channel_id or ""),
        channel_name=raw.get("channelName") or "",
    )
    for item in raw.get("channelPrevueList") or []:
        start = _build_time(item.get("currDate", ""), item.get("startTime", ""))
        stop = _build_time(item.get("currDate", ""), item.get("endTime", ""))
        # 跨天节目：end < start 时 end 加一天
        if start and stop and stop <= start:
            stop += dt.timedelta(days=1)
        cid = str(item.get("channelID") or "")
        if cid and not g.channel_id:
            g.channel_id = cid
        g.programmes.append(Programme(
            channel_id=cid or g.channel_id,
            title=item.get("prevueName") or "",
            start=start,
            stop=stop,
            is_back=str(item.get("isBack")) == "1",
            is_live=str(item.get("isLive")) == "1",
            prevue_id=str(item.get("prevueID") or ""),
        ))
    g.programmes.sort(key=lambda p: p.start or dt.datetime.min)
    return g


def fetch_guide(cfg: Config, http: HttpClient, jsessionid: str,
                channel_id: str, date: str | None = None,
                template: str | None = None) -> ChannelGuide:
    """拉单个频道的节目单。

    date: YYYYMMDD，默认今天
    template: EPG 模板名，默认用配置里的
    """
    date = date or dt.date.today().strftime("%Y%m%d")
    template = template or cfg.epg.template
    query = "channelID=%s&curdate=%s&pageSize=500" % (channel_id, date)

    paths = [_HW_PATH % template, _HW_PATH_ALT % template]
    last_err: Exception | None = None
    for path in paths:
        url = "%s%s?%s" % (cfg.base_url, path, query)
        resp = http.request(
            "GET", url,
            headers={
                "Cookie": "JSESSIONID=%s" % jsessionid,
                "X-Requested-With": "XMLHttpRequest",
            },
        )
        if resp.status != 200:
            last_err = EpgError("%s 返回 HTTP %d" % (path, resp.status))
            continue
        try:
            return parse_guide(_to_json(resp.text), fallback_channel_id=channel_id)
        except EpgError as e:
            last_err = e
            continue
    raise last_err or EpgError("节目单拉取失败")


# ---------------- XMLTV ----------------

def _xmltv_time(t: dt.datetime) -> str:
    return t.strftime("%Y%m%d%H%M%S +0800")


def build_xmltv(
    guides: list[ChannelGuide],
    channel_names: dict[str, str] | None = None,
    generator: str = "ctc-iptv",
) -> str:
    """把多个频道的节目单拼成 XMLTV。"""
    tv = ET.Element("tv", {"generator-info-name": generator})
    names = channel_names or {}

    seen = set()
    for g in guides:
        if not g.channel_id or g.channel_id in seen:
            continue
        seen.add(g.channel_id)
        ch_el = ET.SubElement(tv, "channel", {"id": g.channel_id})
        dn = ET.SubElement(ch_el, "display-name", {"lang": "zh"})
        dn.text = names.get(g.channel_id) or g.channel_name or g.channel_id

    for g in guides:
        for p in g.programmes:
            if not p.start or not p.stop or not p.title:
                continue
            attrs = {
                "start": _xmltv_time(p.start),
                "stop": _xmltv_time(p.stop),
                "channel": g.channel_id,
            }
            prog = ET.SubElement(tv, "programme", attrs)
            ET.SubElement(prog, "title", {"lang": "zh"}).text = p.title
            if p.is_back:
                # 非标准扩展：告诉下游这个节目可以回看
                ET.SubElement(prog, "catchup", {"available": "1"})

    _indent(tv)
    body = ET.tostring(tv, encoding="unicode")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + body + "\n"


def _indent(elem, level: int = 0) -> None:
    """标准的 ElementTree 美化缩进（保证每个子元素前后都有换行）。"""
    pad = "\n" + "  " * level
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = pad + "  "
        if not elem.tail or not elem.tail.strip():
            elem.tail = pad
        for child in elem:
            _indent(child, level + 1)
        if not child.tail or not child.tail.strip():
            child.tail = pad
    else:
        if level and (not elem.tail or not elem.tail.strip()):
            elem.tail = pad


def xmltv_escape(s: str) -> str:
    return escape(s)

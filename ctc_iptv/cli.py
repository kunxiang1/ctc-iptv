"""命令行入口。

    python -m ctc_iptv auth                只认证，打印会话
    python -m ctc_iptv channels            拉频道列表
    python -m ctc_iptv m3u                 生成播放列表
    python -m ctc_iptv epg                 拉节目单生成 XMLTV
    python -m ctc_iptv catchup             生成回放地址
    python -m ctc_iptv keepalive           定时重新认证（保活）
    python -m ctc_iptv all                 一条龙
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time

from . import __version__
from .auth import AuthError, Authenticator, _local_ip_for
from .catchup import CatchupError, build_catchup_url, window
from .channels import (ChannelError, fetch_channels, load_json, save_json,
                       save_tsv)
from .config import ConfigError, load, mask
from .epg import ChannelGuide, EpgError, build_xmltv, fetch_guide
from .m3u import build_m3u, stats, write_m3u


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("-c", "--config", help="配置文件路径")
    p.add_argument("-v", "--verbose", action="store_true")
    p.add_argument("--interface", help="覆盖 network.interface（如 pppoe-iptvwan）")


def _cfg(args):
    cfg = load(args.config)
    if getattr(args, "interface", None):
        cfg.network.interface = args.interface
    cfg.validate()
    return cfg


def cmd_auth(args) -> int:
    cfg = _cfg(args)
    print("配置:")
    print("  " + mask(cfg).replace("\n", "\n  "))
    a = Authenticator(cfg)
    ip = _local_ip_for(cfg.network.interface)
    print("\n本机 IP = %s" % ip)
    jsid, token = a.authenticate(verbose=True)
    print("\nJSESSIONID = %s" % jsid)
    print("UserToken  = %s" % token)
    print("\nCookie 头: %s=%s; JSESSIONID=%s; APP_ONELINE_STATUS=1"
          % (cfg.account.user_id, dt.date.today().isoformat(), jsid))
    return 0


def cmd_channels(args) -> int:
    cfg = _cfg(args)
    auth = Authenticator(cfg)
    jsid, token = auth.authenticate(verbose=args.verbose)
    chans = fetch_channels(cfg, auth.http, jsid, token, verbose=args.verbose)

    save_json(chans, cfg.output.channels_json)
    tsv = os.path.splitext(cfg.output.channels_json)[0] + ".tsv"
    save_tsv(chans, tsv)
    print("\n%s" % stats(chans))
    print("\n已保存: %s, %s" % (cfg.output.channels_json, tsv))
    return 0


def cmd_m3u(args) -> int:
    cfg = _cfg(args)
    auth = Authenticator(cfg)
    jsid, token = auth.authenticate(verbose=args.verbose)
    chans = fetch_channels(cfg, auth.http, jsid, token, verbose=args.verbose)

    proxy = args.proxy or "http://%s:7088" % (args.proxy_host or "127.0.0.1")
    content = build_m3u(
        chans,
        mode=args.mode,
        proxy_base=proxy,
        epg_url=args.epg_url or "",
        with_catchup=not args.no_catchup,
    )
    write_m3u(cfg.output.m3u, content)
    print("\n%s" % stats(chans))
    print("\n已写入 %s（%d 条）"
          % (cfg.output.m3u, content.count("#EXTINF")))
    return 0


def cmd_epg(args) -> int:
    cfg = _cfg(args)
    auth = Authenticator(cfg)
    jsid, _ = auth.authenticate(verbose=args.verbose)

    # 频道名映射：channel_id -> name
    names: dict[str, str] = {}
    ids: list[str] = []
    if args.channel:
        ids = [args.channel]
    else:
        chans = fetch_channels(cfg, auth.http, jsid, auth.get_encry_token())
        ids = [c.channel_id for c in chans if c.channel_id]
        names = {c.channel_id: c.name for c in chans}
        if args.limit:
            ids = ids[:args.limit]

    guides: list[ChannelGuide] = []
    ok = 0
    for i, cid in enumerate(ids, 1):
        try:
            g = fetch_guide(cfg, auth.http, jsid, cid, date=args.date)
            if g.programmes:
                guides.append(g)
                ok += 1
                if args.verbose:
                    print("  [%d/%d] %s: %d 条节目"
                          % (i, len(ids), g.channel_name or cid, len(g.programmes)))
        except EpgError as e:
            if args.verbose:
                print("  [%d/%d] %s 失败: %s" % (i, len(ids), cid, e))
            continue

    if not guides:
        print("没有拿到任何节目单", file=sys.stderr)
        return 1

    xml = build_xmltv(guides, names)
    with open(cfg.output.xmltv, "w", encoding="utf-8") as f:
        f.write(xml)
    total = sum(len(g.programmes) for g in guides)
    print("\n已写入 %s：%d 个频道，%d 条节目"
          % (cfg.output.xmltv, ok, total))
    return 0


def cmd_catchup(args) -> int:
    cfg = _cfg(args)
    if not args.channel:
        print("需要 --channel", file=sys.stderr)
        return 2

    # 优先从本地 JSON 读，避免每次都认证
    chans = []
    if os.path.exists(cfg.output.channels_json):
        chans = load_json(cfg.output.channels_json)
    if not chans:
        auth = Authenticator(cfg)
        jsid, token = auth.authenticate()
        chans = fetch_channels(cfg, auth.http, jsid, token)

    target = None
    for c in chans:
        if c.channel_id == args.channel or c.user_channel_id == args.channel \
                or c.name == args.channel:
            target = c
            break
    if not target:
        print("找不到频道: %s" % args.channel, file=sys.stderr)
        return 1

    if not target.supports_catchup:
        print("频道 %s 不支持时移/回放（TimeShift=%s, 长度=%d 秒）"
              % (target.name, target.time_shift, target.time_shift_length),
              file=sys.stderr)
        return 1

    now = dt.datetime.now()
    start = (dt.datetime.fromisoformat(args.start) if args.start
             else now - dt.timedelta(minutes=args.minutes or 10))
    stop = (dt.datetime.fromisoformat(args.stop) if args.stop
            else start + dt.timedelta(minutes=args.duration or 5))

    try:
        url = build_catchup_url(target, start, stop)
    except CatchupError as e:
        print("生成回放地址失败: %s" % e, file=sys.stderr)
        return 1

    win_start, win_stop = window(target, now)
    print("频道: %s" % target.name)
    print("可回看窗口: %s ~ %s（%d 秒）"
          % (win_start.strftime("%F %T"), win_stop.strftime("%F %T"),
             target.time_shift_length))
    print("回放区间: %s ~ %s" % (start.strftime("%F %T"), stop.strftime("%F %T")))
    print("\n%s" % url)
    return 0


def cmd_keepalive(args) -> int:
    """定时重新认证，保持会话/凭据新鲜。"""
    cfg = _cfg(args)
    interval = args.interval or 6 * 3600
    once = args.once

    print("配置:\n  " + mask(cfg).replace("\n", "\n  "))
    print("间隔: %d 秒（%.1f 小时）" % (interval, interval / 3600))
    print()

    fail = 0
    while True:
        ts = dt.datetime.now().strftime("%F %T")
        try:
            auth = Authenticator(cfg)
            jsid, token = auth.authenticate()
            chans = fetch_channels(cfg, auth.http, jsid, token)
            mc = sum(1 for c in chans if c.is_multicast)
            if mc == 0:
                print("[%s] 警告: 拿到 %d 个频道但没有组播地址" % (ts, len(chans)))
                fail += 1
            else:
                print("[%s] OK: %d 频道（组播 %d）" % (ts, len(chans), mc))
                fail = 0
                # 顺手更新 m3u
                content = build_m3u(
                    chans, mode=args.mode,
                    proxy_base=args.proxy or "http://127.0.0.1:7088",
                    epg_url=args.epg_url or "",
                )
                try:
                    write_m3u(cfg.output.m3u, content)
                except Exception:
                    pass
        except (AuthError, ChannelError) as e:
            fail += 1
            print("[%s] 失败(%d): %s" % (ts, fail, e), file=sys.stderr)

        if once:
            return 0 if fail == 0 else 1
        time.sleep(interval)


def cmd_all(args) -> int:
    cfg = _cfg(args)
    auth = Authenticator(cfg)
    jsid, token = auth.authenticate(verbose=args.verbose)
    chans = fetch_channels(cfg, auth.http, jsid, token, verbose=args.verbose)

    save_json(chans, cfg.output.channels_json)
    print("\n%s" % stats(chans))

    proxy = args.proxy or "http://127.0.0.1:7088"
    content = build_m3u(chans, mode=args.mode, proxy_base=proxy,
                        epg_url=args.epg_url or "")
    write_m3u(cfg.output.m3u, content)
    print("\n已写入 %s（%d 条）" % (cfg.output.m3u, content.count("#EXTINF")))

    if args.with_epg:
        guides = []
        names = {c.channel_id: c.name for c in chans}
        limit = args.epg_limit or 0
        targets = [c.channel_id for c in chans if c.channel_id]
        if limit:
            targets = targets[:limit]
        for cid in targets:
            try:
                g = fetch_guide(cfg, auth.http, jsid, cid)
                if g.programmes:
                    guides.append(g)
            except EpgError:
                continue
        if guides:
            xml = build_xmltv(guides, names)
            with open(cfg.output.xmltv, "w", encoding="utf-8") as f:
                f.write(xml)
            print("已写入 %s（%d 频道）" % (cfg.output.xmltv, len(guides)))
        else:
            print("警告: 没拿到节目单（账号可能未开通 EPG 业务）")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="ctc_iptv",
        description="中国电信 IPTV 认证 / 频道 / EPG / 回放工具",
    )
    ap.add_argument("--version", action="version",
                    version="ctc-iptv %s" % __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("auth", help="只认证，打印会话")
    _add_common(p)
    p.set_defaults(func=cmd_auth)

    p = sub.add_parser("channels", help="拉频道列表")
    _add_common(p)
    p.set_defaults(func=cmd_channels)

    p = sub.add_parser("m3u", help="生成播放列表")
    _add_common(p)
    p.add_argument("--mode", choices=("proxy", "direct", "rtsp"), default="proxy",
                   help="proxy=HTTP代理(默认) direct=组播 rtsp=单播")
    p.add_argument("--proxy", help="msd_lite 地址，如 http://192.168.1.1:7088")
    p.add_argument("--proxy-host", help="只给主机名，端口默认 7088")
    p.add_argument("--epg-url", help="XMLTV 地址，写进 m3u 头")
    p.add_argument("--no-catchup", action="store_true", help="不生成回看模板")
    p.set_defaults(func=cmd_m3u)

    p = sub.add_parser("epg", help="拉节目单生成 XMLTV")
    _add_common(p)
    p.add_argument("--channel", help="只拉这个 ChannelID")
    p.add_argument("--date", help="YYYYMMDD，默认今天")
    p.add_argument("--limit", type=int, help="最多拉几个频道")
    p.set_defaults(func=cmd_epg)

    p = sub.add_parser("catchup", help="生成回放地址")
    _add_common(p)
    p.add_argument("--channel", required=True, help="ChannelID / 频道号 / 频道名")
    p.add_argument("--start", help="开始时间 ISO 格式")
    p.add_argument("--stop", help="结束时间 ISO 格式")
    p.add_argument("--minutes", type=int, help="往回推多少分钟（默认 10）")
    p.add_argument("--duration", type=int, help="时长分钟（默认 5）")
    p.set_defaults(func=cmd_catchup)

    p = sub.add_parser("keepalive", help="定时重新认证（保活）")
    _add_common(p)
    p.add_argument("--interval", type=int, help="间隔秒数，默认 21600（6 小时）")
    p.add_argument("--once", action="store_true", help="只跑一次")
    p.add_argument("--mode", choices=("proxy", "direct", "rtsp"), default="proxy")
    p.add_argument("--proxy")
    p.add_argument("--epg-url")
    p.set_defaults(func=cmd_keepalive)

    p = sub.add_parser("all", help="认证+频道+m3u(+EPG)")
    _add_common(p)
    p.add_argument("--mode", choices=("proxy", "direct", "rtsp"), default="proxy")
    p.add_argument("--proxy")
    p.add_argument("--epg-url")
    p.add_argument("--with-epg", action="store_true", help="同时拉节目单")
    p.add_argument("--epg-limit", type=int, help="EPG 最多拉几个频道")
    p.set_defaults(func=cmd_all)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as e:
        print("配置错误: %s" % e, file=sys.stderr)
        return 2
    except AuthError as e:
        print("认证失败: %s" % e, file=sys.stderr)
        return 3
    except ChannelError as e:
        print("频道列表失败: %s" % e, file=sys.stderr)
        return 4
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

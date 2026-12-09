"""配置加载。

配置用 TOML，默认从以下位置按顺序查找：
    ./config.toml
    ~/.config/ctc-iptv/config.toml
    /etc/ctc-iptv/config.toml

也可以用环境变量覆盖单项，或直接传 dict。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    try:
        import tomli as tomllib  # type: ignore
    except ImportError:
        tomllib = None  # type: ignore


SEARCH_PATHS = [
    "config.toml",
    os.path.expanduser("~/.config/ctc-iptv/config.toml"),
    "/etc/ctc-iptv/config.toml",
]


class ConfigError(Exception):
    pass


@dataclass
class Account:
    user_id: str = ""
    password: str = ""


@dataclass
class Device:
    stbid: str = ""
    mac: str = ""            # 逻辑 MAC（soft STB 绑定后的值）
    stb_type: str = "rzdITV"
    stb_version: str = "3.0.1.7"


@dataclass
class Epg:
    host: str = "115.153.227.232"
    port: int = 8282
    area_id: str = ""
    user_group_id: str = "547"
    template: str = "gd4kformal2"
    user_agent: str = "rzdITV-3.0.1.7"


@dataclass
class Network:
    # 绑定的本机接口（IPTV 专网），留空则用系统默认路由
    interface: str = ""
    timeout: int = 30


@dataclass
class Output:
    m3u: str = "iptv.m3u"
    xmltv: str = "epg.xml"
    channels_json: str = "channels.json"


@dataclass
class Config:
    account: Account = field(default_factory=Account)
    device: Device = field(default_factory=Device)
    epg: Epg = field(default_factory=Epg)
    network: Network = field(default_factory=Network)
    output: Output = field(default_factory=Output)

    def validate(self) -> None:
        missing = []
        if not self.account.user_id:
            missing.append("account.user_id")
        if not self.account.password:
            missing.append("account.password")
        if not self.device.stbid:
            missing.append("device.stbid")
        if not self.device.mac:
            missing.append("device.mac")
        if not self.epg.area_id:
            missing.append("epg.area_id")
        if missing:
            raise ConfigError(
                "配置缺少必填项: %s\n请参考 config.example.toml" % ", ".join(missing)
            )

    @property
    def base_url(self) -> str:
        return "http://%s:%d" % (self.epg.host, self.epg.port)


def find_config_file(explicit: str | None = None) -> str | None:
    if explicit:
        if not os.path.exists(explicit):
            raise ConfigError("配置文件不存在: %s" % explicit)
        return explicit
    for p in SEARCH_PATHS:
        if os.path.exists(p):
            return p
    return None


def _pick(d: dict, key: str, default):
    v = d.get(key, default)
    return default if v is None else v


def load(path: str | None = None) -> Config:
    """加载配置。path 为空则自动查找。"""
    f = find_config_file(path)
    if not f:
        raise ConfigError(
            "找不到配置文件。请复制 config.example.toml 为 config.toml 并填写。\n"
            "查找路径:\n  " + "\n  ".join(SEARCH_PATHS)
        )
    if tomllib is None:
        raise ConfigError("需要 Python 3.11+ 或安装 tomli")

    with open(f, "rb") as fh:
        raw = tomllib.load(fh)

    acc = raw.get("account", {})
    dev = raw.get("device", {})
    epg = raw.get("epg", {})
    net = raw.get("network", {})
    out = raw.get("output", {})

    cfg = Config(
        account=Account(
            user_id=_pick(acc, "user_id", ""),
            password=_pick(acc, "password", ""),
        ),
        device=Device(
            stbid=_pick(dev, "stbid", ""),
            mac=_pick(dev, "mac", ""),
            stb_type=_pick(dev, "stb_type", "rzdITV"),
            stb_version=_pick(dev, "stb_version", "3.0.1.7"),
        ),
        epg=Epg(
            host=_pick(epg, "host", "115.153.227.232"),
            port=int(_pick(epg, "port", 8282)),
            area_id=str(_pick(epg, "area_id", "")),
            user_group_id=str(_pick(epg, "user_group_id", "547")),
            template=_pick(epg, "template", "gd4kformal2"),
            user_agent=_pick(epg, "user_agent", "rzdITV-3.0.1.7"),
        ),
        network=Network(
            interface=_pick(net, "interface", ""),
            timeout=int(_pick(net, "timeout", 30)),
        ),
        output=Output(
            m3u=_pick(out, "m3u", "iptv.m3u"),
            xmltv=_pick(out, "xmltv", "epg.xml"),
            channels_json=_pick(out, "channels_json", "channels.json"),
        ),
    )

    # 环境变量覆盖（便于 CI / 避免明文落盘）
    env_map = {
        "CTC_USER_ID": ("account", "user_id"),
        "CTC_PASSWORD": ("account", "password"),
        "CTC_STBID": ("device", "stbid"),
        "CTC_MAC": ("device", "mac"),
        "CTC_EPG_HOST": ("epg", "host"),
        "CTC_AREA_ID": ("epg", "area_id"),
    }
    for env, (sec, key) in env_map.items():
        val = os.environ.get(env)
        if val:
            setattr(getattr(cfg, sec), key, val)

    return cfg


def mask(cfg: Config) -> str:
    """返回脱敏后的配置摘要，可安全打印/写日志。"""
    def m(s: str, keep: int = 3) -> str:
        if not s:
            return "(空)"
        if len(s) <= keep * 2:
            return s[:1] + "*" * (len(s) - 1)
        return s[:keep] + "*" * (len(s) - keep * 2) + s[-keep:]

    return (
        "user_id=%s password=%s stbid=%s mac=%s\n"
        "epg=%s area_id=%s group=%s template=%s\n"
        "interface=%s"
        % (
            m(cfg.account.user_id), m(cfg.account.password, 1),
            m(cfg.device.stbid, 4), m(cfg.device.mac, 2),
            cfg.base_url, cfg.epg.area_id, cfg.epg.user_group_id, cfg.epg.template,
            cfg.network.interface or "(默认)",
        )
    )

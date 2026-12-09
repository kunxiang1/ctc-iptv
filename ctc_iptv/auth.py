"""认证：拿 EncryToken → 生成 Authenticator → 换 JSESSIONID。

算法（已在真实抓包上验证，明文/密文逐字节一致）：

    key   = password + '0' * (24 - len(password))     # 必须 24 字节
    明文   = random $ EncryToken $ userId $ stbid $ ip $ mac $ reserved $ CTC
    auth  = 3DES-EDE-ECB(key, 明文) → hex 大写（PKCS5 填充）

其中 reserved 在机顶盒上是 "other"，软终端上是空串；两种都被服务器接受。
"""

from __future__ import annotations

import os
import random
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from ._des import tdes_encrypt_hex
from .config import Config


class AuthError(Exception):
    pass


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def text(self) -> str:
        for enc in ("utf-8", "gbk", "latin-1"):
            try:
                return self.body.decode(enc)
            except UnicodeDecodeError:
                continue
        return self.body.decode("utf-8", "ignore")

    def header(self, name: str) -> str:
        return self.headers.get(name.lower(), "")


def _local_ip_for(interface: str) -> str:
    """取指定接口的 IPv4 地址；接口为空则取默认出口地址。"""
    if interface:
        try:
            out = subprocess.run(
                ["ip", "-4", "addr", "show", interface],
                capture_output=True, text=True, timeout=5,
            ).stdout
            m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out)
            if m:
                return m.group(1)
        except Exception:
            pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("223.5.5.5", 53))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "0.0.0.0"


class HttpClient:
    """支持绑定网络接口的极简 HTTP 客户端。

    interface 非空时优先用 curl（跨平台、支持 --interface），
    没有 curl 则退回 urllib + SO_BINDTODEVICE（仅 Linux）。
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.interface = cfg.network.interface
        self.timeout = cfg.network.timeout
        self._curl = shutil.which("curl") if self.interface else None

    def request(
        self,
        method: str,
        url: str,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Response:
        hdrs = {"User-Agent": self.cfg.epg.user_agent}
        if headers:
            hdrs.update(headers)

        if self.interface and self._curl:
            return self._via_curl(method, url, data, hdrs)
        return self._via_urllib(method, url, data, hdrs)

    # ---------- curl 后端 ----------
    def _via_curl(self, method, url, data, headers) -> Response:
        cmd = [
            self._curl, "-s", "-i",
            "--interface", self.interface,
            "--max-time", str(self.timeout),
            "-X", method,
        ]
        for k, v in headers.items():
            cmd += ["-H", "%s: %s" % (k, v)]
        if data is not None:
            cmd += ["--data-binary", urllib.parse.urlencode(data)]
        cmd.append(url)

        p = subprocess.run(cmd, capture_output=True, timeout=self.timeout + 10)
        raw = p.stdout
        head, sep, body = raw.partition(b"\r\n\r\n")
        if not sep:
            raise AuthError("curl 响应异常: %r" % raw[:200])
        status = 0
        hdict: dict[str, str] = {}
        for i, line in enumerate(head.split(b"\r\n")):
            t = line.decode("latin-1")
            if i == 0:
                m = re.match(r"HTTP/[\d.]+\s+(\d+)", t)
                if m:
                    status = int(m.group(1))
                continue
            if ":" in t:
                k, v = t.split(":", 1)
                hdict[k.strip().lower()] = v.strip()
        return Response(status, hdict, body)

    # ---------- urllib 后端 ----------
    def _via_urllib(self, method, url, data, headers) -> Response:
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            headers = dict(headers)
            headers["Content-Type"] = "application/x-www-form-urlencoded"

        req = urllib.request.Request(url, data=body, method=method,
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                hd = {k.lower(): v for k, v in r.headers.items()}
                return Response(r.status, hd, r.read())
        except urllib.error.HTTPError as e:
            hd = {k.lower(): v for k, v in e.headers.items()}
            return Response(e.code, hd, e.read())
        except urllib.error.URLError as e:
            raise AuthError("请求失败: %s (%s)" % (url, e.reason)) from e


class Authenticator:
    """封装整套认证流程。"""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.http = HttpClient(cfg)

    # ---------- 1. 拿 EncryToken ----------
    def get_encry_token(self) -> str:
        """POST authLoginHWCTC.jsp，从返回的 HTML 里提取 EncryToken。

        页面里形如：  var EncryptToken = "7DB0DEA9...";
        """
        url = self.cfg.base_url + "/EPG/jsp/authLoginHWCTC.jsp"
        resp = self.http.request(
            "POST", url,
            data={"UserID": self.cfg.account.user_id, "VIP": ""},
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": "%s/EPG/jsp/AuthenticationURL?UserID=%s&Action=Login"
                           % (self.cfg.base_url, self.cfg.account.user_id),
            },
        )
        if resp.status != 200:
            raise AuthError("authLoginHWCTC 返回 HTTP %d" % resp.status)

        for pat in (
            r'var\s+EncryptToken\s*=\s*"([^"]+)"',
            r"var\s+EncryptToken\s*=\s*'([^']+)'",
            r'EncryptToken\s*=\s*"([^"]+)"',
            r'CTCGetAuthInfo\(\s*"([^"]+)"',
        ):
            m = re.search(pat, resp.text)
            if m:
                return m.group(1)
        raise AuthError(
            "页面里找不到 EncryToken（%d 字节）。可能账号/服务器不对。"
            % len(resp.body)
        )

    # ---------- 2. 生成 Authenticator ----------
    def build_authenticator(self, encry_token: str, ip: str | None = None,
                            reserved: str = "other") -> tuple[str, str]:
        """返回 (authenticator_hex, 明文)。"""
        ip = ip or _local_ip_for(self.cfg.network.interface)
        rnd = random.randint(1000, 9999)
        plain = "$".join([
            str(rnd),
            encry_token,
            self.cfg.account.user_id,
            self.cfg.device.stbid,
            ip,
            self.cfg.device.mac,
            reserved,
            "CTC",
        ])
        return tdes_encrypt_hex(self.cfg.account.password, plain), plain

    # ---------- 3. 认证 ----------
    def authenticate(self, verbose: bool = False) -> tuple[str, str]:
        """完整认证。返回 (JSESSIONID, EncryToken)。"""
        token = self.get_encry_token()
        if verbose:
            print("  EncryToken = %s" % token)

        auth, plain = self.build_authenticator(token)
        if verbose:
            print("  明文 = %s" % plain)
            print("  auth = %s..." % auth[:48])

        url = self.cfg.base_url + "/EPG/jsp/ValidAuthenticationHWCTC.jsp"
        data = {
            "UserID": self.cfg.account.user_id,
            "Lang": "",
            "SupportHD": "1",
            "NetUserID": "",
            "Authenticator": auth,
            "STBType": self.cfg.device.stb_type,
            "STBVersion": self.cfg.device.stb_version,
            "conntype": "dhcp",
            "STBID": self.cfg.device.stbid,
            "templateName": self.cfg.epg.template,
            "areaId": self.cfg.epg.area_id,
            "userToken": token,
            "userGroupId": self.cfg.epg.user_group_id,
            "productPackageId": "",
            "mac": self.cfg.device.mac,
            "UserField": "",
            "SoftwareVersion": self.cfg.device.stb_version,
            "IsSmartStb": "1",
            "desktopId": "",
            "stbmaker": "",
            "XMPPCapability": "",
            "ChipID": "",
            "VIP": "",
        }
        resp = self.http.request(
            "POST", url, data=data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": self.cfg.base_url + "/EPG/jsp/authLoginHWCTC.jsp",
            },
        )

        cookie = resp.header("set-cookie")
        m = re.search(r"JSESSIONID=([A-Za-z0-9]+)", cookie)
        if m and resp.status == 200:
            return m.group(1), token

        # 失败：解析错误码
        err = re.search(r"ERROR_ID=(\d+)", resp.text)
        code = err.group(1) if err else "?"
        raise AuthError(
            "认证失败（ERROR_ID=%s）。常见原因：\n"
            "  - STBID/MAC 与账号不匹配（账号可能被重新绑定过）\n"
            "  - 账号被其他设备占用（机顶盒/软终端同时在线）\n"
            "  - areaId / userGroupId 不对\n"
            "参考: http://%s/EPG/jsp/ComInfoDisplay.jsp?ERROR_TYPE=2&ERROR_ID=%s"
            % (code, self.cfg.epg.host, code)
        )


def make_session(cfg: Config, verbose: bool = False) -> tuple[HttpClient, str, str]:
    """一次性完成认证，返回 (http, jsessionid, encry_token)。"""
    a = Authenticator(cfg)
    jsid, token = a.authenticate(verbose=verbose)
    return a.http, jsid, token

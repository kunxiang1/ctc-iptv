# ctc-iptv

中国电信 IPTV 工具箱：**全自动认证 · 频道列表 · EPG(节目单) · 回放 · 保活**

不需要抓包，不需要机顶盒一直开着，不需要手动填 Cookie。

```
$ ctc-iptv all
共 177 个频道（组播 177 / 单播 0），支持时移 161
  卫视           34
  纪实/生活        28
  其他/专题        26
  央视           23
  影视剧场         21
  少儿/教育        14
  江西本地         12
  体育           10
  央视/CGTN        9

已写入 iptv.m3u（177 条）
```

---

## 它是怎么做到的

电信 IPTV 机顶盒认证时会给服务器发一个 `Authenticator`（256 位十六进制），
它其实是 **3DES 加密的一段明文**：

```
明文 = 随机数 $ EncryToken $ UserID $ STBID $ IP $ MAC $ reserved $ CTC
密钥 = 密码用 '0' 补齐到 24 字节
模式 = DES-EDE3-ECB + PKCS5Padding
```

**关键点：那个「密码」就是你的 ITV 宽带账号密码。**

```java
// 反编译自软终端 APK 的 com.jxiptv.softconsole.common.EkfansCommon
public static String Union3DesEncrypt(String password, String plaintext) {
    int n = 24 - password.length();
    for (int i = 0; i < n; i++) password += '0';          // 补到 24 字节
    SecretKey key = SecretKeyFactory.getInstance("DESede")
                      .generateSecret(new DESedeKeySpec(password.getBytes()));
    Cipher c = Cipher.getInstance("DESede");              // ECB/PKCS5
    c.init(Cipher.ENCRYPT_MODE, key);
    return byte2hex(c.doFinal(plaintext.getBytes()));
}
```

> 验证方法：拿一个真实抓到的 `Authenticator` 用密码解密，能得到完整可读的明文；
> 反向加密逐字节一致。本项目自带的 `tests/test_des.py` 就包含这个测试向量。

有了算法，流程就全自动了：

```
1. POST /EPG/jsp/authLoginHWCTC.jsp        ← 服务器在 HTML 里回一个 EncryToken
2. 自己算 Authenticator                     ← 3DES，密钥是密码
3. POST /EPG/jsp/ValidAuthenticationHWCTC.jsp → 拿到 JSESSIONID
4. POST /EPG/jsp/getchannellistHWCTC.jsp    → 177 个频道（含 igmp:// 组播地址）
5. GET  .../prevueAndTvodPrevueList.jsp     → 节目单
```

---

## 安装

零第三方依赖，只用 Python 标准库（3.9+）。

```bash
git clone https://github.com/kunxiang1/ctc-iptv.git
cd ctc-iptv
pip install .
```

或者直接用：

```bash
python -m ctc_iptv --help
```

---

## 配置

```bash
cp config.example.toml config.toml
# 编辑 config.toml，填上你的账号信息
```

最少的必填项：

```toml
[account]
user_id  = "你的ITV账号"
password = "你的ITV密码"      # ← 这就是 3DES 的密钥

[device]
stbid    = "你的STBID"        # 32 位十六进制
mac      = "你的MAC"          # 软终端设备是 99:99:xx:xx:xx:xx

[epg]
area_id  = "你的地区编号"

[network]
interface = "pppoe-iptvwan"   # IPTV 独立 PPPoE 会话的接口名
```

### 这些参数怎么找

| 参数 | 来源 |
|---|---|
| `user_id` / `password` | 你的 IPTV 开户信息（光猫/机顶盒/装维给的单子） |
| `stbid` / `mac` | 机顶盒抓包看 `ValidAuthenticationHWCTC.jsp` 的 POST body；软终端设备是服务器分配的 |
| `area_id` / `user_group_id` / `template` | 同上，抓包里的 `areaId` / `userGroupId` / `templateName` |

> ⚠️ **账号会被绑定到最近一次成功认证的设备上。**
> 换设备登录（比如装了软终端 App）之后，旧的 STBID 就会失效，
> 报 `ERROR_ID=04 / 30007 机顶盒验证失败`。这时候要抓新的 STBID。

---

## 用法

```bash
# 只测试认证（最常用，先确认参数对不对）
ctc-iptv auth

# 拉频道列表
ctc-iptv channels -v

# 生成 m3u（默认转成 msd_lite/udpxy 的 HTTP 地址）
ctc-iptv m3u --proxy http://192.168.1.1:7088

# 生成 m3u，保留 igmp:// 原样（给支持组播的播放器）
ctc-iptv m3u --mode direct

# 拉节目单生成 XMLTV
ctc-iptv epg --limit 20          # 只拉前 20 个频道（调试用）
ctc-iptv epg                     # 全部
ctc-iptv epg --channel 20000130  # 单个频道

# 生成回放地址（往回推 30 分钟，看 5 分钟）
ctc-iptv catchup --channel 20000130 --minutes 30 --duration 5

# 定时保活（每 6 小时重新认证 + 刷新 m3u）
ctc-iptv keepalive --interval 21600

# 一条龙
ctc-iptv all --proxy http://192.168.1.1:7088 --with-epg
```

---

## Docker

```bash
cp config.example.toml config.toml
# 填好配置

# 跑一次
docker compose run --rm ctc-iptv all

# 常驻保活
docker compose up -d keepalive
```

`network_mode: host` 是为了让容器走宿主机的 IPTV 出口。
如果你的 IPTV 走普通宽带（不需要独立拨号），可以去掉。

---

## OpenWrt / 路由器

路由器上装完整 Python 太重。提供一个纯 shell 脚本：

```sh
# 1. 上传
scp scripts/reauth.sh root@192.168.1.1:/root/iptv/
scp scripts/ctc-iptv.conf.example root@192.168.1.1:/root/iptv/ctc-iptv.conf

# 2. 填配置
ssh root@192.168.1.1
vi /root/iptv/ctc-iptv.conf
chmod 600 /root/iptv/ctc-iptv.conf
chmod 755 /root/iptv/reauth.sh

# 3. 试跑
/root/iptv/reauth.sh

# 4. 定时（每 6 小时）
echo '0 */6 * * * /root/iptv/reauth.sh --quiet >/dev/null 2>&1' >> /etc/crontabs/root
echo '( sleep 120; /root/iptv/reauth.sh --quiet ) >/dev/null 2>&1 &' >> /etc/rc.local
/etc/init.d/cron restart
```

只依赖 `curl` + `openssl` + `hexdump`（OpenWrt 自带）。

> **注意**：BusyBox 的 `crond` **不支持 `@reboot`**，开机执行要写 `/etc/rc.local`。
> 另外 BusyBox 没有 `date +%N`，脚本里用进程号+秒+分混合生成随机数。

---

## 两个 EPG 服务器，给的东西不一样

实测同一个账号：

| 服务器 | 返回 |
|---|---|
| `115.153.227.232:8282` | **组播 `igmp://239.252.x.x:5140` + 单播** |
| `115.153.207.103:8282` | 只有 RTSP 单播 |

**想要组播就用前者。** 单播地址带 IP + 时间戳鉴权，不能给 `msd_lite` 用。

---

## 回放（catchup）

电信 IPTV 的回放是**直播地址变形**：

```
/PLTV/  →  /TVOD/
+ servicetype=3
+ playseek=<开始>-<结束>     (YYYYMMDDHHMMSS)
+ timezone=UTC
```

`m3u` 里的 `catchup-source` 就是给播放器（TiviMate 等）用的模板，
播放器会把 `${(b)yyyyMMddHHmmss}` 替换成实际时间。

**前提**：频道 `TimeShift="1"` 且账号开通了时移/回看业务。
很多账号只有 **1 小时时移**（`TimeShiftLength=3600`），没有 7 天回看 ——
这时候节目单里 `isBack` 全是 `0`，`playseek` 会被服务器拒绝。

用 `ctc-iptv catchup` 能看到你这个频道的可回看窗口：

```
频道: CCTV1-高清
可回看窗口: 2026-12-09 08:57:50 ~ 2026-12-09 09:57:50（3600 秒）
回放区间: 2026-12-09 09:27:50 ~ 2026-12-09 09:32:50
```

---

## 排错

| 现象 | 原因 / 处理 |
|---|---|
| `ERROR_ID=04` / `30007 机顶盒验证失败` | STBID/MAC 和账号不匹配。账号被别的设备绑过了，需要抓新的 |
| 拿到频道但全是 `rtsp://` | EPG 服务器选错了，换成给组播的那台 |
| `拿不到 EncryToken` | 账号/服务器不对，或者 IPTV 接口没起来（`ip addr show pppoe-iptvwan`） |
| `SessionTimeOut.jsp` | JSESSIONID 过期，重新跑一次 |
| 频道数为 0 | 同上，或者 STBID 末尾 6 位传错了 |
| `认证失败` 但参数看起来都对 | 账号可能被机顶盒/软终端同时占用，把别的设备断网再试 |

---

## 项目结构

```
ctc_iptv/
  _des.py       纯 Python DES / 3DES-EDE（零依赖，允许退化密钥）
  auth.py       认证：EncryToken → Authenticator → JSESSIONID
  channels.py   频道列表解析 + 分组
  epg.py        节目单 → XMLTV
  catchup.py    回放 URL 生成
  m3u.py        播放列表生成
  config.py     TOML 配置
  cli.py        命令行
scripts/
  reauth.sh     OpenWrt 轻量保活（curl + openssl）
tests/
  test_des.py   DES 标准向量 + 真实 Authenticator 验证
```

---

## 为什么自己实现 DES

电信的 3DES 密钥经常是**退化密钥**（密码补零后 K2 == K3 == 全零）。
这时：

- `pycryptodome` 的 `DES3.new()` 直接拒绝（"key degenerates to single DES"）
- 部分平台的 OpenSSL 没有 `des-ede3` 算法
- 我们的设备是 ARM 路由器，没法保证有什么

所以干脆用纯 Python 实现，**任何能跑 Python 的地方都能算**。
自己实现还有个好处：算法逻辑完全可读可审计。

`tests/test_des.py` 里有三组测试：
标准 DES 向量、路由器实测的 3DES 向量、真实 IPTV Authenticator 的解密。

---

## 免责声明

- 本项目仅用于**个人学习和自己账号的设备管理**。
- 请遵守你与运营商的服务协议。滥用（大量并发、转售、分享给非家庭成员）可能被限速或停机。
- 不提供任何账号、密码、密钥，所有参数需要你自己从合法渠道获取。
- 代码按 MIT 协议「as is」提供，作者不对使用后果负责。

## License

MIT

# 项目：ctc-iptv（中国电信 IPTV 工具箱）

> 开源仓库：<https://github.com/kunxiang1/ctc-iptv>（MIT）
> 建立于 2026-12-09，从 `2026-12-01-XG-040G-MF刷机` 的 IPTV 部分独立出来

## 一句话

**电信 IPTV 的 Authenticator 是 3DES，密钥就是 ITV 登录密码。**
破解这个之后，频道表 / EPG / 回放 / 保活全部可以自动化，不再需要抓包。

## 核心发现（这是整个项目的基础）

```
明文 = 随机数 $ EncryToken $ UserID $ STBID $ IP $ MAC $ reserved $ CTC
密钥 = password + '0' * (24 - len(password))       # 补到 24 字节
模式 = DES-EDE3-ECB + PKCS5Padding
```

来源：软终端 APK `com.jxiptv.softconsole` 的
`com.jxiptv.softconsole.common.EkfansCommon.Union3DesEncrypt`
+ `com.jxiptv.softconsole.webview.Authentication.GetAuthInfo`

**验证方式**：`tests/test_des.py` 里有端到端测试（虚构数据，格式真实）。

## 关键坑（踩过的，别再踩）

### 1. 账号会绑定到最近一次认证的设备

换设备登录（装软终端 App）后，**旧 STBID 立刻失效**，报
`ERROR_ID=04` / `30007 机顶盒验证失败`。

- 机顶盒 STBID：硬件自带，32 位 hex
- 软终端 STBID：`00100399010495001550` + 逻辑MAC（去掉冒号）

**排查顺序**：先看 STBID/MAC 对不对，再看是不是被别的设备占了。

### 2. 两个 EPG 服务器给的东西不一样

| 服务器 | 返回 |
|---|---|
| `115.153.227.232:8282` | **组播 igmp + 单播** ✅ |
| `115.153.207.103:8282` | 只有 RTSP 单播 |

要组播必须用 227.232。单播地址带 IP+时间戳鉴权，不能给 msd_lite。

### 3. pycryptodome 不接受退化密钥

密码补零后 K2 == K3，`DES3.new()` 直接拒绝。
所以项目里 `_des.py` 是纯 Python 实现（也能在没装 openssl 的地方跑）。

### 4. BusyBox 的坑（写 shell 脚本时）

- `date +%N` 不支持 → 随机数用 `$$` + `%S` + `%M`
- `crond` **不支持 `@reboot`** → 开机执行写 `/etc/rc.local`
- `nc -z` 不支持 → 用 `curl -w '%{http_code}'`
- `sort -t$'\t' -k1,1n` 不生效 → 用 `sort -n`

### 5. XMLTV 的 channel id 要对上

`prevueAndTvodPrevueList.jsp` 响应顶层**没有** channelID，
藏在 `channelPrevueList[].channelID` 里，要回填，否则 XMLTV 里 `channel id=""`。

### 6. m3u 的 catchup-source 别把模板编码了

`playseek=${(b)yyyyMMddHHmmss}-${(e)yyyyMMddHHmmss}` 里的 `$(){}` 必须原样保留，
只编码普通值。用 `quote(v, safe="")` 逐项拼，别用 `urlencode` 整个 dict。

## 当前部署状态（路由器 192.168.199.1）

| 项 | 状态 |
|---|---|
| 代码位置 | `/root/ctc-iptv/`（Python 3.14 + urllib/xml 已装） |
| 配置 | `/root/ctc-iptv/config.toml`（600，**不进仓库**） |
| 产物 | `/www/iptv.m3u`（177 条）、`/www/epg.xml`（105 频道 3731 节目） |
| 保活 | crontab `0 */6 * * * python3 -m ctc_iptv keepalive --once ...` |
| 开机 | `/etc/rc.local` 延迟 120 秒执行一次 |
| msd_lite | `http://192.168.199.1:7088/udp/<组播>` |
| 备选 | `scripts/reauth.sh`（纯 shell，只需 curl+openssl，也验证过可用） |

验收脚本：`scripts/verify.sh`（m3u/分组/HTTP/出流/EPG 一次查完）

## 实测数据（2026-12-09）

- 频道 177 个，**全部组播**（igmp://239.252.x.x:5140）
- 支持时移 161 个（`TimeShiftLength=3600`，**只有 1 小时，没有 7 天回看**）
- EPG 105 个频道有数据，3731 条节目
- 出流抽查 3 个频道各 400KB，HTTP 200
- 账号并发上限 4 路（之前实测）

## 回放的现实

- 代码支持 `/PLTV/ → /TVOD/ + playseek + servicetype=3 + timezone=UTC`
- 但**这个账号只有 1 小时时移**，节目单里 `isBack` 全是 0
- 真正的 7 天回看要运营商开通 TVOD 业务
- `ctc-iptv catchup --channel X --minutes 30` 会告诉你可回看窗口

## 和另一个项目的关系

`2026-12-01-XG-040G-MF刷机` 是刷光猫 + IPTV 接入的主项目，
IPTV 的认证/频道部分已经独立成这个仓库，主项目中只保留部署记录和 N1 播放配置。

## 推送方式

```powershell
$git='D:\Documents\toolchain\git\cmd\git.exe'
$t=(Get-Content 'C:\Users\Administrator\.config\github\token' -Raw).Trim()
& $git -C <repo> push "https://kunxiang1:$t@github.com/kunxiang1/ctc-iptv.git" main
# token 只放在命令行，不要写进 remote URL（会落进 .git/config）
```

## 待办 / 可改进

- [ ] 回放：如果账号开通了 TVOD，补上 7 天回看的验证
- [ ] EPG：加速（现在串行拉 105 个频道，约 2 分钟；可并发）
- [ ] bash 版 m3u 没有分组（Python 版有），要不要补
- [ ] 多省份适配：`area_id`/`template`/`user_group_id` 是江西的值，
      其它省份要按抓包改；可以做成预设表

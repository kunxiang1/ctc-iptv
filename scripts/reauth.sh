#!/bin/sh
# ---------------------------------------------------------------------------
# ctc-iptv 轻量保活脚本（OpenWrt / BusyBox 可用，仅依赖 curl + openssl）
#
# 作用：定时重新认证，拿到最新的频道组播表，重新生成 m3u。
#
# 用法：
#   1. 复制 ctc-iptv.conf.example 为 /root/iptv/ctc-iptv.conf 并填好
#   2. chmod 755 reauth.sh
#   3. ./reauth.sh 手动跑一次
#   4. 加 crontab:  0 */6 * * * /root/iptv/reauth.sh --quiet
#
# 参数：--quiet 静默（只写日志）
# ---------------------------------------------------------------------------

set -u

CONF="${CTC_CONF:-/root/iptv/ctc-iptv.conf}"
QUIET=0
[ "${1:-}" = "--quiet" ] && QUIET=1

if [ ! -f "$CONF" ]; then
	echo "找不到配置 $CONF" >&2
	exit 1
fi
# shellcheck disable=SC1090
. "$CONF"

: "${CTC_USER_ID:?配置缺少 CTC_USER_ID}"
: "${CTC_PASSWORD:?配置缺少 CTC_PASSWORD}"
: "${CTC_STBID:?配置缺少 CTC_STBID}"
: "${CTC_MAC:?配置缺少 CTC_MAC}"
: "${CTC_EPG_HOST:=115.153.227.232}"
: "${CTC_EPG_PORT:=8282}"
: "${CTC_AREA_ID:?配置缺少 CTC_AREA_ID}"
: "${CTC_USER_GROUP:=547}"
: "${CTC_TEMPLATE:=gd4kformal2}"
: "${CTC_STB_TYPE:=rzdITV}"
: "${CTC_STB_VER:=3.0.1.7}"
: "${CTC_INTERFACE:=}"
: "${CTC_OUT_DIR:=/root/iptv}"
: "${CTC_M3U:=/www/iptv.m3u}"
: "${CTC_LOG:=/var/log/ctc-iptv.log}"
: "${CTC_PROXY_BASE:=http://127.0.0.1:7088}"

UA="$CTC_STB_VER"
BASE="http://$CTC_EPG_HOST:$CTC_EPG_PORT"
CURL_IF=""
[ -n "$CTC_INTERFACE" ] && CURL_IF="--interface $CTC_INTERFACE"

log() {
	[ "$QUIET" = "1" ] && return
	echo "$(date '+%F %T') $*"
}

logf() {
	echo "$(date '+%F %T') $*" >>"$CTC_LOG"
}

mkdir -p "$CTC_OUT_DIR"

# ---------- 1. 本机 IP ----------
if [ -n "$CTC_INTERFACE" ]; then
	IP=$(ip addr show "$CTC_INTERFACE" 2>/dev/null \
		| grep 'inet ' | sed 's/.*inet \([0-9.]*\).*/\1/' | head -1)
else
	IP=$(ip route get 223.5.5.5 2>/dev/null \
		| sed 's/.*src \([0-9.]*\).*/\1/' | head -1)
fi
if [ -z "${IP:-}" ]; then
	logf "ERROR: 取不到本机 IP（接口=${CTC_INTERFACE:-默认}）"
	log "❌ 取不到本机 IP"
	exit 2
fi
log "IP = $IP"

# 确保到 EPG 的路由（IPTV 专网常见）
[ -n "$CTC_INTERFACE" ] && ip route add "$CTC_EPG_HOST"/32 dev "$CTC_INTERFACE" 2>/dev/null

# ---------- 2. 生成 3DES key 的 hex ----------
# key = password + '0' * (24 - len(password))
# 用 hexdump 把 ASCII 转 hex，再补 '0'(0x30)
KEY_HEX=$(printf '%s' "$CTC_PASSWORD" | hexdump -v -e '1/1 "%02x"')
PADLEN=$((24 - ${#CTC_PASSWORD}))
i=0
while [ $i -lt $PADLEN ]; do
	KEY_HEX="${KEY_HEX}30"
	i=$((i + 1))
done

# ---------- 3. 拿 EncryToken ----------
PAGE=$(curl -s $CURL_IF --max-time 30 \
	-A "$UA" \
	-H "Content-Type: application/x-www-form-urlencoded" \
	-H "Referer: $BASE/EPG/jsp/AuthenticationURL?UserID=$CTC_USER_ID&Action=Login" \
	--data-binary "UserID=$CTC_USER_ID&VIP=" \
	"$BASE/EPG/jsp/authLoginHWCTC.jsp" 2>/dev/null)

TOKEN=$(echo "$PAGE" | grep -o 'EncryptToken = "[^"]*"' | head -1 | cut -d'"' -f2)
if [ -z "$TOKEN" ]; then
	logf "ERROR: 拿不到 EncryToken（页面 $(echo "$PAGE" | wc -c) 字节）"
	log "❌ 拿不到 EncryToken"
	exit 3
fi
log "EncryToken = $TOKEN"

# ---------- 4. 生成 Authenticator ----------
# 4 位随机（BusyBox 没有 date +%N，用进程号/秒/分混合）
RAND=$((( $$ * 137 + $(date +%S) * 31 + $(date +%M) * 7 ) % 9000 + 1000))
PLAIN="${RAND}\$${TOKEN}\$${CTC_USER_ID}\$${CTC_STBID}\$${IP}\$${CTC_MAC}\$other\$CTC"

AUTH=$(printf '%s' "$PLAIN" \
	| openssl enc -des-ede3-ecb -K "$KEY_HEX" -nosalt 2>/dev/null \
	| hexdump -v -e '1/1 "%02X"')

if [ -z "$AUTH" ]; then
	logf "ERROR: 3DES 失败（检查 openssl 是否支持 des-ede3-ecb）"
	log "❌ 3DES 失败"
	exit 4
fi
log "auth = $(echo "$AUTH" | cut -c1-32)..."

# ---------- 5. 认证 ----------
BODY="UserID=${CTC_USER_ID}&Lang=&SupportHD=1&NetUserID=&Authenticator=${AUTH}"
BODY="${BODY}&STBType=${CTC_STB_TYPE}&STBVersion=${CTC_STB_VER}&conntype=dhcp"
BODY="${BODY}&STBID=${CTC_STBID}&templateName=${CTC_TEMPLATE}&areaId=${CTC_AREA_ID}"
BODY="${BODY}&userToken=${TOKEN}&userGroupId=${CTC_USER_GROUP}&productPackageId="
BODY="${BODY}&mac=${CTC_MAC}&UserField=&SoftwareVersion=${CTC_STB_VER}"
BODY="${BODY}&IsSmartStb=1&desktopId=&stbmaker=&XMPPCapability=&ChipID=&VIP="

RESP=$(curl -s -i $CURL_IF --max-time 30 \
	-A "$UA" \
	-H "Content-Type: application/x-www-form-urlencoded" \
	-H "Referer: $BASE/EPG/jsp/authLoginHWCTC.jsp" \
	--data-binary "$BODY" \
	"$BASE/EPG/jsp/ValidAuthenticationHWCTC.jsp" 2>/dev/null)

JSID=$(echo "$RESP" | grep -i 'Set-Cookie: JSESSIONID=' \
	| sed 's/.*JSESSIONID=\([A-Za-z0-9]*\).*/\1/' | head -1)
if [ -z "$JSID" ]; then
	ERR=$(echo "$RESP" | grep -o 'ERROR_ID=[0-9]*' | head -1)
	logf "ERROR: 认证失败 $ERR（检查 STBID/MAC/areaId 是否与账号匹配）"
	log "❌ 认证失败 $ERR"
	exit 5
fi
log "JSESSIONID = $JSID"

# ---------- 6. 拿频道表 ----------
curl -s $CURL_IF --max-time 60 \
	-A "$UA" \
	-H "Cookie: JSESSIONID=$JSID" \
	-H "Content-Type: application/x-www-form-urlencoded" \
	--data-binary "conntype=dhcp&UserToken=${TOKEN}&tempKey=&stbid=$(echo "$CTC_STBID" | tail -c 7)&SupportHD=1&UserID=${CTC_USER_ID}&Lang=1" \
	-o "$CTC_OUT_DIR/channels.raw.txt" \
	"$BASE/EPG/jsp/getchannellistHWCTC.jsp" 2>/dev/null

N=$(grep -o "CTCSetConfig('Channel'" "$CTC_OUT_DIR/channels.raw.txt" 2>/dev/null | wc -l)
IG=$(grep -o 'igmp://[0-9.]*:[0-9]*' "$CTC_OUT_DIR/channels.raw.txt" 2>/dev/null | wc -l)
log "频道 $N，组播 $IG"

if [ "$N" -lt 10 ]; then
	logf "ERROR: 频道表异常 (N=$N IG=$IG)"
	log "❌ 频道表异常"
	exit 6
fi

# ---------- 7. 保存会话 ----------
printf '%s=%s; JSESSIONID=%s; APP_ONELINE_STATUS=1' \
	"$CTC_USER_ID" "$(date +%F)" "$JSID" >"$CTC_OUT_DIR/.cookie"
echo "$TOKEN" >"$CTC_OUT_DIR/.usertoken"
chmod 600 "$CTC_OUT_DIR/.cookie" "$CTC_OUT_DIR/.usertoken" 2>/dev/null

# ---------- 8. 生成 m3u ----------
M3U_TMP="$CTC_OUT_DIR/iptv.m3u.tmp"
{
	echo '#EXTM3U'
	# 解出每个频道的 名称 + 组播地址
	sed "s/CTCSetConfig('Channel','/\n@@CH@@/g" "$CTC_OUT_DIR/channels.raw.txt" \
	| grep '^@@CH@@' \
	| awk -F'@@CH@@' '{
		s = $2
		name = ""
		addr = ""
		# 取出 ChannelName="..."
		if (match(s, /ChannelName="[^"]*"/)) {
			name = substr(s, RSTART + 13, RLENGTH - 14)
		}
		# 取出组播地址
		if (match(s, /igmp:\/\/[0-9.]+:[0-9]+/)) {
			addr = substr(s, RSTART + 7, RLENGTH - 7)
		} else {
			next
		}
		printf "#EXTINF:-1 tvg-name=\"%s\",%s\nhttp://%s/udp/%s\n", name, name, "'"${CTC_PROXY_BASE#http://}"'", addr
	}'
} >"$M3U_TMP" 2>/dev/null

LINES=$(grep -c '#EXTINF' "$M3U_TMP" 2>/dev/null || echo 0)
if [ "$LINES" -gt 10 ]; then
	mv -f "$M3U_TMP" "$CTC_M3U"
	logf "OK: 频道=$N 组播=$IG m3u=$LINES JSESSIONID=$JSID"
	log "✅ 完成：$N 频道，m3u $LINES 条"
	exit 0
fi

rm -f "$M3U_TMP"
logf "ERROR: m3u 只生成 $LINES 条，保留旧文件"
log "❌ m3u 生成失败"
exit 7

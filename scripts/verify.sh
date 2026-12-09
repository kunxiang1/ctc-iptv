#!/bin/sh
# 最终验收
echo "=== 1. m3u 内容 ==="
wc -c /www/iptv.m3u
grep -c EXTINF /www/iptv.m3u
echo "--- 前 2 条 ---"
head -2 /www/iptv.m3u | cut -c1-160
echo "--- 分组统计 ---"
grep -o 'group-title="[^"]*"' /www/iptv.m3u | sort | uniq -c
echo "--- catchup 条数 ---"
grep -c 'catchup="append"' /www/iptv.m3u

echo
echo "=== 2. HTTP 可访问 ==="
curl -s -o /dev/null -w 'HTTP %{http_code}  %{size_download} bytes' http://192.168.199.1/iptv.m3u
echo

echo
echo "=== 3. 出流抽查 ==="
for ch in 239.252.219.200:5140 239.252.220.183:5140 239.252.220.212:5140; do
	printf '%s -> ' "$ch"
	curl -s -o /dev/null -w '%{http_code} %{size_download}\n' --max-time 6 --max-filesize 400000 \
		"http://192.168.199.1:7088/udp/$ch"
done

echo
echo "=== 4. EPG 链接 ==="
ls -la /root/ctc-iptv/epg.xml 2>/dev/null | head -1
[ -f /www/epg.xml ] && echo "/www/epg.xml 存在" || echo "/www/epg.xml 不存在（可选）"

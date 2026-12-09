# ctc-iptv —— 中国电信 IPTV 工具箱
#
# 用法：
#   docker build -t ctc-iptv .
#   docker run --rm -v $PWD:/data ctc-iptv auth
#
# 注意：认证请求需要从能访问 IPTV 专网的网络发出。
#       如果你的 IPTV 是独立 PPPoE 会话，容器要能拿到那条会话的出口
#       （host 网络模式 + 在宿主机上先拨号），或者干脆跑在路由器上。

FROM python:3.12-alpine

LABEL org.opencontainers.image.title="ctc-iptv"
LABEL org.opencontainers.image.description="中国电信 IPTV 认证 / 频道 / EPG / 回放工具"
LABEL org.opencontainers.image.source="https://github.com/kunxiang1/ctc-iptv"
LABEL org.opencontainers.image.licenses="MIT"

WORKDIR /app

# 零第三方依赖，直接复制即可
COPY ctc_iptv/ ./ctc_iptv/
COPY pyproject.toml README.md LICENSE ./
COPY config.example.toml ./
COPY scripts/ ./scripts/

# 装成命令行工具
RUN pip install --no-cache-dir --no-deps . && \
    chmod +x scripts/*.sh

# 挂载点：放 config.toml，产物也写这里
VOLUME ["/data"]
WORKDIR /data

ENTRYPOINT ["ctc-iptv"]
CMD ["--help"]

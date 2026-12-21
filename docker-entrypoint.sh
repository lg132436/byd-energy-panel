#!/bin/sh
# 容器入口：自动对齐文件属主后降权运行。
#
# 为什么需要这个脚本：
#   容器内应用不该以 root 常驻，但宿主机上的挂载目录属主是「登录 NAS 的那个用户」
#   （群晖家目录默认 711、属主形如 1026:100），与镜像内的固定 uid 对不上，
#   直接以固定 uid 运行会 Permission denied。
#
# 做法：
#   1. 以 root 启动（镜像不再写死 USER）
#   2. 自动探测照片目录的属主，或读环境变量 PUID/PGID
#   3. 把 /data 改成该属主（只动容器自己的数据目录）
#   4. 降权到该 uid:gid 运行应用
#
# 结果：宿主机上不需要任何 chown / chmod 操作。
set -e

if [ "$(id -u)" = "0" ]; then
    PUID="${PUID:-}"
    PGID="${PGID:-}"

    # 未显式指定时，从已挂载的照片目录自动探测属主
    if [ -z "$PUID" ] || [ -z "$PGID" ]; then
        for d in /photos/charge /photos/monthly /photos/fuel; do
            if [ -d "$d" ]; then
                _u=$(stat -c %u "$d" 2>/dev/null || true)
                _g=$(stat -c %g "$d" 2>/dev/null || true)
                if [ -n "$_u" ] && [ "$_u" != "0" ]; then
                    PUID="$_u"
                    PGID="$_g"
                    break
                fi
            fi
        done
    fi

    PUID="${PUID:-1000}"
    PGID="${PGID:-1000}"

    # 数据目录归运行用户所有；只处理 /data，不碰用户的照片目录
    mkdir -p /data/backups /data/logs /data/uploads
    chown -R "$PUID:$PGID" /data 2>/dev/null || true

    echo "[entrypoint] 运行身份 uid=$PUID gid=$PGID"

    if command -v setpriv >/dev/null 2>&1; then
        exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$@"
    elif command -v su-exec >/dev/null 2>&1; then
        exec su-exec "$PUID:$PGID" "$@"
    else
        # 兜底：没有降权工具时保持 root 运行（功能可用，权限最宽）
        echo "[entrypoint] 警告：无 setpriv/su-exec，将以 root 运行" >&2
        exec "$@"
    fi
fi

exec "$@"

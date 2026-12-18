#!/system/bin/sh
# post-fs-data.sh — 只准备目录，启动放到 service 阶段。
MODDIR=${0%/*}
mkdir -p "$MODDIR/core/config" "$MODDIR/core/state" "$MODDIR/core/log" 2>/dev/null

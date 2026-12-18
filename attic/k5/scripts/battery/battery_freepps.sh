#!/system/bin/sh

MODDIR=$(cd "$(dirname "$0")/../.." 2>/dev/null && pwd) || exit 1
MODPATH="$MODDIR"
export MODDIR MODPATH
. "$MODDIR/lib/battery.sh" || exit 1

REASON="当前底层尚未适配公版 PPS，能力暂不可用"
case "${1:-}" in
    status)
        printf 'available=0\nreason=%s\n' "$REASON"
        ;;
    on)
        printf '%s\n' "$REASON" >&2
        exit 1
        ;;
    boot|ensure)
        log "freepps: unavailable, skipped binary startup"
        exit 0
        ;;
    off|restore)
        bt_restore_freepps || { echo "公版 PPS 已有快照恢复失败" >&2; exit 1; }
        if [ "$1" = "off" ]; then
            cfg_set freepps 0 || { echo "保存公版 PPS 关闭状态失败" >&2; exit 1; }
        fi
        echo "公版 PPS 已停用；仅恢复本模块已记录的节点快照"
        ;;
    *)
        echo "用法: battery_freepps.sh status|on|off|boot|ensure|restore" >&2
        exit 2
        ;;
esac

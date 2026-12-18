#!/system/bin/sh

SELF_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd) || exit 1
MODDIR="$SELF_DIR"
MODE="${1:-}"
case "$MODE" in ''|restore) ;; *) echo "用法: stop.sh [restore]" >&2; exit 2 ;; esac
mkdir -p "$MODDIR/state" "$MODDIR/config" || exit 1
: > "$MODDIR/stop" || { echo "无法创建 工具箱 停止标记" >&2; exit 1; }

is_k5_pid() {
    pid="$1"
    case "$pid" in ''|*[!0-9]*) return 1 ;; esac
    if [ ! -r "/proc/$pid/cmdline" ]; then
        [ -d "/proc/$pid" ] && return 2
        return 1
    fi
    if ! args=$(tr '\000' '\n' < "/proc/$pid/cmdline" 2>/dev/null); then
        [ -d "/proc/$pid" ] && return 2
        return 1
    fi
    executable=$(printf '%s\n' "$args" | sed -n '1p')
    script=$(printf '%s\n' "$args" | sed -n '2p')
    case "$executable" in
        sh|*/sh)
            case "$script" in "$MODDIR/service.sh"|"$MODDIR/scripts/thermal_core.sh"|"$MODDIR/scripts/charge_power.sh"|"$MODDIR/scripts/battery/"*.sh) return 0 ;; esac
            ;;
        inotifyd|*/inotifyd)
            [ "$script" = "$MODDIR/scripts/battery/battery_fv_handler.sh" ] && return 0
            ;;
        "$MODDIR/bin/freepps") return 0 ;;
    esac
    return 1
}

stop_pid() {
    pid="$1"
    is_k5_pid "$pid"
    identity_rc=$?
    [ "$identity_rc" = "1" ] && return 0
    [ "$identity_rc" = "0" ] || return 1
    kill "$pid" 2>/dev/null || return 1
    n=0
    while [ "$n" -lt 5 ]; do
        is_k5_pid "$pid"
        identity_rc=$?
        [ "$identity_rc" = "1" ] && return 0
        [ "$identity_rc" = "0" ] || return 1
        sleep 1
        n=$((n + 1))
    done
    is_k5_pid "$pid" || { [ "$?" = "1" ] && return 0; return 1; }
    kill -9 "$pid" 2>/dev/null || return 1
    sleep 1
    is_k5_pid "$pid"
    [ "$?" = "1" ]
}

failed=0
seen=0
for proc in /proc/[0-9]*; do
    pid=${proc#/proc/}
    [ "$pid" = "$$" ] && continue
    if is_k5_pid "$pid"; then
        case "$script" in
            "$MODDIR/service.sh"|"$MODDIR/scripts/thermal_core.sh"|"$MODDIR/scripts/charge_power.sh"|"$MODDIR/scripts/battery/battery_watchdog.sh"|"$MODDIR/scripts/battery/battery_cloud.sh")
                stop_pid "$pid" || { echo "停止 工具箱 重拉入口失败: $pid" >&2; failed=1; }
                ;;
        esac
    else
        [ "$?" = "2" ] && { echo "无法读取仍存活进程身份: $pid" >&2; failed=1; }
    fi
done
for proc in /proc/[0-9]*; do
    [ -d "$proc" ] || continue
    pid=${proc#/proc/}
    [ "$pid" = "$$" ] && continue
    seen=1
    if is_k5_pid "$pid"; then
        stop_pid "$pid" || { echo "停止 工具箱 进程失败: $pid" >&2; failed=1; }
    else
        [ "$?" = "2" ] && { echo "无法读取仍存活进程身份: $pid" >&2; failed=1; }
    fi
done
for proc in /proc/[0-9]*; do
    pid=${proc#/proc/}
    [ "$pid" = "$$" ] && continue
    if is_k5_pid "$pid"; then
        echo "工具箱 进程仍存活: $pid" >&2
        failed=1
    else
        [ "$?" = "2" ] && { echo "无法确认存活进程身份: $pid" >&2; failed=1; }
    fi
done
[ "$seen" -eq 1 ] || { echo "无法枚举进程，拒绝报告停止成功" >&2; exit 1; }
if [ "$failed" -ne 0 ]; then
    echo "仍有 工具箱 进程未确认停止；拒绝报告成功" >&2
    exit 1
fi

rm -f "$MODDIR/config/core.pid" "$MODDIR/config/.heartbeat" "$MODDIR/config/service.pid" "$MODDIR/config/.service_lock/pid"
rmdir "$MODDIR/config/.service_lock" 2>/dev/null
if [ "$MODE" = "restore" ]; then
    restore_failed=0
    if [ -f "$MODDIR/scripts/thermal_core.sh" ]; then
        sh "$MODDIR/scripts/thermal_core.sh" "$MODDIR" restore || { echo "工具箱 温控恢复失败" >&2; restore_failed=1; }
    else
        echo "缺少 工具箱 温控恢复入口" >&2
        restore_failed=1
    fi
    MODPATH="$MODDIR"
    export MODDIR MODPATH
    . "$MODDIR/lib/battery.sh" || { echo "加载 工具箱 电池恢复逻辑失败" >&2; exit 1; }
    if [ -e "$MODDIR/state/direct_current_defaults" ]; then
        restore_current_limit || { echo "工具箱 电流限制恢复失败" >&2; restore_failed=1; }
    fi
    if [ -e "$MODDIR/state/direct_control_defaults" ]; then
        restore_control_limit || { echo "工具箱 控制限制恢复失败" >&2; restore_failed=1; }
    fi
    if [ "$(cat "$MODDIR/state/baa_mounted_by_k5" 2>/dev/null)" = "1" ]; then
        sh "$MODDIR/scripts/battery/battery_baa.sh" umount || { echo "工具箱 BAA 恢复失败" >&2; restore_failed=1; }
        [ ! -e "$MODDIR/state/baa_mounted_by_k5" ] || { echo "工具箱 BAA 恢复未清除接管标记" >&2; restore_failed=1; }
    fi
    bt_restore_fv || { echo "工具箱 FV 默认值恢复失败" >&2; restore_failed=1; }
    bt_restore_cycle || { echo "工具箱 循环计数恢复失败" >&2; restore_failed=1; }
    bt_restore_cloud || { echo "工具箱 云配置隔离文件恢复失败" >&2; restore_failed=1; }
    bt_restore_freepps || { echo "工具箱 FreePPS 已有快照恢复失败" >&2; restore_failed=1; }
    if [ "$(cat "$MODDIR/state/pss_disabled_by_module" 2>/dev/null)" = "1" ]; then
        if pm enable "$PSS" && [ "$(pss_state)" = "enabled" ]; then
            rm -f "$MODDIR/state/pss_disabled_by_module" || restore_failed=1
        else
            echo "恢复 工具箱 接管的 PSS 状态失败" >&2
            restore_failed=1
        fi
    fi
    [ "$restore_failed" = "0" ] || exit 1
fi
exit 0

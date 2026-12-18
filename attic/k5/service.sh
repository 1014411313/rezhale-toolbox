#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */*) MODDIR="${SELF%/*}" ;;
    *) MODDIR="." ;;
esac
[ -f "$MODDIR/lib/common.sh" ] || exit 1
. "$MODDIR/lib/common.sh"
[ -f "$MODDIR/lib/battery.sh" ] && . "$MODDIR/lib/battery.sh"

PARENT_MODDIR="${MODDIR%/core}"
CONFDIR="$MODDIR/config"
LOGDIR="$MODDIR/log"
SVC_LOG="$LOGDIR/service.log"
CORE_STDOUT="$LOGDIR/core.stdout"
CORE="$MODDIR/scripts/thermal_core.sh"
PIDFILE="$CONFDIR/core.pid"
HEARTBEAT="$CONFDIR/.heartbeat"
PROP="$MODDIR/module.prop"
SETTINGS_FILE="$CONFDIR/settings.json"
DEF_SETTINGS="$CONFDIR/default_settings.json"
[ -s "$DEF_SETTINGS" ] || DEF_SETTINGS="$MODDIR/assets/defaults/default_settings.json"

mkdir -p "$CONFDIR" "$LOGDIR" 2>/dev/null
[ -f "$MODDIR/stop" ] && exit 0
[ -f "$PARENT_MODDIR/disable" ] && exit 0
[ -f "$PARENT_MODDIR/remove" ] && exit 0
SERVICE_LOCK="$CONFDIR/.service_lock"
if ! mkdir "$SERVICE_LOCK" 2>/dev/null; then
    old_pid=$(cat "$SERVICE_LOCK/pid" 2>/dev/null)
    tc_uint "$old_pid" || exit 1
    kill -0 "$old_pid" 2>/dev/null && exit 0
    mkdir "$CONFDIR/.service_recovery" 2>/dev/null || exit 0
    old_pid=$(cat "$SERVICE_LOCK/pid" 2>/dev/null)
    if ! tc_uint "$old_pid" || kill -0 "$old_pid" 2>/dev/null; then
        rmdir "$CONFDIR/.service_recovery" 2>/dev/null
        exit 0
    fi
    if [ -L "$SERVICE_LOCK" ] || ! rm -f "$SERVICE_LOCK/pid" || ! rmdir "$SERVICE_LOCK"; then
        rmdir "$CONFDIR/.service_recovery" 2>/dev/null
        exit 1
    fi
    rmdir "$CONFDIR/.service_recovery" 2>/dev/null || exit 1
    mkdir "$SERVICE_LOCK" 2>/dev/null || exit 0
fi
printf '%s\n' "$$" > "$SERVICE_LOCK/pid" || { rmdir "$SERVICE_LOCK" 2>/dev/null; exit 1; }
tc_atomic_write "$CONFDIR/service.pid" "$$"
cleanup_service_lock() {
    rm -f "$CONFDIR/service.pid" "$SERVICE_LOCK/pid" 2>/dev/null
    rmdir "$SERVICE_LOCK" 2>/dev/null
}
trap cleanup_service_lock EXIT

slog() {
    tc_log "$SVC_LOG" "[SVC] $*"
}

set_desc() {
    tc_set_desc "$PROP" "$1"
}

proc_is_core() {
    local pid="$1"
    tc_uint "$pid" || return 1
    tc_proc_matches "$pid" "$CORE"
}

read_pid() {
    cat "$PIDFILE" 2>/dev/null
}

kill_core() {
    local pid="$1"
    tc_uint "$pid" || return 1
    kill "$pid" 2>/dev/null
    sleep 2
    if proc_is_core "$pid"; then
        kill -9 "$pid" 2>/dev/null
        sleep 1
    fi
    proc_is_core "$pid" && return 1
    return 0
}

rotate_stdout() {
    local sz
    [ -f "$CORE_STDOUT" ] || return 0
    sz=$(wc -c < "$CORE_STDOUT" 2>/dev/null || printf '0')
    if tc_uint "$sz" && [ "$sz" -gt 131072 ]; then
        tail -n 200 "$CORE_STDOUT" > "$CORE_STDOUT.tmp" 2>/dev/null && mv -f "$CORE_STDOUT.tmp" "$CORE_STDOUT" 2>/dev/null
    fi
}

start_core() {
    local pid
    pid=$(read_pid)
    if proc_is_core "$pid"; then
        return 0
    fi
    rm -f "$PIDFILE" 2>/dev/null
    rotate_stdout
    chmod 0755 "$CORE" 2>/dev/null
    nohup "$CORE" "$MODDIR" >> "$CORE_STDOUT" 2>&1 &
    pid=$!
    tc_atomic_write "$PIDFILE" "$pid"
    tc_atomic_write "$HEARTBEAT" "$(tc_now)"
    sleep 1
    if proc_is_core "$pid"; then
        slog "thermal_core 已启动 pid=$pid"
        return 0
    fi
    slog "thermal_core 启动失败 pid=$pid"
    set_desc "异常｜温控核心启动失败"
    return 1
}

i=0
while [ "$(getprop sys.boot_completed 2>/dev/null)" != "1" ]; do
    i=$((i + 1))
    [ "$i" -ge 30 ] && { slog "等待开机完成超时，提前启动核心"; break; }
    sleep 1
done
slog "service 启动（等待 ${i}s）"
if [ -f "$MODDIR/stop" ] || [ -f "$PARENT_MODDIR/disable" ] || [ -f "$PARENT_MODDIR/remove" ]; then
    exit 0
fi

if [ ! -s "$SETTINGS_FILE" ]; then
    if [ -s "$DEF_SETTINGS" ]; then
        cp -f "$DEF_SETTINGS" "$CONFDIR/.settings.new" 2>/dev/null
        mv -f "$CONFDIR/.settings.new" "$SETTINGS_FILE" 2>/dev/null
        slog "已生成默认配置 settings.json"
    fi
else
    if ! tc_settings_valid "$SETTINGS_FILE"; then
        slog "配置损坏，保留原文件并拒绝启动"
        set_desc "异常｜工具箱配置无效"
        exit 1
    fi
fi

[ -s "$CONFDIR/current_mode" ] || tc_atomic_write "$CONFDIR/current_mode" "default"
rm -f "$CONFDIR/bypass_current" 2>/dev/null
if [ -f "$CONFDIR/mtk_fix" ]; then
    rm -f "$CONFDIR/bypass_active" "$CONFDIR/bypass_allow" "$CONFDIR/bypass_trigger" 2>/dev/null
fi

chmod 0755 "$CORE" 2>/dev/null
set_desc "初始化中｜正在探测温控环境"
start_core
( bt_service_start >> "$LOGDIR/battery-init.log" 2>&1 & )

while true; do
    sleep 30
    if [ -f "$MODDIR/stop" ] || [ -f "$PARENT_MODDIR/disable" ] || [ -f "$PARENT_MODDIR/remove" ]; then
        [ -f "$MODDIR/stop" ] || sh "$MODDIR/stop.sh" restore >> "$LOGDIR/service.log" 2>&1
        exit 0
    fi

    if [ -f "$MODDIR/disable" ]; then
        pid=$(read_pid)
        if ! proc_is_core "$pid"; then
            set_desc "已禁用｜模块已被 Magisk 停用"
        fi
        continue
    fi

    pid=$(read_pid)
    if ! proc_is_core "$pid"; then
        slog "核心进程未运行，准备重启"
        set_desc "重连中｜正在拉起温控核心"
        start_core
        continue
    fi

    hb=$(cat "$HEARTBEAT" 2>/dev/null)
    hb=$(tc_int "$hb" 0)
    now=$(tc_now)
    now=$(tc_int "$now" 0)
    if [ "$hb" -gt 0 ] && [ $((now - hb)) -gt 180 ]; then
        sleep 6
        hb=$(cat "$HEARTBEAT" 2>/dev/null)
        hb=$(tc_int "$hb" 0)
        now=$(tc_now)
        now=$(tc_int "$now" 0)
        if [ "$hb" -gt 0 ] && [ $((now - hb)) -gt 180 ]; then
            slog "核心心跳超时 $((now - hb))s，准备重启"
            set_desc "重连中｜正在重启温控核心"
            if kill_core "$pid"; then
                rm -f "$PIDFILE" 2>/dev/null
                start_core
            else
                slog "核心进程无法终止，跳过本轮重启"
            fi
        fi
    fi
done

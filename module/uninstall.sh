#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */*) MODDIR="${SELF%/*}" ;;
    *) MODDIR="." ;;
esac
case "$MODDIR" in
    /data/adb/modules/rezhaletoolbox|/data/adb/modules_update/rezhaletoolbox) ;;
    *) printf '拒绝卸载非热炸了工具箱模块路径：%s\n' "$MODDIR" >&2; exit 1 ;;
esac
[ -f "$MODDIR/lib/common.sh" ] || exit 1
. "$MODDIR/lib/common.sh"
[ -f "$MODDIR/lib/battery.sh" ] && . "$MODDIR/lib/battery.sh"

CONFDIR="$MODDIR/config"
LOGDIR="$MODDIR/log"
SVC_LOG="$LOGDIR/service.log"
CORE_LOG="$LOGDIR/core.log"
PIDFILE="$CONFDIR/core.pid"

say() { printf '%s\n' "$*"; }
log() { say "$*"; }

say "===== 开始卸载热炸了工具箱 ====="
say "模块目录：$MODDIR"
say " "

STOPPED=0

stop_path() {
    local pat="$1" sig="${2:-TERM}" d pid
    for d in /proc/[0-9]*; do
        pid=${d#/proc/}
        [ "$pid" = "$$" ] && continue
        [ "$pid" = "$PPID" ] && continue
        tc_proc_matches "$pid" "$pat" || continue
        kill -"$sig" "$pid" 2>/dev/null && STOPPED=1
    done
}

proc_alive() {
    local pat="$1" d pid
    for d in /proc/[0-9]*; do
        pid=${d#/proc/}
        [ "$pid" = "$$" ] && continue
        [ "$pid" = "$PPID" ] && continue
        tc_proc_matches "$pid" "$pat" && return 0
    done
    return 1
}

P=$(cat "$PIDFILE" 2>/dev/null)
if tc_uint "$P" && tc_proc_matches "$P" "$MODDIR/scripts/thermal_core.sh"; then
    kill "$P" 2>/dev/null && { say "- 已停止核心进程 pid=$P"; STOPPED=1; }
fi

stop_path "$MODDIR/service.sh" TERM
stop_path "$MODDIR/scripts/thermal_core.sh" TERM
sleep 1
if proc_alive "$MODDIR/service.sh" || proc_alive "$MODDIR/scripts/thermal_core.sh"; then
    stop_path "$MODDIR/service.sh" KILL
    stop_path "$MODDIR/scripts/thermal_core.sh" KILL
    sleep 1
fi
if proc_alive "$MODDIR/service.sh" || proc_alive "$MODDIR/scripts/thermal_core.sh"; then
    say "[!] 温控进程未能完全停止，请重启设备"
else
    [ "$STOPPED" = "1" ] && say "- 温控核心与服务已停止" || say "- 未发现运行中的核心进程"
fi
say " "

if command -v bt_uninstall >/dev/null 2>&1; then
    say "- 正在还原电池解容接管项…"
    if bt_uninstall; then
        :
    else
        BT_UNINSTALL_STATUS=$?
        say "[!] PPS 恢复失败（返回码：$BT_UNINSTALL_STATUS），卸载已停止；未继续执行充电关闭或模块清理"
        exit "$BT_UNINSTALL_STATUS"
    fi
fi
say " "

if [ -f "$MODDIR/scripts/charge_power.sh" ]; then
    sh "$MODDIR/scripts/charge_power.sh" off >/dev/null 2>&1
    say "- 已恢复充电控制节点"
fi

FPS_RESTORED=0
for pair in "peak_refresh_rate:rt_fps_peak_orig" "min_refresh_rate:rt_fps_min_orig"; do
    key=${pair%%:*}
    file=${pair#*:}
    [ -f "$CONFDIR/$file" ] || continue
    v=$(cat "$CONFDIR/$file" 2>/dev/null)
    case "$v" in
        ''|null|*[!0-9.]*) settings delete system "$key" 2>/dev/null ;;
        *) settings put system "$key" "$v" 2>/dev/null ;;
    esac
    rm -f "$CONFDIR/$file" 2>/dev/null
    FPS_RESTORED=1
done
[ "$FPS_RESTORED" = "1" ] && say "- 已恢复刷新率原设置"
rm -f "$CONFDIR/.fps_applied" 2>/dev/null
say " "

say "- 未清理无本模块所有权记录的全局游戏三倍速属性"
say " "

THERMAL_PATH=""
[ -s "$CONFDIR/rt_thermal_path" ] && THERMAL_PATH=$(cat "$CONFDIR/rt_thermal_path" 2>/dev/null)
case "$THERMAL_PATH" in
    /data/vendor/thermal/config|/data/thermal/config|/data/vendor/thermal/thermal-config) ;;
    *) THERMAL_PATH="" ;;
esac
if [ -z "$THERMAL_PATH" ] || [ ! -d "$THERMAL_PATH" ]; then
    for c in /data/vendor/thermal/config /data/thermal/config /data/vendor/thermal/thermal-config; do
        [ -d "$c" ] && { THERMAL_PATH="$c"; break; }
    done
fi

BK_MOD="$MODDIR/backup/thermal-config"
BK_MIR="/data/adb/rezhaletoolbox_backup/thermal-config"

BK=""
tc_backup_valid "$BK_MOD" && BK="$BK_MOD"
[ -z "$BK" ] && tc_backup_valid "$BK_MIR" && BK="$BK_MIR"

if [ -n "$THERMAL_PATH" ]; then
    say "- 温控目录：$THERMAL_PATH"
    ctx=$(tc_context_of "$THERMAL_PATH")
    chattr -R -i -a "$THERMAL_PATH" 2>/dev/null
    case "$THERMAL_PATH" in
        */config|*/thermal-config)
            rm -rf "$THERMAL_PATH"/* 2>/dev/null
            rm -f "$THERMAL_PATH"/.[!.]* 2>/dev/null
            ;;
        *)
            say "! 温控目录层级异常，跳过清理：$THERMAL_PATH"
            ;;
    esac
    if [ -n "$BK" ]; then
        tc_copy_tree "$BK" "$THERMAL_PATH"
        rm -f "$THERMAL_PATH/.done" 2>/dev/null
        say "[OK] 已还原原厂温控配置（来自 $BK）"
    else
        say "[!] 无原厂备份，已清空覆盖文件，交由守护进程重建默认配置"
    fi
    chown -R root:system "$THERMAL_PATH" 2>/dev/null
    chmod -R 0771 "$THERMAL_PATH" 2>/dev/null
    if [ -n "$ctx" ]; then
        tc_apply_context "$THERMAL_PATH" "$ctx"
    else
        chcon -R u:object_r:thermal_data_file:s0 "$THERMAL_PATH" 2>/dev/null
    fi
else
    say "[!] 未找到温控目录，跳过还原"
fi

DAEMON=""
for d in mi_thermald thermal-engine thermald thermal-manager; do
    if [ -x "/system/bin/$d" ] || [ -x "/vendor/bin/$d" ] || [ -x "/system/vendor/bin/$d" ]; then
        DAEMON="$d"
        break
    fi
done
if [ -n "$DAEMON" ]; then
    if command -v stop >/dev/null 2>&1; then stop "$DAEMON" 2>/dev/null; else setprop ctl.stop "$DAEMON" 2>/dev/null; fi
    sleep 1
    if command -v start >/dev/null 2>&1; then start "$DAEMON" 2>/dev/null; else setprop ctl.start "$DAEMON" 2>/dev/null; fi
    say "[OK] 已重启温控守护进程：$DAEMON"
fi
say " "

ORIG=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
NODE=$(cat "$CONFDIR/rt_charge_node" 2>/dev/null)
case "$NODE" in
    /sys/*) ;;
    *) NODE="" ;;
esac
if [ ! -f "$MODDIR/scripts/charge_power.sh" ]; then
    if [ -z "$NODE" ]; then
        for n in /sys/class/power_supply/battery/constant_charge_current_max \
                 /sys/class/power_supply/battery/constant_charge_current \
                 /sys/class/power_supply/battery/current_max; do
            [ -f "$n" ] && { NODE="$n"; break; }
        done
    fi
    case "$ORIG" in
        ''|*[!0-9]*) say "- 无充电电流原值记录，跳过回写" ;;
        *)
            if [ -n "$NODE" ] && [ -f "$NODE" ]; then
                chmod 0644 "$NODE" 2>/dev/null
                if printf '%s' "$ORIG" > "$NODE" 2>/dev/null; then
                    say "[OK] 已还原充电电流原值 $ORIG（$NODE）"
                else
                    say "[!] 回写充电电流失败：$NODE"
                fi
            else
                say "[!] 找不到充电电流节点，跳过回写"
            fi
            ;;
    esac
fi
say " "

APP_PKG="com.rezhale.toolbox"
if command -v pm >/dev/null 2>&1 && pm list packages 2>/dev/null | grep -qxF "package:$APP_PKG"; then
    if pm uninstall --user 0 "$APP_PKG" >/dev/null 2>&1; then
        say "[OK] 已卸载控制台 APK（$APP_PKG）"
    elif pm uninstall "$APP_PKG" >/dev/null 2>&1; then
        say "[OK] 已卸载控制台 APK（$APP_PKG，全局）"
    else
        say "[!] 控制台 APK 卸载失败，请手动卸载 $APP_PKG"
    fi
else
    say "- 未安装 $APP_PKG，跳过"
fi
say " "
rm -rf /data/adb/rezhaletoolbox_backup 2>/dev/null && say "- 已清理镜像备份 /data/adb/rezhaletoolbox_backup"
rm -rf /data/local/tmp/rezhaletoolbox_diag_* /data/local/tmp/rezhaletoolbox_diag.out /data/local/tmp/rezhaletoolbox_diag.code /data/local/tmp/rezhaletoolbox_diag.pid /data/local/tmp/rezhaletoolbox_diag.lock /data/local/tmp/rezhaletoolbox_dtbo_pad*.img 2>/dev/null
say "- 已清理本模块诊断临时项；其他模块、旧备份与共享日志保持原状"
say " "


rm -rf "$CONFDIR/.core_lock" 2>/dev/null
rm -f "$MODDIR/state/thermal_list" "$MODDIR/thermal_list" "$MODDIR/切换log.log" 2>/dev/null
say "- 已清理运行态残留文件"

case "$MODDIR" in
    /data/adb/modules/rezhaletoolbox)
        rm -rf /data/adb/modules_update/rezhaletoolbox 2>/dev/null
        find "$MODDIR" -mindepth 1 -maxdepth 1 ! -name 'uninstall.sh' -exec rm -rf {} + 2>/dev/null
        sync 2>/dev/null
        say "[OK] 已清理新模块目录内容：$MODDIR（目录由 Root 管理器移除）"
        ;;
    /data/adb/modules_update/rezhaletoolbox)
        find "$MODDIR" -mindepth 1 -maxdepth 1 ! -name 'uninstall.sh' -exec rm -rf {} + 2>/dev/null
        sync 2>/dev/null
        say "[OK] 已清理新模块更新目录内容：$MODDIR（目录由 Root 管理器移除）"
        ;;
esac

say " "
say "===== 卸载完成，重启后全部生效 ====="
exit 0

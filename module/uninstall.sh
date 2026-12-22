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

CONFIRMED_BY_UI="${REZHALE_UNINSTALL_CONFIRMED:-0}"

read_volkey() {
    local secs="${1:-15}" start now end ev
    command -v getevent >/dev/null 2>&1 || { printf 'noevent'; return 0; }
    start=$(date +%s)
    end=$((start + secs))
    while :; do
        ev=$(getevent -qlc 1 2>/dev/null) || ev=""
        case "$ev" in
            *KEY_VOLUMEUP*DOWN*) printf 'up'; return 0 ;;
            *KEY_VOLUMEDOWN*DOWN*) printf 'down'; return 0 ;;
        esac
        now=$(date +%s)
        [ "$now" -lt "$end" ] || break
        sleep 1
    done
    printf 'none'
}

say "===== 开始卸载热炸了工具箱 ====="
say "模块目录：$MODDIR"
say " "

STEP=0
STAGE="准备卸载"
stap() {
    STEP=$((STEP + 1))
    STAGE="$*"
    say "[$STEP/10] $*"
}
herrt() {
    local n=0 mark
    while kill -0 "$HERT_ROOT" 2>/dev/null; do
        sleep 2
        n=$((n + 2))
        case "$((n / 2 % 4))" in
            0) mark="|" ;;
            1) mark="/" ;;
            2) mark="-" ;;
            *) mark="\\" ;;
        esac
        printf '    %s 正在%s…（已用 %ss）\n' "$mark" "$STAGE" "$n"
    done
}
HERT_ROOT="$$"
herrt &
HERT_PID=$!
trap 'kill "$HERT_PID" 2>/dev/null' EXIT

stap "停止温控核心进程"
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
    say "[!] 温控进程未能完全停止，请重启设备；模块保留供后续重试"
    exit 1
else
    [ "$STOPPED" = "1" ] && say "- 温控核心与服务已停止" || say "- 未发现运行中的核心进程"
fi
say " "

stap "恢复电池解容接管项"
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

stap "恢复充电控制节点"
if [ -f "$MODDIR/scripts/charge_power.sh" ]; then
    if sh "$MODDIR/scripts/charge_power.sh" off >/dev/null 2>&1; then
        say "- 已恢复充电控制节点"
    else
        say "[!] 充电控制节点恢复失败，已停止模块清理"
        exit 1
    fi
fi

stap "恢复刷新率设置"
FPS_RESTORED=0
restore_fps_setting() {
    local key="$1" file="$2" value current
    [ -f "$CONFDIR/$file" ] || return 0
    command -v settings >/dev/null 2>&1 || return 1
    value=$(cat "$CONFDIR/$file" 2>/dev/null) || return 1
    case "$value" in
        null)
            settings delete system "$key" >/dev/null 2>&1 || return 1
            current=$(settings get system "$key" 2>/dev/null) || return 1
            case "$current" in
                ''|null) ;;
                *) return 1 ;;
            esac
            ;;
        ''|*[!0-9.]) return 1 ;;
        *)
            settings put system "$key" "$value" >/dev/null 2>&1 || return 1
            current=$(settings get system "$key" 2>/dev/null) || return 1
            [ "$current" = "$value" ] || return 1
            ;;
    esac
    rm -f "$CONFDIR/$file" 2>/dev/null || return 1
    return 0
}
for pair in "peak_refresh_rate:rt_fps_peak_orig" "min_refresh_rate:rt_fps_min_orig"; do
    key=${pair%%:*}
    file=${pair#*:}
    if [ -f "$CONFDIR/$file" ]; then
        if ! restore_fps_setting "$key" "$file"; then
            say "[!] 刷新率原设置恢复失败，已停止模块清理并保留快照：$file"
            exit 1
        fi
        FPS_RESTORED=1
    fi
done
[ "$FPS_RESTORED" = "1" ] && say "- 已恢复刷新率原设置"
rm -f "$CONFDIR/.fps_applied" 2>/dev/null || exit 1
say " "

say "- 未清理无本模块所有权记录的全局游戏三倍速属性"
say " "

stap "还原原厂温控配置"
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
    case "$THERMAL_PATH" in
        */config|*/thermal-config) ;;
        *)
            say "[!] 温控目录层级异常，已停止卸载并保留模块：$THERMAL_PATH"
            exit 1
            ;;
    esac
    if [ -z "$BK" ]; then
        say "[!] 未找到可验证的原厂温控备份"
        if [ "$CONFIRMED_BY_UI" != "1" ]; then
            say "  音量上键 (+) → 继续卸载（将清空当前温控覆盖文件，由系统守护重建默认配置）"
            say "  音量下键 (-) → 取消，保留模块和当前温控配置"
            say "  15 秒内没有音量键操作将默认取消"
            VK=$(read_volkey 15)
            case "$VK" in
                up) say "- 已选择继续卸载：将清空当前温控覆盖文件" ;;
                down) say "- 已取消卸载，模块和温控配置保持原状"; exit 3 ;;
                noevent) say "- 未检测到音量键事件接口，已取消卸载，模块和温控配置保持原状"; exit 3 ;;
                *) say "- 超时未收到音量键，已取消卸载，模块和温控配置保持原状"; exit 3 ;;
            esac
        else
            say "- 已在界面确认继续卸载：将清空当前温控覆盖文件"
        fi
        chattr -R -i -a "$THERMAL_PATH" 2>/dev/null
        rm -rf "$THERMAL_PATH"/* 2>/dev/null
        rm -f "$THERMAL_PATH"/.[!.]* 2>/dev/null
        ctx=$(tc_context_of "$THERMAL_PATH")
        chown -R root:system "$THERMAL_PATH" 2>/dev/null
        chmod -R 0771 "$THERMAL_PATH" 2>/dev/null
        if [ -n "$ctx" ]; then
            tc_apply_context "$THERMAL_PATH" "$ctx"
        else
            tc_apply_context "$THERMAL_PATH" u:object_r:thermal_data_file:s0
        fi
        say "[!] 无原厂备份，已清空覆盖文件，交由守护进程重建默认配置"
    else
        ctx=$(tc_context_of "$THERMAL_PATH")
        THERMAL_PARENT=${THERMAL_PATH%/*}
        THERMAL_NAME=${THERMAL_PATH##*/}
        RESTORE_STAGE="$THERMAL_PARENT/.${THERMAL_NAME}.rezhaletoolbox_restore_$$"
        RESTORE_OLD="$THERMAL_PARENT/.${THERMAL_NAME}.rezhaletoolbox_before_uninstall_$$"
        if [ -e "$RESTORE_STAGE" ] || [ -e "$RESTORE_OLD" ] || ! mkdir -m 0700 "$RESTORE_STAGE" 2>/dev/null; then
            say "[!] 无法建立温控恢复暂存目录，已停止卸载"
            exit 1
        fi
        if ! tc_copy_tree "$BK" "$RESTORE_STAGE" || ! tc_backup_valid "$RESTORE_STAGE"; then
            rm -rf "$RESTORE_STAGE" 2>/dev/null
            say "[!] 原厂温控备份暂存或校验失败，现有温控目录保持不变"
            exit 1
        fi
        chattr -R -i -a "$THERMAL_PATH" 2>/dev/null
        if ! mv "$THERMAL_PATH" "$RESTORE_OLD" 2>/dev/null; then
            rm -rf "$RESTORE_STAGE" 2>/dev/null
            say "[!] 无法暂存当前温控目录，已停止卸载"
            exit 1
        fi
        if ! mv "$RESTORE_STAGE" "$THERMAL_PATH" 2>/dev/null; then
            if ! mv "$RESTORE_OLD" "$THERMAL_PATH" 2>/dev/null; then
                say "[!] 切换原厂温控配置失败，当前目录保存在 $RESTORE_OLD；模块保留"
            else
                rm -rf "$RESTORE_STAGE" 2>/dev/null
                say "[!] 切换原厂温控配置失败，已恢复卸载前目录；模块保留"
            fi
            exit 1
        fi
        rm -f "$THERMAL_PATH/.done" 2>/dev/null
        if ! chown -R root:system "$THERMAL_PATH" 2>/dev/null ||
           ! chmod -R 0771 "$THERMAL_PATH" 2>/dev/null ||
           { [ -n "$ctx" ] && ! tc_apply_context "$THERMAL_PATH" "$ctx"; } ||
           { [ -z "$ctx" ] && ! tc_apply_context "$THERMAL_PATH" u:object_r:thermal_data_file:s0; }; then
            if rm -rf "$THERMAL_PATH" 2>/dev/null && mv "$RESTORE_OLD" "$THERMAL_PATH" 2>/dev/null; then
                say "[!] 原厂温控配置属性设置失败，已恢复卸载前目录；模块保留"
            else
                say "[!] 原厂温控配置属性设置失败，当前目录保存在 $THERMAL_PATH，旧目录在 $RESTORE_OLD；模块保留"
            fi
            exit 1
        fi
        rm -rf "$RESTORE_OLD" 2>/dev/null || {
            say "[!] 原厂温控配置已切换，但旧目录清理失败；模块保留供检查"
            exit 1
        }
        say "[OK] 已还原原厂温控配置（来自 $BK）"
    fi
else
    say "[!] 未找到温控目录，跳过还原"
fi

stap "重启温控守护进程"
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

stap "恢复充电电流记录"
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

stap "卸载旧签名控制台 APP"
APP_PKG="com.rezhale.toolbox"
if ! command -v pm >/dev/null 2>&1; then
    say "[!] 找不到 pm，无法确认或卸载控制台 APK；已停止模块清理"
    exit 1
fi
PACKAGE_LIST=$(pm list packages 2>/dev/null); PACKAGE_RC=$?
if [ "$PACKAGE_RC" -ne 0 ]; then
    say "[!] pm 查询已安装包失败（退出码 $PACKAGE_RC），已停止模块清理"
    exit "$PACKAGE_RC"
fi
if printf '%s\n' "$PACKAGE_LIST" | grep -qxF "package:$APP_PKG"; then
    if pm uninstall --user 0 "$APP_PKG" >/dev/null 2>&1; then
        say "[OK] 已卸载控制台 APK（$APP_PKG）"
    elif pm uninstall "$APP_PKG" >/dev/null 2>&1; then
        say "[OK] 已卸载控制台 APK（$APP_PKG，全局）"
    else
        say "[!] 控制台 APK 卸载失败，已停止模块清理；修复后可重试卸载：$APP_PKG"
        exit 1
    fi
else
    say "- 未安装 $APP_PKG，跳过"
fi
say " "
stap "清理模块诊断与运行残留"
rm -rf /data/adb/rezhaletoolbox_backup 2>/dev/null && say "- 已清理镜像备份 /data/adb/rezhaletoolbox_backup"
rm -rf /data/local/tmp/rezhaletoolbox_diag_* /data/local/tmp/rezhaletoolbox_diag.out /data/local/tmp/rezhaletoolbox_diag.code /data/local/tmp/rezhaletoolbox_diag.pid /data/local/tmp/rezhaletoolbox_diag.lock /data/local/tmp/rezhaletoolbox_dtbo_pad*.img 2>/dev/null
rm -f /sdcard/Download/rezhaletoolbox_diag_*.tar.gz 2>/dev/null
rm -rf /sdcard/Download/rezhaletoolbox_Log /sdcard/Download/rezhaletoolbox_battery_uninstall_* 2>/dev/null
say "- 已清理本模块诊断、日志与电池快照残留；共享 DTBO 备份保持原状"
say " "

rm -rf "$CONFDIR/.core_lock" 2>/dev/null
rm -f "$MODDIR/state/thermal_list" "$MODDIR/thermal_list" "$MODDIR/切换log.log" 2>/dev/null
say "- 已清理运行态残留文件"

stap "清理模块目录内容"
case "$MODDIR" in
    /data/adb/modules/rezhaletoolbox)
        rm -rf /data/adb/modules_update/rezhaletoolbox 2>/dev/null
        find "$MODDIR" -mindepth 1 -maxdepth 1 ! -name 'uninstall.sh' ! -name 'action.sh' -exec rm -rf {} + 2>/dev/null
        sync 2>/dev/null
        say "[OK] 已清理新模块目录内容：$MODDIR（目录由 Root 管理器移除）"
        ;;
    /data/adb/modules_update/rezhaletoolbox)
        find "$MODDIR" -mindepth 1 -maxdepth 1 ! -name 'uninstall.sh' ! -name 'action.sh' -exec rm -rf {} + 2>/dev/null
        sync 2>/dev/null
        say "[OK] 已清理新模块更新目录内容：$MODDIR（目录由 Root 管理器移除）"
        ;;
esac

say " "
say "===== 清理完成，等待 Root 管理器移除标记 ====="
exit 0

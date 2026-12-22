#!/system/bin/sh

SKIPUNZIP=0
SELF="$0"
case "$SELF" in
    */*) MODPATH="${MODPATH:-${SELF%/*}}" ;;
    *) MODPATH="${MODPATH:-.}" ;;
esac

command -v ui_print >/dev/null 2>&1 || ui_print() { printf '%s\n' "$*"; }
command -v abort >/dev/null 2>&1 || abort() { printf '%s\n' "$*"; exit 1; }
command -v set_perm >/dev/null 2>&1 || set_perm() { chown "$2:$3" "$1" 2>/dev/null; chmod "$4" "$1" 2>/dev/null; }
command -v set_perm_recursive >/dev/null 2>&1 || set_perm_recursive() {
    chown -R "$2:$3" "$1" 2>/dev/null
    find "$1" -type d -exec chmod "$4" {} + 2>/dev/null
    find "$1" -type f -exec chmod "$5" {} + 2>/dev/null
}

[ -f "$MODPATH/lib/common.sh" ] || abort "缺少 lib/common.sh，安装包不完整"
. "$MODPATH/lib/common.sh"

print() { ui_print "$@"; }
frame_mid() { print "------------------------------------------"; }

command -v clear >/dev/null 2>&1 && clear

frame_mid
print " - 热炸了工具箱 4.0.0"
frame_mid
print " - 刷入前请确认已备份重要数据"
print " - 若控制台签名冲突，将普通卸载旧 APP 并删除其应用数据后重装"

PLATFORM=$(getprop ro.board.platform 2>/dev/null)
[ -z "$PLATFORM" ] && PLATFORM=$(getprop ro.hardware 2>/dev/null)
IS_MTK=0
case "$PLATFORM" in
    mt*|MT*) IS_MTK=1 ;;
esac

read_volkey() {
    local out=""
    if command -v timeout >/dev/null 2>&1; then
        out=$(timeout 10 getevent -lc 400 2>/dev/null | grep -m1 -E 'KEY_VOLUMEUP|KEY_VOLUMEDOWN')
        [ -z "$out" ] && out=$(timeout 5 getevent -l 2>/dev/null | grep -m1 -E 'KEY_VOLUMEUP|KEY_VOLUMEDOWN')
    fi
    case "$out" in
        *KEY_VOLUMEUP*) printf 'up' ;;
        *KEY_VOLUMEDOWN*) printf 'down' ;;
        *) printf 'none' ;;
    esac
}

frame_mid
print " - 安装模式"
frame_mid
print " - [1] 标准版：完整温控、充电与旁路功能"
print " - [2] 天玑修复版：关闭充电电流与旁路调节"
frame_mid
print " - 音量上键 (+) → [1]   音量下键 (-) → [2]"
frame_mid

if [ "$IS_MTK" = "1" ]; then
    print " - 平台：$PLATFORM（联发科）"
    print " - 建议选择 [2]"
    frame_mid
    print " - 15 秒无操作，默认选择 [2]"
else
    print " - 平台：${PLATFORM:-未知}"
    frame_mid
    print " - 15 秒无操作，默认选择 [1]"
fi
frame_mid

if [ "$IS_MTK" = "1" ]; then INSTALL_MODE=2; else INSTALL_MODE=1; fi
command -v timeout >/dev/null 2>&1 || print " - 未检测到 timeout，使用默认安装模式"
VK=$(read_volkey)
case "$VK" in
    up) INSTALL_MODE=1 ;;
    down) INSTALL_MODE=2 ;;
esac

if [ "$INSTALL_MODE" = "2" ]; then
    print " - 已选择：[2] 天玑修复模式"
else
    print " - 已选择：[1] 标准模式"
fi
frame_mid

STEP=0
STAGE="准备刷入"
stap() {
    STEP=$((STEP + 1))
    STAGE="$*"
    print "[进度 $STEP] $*"
}
herrt() {
    local n=0 mark
    while kill -0 "$HERT_ROOT" 2>/dev/null; do
        sleep 2
        n=$((n + 2))
        case "$STAGE" in
            *等待音量键*) continue ;;
        esac
        case "$((n / 2 % 4))" in
            0) mark="|" ;;
            1) mark="/" ;;
            2) mark="-" ;;
            *) mark="\\" ;;
        esac
        print "    $mark 正在$STAGE…（已用 ${n}s）"
    done
}
HERT_ROOT="$$"
herrt &
HERT_PID=$!
trap 'kill "$HERT_PID" 2>/dev/null' EXIT

stop_mod_processes() {
    local d pid sig base
    for sig in TERM KILL; do
        for d in /proc/[0-9]*; do
            pid=${d#/proc/}
            [ "$pid" = "$$" ] && continue
            [ "$pid" = "$PPID" ] && continue
            for base in "$MODPATH" "/data/adb/modules/${MODPATH##*/}"; do
                [ -n "$base" ] || continue
                tc_proc_matches "$pid" "$base/scripts/thermal_core.sh" && kill -"$sig" "$pid" 2>/dev/null
                tc_proc_matches "$pid" "$base/service.sh" && kill -"$sig" "$pid" 2>/dev/null
            done
        done
        sleep 1
    done
}

k5_proc_matches() {
    local pid="$1" expected="$2" a0 a1 a2
    [ -r "/proc/$pid/cmdline" ] || return 1
    a0=$(tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null | sed -n '1p')
    a1=$(tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null | sed -n '2p')
    a2=$(tr '\0' '\n' < "/proc/$pid/cmdline" 2>/dev/null | sed -n '3p')
    [ -n "$a0" ] || return 1
    [ "$a0" = "$expected" ] && return 0
    case "$a0" in
        sh|*/sh|ash|*/ash|bash|*/bash|mksh|*/mksh)
            [ "$a1" = "$expected" ] && return 0
            ;;
        inotifyd|*/inotifyd)
            [ "$expected" = "/data/adb/modules/HyperOS_XJ/scripts/battery/battery_fv_handler.sh" ] || return 1
            [ "$a1" = "$expected" ] && [ -n "$a2" ] && return 0
            ;;
    esac
    return 1
}

stop_legacy_k5() {
    local old=/data/adb/modules/HyperOS_XJ d pid sig script
    [ "$old" != "$MODPATH" ] || return 0
    [ -f "$old/module.prop" ] || return 0
    grep -q '^id=HyperOS_XJ$' "$old/module.prop" 2>/dev/null || return 0
    grep -q '^version=K5$' "$old/module.prop" 2>/dev/null || return 0
    print " - 检测到 K5 原版，停止其充电守护并暂时禁用旧模块"
    for sig in TERM KILL; do
        for d in /proc/[0-9]*; do
            pid=${d#/proc/}
            [ "$pid" = "$$" ] && continue
            [ "$pid" = "$PPID" ] && continue
            for script in \
                "$old/scripts/thermal_core.sh" \
                "$old/service.sh" \
                "$old/scripts/charge_power.sh" \
                "$old/scripts/battery/battery_charge.sh" \
                "$old/scripts/battery/battery_watchdog.sh" \
                "$old/scripts/battery/battery_apl.sh" \
                "$old/scripts/battery/battery_cloud.sh" \
                "$old/scripts/battery/battery_cycle.sh" \
                "$old/scripts/battery/battery_fv.sh" \
                "$old/scripts/battery/battery_fv_handler.sh" \
                "$old/scripts/battery/battery_freepps.sh" \
                "$old/bin/freepps"; do
                k5_proc_matches "$pid" "$script" && kill -"$sig" "$pid" 2>/dev/null
            done
        done
        sleep 1
    done
    touch "$old/disable" 2>/dev/null
}

stap "停止旧模块与核心进程"
for _cfg in "$MODPATH/config" "/data/adb/modules/${MODPATH##*/}/config"; do
    OLD_PID=$(cat "$_cfg/core.pid" 2>/dev/null)
    _core_match="${_cfg%/config}/scripts/thermal_core.sh"
    if tc_uint "$OLD_PID" && tc_proc_matches "$OLD_PID" "$_core_match"; then
        kill "$OLD_PID" 2>/dev/null && print " - 已停止旧核心进程 ($OLD_PID)"
    fi
done
stop_mod_processes
stop_legacy_k5

stap "检测机型和 DTBO 支持情况"
BT_INSTALL="$MODPATH/lib/battery.sh"
BT_DTBO_CHOICE=skip
if [ -f "$BT_INSTALL" ]; then
    . "$BT_INSTALL"
    bt_detect_device
    if [ "$BT_DTBO_SUPPORTED" = "1" ]; then
        frame_mid
        if bt_is_hyperos4; then
            BT_DTBO_SLOT=$(slot_letter) || BT_DTBO_SLOT=""
            print " - 是否刷入 $BT_DTBO_NAME 的解容 DTBO？"
            [ -n "$BT_DTBO_SLOT" ] || print " - 当前启动分区未知，即使选择刷入也会跳过"
            print " - 音量上键 (+) → [刷入]    音量下键 (-) → [跳过]"
            print " - 15 秒无操作，默认跳过"
            frame_mid
            BT_KEY_RESULT=skip
            STAGE="等待音量键选择"
            bt_key_choice 15 "刷入" "跳过"
            [ "$BT_KEY_RESULT" = "up" ] && BT_DTBO_CHOICE=flash
        else
            print " - 当前系统不是 HyperOS 4"
            print " - 内置解容 DTBO 仅支持 HyperOS 4，已跳过刷入"
            frame_mid
        fi
    fi
fi

chmod 0755 "$MODPATH/scripts/thermal_core.sh" "$MODPATH/service.sh" \
           "$MODPATH/action.sh" "$MODPATH/scripts/charge_power.sh" \
           "$MODPATH/scripts/diagnose.sh" "$MODPATH/scripts/diagnose_start.sh" "$MODPATH/uninstall.sh" "$MODPATH/customize.sh" 2>/dev/null
chmod 0755 "$MODPATH/assets/hyperos/HyperOS-yes" "$MODPATH/assets/hyperos/HyperOS-off" 2>/dev/null

THERMAL_PATH=""
for c in /data/vendor/thermal/config /data/thermal/config /data/vendor/thermal/thermal-config; do
    if [ -d "$c" ]; then THERMAL_PATH="$c"; break; fi
done

BK_MOD="$MODPATH/backup/thermal-config"
BK_MIR="/data/adb/rezhaletoolbox_backup/thermal-config"

frame_mid

thermal_dirty() {
    local f
    [ -d "$THERMAL_PATH" ] || return 1
    for f in "$THERMAL_PATH"/* "$THERMAL_PATH"/.[!.]*; do
        [ -f "$f" ] || continue
        case "$f" in
            */.done) continue ;;
        esac
        tc_is_payload "$f" "$MODPATH" && return 0
    done
    return 1
}

copy_thermal_backup() {
    local src="$1" dst="$2" stage expected actual file rel
    stage="${dst}.tmp.$$"
    rm -rf "$stage" 2>/dev/null
    mkdir -p "${stage%/*}" 2>/dev/null || return 1
    tc_copy_tree "$src" "$stage" || { rm -rf "$stage" 2>/dev/null; return 1; }
    expected=$(find "$src" -type f ! -name '.done' 2>/dev/null | wc -l)
    actual=$(find "$stage" -type f ! -name '.done' 2>/dev/null | wc -l)
    if [ "$expected" -le 0 ] || [ "$actual" -ne "$expected" ]; then
        rm -rf "$stage" 2>/dev/null
        return 1
    fi
    while IFS= read -r file; do
        rel=${file#"$src"/}
        if [ ! -f "$stage/$rel" ] || ! cmp -s "$file" "$stage/$rel"; then
            rm -rf "$stage" 2>/dev/null
            return 1
        fi
    done <<EOF
$(find "$src" -type f ! -name '.done' 2>/dev/null)
EOF
    rm -rf "$dst" 2>/dev/null
    mv "$stage" "$dst" 2>/dev/null || { rm -rf "$stage" 2>/dev/null; return 1; }
    return 0
}

stap "检查或创建原厂温控备份"
if [ -n "$THERMAL_PATH" ]; then
    N=$(ls -A "$THERMAL_PATH" 2>/dev/null | wc -l)
    print " - 温控配置目录：$THERMAL_PATH（$N 个文件）"
    if tc_backup_valid "$BK_MOD" || tc_backup_valid "$BK_MIR"; then
        if tc_backup_valid "$BK_MIR" && ! tc_backup_valid "$BK_MOD"; then
            copy_thermal_backup "$BK_MIR" "$BK_MOD" || print " [!] 镜像温控备份同步失败，保留现有有效备份"
        elif tc_backup_valid "$BK_MOD" && ! tc_backup_valid "$BK_MIR"; then
            copy_thermal_backup "$BK_MOD" "$BK_MIR" || print " [!] 镜像温控备份同步失败，保留现有有效备份"
        fi
        print " - 检测到原厂温控备份，跳过备份"
    elif [ "${N:-0}" -gt 0 ] && thermal_dirty; then
        print " [!] 当前温控配置含模块写入内容，已跳过原厂备份"
    elif [ "${N:-0}" -gt 0 ]; then
        rm -rf "$BK_MOD" "$BK_MIR" 2>/dev/null
        if ! copy_thermal_backup "$THERMAL_PATH" "$BK_MOD"; then
            rm -rf "$BK_MOD" "$BK_MIR" 2>/dev/null
            abort "原厂温控配置备份失败，已停止安装"
        fi
        printf '%s from=%s files=%s\n' "$(date '+%F %T')" "$THERMAL_PATH" "$N" > "$BK_MOD/.done" 2>/dev/null || {
            rm -rf "$BK_MOD" "$BK_MIR" 2>/dev/null
            abort "原厂温控配置备份标记失败，已停止安装"
        }
        tc_backup_valid "$BK_MOD" || {
            rm -rf "$BK_MOD" "$BK_MIR" 2>/dev/null
            abort "原厂温控配置备份校验失败，已停止安装"
        }
        if ! copy_thermal_backup "$BK_MOD" "$BK_MIR"; then
            rm -rf "$BK_MOD" "$BK_MIR" 2>/dev/null
            abort "原厂温控镜像备份失败，已停止安装"
        fi
        cp -f "$BK_MOD/.done" "$BK_MIR/.done" 2>/dev/null || {
            rm -rf "$BK_MOD" "$BK_MIR" 2>/dev/null
            abort "原厂温控镜像备份标记失败，已停止安装"
        }
        tc_backup_valid "$BK_MIR" || {
            rm -rf "$BK_MOD" "$BK_MIR" 2>/dev/null
            abort "原厂温控镜像备份校验失败，已停止安装"
        }
        print " [OK] 已备份原厂温控配置"
    else
        print " [!] 温控目录为空，跳过备份"
    fi
else
    print " [!] 未找到温控配置目录，开机后由守护进程自动探测"
fi

stap "写入默认配置并清理运行态"
mkdir -p "$MODPATH/config" 2>/dev/null
if [ "$INSTALL_MODE" = "2" ]; then
    [ -s "$MODPATH/assets/defaults/default_settings.mtk.json" ] && cp -f "$MODPATH/assets/defaults/default_settings.mtk.json" "$MODPATH/config/default_settings.json" 2>/dev/null
    frame_mid
    print " [OK] 已启用天玑修复模式"
    print " -    已关闭充电电流与旁路供电调节"
else
    [ -s "$MODPATH/assets/defaults/default_settings.full.json" ] && cp -f "$MODPATH/assets/defaults/default_settings.full.json" "$MODPATH/config/default_settings.json" 2>/dev/null
fi

APK="$MODPATH/热炸了工具箱.apk"
APP_PKG=com.rezhale.toolbox
APK_INSTALL_REASON=""
APK_INSTALL_FAILED=0
APK_OLD_APP_REMOVED=0

is_signature_conflict() {
    case "$1" in
        *INSTALL_FAILED_UPDATE_INCOMPATIBLE*) return 0 ;;
        *) return 1 ;;
    esac
}

uninstall_conflicting_app() {
    local _out _rc
    _out=$(pm uninstall "$APP_PKG" 2>&1); _rc=$?
    if [ "$_rc" -eq 0 ]; then
        APK_OLD_APP_REMOVED=1
        APK_INSTALL_REASON="已卸载签名冲突的旧控制台 APP（应用数据已清除），正在重试安装"
        return 0
    fi
    APK_INSTALL_REASON="检测到签名冲突，但卸载 $APP_PKG 失败（退出码 $_rc）：${_out:-无错误输出}"
    return 1
}

install_apk() {
    local _out _rc
    _out=$(pm install -r -d "$1" 2>&1); _rc=$?
    if [ "$_rc" -eq 0 ]; then APK_INSTALL_REASON=""; return 0; fi
    if is_signature_conflict "$_out"; then
        uninstall_conflicting_app || return 1
        _out=$(pm install -r -d "$1" 2>&1); _rc=$?
        if [ "$_rc" -eq 0 ]; then APK_INSTALL_REASON=""; return 0; fi
        APK_INSTALL_REASON="卸载旧签名控制台 APP 后仍安装失败（退出码 $_rc）：${_out:-无错误输出}"
        return 1
    fi
    APK_INSTALL_REASON="pm install -r -d 失败（退出码 $_rc）：${_out:-无错误输出}"
    _out=$(pm install -r --user 0 "$1" 2>&1); _rc=$?
    if [ "$_rc" -eq 0 ]; then APK_INSTALL_REASON=""; return 0; fi
    APK_INSTALL_REASON="pm install --user 0 失败（退出码 $_rc）：${_out:-无错误输出}"
    _out=$(pm install -r "$1" 2>&1); _rc=$?
    if [ "$_rc" -eq 0 ]; then APK_INSTALL_REASON=""; return 0; fi
    APK_INSTALL_REASON="pm install -r 失败（退出码 $_rc）：${_out:-无错误输出}"
    return 1
}

stap "安装控制台 APP"
if [ -f "$APK" ]; then
    frame_mid
    print " - 正在安装控制台…"
    _w=0
    while [ "$_w" -lt 8 ] && ! command -v pm >/dev/null 2>&1; do
        sleep 1
        _w=$((_w + 1))
    done
    if ! command -v pm >/dev/null 2>&1; then
        APK_INSTALL_REASON="未检测到 pm 命令，无法安装 $APP_PKG"
    elif install_apk "$APK"; then
        APK_PATH=$(pm path "$APP_PKG" 2>&1)
        case "$APK_PATH" in
            package:/*)
                frame_mid
                print " - 已安装控制台 APP（$APP_PKG）"
                ;;
            *) APK_INSTALL_REASON="安装命令返回成功，但 pm path 未找到 $APP_PKG：${APK_PATH:-无输出}" ;;
        esac
    fi
    case "$APK_INSTALL_REASON" in
        '') ;;
        *)
            frame_mid
            APK_INSTALL_FAILED=1
            print " [!] 控制台自动安装失败：$APK_INSTALL_REASON"
            if [ "$APK_OLD_APP_REMOVED" = "1" ]; then
                print " [!] 旧控制台 APP 及其数据已卸载，新版本安装失败；重启后可手动安装：$APK"
            else
                print " [!] 未卸载或删除任何应用；重启后可手动安装：$APK"
            fi
            ;;
    esac
else
    APK_INSTALL_FAILED=1
    frame_mid
    print " [!] 未找到 热炸了工具箱.apk，控制台未安装"
fi

stap "清理运行态残留并保留原值"
CONFDIR="$MODPATH/config"
mkdir -p "$CONFDIR" 2>/dev/null

if [ "$INSTALL_MODE" = "2" ]; then
    printf '1' > "$CONFDIR/mtk_fix"
else
    rm -f "$CONFDIR/mtk_fix" 2>/dev/null
fi

KEPT=0
rm -f "$CONFDIR/.keep_charge_orig" "$CONFDIR/.keep_charge_node" "$CONFDIR/.keep_wireless_orig" 2>/dev/null
[ -s "$CONFDIR/rt_charge_orig" ] && cp -f "$CONFDIR/rt_charge_orig" "$CONFDIR/.keep_charge_orig" 2>/dev/null && KEPT=1
[ -s "$CONFDIR/rt_charge_node" ] && cp -f "$CONFDIR/rt_charge_node" "$CONFDIR/.keep_charge_node" 2>/dev/null
[ -s "$CONFDIR/rt_wireless_orig" ] && cp -f "$CONFDIR/rt_wireless_orig" "$CONFDIR/.keep_wireless_orig" 2>/dev/null

rm -f "$CONFDIR/status.json" "$CONFDIR/runtime.json" "$CONFDIR/core.pid" \
      "$CONFDIR/.dir_ok" "$CONFDIR/.heal" "$CONFDIR/.lock_fail" "$CONFDIR/.lock_unsupported" \
      "$CONFDIR/.maps" "$CONFDIR/.fg_pkg" "$CONFDIR/.fg_time" "$CONFDIR/.fps_applied" \
      "$CONFDIR/.last_restart" "$CONFDIR/.daemon_down" "$CONFDIR/.boot_id" \
      "$CONFDIR/.uni_cache" "$CONFDIR/.uni_sig" "$CONFDIR/.uni_logged" \
      "$CONFDIR/.default_sig" "$CONFDIR/.guard" "$CONFDIR/.hyp_ka" \
      "$CONFDIR/bypass_active" "$CONFDIR/bypass_allow" "$CONFDIR/bypass_trigger" \
      "$CONFDIR/bypass_manual" "$CONFDIR/bypass_current" "$CONFDIR/power_state" 2>/dev/null
rm -rf "$CONFDIR/.core_lock" 2>/dev/null
rm -f "$CONFDIR"/rt_* 2>/dev/null

[ -f "$CONFDIR/.keep_charge_orig" ] && mv -f "$CONFDIR/.keep_charge_orig" "$CONFDIR/rt_charge_orig" 2>/dev/null
[ -f "$CONFDIR/.keep_charge_node" ] && mv -f "$CONFDIR/.keep_charge_node" "$CONFDIR/rt_charge_node" 2>/dev/null
[ -f "$CONFDIR/.keep_wireless_orig" ] && mv -f "$CONFDIR/.keep_wireless_orig" "$CONFDIR/rt_wireless_orig" 2>/dev/null

rm -f "$MODPATH/state/thermal_list" "$MODPATH/thermal_list" "$MODPATH/切换log.log" 2>/dev/null
rm -rf "$MODPATH/log" 2>/dev/null
frame_mid
print " - 已清理运行态残留文件"
[ "$KEPT" = "1" ] && print " - 已保留充电电流原值记录"

NEED_DEFAULT=0
if [ -s "$CONFDIR/settings.json" ]; then
    if head -c 1 "$CONFDIR/settings.json" 2>/dev/null | grep -q '{'; then
        frame_mid
        print " - 保留已有配置"
    else
        cp -f "$CONFDIR/settings.json" "$CONFDIR/settings.json.broken" 2>/dev/null
        NEED_DEFAULT=1
    fi
else
    NEED_DEFAULT=1
fi

if [ "$NEED_DEFAULT" = "1" ]; then
    if [ -s "$CONFDIR/default_settings.json" ]; then
        cp -f "$CONFDIR/default_settings.json" "$CONFDIR/.settings.new" 2>/dev/null
        mv -f "$CONFDIR/.settings.new" "$CONFDIR/settings.json" 2>/dev/null
        frame_mid
        print " [OK] 已生成默认配置"
    else
        frame_mid
        print " [!] 缺少默认配置基线，配置可能异常"
    fi
fi

if [ -s "$CONFDIR/settings.json" ]; then
    cp -f "$CONFDIR/settings.json" "$CONFDIR/settings.json.bak" 2>/dev/null
    frame_mid
    print " - 已备份用户配置到 config/settings.json.bak"
fi

if [ -s "$CONFDIR/settings.json" ] && ! grep -q '"schema"' "$CONFDIR/settings.json"; then
    print " [!] 旧版配置结构，运行时将自动兼容"
fi

frame_mid
print " - 电池解容"
stap "检查 DTBO 当前状态与电池解容配置"
if [ -f "$BT_INSTALL" ]; then
    bt_install
else
    print " [!] 缺少 lib/battery.sh，跳过电池解容整合"
fi
frame_mid

if [ "$INSTALL_MODE" = "2" ]; then
    M=$(cat "$CONFDIR/current_mode" 2>/dev/null)
    [ "$M" = "bypass" ] && tc_atomic_write "$CONFDIR/current_mode" "default"
fi
[ -s "$CONFDIR/current_mode" ] || tc_atomic_write "$CONFDIR/current_mode" "default"

stap "执行刷入自检"
frame_mid
print " - 刷入自检"
FAIL=0

check_md5() {
    local f="$1" want="$2" got
    got=$(tc_md5 "$MODPATH/assets/thermal/$f")
    if [ "$got" = "$want" ]; then
        print " [OK] $f"
    else
        print " [!] $f 校验失败"
        FAIL=$((FAIL + 1))
    fi
}
check_md5 t_blank "$TC_MD5_BLANK"
check_md5 t_bypass_0 "$TC_MD5_BYPASS_0"
check_md5 t_bypass_1 "$TC_MD5_BYPASS_1"
check_md5 t_map "$TC_MD5_MAP"

SCRIPT_LIST="scripts/thermal_core.sh scripts/charge_power.sh scripts/diagnose.sh scripts/diagnose_start.sh service.sh action.sh uninstall.sh lib/common.sh lib/battery.sh"
for _s in "$MODPATH"/scripts/battery/*.sh; do
    [ -f "$_s" ] && SCRIPT_LIST="$SCRIPT_LIST ${_s#$MODPATH/}"
done
for s in $SCRIPT_LIST; do
    if [ -f "$MODPATH/$s" ]; then
        if sh -n "$MODPATH/$s" 2>/dev/null; then :; else
            print " [!] $s 语法错误"
            FAIL=$((FAIL + 1))
        fi
    else
        print " [!] 缺少 $s"
        FAIL=$((FAIL + 1))
    fi
done

if [ -s "$MODPATH/assets/ui/index.html" ]; then
    print " [OK] WebUI"
else
    print " [X] WebUI 缺失"
    FAIL=$((FAIL + 1))
fi

for _j in default_settings.json default_settings.mtk.json default_settings.full.json; do
    if [ -s "$MODPATH/assets/defaults/$_j" ]; then
        print " [OK] $_j"
    else
        print " [!] 缺少 $_j"
        FAIL=$((FAIL + 1))
    fi
done

if [ -n "$THERMAL_PATH" ] && [ -w "$THERMAL_PATH" ]; then
    print " [OK] 温控目录可写"
else
    print " [!] 温控目录当前不可写（开机后由核心修复）"
fi

if [ -f "$MODPATH/热炸了工具箱.apk" ]; then
    print " [OK] 控制台安装包"
else
    print " [!] 缺少控制台安装包"
    FAIL=$((FAIL + 1))
fi

DAEMON=""
for d in mi_thermald thermal-engine thermald thermal-manager; do
    if [ -x "/system/bin/$d" ] || [ -x "/vendor/bin/$d" ] || [ -x "/system/vendor/bin/$d" ]; then
        DAEMON="$d"
        break
    fi
done
if [ -n "$DAEMON" ]; then print " [OK] 温控守护进程：$DAEMON"; else print " [!] 未找到已知温控守护进程（机型差异）"; fi

MODEL=$(getprop ro.product.model 2>/dev/null)
if [ -n "$MODEL" ] && { [ -f "$MODPATH/assets/profiles/$MODEL.conf" ] || [ -f "$MODPATH/assets/profiles/$(printf '%s' "$MODEL" | tr ' ' '_').conf" ]; }; then
    print " [OK] 机型档案：$MODEL"
else
    print " [OK] 机型档案：使用 default.conf"
fi

frame_mid

if [ "$FAIL" -eq 0 ] && [ "$APK_INSTALL_FAILED" = "0" ]; then
    print " - 安装完成，重启生效"
elif [ "$FAIL" -eq 0 ]; then
    print " - 模块自检通过，但控制台 APK 安装失败；本次安装未完整"
else
    print " - 自检发现 $FAIL 项问题，未宣称安装完成；请查看上述输出"
fi

frame_mid

if [ "$INSTALL_MODE" = "2" ]; then
    print " - 当前模式：天玑修复版（无充电电流/旁路调节）"
else
    print " - 当前模式：标准版"
fi

frame_mid

stap "设置文件权限"
set_perm_recursive "$MODPATH" 0 0 0755 0644 2>/dev/null
set_perm "$MODPATH/scripts/thermal_core.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/service.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/action.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/scripts/charge_power.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/scripts/diagnose.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/scripts/diagnose_start.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/uninstall.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/customize.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/assets/hyperos/HyperOS-yes" 0 0 0755 2>/dev/null
set_perm "$MODPATH/assets/hyperos/HyperOS-off" 0 0 0755 2>/dev/null
set_perm "$MODPATH/lib/common.sh" 0 0 0644 2>/dev/null
set_perm "$MODPATH/lib/battery.sh" 0 0 0644 2>/dev/null
set_perm_recursive "$MODPATH/bin" 0 0 0755 0755 2>/dev/null
set_perm_recursive "$MODPATH/scripts" 0 0 0755 0755 2>/dev/null
set_perm "$MODPATH/post-fs-data.sh" 0 0 0755 2>/dev/null
set_perm "$MODPATH/module.prop" 0 0 0644 2>/dev/null
set_perm "$MODPATH/assets/defaults/default_settings.json" 0 0 0644 2>/dev/null
set_perm "$MODPATH/assets/defaults/default_settings.mtk.json" 0 0 0644 2>/dev/null
set_perm "$MODPATH/assets/defaults/default_settings.full.json" 0 0 0644 2>/dev/null
set_perm "$MODPATH/config/default_settings.json" 0 0 0644 2>/dev/null

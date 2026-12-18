#!/system/bin/sh

SELF_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd)
case "$SELF_DIR" in
    scripts) MODDIR="." ;;
    */scripts) MODDIR="${SELF_DIR%/scripts}" ;;
    *) MODDIR="$SELF_DIR" ;;
esac
[ -n "$MODDIR" ] || MODDIR="/data/adb/modules/rezhale_toolbox/core"
[ -f "$MODDIR/lib/common.sh" ] || exit 1
. "$MODDIR/lib/common.sh"
[ -f "$MODDIR/lib/battery.sh" ] && . "$MODDIR/lib/battery.sh"

CONFDIR="$MODDIR/config"
LOGFILE="$MODDIR/log/core.log"
SETTINGS_FILE="$CONFDIR/settings.json"
CT="/sys/class/xm_power/charger/charger_thermal"
WIRED_CURR="$CT/wired_chg_curr"
WIRED_CURR2="$CT/wired_chg_curr2"
WIRELESS_CURR="$CT/wireless_chg_curr"
WIRED_CTRL="$CT/wired_ctrl_limit"
WIRELESS_CTRL="$CT/wireless_ctrl_limit"
WIRED_TH="$CT/wired_thermal_remove"
WIRELESS_TH="$CT/wireless_thermal_remove"
STATE="$CONFDIR/power_state"
WIRELESS_ORIG="$CONFDIR/rt_wireless_orig"
MAX_MA=20000
MIN_W=5
MAX_W=120
CMD="$1"

mkdir -p "$CONFDIR" "$MODDIR/log" 2>/dev/null

log() {
    tc_log "$LOGFILE" "[power] $*"
}

jget() {
    tc_settings_get "$1" "$2"
}

pow_on() {
    case "$(jget power_on false)" in
        true|1) printf '1' ;;
        *) printf '0' ;;
    esac
}

pow_mode() {
    case "$(jget power_mode inf)" in
        inf|p90|p67|fast|mid|slow|custom) jget power_mode inf ;;
        *) printf 'inf' ;;
    esac
}

pow_watt() {
    local w
    case "$(pow_mode)" in
        inf) printf '0' ;;
        p90) printf '90' ;;
        p67) printf '67' ;;
        fast) printf '40' ;;
        mid) printf '25' ;;
        slow) printf '10' ;;
        custom)
            w=$(jget power_custom_w 30)
            w=$(tc_int "$w" 30)
            [ "$w" -lt "$MIN_W" ] && w=$MIN_W
            [ "$w" -gt "$MAX_W" ] && w=$MAX_W
            printf '%s' "$w"
            ;;
    esac
}

ctrl_level() {
    local w="$1"
    if [ "$w" -ge 40 ]; then printf '0'; return 0; fi
    if [ "$w" -ge 30 ]; then printf '2'; return 0; fi
    if [ "$w" -ge 25 ]; then printf '4'; return 0; fi
    if [ "$w" -ge 20 ]; then printf '7'; return 0; fi
    if [ "$w" -ge 15 ]; then printf '10'; return 0; fi
    if [ "$w" -ge 10 ]; then printf '12'; return 0; fi
    printf '14'
}

voltage_uv() {
    local v
    v=$(cat /sys/class/power_supply/battery/voltage_now 2>/dev/null)
    case "$v" in ''|*[!0-9]*|0) v=4000000 ;; esac
    [ "$v" -lt 100000 ] && v=$((v * 1000))
    printf '%s' "$v"
}

watt_current_ma() {
    local w="$1" uv ma
    uv=$(voltage_uv)
    ma=$(awk -v w="$w" -v v="$uv" 'BEGIN { printf "%d", w * 1e9 / v }')
    case "$ma" in ''|*[!0-9]*) ma=0 ;; esac
    [ "$ma" -gt "$MAX_MA" ] && ma=$MAX_MA
    [ "$ma" -lt 500 ] && ma=500
    printf '%s' "$ma"
}

wnode() {
    local p="$1" v="$2"
    [ -e "$p" ] || return 1
    [ -w "$p" ] || chmod 0664 "$p" 2>/dev/null
    printf '%s' "$v" > "$p" 2>/dev/null || return 1
    [ "$(cat "$p" 2>/dev/null)" = "$v" ]
}

nodes_ok() {
    local th="$1" lv="$2" ok=1 p
    for p in "$WIRED_TH" "$WIRELESS_TH"; do
        [ -e "$p" ] || continue
        [ "$(cat "$p" 2>/dev/null)" = "$th" ] || ok=0
    done
    for p in "$WIRED_CTRL" "$WIRELESS_CTRL"; do
        [ -e "$p" ] || continue
        [ "$(cat "$p" 2>/dev/null)" = "$lv" ] || ok=0
    done
    printf '%s' "$ok"
}

save_wireless_orig() {
    local v
    if [ -s "$WIRELESS_ORIG" ]; then
        v=$(cat "$WIRELESS_ORIG" 2>/dev/null)
        case "$v" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac
    fi
    [ -e "$WIRELESS_CURR" ] || return 1
    v=$(cat "$WIRELESS_CURR" 2>/dev/null)
    case "$v" in ''|*[!0-9]*) return 1 ;; esac
    tc_atomic_write "$WIRELESS_ORIG" "$v"
}

refresh_wireless_orig() {
    local v
    [ -e "$WIRELESS_CURR" ] || return 0
    v=$(cat "$WIRELESS_CURR" 2>/dev/null)
    case "$v" in ''|*[!0-9]*) return 0 ;; esac
    tc_atomic_write "$WIRELESS_ORIG" "$v"
}

restore_nodes() {
    local o wo ok=1 failed=0 p
    [ -f "$CONFDIR/mtk_fix" ] && return 0
    o=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
    wo=$(cat "$WIRELESS_ORIG" 2>/dev/null)
    case "$o" in
        ''|*[!0-9]*) [ -f "$CONFDIR/rt_charge_orig" ] && failed=1 ;;
        *)
            [ -e "$WIRED_CURR" ] || [ -e "$WIRED_CURR2" ] || failed=1
            if [ -e "$WIRED_CURR" ] && [ "$(cat "$WIRED_CURR" 2>/dev/null)" != "$o" ]; then ok=0; fi
            if [ -e "$WIRED_CURR2" ] && [ "$(cat "$WIRED_CURR2" 2>/dev/null)" != "$o" ]; then ok=0; fi
            ;;
    esac
    case "$wo" in
        ''|*[!0-9]*) [ -f "$WIRELESS_ORIG" ] && failed=1 ;;
        *)
            [ -e "$WIRELESS_CURR" ] || failed=1
            [ "$(cat "$WIRELESS_CURR" 2>/dev/null)" = "$wo" ] || ok=0
            ;;
    esac
    if [ "$failed" = "0" ] && [ "$(cat "$STATE" 2>/dev/null)" = "off" ] && [ "$(nodes_ok 0 0)" = "1" ] && [ "$ok" = "1" ]; then
        return 0
    fi
    for p in "$WIRED_TH" "$WIRELESS_TH" "$WIRED_CTRL" "$WIRELESS_CTRL"; do
        [ -e "$p" ] || continue
        wnode "$p" 0 || failed=1
    done
    case "$o" in
        ''|*[!0-9]*) ;;
        *)
            for p in "$WIRED_CURR" "$WIRED_CURR2"; do
                [ -e "$p" ] || continue
                wnode "$p" "$o" || failed=1
            done
            ;;
    esac
    case "$wo" in
        ''|*[!0-9]*) ;;
        *) wnode "$WIRELESS_CURR" "$wo" || failed=1 ;;
    esac
    [ "$failed" = "0" ] || return 1
    printf 'off' > "$STATE" 2>/dev/null
}

legacy_apply_power() {
    local m th lv ma="" w sig o wo tw failed=0 p found=0 wireless_saved=0 current_ok=1
    [ -f "$CONFDIR/mtk_fix" ] && return 0
    [ -f "$CONFDIR/bypass_active" ] && return 0
    if [ "$(pow_on)" != "1" ]; then
        restore_nodes
        return $?
    fi
    m=$(pow_mode)
    if [ "$m" = "inf" ]; then
        th=1
        lv=0
    else
        w=$(pow_watt)
        th=0
        lv=$(ctrl_level "$w")
        ma=$(watt_current_ma "$w")
    fi
    sig="$m|$th|$lv|${ma:--}"
    if [ "$(cat "$STATE" 2>/dev/null)" = "$sig" ] && [ "$(nodes_ok "$th" "$lv")" = "1" ]; then
        if [ -n "$ma" ]; then
            o=$((ma * 1000)); wo="$ma"
        else
            o=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
            wo=$(cat "$WIRELESS_ORIG" 2>/dev/null)
        fi
        case "$o" in
            ''|*[!0-9]*) ;;
            *)
                for p in "$WIRED_CURR" "$WIRED_CURR2"; do
                    [ -e "$p" ] || continue
                    [ "$(cat "$p" 2>/dev/null)" = "$o" ] || current_ok=0
                done
                ;;
        esac
        case "$wo" in
            ''|*[!0-9]*) ;;
            *) [ ! -e "$WIRELESS_CURR" ] || [ "$(cat "$WIRELESS_CURR" 2>/dev/null)" = "$wo" ] || current_ok=0 ;;
        esac
        [ "$current_ok" = "1" ] && return 0
    fi
    for p in "$WIRED_TH" "$WIRELESS_TH" "$WIRED_CTRL" "$WIRELESS_CTRL"; do
        [ -e "$p" ] || continue
        found=1
        case "$p" in
            "$WIRED_TH"|"$WIRELESS_TH") wnode "$p" "$th" || failed=1 ;;
            *) wnode "$p" "$lv" || failed=1 ;;
        esac
    done
    if [ -n "$ma" ]; then
        if [ -e "$WIRELESS_CURR" ]; then
            found=1
            save_wireless_orig && wireless_saved=1 || failed=1
        fi
        for p in "$WIRED_CURR" "$WIRED_CURR2"; do
            [ -e "$p" ] || continue
            found=1
            wnode "$p" "$((ma * 1000))" || failed=1
        done
        if [ "$wireless_saved" = "1" ]; then
            wnode "$WIRELESS_CURR" "$ma" || failed=1
        fi
    else
        o=$(cat "$CONFDIR/rt_charge_orig" 2>/dev/null)
        wo=$(cat "$WIRELESS_ORIG" 2>/dev/null)
        case "$o" in
            ''|*[!0-9]*) ;;
            *)
                for p in "$WIRED_CURR" "$WIRED_CURR2"; do
                    [ -e "$p" ] || continue
                    found=1
                    wnode "$p" "$o" || failed=1
                done
                ;;
        esac
        case "$wo" in
            ''|*[!0-9]*) ;;
            *) wnode "$WIRELESS_CURR" "$wo" || failed=1 ;;
        esac
    fi
    [ "$found" = "1" ] && [ "$failed" = "0" ] || return 1
    printf '%s' "$sig" > "$STATE" 2>/dev/null || return 1
    tw="全速"
    [ -n "$w" ] && tw="${w}W"
    log "应用 模式=$m 目标=$tw 温控表=$th 限流档=$lv 电流=${ma:-保持原值}mA"
    return 0
}

bt_supported() {
    [ -f "$MODDIR/config/battery.conf" ] || return 1
    grep -q '^dev_code=unsupported' "$MODDIR/config/battery.conf" 2>/dev/null && return 1
    return 0
}

bt_guard_running() {
    local p
    p=$(cat "$MODDIR/state/cg.pid" 2>/dev/null)
    case "$p" in ''|*[!0-9]*) return 1 ;; esac
    kill -0 "$p" 2>/dev/null
}

bt_stop_apl() {
    local p failed=0
    if command -v pgrep >/dev/null 2>&1; then
        for p in $(pgrep -f '/core/scripts/battery/battery_apl\.sh' 2>/dev/null); do
            kill -9 "$p" 2>/dev/null || { kill -0 "$p" 2>/dev/null && failed=1; }
        done
    fi
    [ "$failed" = "0" ] || return 1
    rm -f "$MODDIR/state/apl.pid" "$MODDIR/state/apl_target_ma" 2>/dev/null
}

bt_stop_guard() {
    local w=0 p failed=0
    command -v pgrep >/dev/null 2>&1 && pgrep -f '/core/scripts/battery/battery_watchdog\.sh' >/dev/null 2>&1 && w=1
    if ! bt_guard_running && [ "$w" = "0" ]; then
        rm -f "$MODDIR/state/cg.pid" 2>/dev/null
        return $?
    fi
    sh "$MODDIR/scripts/battery/battery_charge.sh" stop >/dev/null 2>&1 || failed=1
    if [ "$w" = "1" ]; then
        for p in $(pgrep -f '/core/scripts/battery/battery_watchdog\.sh' 2>/dev/null); do
            kill -9 "$p" 2>/dev/null || { kill -0 "$p" 2>/dev/null && failed=1; }
        done
    fi
    [ "$failed" = "0" ] || return 1
    rm -f "$MODDIR/state/cg.pid" 2>/dev/null
}

bt_apply_power() {
    local m pl fw sig failed=0 need=0
    m=$(pow_mode)
    case "$m" in
        inf) pl=inf; fw="" ;;
        p90) pl=fast; fw=90 ;;
        p67) pl=fast; fw=67 ;;
        fast) pl=fast; fw=40 ;;
        mid) pl=mid; fw="" ;;
        slow) pl=slow; fw="" ;;
        custom) pl=fast; fw=$(pow_watt) ;;
        *) pl=inf; fw="" ;;
    esac
    sig="$m|$pl|$fw"
    if [ "$(cat "$MODDIR/state/bt_power_sig" 2>/dev/null)" != "$sig" ]; then
        bt_stop_guard || return 1
        if [ -n "$fw" ]; then
            cfg_set_many power_limit "$pl" fast_w "$fw" || failed=1
        else
            cfg_set power_limit "$pl" || failed=1
        fi
        [ "$failed" = "0" ] || return 1
        need=1
    fi
    if ! bt_guard_running; then
        ( setsid sh "$MODDIR/scripts/battery/battery_charge.sh" >/dev/null 2>&1 < /dev/null & )
        sleep 1
        bt_guard_running || failed=1
        need=1
    fi
    if command -v pgrep >/dev/null 2>&1; then
        if ! pgrep -f '/core/scripts/battery/battery_watchdog\.sh' >/dev/null 2>&1; then
            ( setsid sh "$MODDIR/scripts/battery/battery_watchdog.sh" >/dev/null 2>&1 < /dev/null & )
        fi
    fi
    if [ "$need" = "1" ]; then
        sh "$MODDIR/scripts/battery/battery_charge.sh" once >/dev/null 2>&1 || failed=1
    fi
    if [ "$m" = "inf" ] && [ "$(cfg_get unlock 1)" = "1" ]; then
        if command -v pgrep >/dev/null 2>&1 && ! pgrep -f '/core/scripts/battery/battery_apl\.sh' >/dev/null 2>&1; then
            ( setsid sh "$MODDIR/scripts/battery/battery_apl.sh" >/dev/null 2>&1 < /dev/null & )
        fi
    else
        bt_stop_apl || failed=1
    fi
    [ "$failed" = "0" ] || return 1
    printf '%s' "$sig" > "$MODDIR/state/bt_power_sig" 2>/dev/null
}

apply_power() {
    local failed=0
    if [ -f "$CONFDIR/mtk_fix" ] || [ -f "$CONFDIR/bypass_active" ]; then
        bt_stop_apl || failed=1
        bt_stop_guard || failed=1
        legacy_apply_power || failed=1
        return "$failed"
    fi
    if [ "$(pow_on)" != "1" ]; then
        bt_stop_apl || failed=1
        if [ -f "$MODDIR/state/bt_power_sig" ]; then
            bt_stop_guard || failed=1
            restore_current_limit 2>/dev/null || failed=1
            restore_control_limit 2>/dev/null || failed=1
            if [ "$failed" = "0" ]; then rm -f "$MODDIR/state/bt_power_sig" 2>/dev/null || failed=1; fi
        fi
        legacy_apply_power || failed=1
        return "$failed"
    fi
    if ! bt_supported; then
        legacy_apply_power
        return $?
    fi
    bt_apply_power
}

case "$CMD" in
    tick|apply)
        apply_power
        ;;
    refresh)
        refresh_wireless_orig
        ;;
    off|restore)
        failed=0
        bt_stop_apl || failed=1
        bt_stop_guard || failed=1
        if [ -f "$MODDIR/state/direct_current_defaults" ] || [ -f "$MODDIR/state/bt_power_sig" ]; then
            restore_current_limit 2>/dev/null || failed=1
        fi
        if [ -f "$MODDIR/state/direct_control_defaults" ] || [ -f "$MODDIR/state/bt_power_sig" ]; then
            restore_control_limit 2>/dev/null || failed=1
        fi
        restore_nodes || failed=1
        if [ "$failed" = "0" ]; then rm -f "$MODDIR/state/bt_power_sig" 2>/dev/null || failed=1; fi
        exit "$failed"
        ;;
    status)
        sw=$(pow_on)
        sm=$(pow_mode)
        swt=$(pow_watt)
        [ "$swt" = "0" ] && swt="全速" || swt="${swt}W"
        printf '开关=%s 模式=%s 目标=%s\n' "$sw" "$sm" "$swt"
        printf 'wired_thermal_remove=%s\n' "$(cat "$WIRED_TH" 2>/dev/null)"
        printf 'wired_ctrl_limit=%s\n' "$(cat "$WIRED_CTRL" 2>/dev/null)"
        printf 'wired_chg_curr=%s\n' "$(cat "$WIRED_CURR" 2>/dev/null)"
        printf '记录=%s\n' "$(cat "$STATE" 2>/dev/null)"
        ;;
    *)
        printf '用法: charge_power.sh tick|apply|refresh|off|status\n'
        ;;
esac

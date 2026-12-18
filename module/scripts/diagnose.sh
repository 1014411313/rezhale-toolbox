#!/system/bin/sh

SELF="$0"
case "$SELF" in
    */*) MODDIR="${SELF%/*}" ;;
    *) MODDIR="." ;;
esac
case "$MODDIR" in
    scripts) MODDIR="." ;;
    */scripts) MODDIR="${MODDIR%/scripts}" ;;
esac

CONFDIR="$MODDIR/config"
OUTDIR=/sdcard/Download
TS=$(date +%Y%m%d_%H%M%S)
WORK=/data/local/tmp/rezhale_toolbox_diag_${TS}_$$
OUT=""

frame_mid() { printf '%s\n' "------------------------------------------"; }
step() { frame_mid; printf ' [%s/9] %s\n' "$1" "$2"; }
run_limited() {
    _secs="$1"; shift
    if command -v timeout >/dev/null 2>&1; then
        timeout "$_secs" "$@"
    else
        "$@"
    fi
}

sanitize() {
    sed -E \
        -e 's/([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}/**:**:**:**:**:**/g' \
        -e 's/(1[3-9][0-9])[0-9]{4}([0-9]{4})/\1****\2/g' \
        -e 's/(sn|serial|Serial|imei|IMEI|meid|MEID)([=: ]+)([0-9A-Za-z]{4})[0-9A-Za-z]{4,}/\1\2\3****/g'
}

mkdir -p "$OUTDIR" 2>/dev/null
if ! touch "$OUTDIR/.rezhale_toolbox_diag_write" 2>/dev/null; then
    OUTDIR=/data/local/tmp
fi
rm -f "$OUTDIR/.rezhale_toolbox_diag_write" 2>/dev/null
OUT="$OUTDIR/rezhale_toolbox_diag_$TS.tar.gz"

mkdir -p "$WORK/log" "$WORK/thermal" "$WORK/config" "$WORK/battery" 2>/dev/null
if [ ! -d "$WORK" ]; then
    frame_mid
    printf ' !! 无法创建临时目录 %s\n' "$WORK"
    printf ' !! 请确认已获取 root 权限后重试\n'
    frame_mid
    exit 1
fi

frame_mid
printf ' - 热炸了工具箱 4.0.0\n'
printf ' - 诊断与日志采集\n'
frame_mid

[ -x "$MODDIR/scripts/thermal_core.sh" ] || chmod 0755 "$MODDIR/scripts/thermal_core.sh" 2>/dev/null

step 1 "模块自检"
run_limited 90 sh "$MODDIR/scripts/thermal_core.sh" "$MODDIR" selfcheck > "$WORK/selfcheck.txt" 2>&1
SC=$?
cat "$WORK/selfcheck.txt"
printf ' - 自检退出码: %s\n' "$SC"

step 2 "现场快照"
printf ' - 机型: %s / %s\n' "$(getprop ro.product.model)" "$(getprop ro.product.marketname)"
printf ' - 平台: %s\n' "$(getprop ro.board.platform)"
printf ' - 系统: %s%s\n' "$(getprop ro.mi.os.version.incremental)" "$(getprop ro.miui.ui.version.name)"
printf ' - 内核: %s\n' "$(uname -r)"
printf ' - 核心进程: %s\n' "$(cat "$CONFDIR/core.pid" 2>/dev/null || printf '无')"
TP=$(cat "$CONFDIR/rt_thermal_path" 2>/dev/null)
case "$TP" in
    /data/*/config|/data/*/thermal-config) ;;
    *) TP="" ;;
esac
printf ' - 温控目录: %s\n' "${TP:-未探测}"
[ -n "$TP" ] && printf ' - 目录文件数: %s\n' "$(ls -A "$TP" 2>/dev/null | wc -l)"
printf ' - 当前档位: %s\n' "$(cat "$CONFDIR/current_mode" 2>/dev/null)"
printf ' - 三倍速属性: support=%s speed=%s\n' "$(getprop debug.game.video.support)" "$(getprop debug.game.video.speed)"
printf ' - 模块描述: %s\n' "$(grep '^description=' "$MODDIR/module.prop" 2>/dev/null | sed 's/^description=//')"

{
    printf 'time=%s\n' "$(date '+%F %T')"
    printf 'model=%s\n' "$(getprop ro.product.model)"
    printf 'platform=%s\n' "$(getprop ro.board.platform)"
    printf 'build=%s\n' "$(getprop ro.build.display.id)"
    printf 'kernel=%s\n' "$(uname -r)"
    printf 'selfcheck_exit=%s\n' "$SC"
    printf 'mode=%s\n' "$(cat "$CONFDIR/current_mode" 2>/dev/null)"
    printf 'hyperos4_support=%s\n' "$(getprop debug.game.video.support)"
    printf 'hyperos4_speed=%s\n' "$(getprop debug.game.video.speed)"
} > "$WORK/summary.txt" 2>/dev/null

step 3 "采集配置与运行态"
WHITELIST="settings.json settings.json.bak settings.json.broken default_settings.json current_mode mtk_fix status.json runtime.json rt_thermal_path rt_thermal_daemon rt_charge_node rt_charge_orig rt_wireless_orig rt_voltage_node rt_platform rt_model power_state bypass_active bypass_manual bypass_trigger bypass_allow .heal .lock_fail .lock_unsupported .default_sig .boot_id"
for _f in $WHITELIST; do
    [ -f "$CONFDIR/$_f" ] && cp -f "$CONFDIR/$_f" "$WORK/config/" 2>/dev/null
done
cp -f "$MODDIR/assets/profiles/default.conf" "$WORK/config/profile-default.conf" 2>/dev/null
for _p in "$MODDIR"/assets/profiles/*.conf; do
    [ -f "$_p" ] || continue
    [ "$(basename "$_p")" = "default.conf" ] && continue
    cp -f "$_p" "$WORK/config/profile-$(basename "$_p")" 2>/dev/null
done
for _j in "$WORK/config"/*.json; do
    [ -f "$_j" ] || continue
    sanitize < "$_j" > "$_j.tmp" 2>/dev/null && mv -f "$_j.tmp" "$_j" 2>/dev/null
done
printf ' - 已采集: %s 个配置项\n' "$(ls -A "$WORK/config" 2>/dev/null | wc -l)"
_ex=""
for _p in "$CONFDIR"/* "$CONFDIR"/.[!.]*; do
    [ -f "$_p" ] || continue
    _b=${_p##*/}
    [ -f "$WORK/config/$_b" ] && continue
    _ex="$_ex$_b "
done
[ -n "$_ex" ] && printf ' - 未采集: %s\n' "$_ex" || printf ' - 未采集: 无\n'

step 4 "采集温控节点"
if [ -n "$TP" ] && [ -d "$TP" ]; then
    cp -a "$TP" "$WORK/thermal/current" 2>/dev/null
    printf ' - 温控目录: %s（%s 个文件）\n' "$TP" "$(ls -A "$WORK/thermal/current" 2>/dev/null | wc -l)"
    (
        cd "$TP" 2>/dev/null
        for f in *; do
            [ -f "$f" ] && printf '%s=%s\n' "$f" "$(head -c 200 "$f" 2>/dev/null)"
        done
    ) > "$WORK/thermal/节点数值.txt" 2>/dev/null
else
    printf ' - 温控目录未探测到，跳过\n'
fi

step 5 "采集日志（每个文件保留尾部 300 行）"
_n=0
for _lf in "$MODDIR"/log/*.log "$MODDIR"/log/core.stdout "$MODDIR"/*.log "$CONFDIR"/log/*.log; do
    [ -f "$_lf" ] || continue
    _base=$(basename "$_lf")
    [ -f "$WORK/log/$_base" ] && _base="more_$_base"
    tail -n 300 "$_lf" 2>/dev/null > "$WORK/log/$_base"
    _n=$((_n + 1))
done
printf ' - 已采集日志: %s 个\n' "$_n"
[ "$_n" -eq 0 ] && printf '本次运行时没有产生日志（模块可能刚启动或未运行）\n' > "$WORK/log/README.txt"

step 6 "电池解容"
if [ -f "$MODDIR/scripts/battery/battery_diag.sh" ]; then
    run_limited 120 sh "$MODDIR/scripts/battery/battery_diag.sh" > "$WORK/battery/诊断.txt" 2>&1
fi
[ -f "$MODDIR/config/battery.conf" ] && cp -f "$MODDIR/config/battery.conf" "$WORK/battery/battery.conf" 2>/dev/null
for _bf in direct_current_defaults direct_control_defaults last_real_cycle.txt fv_default fv_default_src pss_initial cloud_guard.state; do
    [ -f "$MODDIR/state/$_bf" ] && cp -f "$MODDIR/state/$_bf" "$WORK/battery/" 2>/dev/null
done
[ -f "$MODDIR/log/battery.log" ] && tail -n 600 "$MODDIR/log/battery.log" > "$WORK/battery/battery.log" 2>/dev/null
[ -f "$MODDIR/scripts/battery/battery_status.sh" ] && run_limited 30 sh "$MODDIR/scripts/battery/battery_status.sh" > "$WORK/battery/status.txt" 2>&1
[ -f "$MODDIR/scripts/battery/battery_dtbo.sh" ] && run_limited 30 sh "$MODDIR/scripts/battery/battery_dtbo.sh" status > "$WORK/battery/dtbo.txt" 2>&1
[ -f "$MODDIR/scripts/battery/battery_baa.sh" ] && run_limited 30 sh "$MODDIR/scripts/battery/battery_baa.sh" check > "$WORK/battery/baa.txt" 2>&1
printf ' - 电池解容诊断已采集\n'

step 7 "采集运行状态"
{
    printf '=== 模块相关进程 ===\n'
    ps -A 2>/dev/null | grep -E 'thermal|mi_thermald|rezhale_toolbox' | grep -v grep
    printf '\n=== 负载 TOP10 ===\n'
    if command -v top >/dev/null 2>&1; then top -b -n 1 -m 10 2>/dev/null; fi
} > "$WORK/进程状态.txt" 2>/dev/null

{
    printf '=== 电量节点 ===\n'
    for n in temp current_now capacity status voltage_now \
             constant_charge_current_max constant_charge_current \
             charge_counter health; do
        [ -f "/sys/class/power_supply/battery/$n" ] && \
            printf '%s=%s\n' "$n" "$(cat "/sys/class/power_supply/battery/$n" 2>/dev/null)"
    done
    printf '\n=== 充电节点（旁路相关） ===\n'
    for p in /sys/class/xm_power/charger/charger_thermal/wired_chg_curr \
             /sys/class/xm_power/charger/charger_thermal/wired_ctrl_limit \
             /sys/class/xm_power/charger/charger_thermal/wireless_chg_curr \
             /sys/class/power_supply/usb/current_max; do
        if [ -f "$p" ]; then printf '%s=%s\n' "$p" "$(cat "$p" 2>/dev/null)"; else printf '%s=不存在\n' "$p"; fi
    done
} > "$WORK/battery.txt" 2>/dev/null

dmesg 2>/dev/null | tail -n 200 | sanitize > "$WORK/dmesg_tail.txt" 2>/dev/null
logcat -d -t 400 2>/dev/null | grep -iE 'thermal|mi_thermald|rezhale_toolbox' \
    | tail -n 200 | sanitize > "$WORK/logcat_tail.txt" 2>/dev/null

ls -l "$MODDIR" > "$WORK/module_files.txt" 2>/dev/null
for _f in thermal_core.sh service.sh post-fs-data.sh charge_power.sh customize.sh diagnose.sh uninstall.sh lib/common.sh lib/battery.sh battery_charge.sh battery_unlock.sh battery_cloud.sh battery_dtbo.sh battery_fv.sh battery_cycle.sh battery_freepps.sh battery_status.sh battery_diag.sh battery_info.sh battery_watchdog.sh battery_apl.sh thermal/1/thermal-scene.conf thermal/5/thermal-scene.conf; do
    [ -f "$MODDIR/$_f" ] && md5sum "$MODDIR/$_f" >> "$WORK/module_files.txt" 2>/dev/null
done
cp -f "$MODDIR/module.prop" "$WORK/" 2>/dev/null

{
    printf '模块名称=%s\n' "$(grep '^name=' "$MODDIR/module.prop" 2>/dev/null | sed 's/^name=//')"
    printf '模块版本=%s\n' "$(grep '^version=' "$MODDIR/module.prop" 2>/dev/null | sed 's/^version=//')"
    printf '版本号=%s\n' "$(grep '^versionCode=' "$MODDIR/module.prop" 2>/dev/null | sed 's/^versionCode=//')"
    printf '采集时间=%s\n' "$(date '+%F %T')"
    printf '品牌=%s\n' "$(getprop ro.product.brand)"
    printf '厂商=%s\n' "$(getprop ro.product.manufacturer)"
    printf '机型=%s\n' "$(getprop ro.product.model)"
    printf '市场名=%s\n' "$(getprop ro.product.marketname)"
    printf '设备代号=%s\n' "$(getprop ro.product.device)"
    printf '平台=%s\n' "$(getprop ro.board.platform)"
    printf '芯片=%s\n' "$(getprop ro.soc.model)"
    printf '安卓版本=%s\n' "$(getprop ro.build.version.release)"
    printf 'SDK=%s\n' "$(getprop ro.build.version.sdk)"
    printf '系统版本=%s%s\n' "$(getprop ro.mi.os.version.name)" "$(getprop ro.miui.ui.version.name)"
    printf '构建号=%s\n' "$(getprop ro.build.display.id)"
    printf '内核=%s\n' "$(uname -r)"
    printf 'ABI=%s\n' "$(getprop ro.product.cpu.abi)"
    printf 'SELinux=%s\n' "$(getenforce 2>/dev/null)"
    printf 'Root方案=%s\n' "$([ -d /data/adb/ksu ] && printf KernelSU || { [ -d /data/adb/ap ] && printf APatch || printf Magisk; })"
    printf '安装模式=%s\n' "$([ -f "$CONFDIR/mtk_fix" ] && printf 天玑修复版 || printf 标准版)"
    printf '刷机时间=%s\n' "$(date -r "$MODDIR/module.prop" '+%F %T' 2>/dev/null)"
    printf '指纹(前32位)=%s\n' "$(getprop ro.build.fingerprint | cut -c1-32)"
} > "$WORK/机型信息.txt" 2>/dev/null

for f in "$WORK/summary.txt" "$WORK/机型信息.txt" "$WORK/module_files.txt" "$WORK/selfcheck.txt"; do
    [ -f "$f" ] || continue
    sanitize < "$f" > "$f.s" 2>/dev/null && mv -f "$f.s" "$f" 2>/dev/null
done

step 8 "打包为 .tar.gz"
printf ' - 使用 tar.gz（WinRAR / 7-Zip / 系统解压均可直接打开）\n'
_OK=0
if command -v tar >/dev/null 2>&1; then
    if tar -czf "$OUT" -C "$(dirname "$WORK")" "$(basename "$WORK")" 2>/dev/null; then
        _OK=1
    fi
fi

if [ "$_OK" -eq 1 ]; then
    SIZE=$(ls -l "$OUT" 2>/dev/null | awk '{print $5}')
    printf ' - 打包成功（%s 字节）\n' "$SIZE"
    rm -rf "$WORK" 2>/dev/null
    FINAL="$OUT"
else
    DEST="${OUT%.tar.gz}"
    rm -rf "$DEST" 2>/dev/null
    if mv "$WORK" "$DEST" 2>/dev/null; then
        printf ' - 打包失败，已保留为目录: %s\n' "$DEST"
        FINAL="$DEST/"
    else
        printf ' - 打包失败，临时目录保留在: %s\n' "$WORK"
        FINAL="$WORK/"
    fi
fi

step 9 "完成"
printf ' - 输出目录: %s\n' "$OUTDIR"
printf ' - 已保存: %s\n' "$FINAL"
printf ' - 可发送给开发者排查\n'
frame_mid
printf ' - 如需强制还原原厂配置：\n'
printf '  sh %s/scripts/thermal_core.sh %s restore\n' "$MODDIR" "$MODDIR"
frame_mid
exit 0

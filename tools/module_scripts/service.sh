#!/system/bin/sh
# service.sh — 开机后：确保 App 已安装（失败也不影响 K5），再交给 K5 常驻。
MODDIR=${0%/*}
[ -f "$MODDIR/disable" ] && exit 0
[ -f "$MODDIR/remove" ] && exit 0

i=0
while [ "$(getprop sys.boot_completed 2>/dev/null)" != "1" ] && [ "$i" -lt 90 ]; do
    i=$((i + 1)); sleep 1
done

# ---- App 安装（刷写时 pm 往往不可用，改在开机后做） ----
APK="$MODDIR/app/rezhale_toolbox.apk"
LOG="$MODDIR/install.log"
MODCODE=$(sed -n 's/^versionCode=//p' "$MODDIR/module.prop" 2>/dev/null | head -n 1)
say() { printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG" 2>/dev/null; }

if [ -f "$APK" ]; then
    chmod 644 "$APK" 2>/dev/null
    CUR=$(/system/bin/pm dump com.hyperos.xj 2>/dev/null | sed -n 's/.*versionCode=\([0-9]*\).*/\1/p' | head -n 1)
    if [ -z "$CUR" ] || { [ -n "$MODCODE" ] && [ "$CUR" -lt "$MODCODE" ]; }; then
        OUT=$(/system/bin/pm install -r "$APK" 2>&1)
        case "$OUT" in
            *Success*|*success*)
                say "App 已安装（旧版本 ${CUR:-无} → $MODCODE）" ;;
            *INSTALL_FAILED_UPDATE_INCOMPATIBLE*|*signatures*)
                say "App 安装被拒：签名与已装版本不一致，需先卸载 com.hyperos.xj" ;;
            *)
                say "App 安装失败：$(printf '%s' "$OUT" | head -n 3 | tr '\n' ' ')" ;;
        esac
        PUB=/sdcard/Download/HyperOS_XJ_$MODCODE.apk
        cp -f "$APK" "$PUB" 2>/dev/null && chmod 644 "$PUB" 2>/dev/null && say "安装包已复制到 $PUB"
    fi
fi

[ -f "$MODDIR/core/service.sh" ] || exit 1
exec sh "$MODDIR/core/service.sh"

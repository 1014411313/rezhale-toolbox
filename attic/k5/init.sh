#!/system/bin/sh

SELF_DIR=$(cd "$(dirname "$0")" 2>/dev/null && pwd) || exit 1
MODDIR="$SELF_DIR"
MODPATH="$MODDIR"
export MODDIR MODPATH
[ -f "$MODDIR/lib/common.sh" ] || exit 1
PARENT_MODDIR="${MODDIR%/core}"
. "$MODDIR/lib/common.sh"
. "$MODDIR/lib/battery.sh"

mkdir -p "$MODDIR/config" "$MODDIR/state" "$MODDIR/log" || exit 1
if [ ! -s "$MODDIR/config/settings.json" ]; then
    seed="$MODDIR/config/default_settings.json"
    [ -s "$seed" ] || seed="$MODDIR/assets/defaults/default_settings.json"
    [ -s "$seed" ] || { echo "工具箱 缺少默认 settings 配置" >&2; exit 1; }
    cp -f "$seed" "$MODDIR/config/settings.json" || exit 1
fi
if ! tc_settings_valid "$MODDIR/config/settings.json"; then
    echo "工具箱 settings.json 无效，保留原文件并拒绝初始化" >&2
    exit 1
fi

bt_detect_device
if [ "$BT_SUPPORTED" = "1" ]; then
    bt_deploy_payload || { echo "工具箱 电池 payload 部署失败" >&2; exit 1; }
    bt_set_kv dev_code "$BT_CODE" || exit 1
else
    bt_set_kv dev_code unsupported || exit 1
    bt_set_kv unlock 0 || exit 1
    bt_set_kv cloud_guard 0 || exit 1
    bt_set_kv freepps 0 || exit 1
fi
if [ -s "$PARENT_MODDIR/module.prop" ]; then
    for key in version versionCode; do
        value=$(grep -m1 "^$key=" "$PARENT_MODDIR/module.prop" 2>/dev/null)
        [ -n "$value" ] || continue
        sed -i "/^$key=/d" "$MODDIR/module.prop" 2>/dev/null
        printf '%s\n' "$value" >> "$MODDIR/module.prop"
    done
fi
rm -f "$MODDIR/stop" || exit 1
exit 0

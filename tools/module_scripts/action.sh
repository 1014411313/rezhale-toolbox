#!/system/bin/sh
# action.sh — Magisk/KernelSU 模块页的「执行」按钮：立即安装/更新 App。
MODDIR=${0%/*}
APK="$MODDIR/app/rezhale_toolbox.apk"
[ -f "$APK" ] || { echo "缺少 $APK"; exit 1; }
chmod 644 "$APK" 2>/dev/null
OUT=$(/system/bin/pm install -r "$APK" 2>&1)
echo "$OUT"
case "$OUT" in
    *Success*) echo "✓ App 已安装，去桌面找「热炸了工具箱」" ;;
    *INSTALL_FAILED_UPDATE_INCOMPATIBLE*|*signatures*)
        echo "✗ 签名冲突：请先卸载旧版 com.hyperos.xj，再点一次" ;;
    *) echo "✗ 安装失败，见上面输出" ;;
esac

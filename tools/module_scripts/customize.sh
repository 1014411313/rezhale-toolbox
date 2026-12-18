#!/system/bin/sh
# customize.sh — 安装期初始化：校验包 → 初始化 K5 → 安装 App → 修权限。
# 只依赖 K5 自带脚本，不引入旧外壳逻辑。

SKIPUNZIP=0
MODPATH=${MODPATH:-/data/adb/modules_update/rezhale_toolbox}
K5="$MODPATH/core"
APK="$MODPATH/app/rezhale_toolbox.apk"

print " - 热炸了工具箱 4.0（K5 + 新界面）"

# 1) 包完整性
[ "$(grep -cx 'id=rezhale_toolbox' "$MODPATH/module.prop" 2>/dev/null)" = 1 ] || {
    print " [!] module.prop 身份不符，停止安装"; exit 1; }
[ -f "$K5/init.sh" ] || { print " [!] 缺少 k5/init.sh（K5 本体不完整）"; exit 1; }
[ -f "$APK" ] || { print " [!] 缺少 app/rezhale_toolbox.apk"; exit 1; }

# 2) K5 初始化（生成 settings.json、探测机型、部署电池 payload）
mkdir -p "$K5/config" "$K5/state" "$K5/log"
if MODPATH="$K5" MODDIR="$K5" sh "$K5/init.sh"; then
    print " - K5 初始化完成"
else
    print " [!] K5 初始化失败：配置保留，模块仍会安装，开机后可看 k5/log"
fi

# 3) 安装 App
#    注意：安装器里的 pm 以 shell 身份运行，APK 必须先 644，否则读不到文件、静默失败。
_apk_ok=0
if [ -f "$APK" ]; then
    chmod 644 "$APK" 2>/dev/null
    _out=$(pm install -r "$APK" 2>&1); _rc=$?
    if [ "$_rc" = 0 ] && printf '%s' "$_out" | grep -q "Success"; then
        _apk_ok=1
        print " - App 已安装"
    elif printf '%s' "$_out" | grep -qi "INSTALL_FAILED_UPDATE_INCOMPATIBLE\|signatures do not match"; then
        print " [!] App 安装失败：与已装版本签名不一致"
        print "     处理：先卸载 com.hyperos.xj，再安装 /data/adb/modules/rezhale_toolbox/app/rezhale_toolbox.apk"
    else
        print " [!] 刷写期无法安装 App（安装器里 pm 常不可用）：重启后模块会自动装，或点模块页的「执行」按钮"
    fi
    if [ "$_apk_ok" = 1 ] && ! pm list packages 2>/dev/null | grep -q "package:com.hyperos.xj"; then
        _apk_ok=0
        print " [!] pm 报告成功但包列表里没有 com.hyperos.xj，请手动安装"
    fi
    # 兜底：复制一份到公共目录，装完可从文件管理器直接点安装
    if [ "$_apk_ok" != 1 ]; then
        _pub=/sdcard/Download/HyperOS_XJ_4.0.1.apk
        if cp -f "$APK" "$_pub" 2>/dev/null; then
            chmod 644 "$_pub" 2>/dev/null
            print "     已复制安装包到：$_pub（点一下即可安装）"
        fi
    fi
fi

# 4) 权限
set_perm_recursive "$MODPATH" 0 0 0755 0644 2>/dev/null
for _s in "$MODPATH/customize.sh" "$MODPATH/service.sh" "$MODPATH/post-fs-data.sh" \
          "$MODPATH/uninstall.sh" "$K5"/*.sh "$K5/scripts"/*.sh "$K5/scripts/battery"/*.sh \
          "$MODPATH/META-INF/com/google/android/update-binary"; do
    [ -f "$_s" ] && set_perm "$_s" 0 0 0755 2>/dev/null
done
[ -f "$K5/bin/freepps" ] && set_perm "$K5/bin/freepps" 0 0 0755 2>/dev/null
set_perm "$MODPATH/app/rezhale_toolbox.apk" 0 0 0644 2>/dev/null

if [ "$_apk_ok" = 1 ]; then
    print " - 模块与 App 均安装完成，重启后生效"
else
    print " - 模块已安装，但 App 未自动装上：请到 /sdcard/Download 找到 HyperOS_XJ_4.0.1.apk 手动安装"
fi

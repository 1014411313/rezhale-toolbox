#!/system/bin/sh
# xjapply.sh — 界面意图 → K5 真实执行。
#
# 用法：sh xjapply.sh <target> <value>
#   target 取值见文末映射表；value 为纯文本（布尔用 1/0）。
# 输出：单行结果
#   OK:<人类可读的生效说明>
#   ERR:<人类可读的失败原因>
#
# 约束：
#   - 只读写 K5 自己的配置文件，不猜机型、不写未知节点；
#   - 每个键写入前校验取值域，校验不过就整体拒绝；
#   - 配置文件用临时文件原子替换，避免写坏后连开机脚本都读不到；
#   - 脚本不执行界面传来的任意命令，只按 target 分支调用固定的 K5 入口。

MODDIR=/data/adb/modules/rezhale_toolbox
# K5 在模块里可能叫 k5/（现行发行布局）或 core/（旧底稿布局），按实际存在挑一个
K5=""
for _d in "$MODDIR/core" "$MODDIR/k5"; do
  [ -d "$_d" ] && { K5="$_d"; break; }
done
[ -n "$K5" ] || fail "K5 目录不存在（core/ 与 k5/ 都没有）"
# K5 的各脚本用 MODDIR/MODPATH 定位自己的 lib 与状态目录，必须显式传进去
MODDIR="$K5"
MODPATH="$K5"
export MODDIR MODPATH
SETTINGS="$K5/config/settings.json"

say() { printf '%s\n' "$1"; exit 0; }
fail() { printf 'ERR:%s\n' "$1"; exit 1; }

[ -d "$K5" ] || fail "K5 核心目录不存在：$K5（模块未安装或路径不同）"
[ -f "$SETTINGS" ] || fail "设置文件缺失：$SETTINGS"

TARGET="$1"
VALUE="$2"
[ -n "$TARGET" ] || fail "缺少 target"

# ---------------------------------------------------------------- 工具函数
is_bool() { case "$1" in 1|0|true|false) return 0 ;; esac; return 1; }
is_uint() { case "$1" in ''|*[!0-9]*) return 1 ;; esac; return 0; }
bool_json() { case "$1" in 1|true) printf 'true' ;; *) printf 'false' ;; esac; }

is_level() {
  case "$1" in unlimited|level_1|level_2|level_3|level_4|level_5) return 0 ;; esac
  return 1
}

# 单键写入（JSON 里该键必须已存在；不存在视为配置异常，不新建）
set_setting() {
  _k="$1"; _v="$2"
  _tmp="$SETTINGS.tmp.$$"
  awk -v k="$_k" -v v="$_v" '
    BEGIN { done = 0 }
    {
      if (!done && $0 ~ ("^[ \t]*\"" k "\"[ \t]*:")) {
        match($0, /^[ \t]*/)
        ind = substr($0, 1, RLENGTH)
        comma = ""
        if ($0 ~ /,[ \t]*$/) comma = ","
        printf "%s\"%s\": %s%s\n", ind, k, v, comma
        done = 1
        next
      }
      print
    }
    END { if (!done) exit 3 }
  ' "$SETTINGS" > "$_tmp" 2>/dev/null
  if [ $? -ne 0 ] || [ ! -s "$_tmp" ]; then
    rm -f "$_tmp"
    fail "写入 $_k 失败（键不存在或文件不可写）"
  fi
  # 结构自检：括号成对，避免半截文件覆盖原配置
  _open=$(tr -cd '{' < "$_tmp" | wc -c)
  _close=$(tr -cd '}' < "$_tmp" | wc -c)
  if [ "$_open" != "$_close" ]; then
    rm -f "$_tmp"
    fail "配置结构校验失败，已放弃写入（原文件未改动）"
  fi
  mv -f "$_tmp" "$SETTINGS" || { rm -f "$_tmp"; fail "配置替换失败"; }
  chmod 600 "$SETTINGS" 2>/dev/null
}

capture() { # 执行并把输出落临时文件：拉起的守护进程会继承 stdout，管道方式会永远等不到 EOF
  _tf="/data/local/tmp/.xjapply.$$"
  timeout 30 sh "$@" >"$_tf" 2>&1 </dev/null
  _rc=$?
  _out=$(cat "$_tf" 2>/dev/null)
  rm -f "$_tf"
}

last_warn() { # 取最后一条 “!” 开头的步骤提示
  printf '%s' "$_out" | grep -E '^[[:space:]]*[!]' | tail -n 1 | sed 's/^[[:space:]!]*//'
}

# K5 的 apply 在本机型上会“干了活但返回 1”，因此以回读状态为准
apply_power_soft() {
  capture "$K5/scripts/charge_power.sh" apply
  [ "$_rc" = 0 ] && return 0
  _st=$(sh "$K5/scripts/charge_power.sh" status 2>/dev/null)
  case "$_st" in *"开关=1"*) return 0 ;; esac
  return 1
}

run_k5() { # 执行 K5 入口，返回其输出与退出码
  _out=$(sh "$@" 2>&1)
  _rc=$?
  printf '%s' "$_out"
  return $_rc
}

apply_thermal() {
  run_k5 "$K5/scripts/thermal_core.sh" "$K5" apply >/dev/null 2>&1 ||
    fail "温控执行失败（thermal_core.sh apply 返回非零；可看 core/log）"
}

apply_power() {
  run_k5 "$K5/scripts/charge_power.sh" apply >/dev/null 2>&1 ||
    fail "充电功率执行失败（charge_power.sh apply 返回非零）"
}

# ---------------------------------------------------------------- 功率
case "$TARGET" in
  charge.power)
    # value: "full" 或 5–120 的整数
    if [ "$VALUE" = full ]; then
      set_setting power_on true
      set_setting power_mode '"inf"'
      apply_power_soft || fail "功率上限已写入，但下发未确认（charge_power.sh status 未见 开关=1）"
      say "功率上限已设为全速（仍保留系统保护）"
    fi
    is_uint "$VALUE" && [ "$VALUE" -ge 5 ] && [ "$VALUE" -le 120 ] ||
      fail "功率必须是 full 或 5–120"
    set_setting power_on true
    set_setting power_mode '"custom"'
    set_setting power_custom_w "$VALUE"
    _rc=0
    apply_power_soft || fail "功率上限已写入配置，但下发未确认（可稍后重试）"
    say "功率上限已设为 ${VALUE}W"
    ;;

  charge.power.off)
    set_setting power_on false
    sh "$K5/scripts/charge_power.sh" off >/dev/null 2>&1
    _st=$(sh "$K5/scripts/charge_power.sh" status 2>/dev/null)
    case "$_st" in
      *"开关=0"*) say "已恢复系统默认功率（不再限制上限）" ;;
      *) fail "配置已改为关闭，但下发未确认：$(printf '%s' "$_st" | head -1)" ;;
    esac
    ;;

  # ------------------------------------------------------------ 温控档位
  thermal.mode)
    case "$VALUE" in
      stock|default) set_setting default_mode '"default"' ;;
      unlimited) set_setting default_mode '"unlimited"' ;;
      level_1|level_2|level_3|level_4|level_5) set_setting default_mode "\"$VALUE\"" ;;
      *) fail "温控档位非法：$VALUE" ;;
    esac
    apply_thermal
    say "普通场景档位已应用：$VALUE"
    ;;

  thermal.enabled)
    is_bool "$VALUE" || fail "总开关只接受 1/0"
    set_setting enabled "$(bool_json "$VALUE")"
    apply_thermal
    say "温控场景引擎已$( [ "$VALUE" = 1 ] && echo 开启 || echo 关闭)"
    ;;

  # ------------------------------------------------------------ 充电场景
  scene.charge.enabled)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    set_setting charge_mode "$(bool_json "$VALUE")"
    apply_thermal
    say "充电场景已$( [ "$VALUE" = 1 ] && echo 开启 || echo 关闭)"
    ;;

  scene.charge.screenOn)
    is_level "$VALUE" || fail "亮屏档位非法"
    set_setting charge_level "\"$VALUE\""
    apply_thermal
    say "亮屏充电档位已应用：$VALUE"
    ;;

  scene.charge.screenOff)
    is_level "$VALUE" || fail "息屏档位非法"
    set_setting sleep_level "\"$VALUE\""
    apply_thermal
    say "息屏充电档位已应用：$VALUE"
    ;;

  # ------------------------------------------------------------ 定时窗口
  scene.schedule.enabled)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    # 关闭时把窗口折成 0/0，开启时保留原时段
    if [ "$VALUE" = 0 ]; then
      set_setting time_start 0
      set_setting time_end 0
    fi
    apply_thermal
    say "定时窗口已$( [ "$VALUE" = 1 ] && echo 开启 || echo 关闭)"
    ;;

  scene.schedule.from)
    is_uint "$VALUE" && [ "$VALUE" -le 23 ] || fail "起始小时需在 0–23"
    set_setting time_start "$VALUE"
    apply_thermal
    say "定时起始已设为 ${VALUE} 点"
    ;;

  scene.schedule.to)
    is_uint "$VALUE" && [ "$VALUE" -le 23 ] || fail "结束小时需在 0–23"
    set_setting time_end "$VALUE"
    apply_thermal
    say "定时结束已设为 ${VALUE} 点"
    ;;

  scene.schedule.level)
    is_level "$VALUE" || fail "时段档位非法"
    set_setting time_level "\"$VALUE\""
    apply_thermal
    say "时段档位已应用：$VALUE"
    ;;

  # ------------------------------------------------------------ 游戏场景
  scene.game.enabled)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    set_setting game_mode "$(bool_json "$VALUE")"
    apply_thermal
    say "游戏场景已$( [ "$VALUE" = 1 ] && echo 开启 || echo 关闭)"
    ;;

  scene.game.level)
    is_level "$VALUE" || fail "游戏档位非法"
    set_setting game_level "\"$VALUE\""
    apply_thermal
    say "游戏档位已应用：$VALUE"
    ;;

  scene.game.fps)
    is_uint "$VALUE" && [ "$VALUE" -le 144 ] || fail "帧率需在 0–144（0 表示不改）"
    set_setting game_fps "$VALUE"
    apply_thermal
    say "游戏帧率已设为 ${VALUE}"
    ;;

  scene.game.bypass)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    set_setting game_bypass "$(bool_json "$VALUE")"
    apply_thermal
    say "游戏时旁路已$( [ "$VALUE" = 1 ] && echo 开启 || echo 关闭)"
    ;;

  scene.game.apps)
    # value: 逗号分隔包名（可为空）
    case "$VALUE" in *\"*|*\\*) fail "应用列表含非法字符" ;; esac
    set_setting game_apps "\"$VALUE\""
    apply_thermal
    say "游戏应用列表已更新（$VALUE）"
    ;;

  # ------------------------------------------------------------ 三倍速
  boost.triple)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    set_setting hyperos4 "$(bool_json "$VALUE")"
    apply_thermal
    if [ "$VALUE" = 1 ]; then
      say "三倍速已开启（由温控守护维持系统属性）"
    else
      say "三倍速已关闭"
    fi
    ;;

  # ------------------------------------------------------------ 旁路
  bypass.mode)
    case "$VALUE" in
      off) printf '0' > "$K5/state/bypass_manual" 2>/dev/null ;;
      manual) printf '1' > "$K5/state/bypass_manual" 2>/dev/null ;;
      auto) rm -f "$K5/state/bypass_manual" 2>/dev/null ;;
      *) fail "旁路模式非法：$VALUE" ;;
    esac
    apply_thermal
    say "旁路模式已设为 $VALUE"
    ;;

  bypass.tempOn)
    is_uint "$VALUE" && [ "$VALUE" -le 60 ] || fail "温度阈值 0–60℃"
    set_setting bypass_temp_on "$VALUE"
    apply_thermal
    say "旁路开启温度已设为 ${VALUE}℃"
    ;;

  bypass.tempOff)
    is_uint "$VALUE" && [ "$VALUE" -le 60 ] || fail "温度阈值 0–60℃"
    set_setting bypass_temp_off "$VALUE"
    apply_thermal
    say "旁路回落温度已设为 ${VALUE}℃"
    ;;

  bypass.socThreshold)
    is_uint "$VALUE" && [ "$VALUE" -le 100 ] || fail "电量阈值 0–100"
    set_setting bypass_level "$VALUE"
    apply_thermal
    say "旁路电量阈值已设为 ${VALUE}%"
    ;;

  bypass.currentA)
    # value: 0.1–2.0（A），K5 存 µA
    _ua=$(awk -v v="$VALUE" 'BEGIN { if (v !~ /^[0-9]+(\.[0-9]+)?$/) exit 1; n = v * 1000000; if (n < 100000 || n > 2000000) exit 1; printf "%d", n }') ||
      fail "旁路电流需在 0.1–2.0A"
    set_setting bypass_current "$_ua"
    apply_thermal
    say "旁路电流上限已设为 ${VALUE}A"
    ;;

  # ------------------------------------------------------------ 电池
  battery.unlock)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    if [ "$VALUE" = 1 ]; then
      capture "$K5/scripts/battery/battery_unlock.sh" on
      _st=$(sh "$K5/scripts/battery/battery_unlock.sh" status 2>/dev/null)
      case "$_st" in
        *"BAA挂载  : active"*|*"解容开关 : 开启"*)
          if [ "$_rc" = 0 ]; then say "电池解容已开启"
          else _w=$(last_warn); say "电池解容已开启（部分步骤未完成${_w:+：$_w}）"; fi ;;
        *) fail "开启解容未生效：$(last_warn)" ;;
      esac
    else
      capture "$K5/scripts/battery/battery_unlock.sh" off
      _st=$(sh "$K5/scripts/battery/battery_unlock.sh" status 2>/dev/null)
      case "$_st" in
        *"解容开关 : 关闭"*)
          if [ "$_rc" = 0 ]; then say "电池解容已关闭"
          else _w=$(last_warn); say "电池解容已关闭（部分步骤未完成${_w:+：$_w}）"; fi ;;
        *) fail "关闭解容未确认：$(last_warn)" ;;
      esac
    fi
    ;;

  battery.sync)
    run_k5 "$K5/scripts/battery/battery_unlock.sh" sync >/dev/null 2>&1 ||
      fail "重新同步失败（battery_unlock.sh sync）"
    say "已重新同步解容状态"
    ;;

  battery.pss)
    case "$VALUE" in
      off)
        run_k5 "$K5/scripts/battery/battery_unlock.sh" pss off >/dev/null 2>&1 || fail "关闭 PSS 失败"
        run_k5 "$K5/scripts/battery/battery_unlock.sh" pssguard off >/dev/null 2>&1
        say "PSS 已关闭" ;;
      on)
        run_k5 "$K5/scripts/battery/battery_unlock.sh" pss on >/dev/null 2>&1 || fail "开启 PSS 失败"
        run_k5 "$K5/scripts/battery/battery_unlock.sh" pssguard off >/dev/null 2>&1
        say "PSS 已解锁" ;;
      guard)
        run_k5 "$K5/scripts/battery/battery_unlock.sh" pss on >/dev/null 2>&1 || fail "开启 PSS 失败"
        run_k5 "$K5/scripts/battery/battery_unlock.sh" pssguard on >/dev/null 2>&1 || fail "开启 PSS 守护失败"
        say "PSS 已开启并启用守护" ;;
      *) fail "PSS 模式非法：$VALUE" ;;
    esac
    ;;

  battery.freepps)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    if [ "$VALUE" = 1 ]; then
      run_k5 "$K5/scripts/battery/battery_freepps.sh" on >/dev/null 2>&1 ||
        fail "开启公版 PPS 失败（可能底层不支持）"
      say "公版 PPS 已开启"
    else
      run_k5 "$K5/scripts/battery/battery_freepps.sh" off >/dev/null 2>&1 ||
        fail "关闭公版 PPS 失败"
      say "公版 PPS 已关闭"
    fi
    ;;

  battery.cloudBlock)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    capture "$K5/scripts/battery/battery_cloud.sh" "$( [ "$VALUE" = 1 ] && echo on || echo off )"
    _st=$(sh "$K5/scripts/battery/battery_cloud.sh" status 2>/dev/null)
    if [ "$VALUE" = 1 ]; then
      case "$_st" in *"云控屏蔽 : 开"*) say "云控屏蔽已开启" ;; *) fail "云控屏蔽未确认：$(last_warn)" ;; esac
    else
      case "$_st" in *"云控屏蔽 : 关"*) say "云控屏蔽已关闭" ;; *) fail "云控屏蔽未确认：$(last_warn)" ;; esac
    fi
    ;;

  battery.fvGuard)
    is_bool "$VALUE" || fail "开关只接受 1/0"
    capture "$K5/scripts/battery/battery_unlock.sh" fv "$( [ "$VALUE" = 1 ] && echo on || echo off )"
    _st=$(sh "$K5/scripts/battery/battery_unlock.sh" status 2>/dev/null)
    _fv=$(printf '%s' "$_st" | sed -n 's/.*smart_fv : \([0-9]*\).*/\1/p' | head -n 1)
    if [ "$VALUE" = 1 ]; then
      case "$_fv" in
        1) say "满电电压守护已开启" ;;
        *) fail "满电电压守护未确认（smart_fv=${_fv:-未知}）$(last_warn)" ;;
      esac
    else
      case "$_fv" in
        0) say "满电电压守护已关闭" ;;
        *) fail "满电电压守护未确认（smart_fv=${_fv:-未知}）$(last_warn)" ;;
      esac
    fi
    ;;

  battery.cycleMask)
    # value: 1–9999 的整数，或 clear
    if [ "$VALUE" = clear ]; then
      capture "$K5/scripts/battery/battery_unlock.sh" cycle clear
      _cf=$(grep -E '^cycle_fake=' "$K5/config/battery.conf" 2>/dev/null | cut -d= -f2-)
      [ -z "$_cf" ] && say "循环伪装已清除"
      fail "循环伪装未能清除（cycle_fake=${_cf:-未知}）$(last_warn)"
    fi
    is_uint "$VALUE" && [ "$VALUE" -ge 1 ] && [ "$VALUE" -le 9999 ] ||
      fail "循环次数需在 1–9999"
    capture "$K5/scripts/battery/battery_unlock.sh" cycle "$VALUE"
    _cf=$(grep -E '^cycle_fake=' "$K5/config/battery.conf" 2>/dev/null | cut -d= -f2-)
    if [ "$_cf" = "$VALUE" ]; then
      say "循环伪装已设为 ${VALUE}"
    else
      fail "循环伪装未写入（cycle_fake=${_cf:-空}）$(last_warn)"
    fi
    ;;

  # ------------------------------------------------------------ DTBO
  dtbo.backup)
    _out=$(run_k5 "$K5/scripts/battery/battery_dtbo.sh" backup 2>&1)
    _rc=$?
    [ "$_rc" = 0 ] || fail "备份失败：${_out}"
    say "已备份当前分区：${_out}"
    ;;

  dtbo.flash)
    # value: 镜像绝对路径|槽位（可选）
    _img=${VALUE%%|*}
    _slot=${VALUE#*|}
    [ "$_slot" = "$VALUE" ] && _slot=""
    [ -f "$_img" ] || fail "镜像文件不存在：$_img"
    case "$_img" in
      /sdcard/*|/storage/*|/data/*) ;;
      *) fail "只允许刷写 /sdcard、/storage 或 /data 下的镜像" ;;
    esac
    if [ -n "$_slot" ]; then
      _out=$(run_k5 "$K5/scripts/battery/battery_dtbo.sh" flash "$_img" "$_slot" 2>&1)
    else
      _out=$(run_k5 "$K5/scripts/battery/battery_dtbo.sh" flash "$_img" 2>&1)
    fi
    _rc=$?
    [ "$_rc" = 0 ] || fail "刷入失败（分区未改动）：${_out}"
    say "DTBO 刷入完成：${_out}"
    ;;

  dtbo.restore)
    _backup=${VALUE}
    [ -n "$_backup" ] || fail "缺少备份标识"
    _out=$(run_k5 "$K5/scripts/battery/battery_dtbo.sh" flash "$_backup" 2>&1)
    _rc=$?
    [ "$_rc" = 0 ] || fail "恢复失败：${_out}"
    say "已从备份恢复：${_out}"
    ;;

  *)
    fail "未知操作：$TARGET"
    ;;
esac
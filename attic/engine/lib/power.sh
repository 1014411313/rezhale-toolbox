#!/system/bin/sh
# engine/lib/power.sh — 充电功率档执行。逻辑整理自解容工具箱的 power_limit /
# charge_power 与 common.sh 的直接控制节点，写节点全部在本进程内完成。

WIRED_CURR=${WIRED_CURR:-/sys/class/xm_power/charger/charger_thermal/wired_chg_curr}
WIRED_CURR2=${WIRED_CURR2:-/sys/class/xm_power/charger/charger_thermal/wired_chg_curr2}
WIRELESS_CURR=${WIRELESS_CURR:-/sys/class/xm_power/charger/charger_thermal/wireless_chg_curr}
WIRED_CTRL=${WIRED_CTRL:-/sys/class/xm_power/charger/charger_thermal/wired_ctrl_limit}
WIRELESS_CTRL=${WIRELESS_CTRL:-/sys/class/xm_power/charger/charger_thermal/wireless_ctrl_limit}
WIRED_TH=${WIRED_TH:-/sys/class/xm_power/charger/charger_thermal/wired_thermal_remove}
WIRELESS_TH=${WIRELESS_TH:-/sys/class/xm_power/charger/charger_thermal/wireless_thermal_remove}

device_current_cap_ma() {
  local target raw cap battery
  target=$1
  battery=${BAT:-/sys/class/power_supply/battery}
  raw=$(cat "$battery/constant_charge_current_max" 2>/dev/null)
  case "$raw" in ''|*[!0-9]*) printf '%s' "$target"; return 0 ;; esac
  [ "$raw" -ge 100000 ] && [ "$raw" -le 100000000 ] || { printf '%s' "$target"; return 0; }
  cap=$((raw / 1000))
  [ "$cap" -ge 300 ] || { printf '%s' "$target"; return 0; }
  [ "$target" -le "$cap" ] && cap=$target
  printf '%s' "$cap"
}

max_ma() {
  _m=$(cfg_get max_ma "")
  case "$_m" in
    ''|*[!0-9]*)
      _dev=$(cfg_get dev_code "")
      [ -n "$_dev" ] || _dev=$(getprop ro.product.vendor.device 2>/dev/null)
      [ -n "$_dev" ] || _dev=$(getprop ro.product.device 2>/dev/null)
      case "$_dev" in
        dada) _m=12000 ;;
        miro) _m=10250 ;;
        songyuan|pudding) _m=9200 ;;
        warsaw|myron|annibale|popsicle) _m=9000 ;;
        bixi) _m=6500 ;;
        *) _m=8000 ;;
      esac ;;
  esac
  printf '%s' "$_m"
}

read_voltage_uv() {
  for _p in /sys/class/power_supply/battery/voltage_now \
            /sys/class/power_supply/main/voltage_now \
            /sys/class/power_supply/usb/voltage_now; do
    _v=$(cat "$_p" 2>/dev/null)
    case "$_v" in ''|*[!0-9]*|0) continue ;; esac
    [ "$_v" -lt 1000 ] && continue
    [ "$_v" -lt 100000 ] && _v=$((_v * 1000))
    printf '%s' "$_v"
    return 0
  done
  printf '%s' 4000000
}

tier_watt() {
  case "$1" in
    inf) echo 0 ;;
    fast) _w=$(cfg_get fast_w 40) ;;
    mid) _w=$(cfg_get mid_w 25) ;;
    slow) _w=$(cfg_get slow_w 10) ;;
    ''|*[!0-9]*) _w=0 ;;
    *) _w=$1 ;;
  esac
  case "$_w" in ''|*[!0-9]*) _w=0 ;; esac
  echo "$_w"
}

watt_to_ma() {
  _w=$1 _uv=$2
  _ma=$(awk -v w="$_w" -v v="$_uv" 'BEGIN { printf "%d", w * 1e9 / v }')
  case "$_ma" in ''|*[!0-9]*) _ma=0 ;; esac
  _mx=$(max_ma)
  [ "$_ma" -gt "$_mx" ] && _ma=$_mx
  [ "$_ma" -lt 500 ] && _ma=500
  echo "$_ma"
}

power_valid_apl_cap_ma() {
  local cap
  cap=$1
  case "$cap" in ''|*[!0-9]*) return 1 ;; esac
  [ "${#cap}" -le 5 ] 2>/dev/null || return 1
  while [ "${cap#0}" != "$cap" ]; do cap=${cap#0}; done
  case "$cap" in ''|*[!0-9]*) return 1 ;; esac
  [ "${#cap}" -le 5 ] 2>/dev/null && [ "$cap" -ge 300 ] 2>/dev/null && [ "$cap" -le 20000 ] 2>/dev/null || return 1
  printf '%s' "$cap"
}

# inf 档的电流目标由 APL 决定（apl.sh 每拍写 $STATE/apl_target_ma）。
# 读不到目标（APL 关闭 / 让路 / 未插枪）返回非 0，调用方退回原有「不限速」行为。
apl_target_ma() {
  [ "$(cfg_get apl_enable 0)" = "1" ] || return 1
  _t=$(cat "$STATE/apl_target_ma" 2>/dev/null)
  case "$_t" in ''|*[!0-9]*) return 1 ;; esac
  # 锁温时目标会低于 2000mA（5W ≈ 1250mA），下限放到 300mA，否则会被当成「无目标」退回全速
  [ "$_t" -ge 300 ] || return 1
  if [ -n "$APL_LIB" ]; then
    if [ "$#" -gt 0 ]; then _c=$1; else _c=$(apl_ceiling_ma); fi
    _c=$(power_valid_apl_cap_ma "$_c") || return 1
    [ "$_t" -gt "$_c" ] && _t="$_c"
  fi
  [ "$_t" -ge 300 ] || return 1
  printf '%s' "$_t"
}

ctrl_level() {
  _w=$1
  [ "$_w" -ge 40 ] && { echo 0; return 0; }
  [ "$_w" -ge 30 ] && { echo 2; return 0; }
  [ "$_w" -ge 25 ] && { echo 4; return 0; }
  [ "$_w" -ge 20 ] && { echo 7; return 0; }
  [ "$_w" -ge 15 ] && { echo 10; return 0; }
  [ "$_w" -ge 10 ] && { echo 12; return 0; }
  echo 14
}

# inf 档的温控总闸：电池温度 ≥ thermal_ceil（默认 580 = 58.0℃）时把 wired_thermal_remove
# 交回驱动 DT 温控表；带滞回，避免在阈值附近反复翻转触发 PMIC 重协商。
power_thermal_target() {
  [ "${BAT_TEMP_VALID:-0}" = 1 ] || { printf '%s' 0; return 0; }
  _t=${BAT_TEMP:-0}
  case "${_t#-}" in ''|*[!0-9]*) printf '%s' 0; return ;; esac
  _on=$(cfg_get thermal_ceil 580)
  case "$_on" in ''|*[!0-9]*) _on=580 ;; esac
  _hyst=$(cfg_get thermal_ceil_hyst 30)
  case "$_hyst" in ''|*[!0-9]*) _hyst=30 ;; esac
  _f="$BT_STATE/thermal_gate"
  _st=$(cat "$_f" 2>/dev/null)
  if [ "$_t" -ge "$_on" ]; then
    printf '%s' 0 > "$_f" 2>/dev/null
    printf '%s' 0
    return
  fi
  if [ "$_st" = "0" ] && [ "$_t" -gt $((_on - _hyst)) ]; then
    printf '%s' 0
    return
  fi
  [ "$_st" = "0" ] && printf '%s' 1 > "$_f" 2>/dev/null
  printf '%s' 1
}

# 非 inf 档闭环反馈：系统会把电流节点"顶高"（实测低值压得住、中值被顶），开环写一次
# 对不准档位实际功率，这里按实测电池电流每 2 拍微调写入值，让它贴住目标。
power_closed_loop_ma() {
  _tier="$1" _want="$2"
  case "$_want" in ''|*[!0-9]*) printf '%s' "$_want"; return ;; esac
  _b="${BAT:-/sys/class/power_supply/battery}"
  _f="$BT_STATE/closed_loop"
  _c=$(cat "$_f" 2>/dev/null)
  _ct=${_c%%"|"*}
  _cn=${_c#*"|"}
  case "$_cn" in ''|*[!0-9]*) _cn="$_want" ;; esac
  [ "$_ct" = "$_tier" ] || _cn="$_want"
  case "$(cat "$_b/status" 2>/dev/null)" in
    Discharging|"Not charging")
      printf '%s|%s\n' "$_tier" "$_want" > "$_f.tmp" 2>/dev/null && mv -f "$_f.tmp" "$_f" 2>/dev/null
      printf '%s' "$_want"
      return ;;
  esac
  _i=$(cat "$_b/current_now" 2>/dev/null)
  case "$_i" in ''|*[!0-9-]*) printf '%s' "$_cn"; return ;; esac
  _i=${_i#-}
  _i=$((_i / 1000))
  if [ $(( ${TICK_N:-0} % 2 )) -eq 0 ]; then
    [ "$_i" -gt $((_want * 115 / 100)) ] && _cn=$((_cn * 80 / 100))
    [ "$_i" -lt $((_want * 85 / 100)) ] && _cn=$((_cn * 110 / 100))
  fi
  [ "$_cn" -gt "$_want" ] && _cn="$_want"
  _fl=$((_want * 25 / 100))
  [ "$_fl" -lt 400 ] && _fl=400
  [ "$_cn" -lt "$_fl" ] && _cn="$_fl"
  printf '%s|%s\n' "$_tier" "$_cn" > "$_f.tmp" 2>/dev/null && mv -f "$_f.tmp" "$_f" 2>/dev/null
  printf '%s' "$_cn"
}

power_thermal_limit_ma() {
  local want mode line temp now saved old_mode target last floor step boot saved_boot saved_want
  want=$1
  mode=$(cat "$CONFDIR/current_mode" 2>/dev/null)
  line=$(apl_level_temp_c "$mode")
  if [ "$(json_get charge_gov true)" != true ] || [ -z "$line" ]; then
    rm -f "$BT_STATE/power_thermal_ma" 2>/dev/null
    printf '%s' "$want"
    return 0
  fi
  [ "${BAT_TEMP_VALID:-0}" = 1 ] || {
    saved=$(cat "$BT_STATE/power_thermal_ma" 2>/dev/null)
    IFS='|' read -r old_mode target last saved_boot saved_want <<EOF
$saved
EOF
    case "$target" in ''|*[!0-9]*) target=$want ;; esac
    [ "$old_mode" = "$mode" ] || target=$want
    [ "$target" -le "$want" ] || target=$want
    printf '%s' "$target"
    return 0
  }
  temp=${BAT_TEMP:-}
  case "${temp#-}" in ''|*[!0-9]*) return 1 ;; esac
  now=${XJ_NOW:-$(date +%s)}
  boot=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
  saved=$(cat "$BT_STATE/power_thermal_ma" 2>/dev/null)
  IFS='|' read -r old_mode target last saved_boot saved_want <<EOF
$saved
EOF
  case "$target" in ''|*[!0-9]*) target=$want ;; esac
  case "$last" in ''|*[!0-9]*) last=0 ;; esac
  [ "$old_mode" = "$mode" ] && [ "$saved_boot" = "$boot" ] || { target=$want; last=0; }
  case "$saved_want" in
    ''|*[!0-9]*) ;;
    *) [ "$target" -lt "$saved_want" ] || target=$want ;;
  esac
  [ "$target" -le "$want" ] || target=$want
  case "${BAT_VOLT:-}" in ''|*[!0-9]*|0) return 1 ;; esac
  floor=$(awk -v v="$BAT_VOLT" 'BEGIN { printf "%d", 5e9 / v }')
  [ "$floor" -ge 300 ] || floor=300
  [ "$floor" -le "$want" ] || floor=$want
  if [ "$last" = 0 ] || [ "$now" -lt "$last" ] || [ $((now - last)) -ge 2 ]; then
    if [ "$temp" -ge $((line * 10)) ]; then
      step=$((target * 12 / 100)); [ "$step" -ge 150 ] || step=150
      target=$((target - step))
    elif [ "$temp" -le $(((line - 2) * 10)) ]; then
      step=$((target * 8 / 100)); [ "$step" -ge 100 ] || step=100
      target=$((target + step))
    fi
    last=$now
  fi
  [ "$target" -ge "$floor" ] || target=$floor
  [ "$target" -le "$want" ] || target=$want
  printf '%s|%s|%s|%s|%s\n' "$mode" "$target" "$last" "$boot" "$want" > "$BT_STATE/power_thermal_ma.tmp" 2>/dev/null &&
    mv -f "$BT_STATE/power_thermal_ma.tmp" "$BT_STATE/power_thermal_ma" 2>/dev/null || return 1
  printf '%s' "$target"
}

power_publish_target() {
  printf '%s' "$1" > "$BT_STATE/power_target_ma" 2>/dev/null
  if [ -n "$1" ] && [ "${BAT_VOLT:-0}" -gt 0 ]; then
    awk -v ma="$1" -v uv="$BAT_VOLT" 'BEGIN { printf "%.1f", ma * uv / 1e9 }' > "$BT_STATE/power_target_w" 2>/dev/null
  else
    rm -f "$BT_STATE/power_target_w" 2>/dev/null
  fi
  printf '%s' "$2" > "$BT_STATE/power_apply_state" 2>/dev/null
  [ "$2" = applied ] || rm -f "$BT_STATE/power_applied" 2>/dev/null
}

wnode() {
  [ -e "$1" ] || return 1
  [ -w "$1" ] || chmod 0664 "$1" 2>/dev/null
  { echo "$2" > "$1"; } 2>/dev/null
}

# ---------- 全局限流写入间隔（参照 charge_guard.sh 的 cg_gap_ok）----------
# 【为什么只用在 inf 档】inf 每次写电流节点都会让 PMIC 重协商 PD 契约，必须压住写入频率；
#   非 inf 档是「开环写目标 + power_closed_loop_ma 闭环微调」（每 2 拍修一次），
#   用 60 秒下限压住会让实际功率明显偏离目标值 —— 参照实现没有闭环这一路，所以不能照搬。
#   cg_last_write_ts 只由 inf 安顿路径更新，与 power_write_ts（非 inf 同签名节流）互不干扰。
CG_GAP_DEFAULT=60

# 返回 0 = 距上次写入已超过最小间隔，允许写；1 = 还在间隔内，拒绝。
cg_gap_ok() {
  # APL 硬故障紧急通道：apl.sh 判定 A 档硬故障时写 state/apl_urgent，
  #   放行一次绕过 60 秒下限（否则「立即退让」会被拖到最多 60 秒后才生效）。
  #   标志仅在本拍写入与验证全部成功后清除，失败时留给下拍重试。
  if [ -f "$STATE/apl_urgent" ]; then
    log "power: APL 紧急通道放行（绕过 cg_min_write_gap）"
    return 0
  fi
  _gap=$(cfg_get cg_min_write_gap "$CG_GAP_DEFAULT")
  case "$_gap" in ''|*[!0-9]*) _gap=$CG_GAP_DEFAULT ;; esac
  [ "$_gap" -gt 0 ] 2>/dev/null || _gap=$CG_GAP_DEFAULT
  _lw=$(cat "$BT_STATE/cg_last_write_ts" 2>/dev/null)
  case "$_lw" in ''|*[!0-9]*) _lw=0 ;; esac
  [ "$_lw" = "0" ] && return 0          # 从未写过 → 放行
  _now=$(date +%s)
  # 未来时间戳（系统时间被回拨 / 文件损坏）→ 清掉放行；mksh 的 $(( )) 是 32 位算术，
  #   直接相减会溢出成正数把限流静默废掉，所以先比大小。
  if [ "$_lw" -gt "$_now" ] 2>/dev/null; then
    rm -f "$BT_STATE/cg_last_write_ts" 2>/dev/null
    return 0
  fi
  _diff=$((_now - _lw))
  case "$_diff" in ''|*[!0-9]*) return 0 ;; esac
  [ "$_diff" -ge "$_gap" ] && return 0
  return 1
}

# 记录「inf 档刚刚真正写了电流节点」的时间戳；只在写入成功时调用。
cg_note_write() {
  date +%s > "$BT_STATE/cg_last_write_ts" 2>/dev/null
}

# 「已安顿 / 已封顶 / 失败计数」描述的是【本次开机】的驱动状态：重启后驱动会把节点复位，
#   留着旧标志会让 inf 档开机即自认已安顿 → 永久低功率。用 boot_id 识别新的一次开机并清掉。
power_boot_clear_stale() {
  _b=$(cat /proc/sys/kernel/random/boot_id 2>/dev/null)
  [ -n "$_b" ] || return 0
  [ "$_b" = "$(cat "$BT_STATE/power_boot_id" 2>/dev/null)" ] && return 0
  rm -f "$BT_STATE/inf_settled" "$BT_STATE/inf_settle_fail" "$BT_STATE/inf_node_capped" 2>/dev/null
  printf '%s' "$_b" > "$BT_STATE/power_boot_id" 2>/dev/null
}

save_orig_gate() {
  local c t
  [ ! -e "$WIRED_CTRL" ] || [ -f "$BT_STATE/power_orig_ctrl" ] || {
    c=$(cat "$WIRED_CTRL" 2>/dev/null)
    case "$c" in ''|*[!0-9]*) return 1 ;; esac
    printf '%s' "$c" > "$BT_STATE/power_orig_ctrl.tmp" 2>/dev/null &&
      mv -f "$BT_STATE/power_orig_ctrl.tmp" "$BT_STATE/power_orig_ctrl" || return 1
  }
  [ ! -e "$WIRED_TH" ] || [ -f "$BT_STATE/power_orig_th" ] || {
    t=$(cat "$WIRED_TH" 2>/dev/null)
    case "$t" in ''|*[!0-9]*) return 1 ;; esac
    printf '%s' "$t" > "$BT_STATE/power_orig_th.tmp" 2>/dev/null &&
      mv -f "$BT_STATE/power_orig_th.tmp" "$BT_STATE/power_orig_th" || return 1
  }
  return 0
}

restore_gate() {
  local failed=0 c t
  if [ -f "$BT_STATE/power_orig_ctrl" ]; then
    c=$(cat "$BT_STATE/power_orig_ctrl" 2>/dev/null)
    case "$c" in ''|*[!0-9]*) failed=1 ;;
      *) wnode "$WIRED_CTRL" "$c" && [ "$(cat "$WIRED_CTRL" 2>/dev/null)" = "$c" ] &&
           rm -f "$BT_STATE/power_orig_ctrl" || failed=1 ;;
    esac
  fi
  if [ -f "$BT_STATE/power_orig_th" ]; then
    t=$(cat "$BT_STATE/power_orig_th" 2>/dev/null)
    case "$t" in ''|*[!0-9]*) failed=1 ;;
      *) wnode "$WIRED_TH" "$t" && [ "$(cat "$WIRED_TH" 2>/dev/null)" = "$t" ] &&
           rm -f "$BT_STATE/power_orig_th" || failed=1 ;;
    esac
  fi
  [ "$failed" = 0 ]
}

power_current_valid() {
  case "$1" in ''|*[!0-9]*) return 1 ;; 0) return 0 ;; esac
  [ "$1" -ge 100000 ] && [ "$1" -le 100000000 ]
}

power_validate_current_nodes() {
  local node value
  for node in "$WIRED_CURR" "$WIRED_CURR2"; do
    [ -e "$node" ] || continue
    value=$(cat "$node" 2>/dev/null) || return 1
    power_current_valid "$value" || return 1
  done
  return 0
}

save_orig_current() {
  local node file value
  for node in "$WIRED_CURR" "$WIRED_CURR2"; do
    [ -e "$node" ] || continue
    file="$BT_STATE/power_orig_curr"
    [ "$node" != "$WIRED_CURR2" ] || file="$BT_STATE/power_orig_curr2"
    [ ! -s "$file" ] || continue
    value=$(cat "$node" 2>/dev/null)
    # 0 是该节点的驱动默认值，不能当可恢复的原厂值保存，但也不能阻断 power_apply：
    # restore_current 对 0 同样跳过，不会把 0 写回节点。
    case "$value" in ''|*[!0-9]*|0) continue ;; esac
    power_current_valid "$value" || return 1
    printf '%s' "$value" > "$file.tmp" 2>/dev/null && mv -f "$file.tmp" "$file" || return 1
  done
  return 0
}

restore_current() {
  local node file value failed=0
  for node in "$WIRED_CURR" "$WIRED_CURR2"; do
    file="$BT_STATE/power_orig_curr"
    [ "$node" != "$WIRED_CURR2" ] || file="$BT_STATE/power_orig_curr2"
    [ -f "$file" ] || continue
    value=$(cat "$file" 2>/dev/null)
    power_current_valid "$value" && [ "$value" != 0 ] || { failed=1; continue; }
    wnode "$node" "$value" && [ "$(cat "$node" 2>/dev/null)" = "$value" ] &&
      rm -f "$file" || failed=1
  done
  [ "$failed" = 0 ]
}

# 节点是否已符合期望值；$1=th $2=lv $3=ma(可空)。输出 1=符合 / 0=需要重写。
nodes_ok() {
  _th="$1" _lv="$2" _ma="$3" _ok=1
  _p=$WIRED_TH
  if [ -e "$_p" ] && [ "$(cat "$_p" 2>/dev/null)" != "$_th" ]; then _ok=0; fi
  _p=$WIRED_CTRL
  if [ -e "$_p" ] && [ "$(cat "$_p" 2>/dev/null)" != "$_lv" ]; then _ok=0; fi
  if [ -n "$_ma" ]; then
    # 电流节点回读容差 2%（下限 100µA）：驱动会对写入值做量化/裁剪（如 20000→19700），
    #   要求完全相等会每拍判「未生效」→ 每拍重写 → PD 重协商锯齿。
    [ -e "$WIRED_CURR" ] || _ok=0
    _want_uv=$((_ma * 1000))
    _tol_uv=$((_ma * 1000 / 50))
    [ "$_tol_uv" -lt 100 ] && _tol_uv=100
    for _p in "$WIRED_CURR" "$WIRED_CURR2"; do
      [ -e "$_p" ] || continue
      _now=$(cat "$_p" 2>/dev/null)
      case "$_now" in ''|*[!0-9]*) _ok=0; continue ;; esac
      if [ "${4:-0}" = 1 ] && [ "${_tier:-}" != inf ]; then
        [ "$_now" -le "$_want_uv" ] || _ok=0
      else
        _d=$((_now - _want_uv)); [ "$_d" -lt 0 ] && _d=$((0 - _d))
        [ "$_d" -le "$_tol_uv" ] || _ok=0
      fi
    done
  fi
  echo "$_ok"
}

power_rollback_nodes() {
  local failed=0
  if [ "$1" = 1 ]; then wnode "$WIRED_TH" "$5" >/dev/null 2>&1 || :; [ "$(cat "$WIRED_TH" 2>/dev/null)" = "$5" ] || failed=1; fi
  if [ "$2" = 1 ]; then wnode "$WIRED_CTRL" "$6" >/dev/null 2>&1 || :; [ "$(cat "$WIRED_CTRL" 2>/dev/null)" = "$6" ] || failed=1; fi
  if [ "$3" = 1 ]; then wnode "$WIRED_CURR" "$7" >/dev/null 2>&1 || :; [ "$(cat "$WIRED_CURR" 2>/dev/null)" = "$7" ] || failed=1; fi
  if [ "$4" = 1 ]; then wnode "$WIRED_CURR2" "$8" >/dev/null 2>&1 || :; [ "$(cat "$WIRED_CURR2" 2>/dev/null)" = "$8" ] || failed=1; fi
  [ "$failed" = 0 ]
}

# 应用一个功率档；inf=不限速，其余按瓦数换算电流写节点。
# inf：th=1（解除驱动 DT 温控）+ ctrl=0，电流节点只做一次性「安顿」。th 绝不能写 0：
#   驱动 DT 温控表一旦接管会把功率压到约 2W，此时电流节点写多少都没用（参考实现实测）。
#   所以 APL 目标只作安顿值，不改 th，也不进幂等签名 —— APL 每拍会变，进了签名就会
#   每拍重写 wired_chg_curr，而每次写都触发 PMIC 重协商 PD 契约（功率锯齿）。
# 其余档：th=0 + ctrl 阶梯 + 按瓦数换算电流。
power_apply() {
  local _old_th _old_ctrl _old_curr _old_curr2
  local _write_th _write_ctrl _write_curr _write_curr2 _rollback_failed _preflight_failed _safe_th
  local _prev_target _apl_base_ma _apl_raise _sig_tier _sig_th _sig_level _sig_ma _sig_apl
  local _hard_cap_ma _hard_cap_reduce _cap_node _cap_node_ma
  local _orig_curr_existed=0 _orig_curr2_existed=0 _orig_ctrl_existed=0 _orig_th_existed=0
  if ! power_validate_current_nodes; then
    if [ "${BAT_TEMP_VALID:-0}" = 1 ] && [ "$(power_thermal_target)" = 0 ] && [ -e "$WIRED_TH" ]; then
      _safe_th=$(cat "$WIRED_TH" 2>/dev/null)
      case "$_safe_th" in ''|*[!0-9]*) power_publish_target "" pending; return 1 ;; esac
      if [ "$_safe_th" != 0 ]; then
        save_orig_gate || { power_publish_target "" pending; return 1; }
        if ! wnode "$WIRED_TH" 0 || [ "$(cat "$WIRED_TH" 2>/dev/null)" != 0 ]; then
          power_publish_target "" pending
          return 1
        fi
      fi
    fi
    power_publish_target "" pending
    return 1
  fi
  if [ "${BAT_TEMP_VALID:-0}" != 1 ]; then
    if [ -e "$WIRED_TH" ]; then
      _old_th=$(cat "$WIRED_TH" 2>/dev/null)
      case "$_old_th" in ''|*[!0-9]*) power_publish_target "" pending; return 0 ;; esac
      save_orig_gate || { power_publish_target "" pending; return 1; }
      if ! wnode "$WIRED_TH" 0 || [ "$(cat "$WIRED_TH" 2>/dev/null)" != 0 ]; then
        wnode "$WIRED_TH" "$_old_th" >/dev/null 2>&1 || :
        if [ "$(cat "$WIRED_TH" 2>/dev/null)" = "$_old_th" ]; then
          power_publish_target "" failed
        else
          power_publish_target "" pending
        fi
        return 1
      fi
    fi
    power_publish_target "" failed
    return 1
  fi
  if [ -n "${BAT_VOLT:-}" ]; then
    case "$BAT_VOLT" in ''|*[!0-9]*|0) power_publish_target "" failed; return 1 ;; esac
  fi
  _tier=$(norm_power "$1")
  _th=1 _lv=0 _ma="" _apl_active=0 _thermal_active=0
  if [ "$_tier" = "inf" ]; then
    power_boot_clear_stale
    _hard_cap_ma=
    if [ -n "$APL_LIB" ] && [ "$(cfg_get apl_enable 0)" = 1 ]; then
      _hard_cap_ma=$(power_valid_apl_cap_ma "$(apl_ceiling_ma)") || {
        power_publish_target "" pending
        return 1
      }
      if _ma=$(apl_target_ma "$_hard_cap_ma"); then
        _apl_active=1
        rm -f "$BT_STATE/inf_settled" "$BT_STATE/inf_node_capped" "$BT_STATE/inf_settle_fail" 2>/dev/null
      else
        _ma=$_hard_cap_ma
      fi
    elif _ma=$(apl_target_ma); then
      _apl_active=1
      rm -f "$BT_STATE/inf_settled" "$BT_STATE/inf_node_capped" "$BT_STATE/inf_settle_fail" 2>/dev/null
    else
      _ma=$(apl_ceiling_ma)
    fi
    case "$_ma" in ''|*[!0-9]*|0) power_publish_target "" pending; return 1 ;; esac
    [ "$_ma" -ge 300 ] || { power_publish_target "" pending; return 1; }
    _th=$(power_thermal_target)
    # APL 目标属于 inf 控制状态；无 APL 时才使用一次性安顿语义。
    _sig="inf|${_th}|0|${_ma}|${_apl_active}"
    _chk=""
    if [ "$_apl_active" = "1" ]; then
      _chk="$_ma"
      if [ "$(cat "$BT_STATE/apl_target_fail" 2>/dev/null)" != "$_ma" ]; then
        rm -f "$BT_STATE/apl_target_fail" "$BT_STATE/apl_target_fail_count" "$BT_STATE/apl_target_fail_log" 2>/dev/null
      fi
    fi
  else
    # 离开 inf 档就清「已安顿」与失败计数，让下次回到全速重新算一次（生效档位已含 power_limit 约束）。
    rm -f "$BT_STATE/inf_settled" "$BT_STATE/inf_settle_fail" 2>/dev/null
    _w=$(tier_watt "$_tier")
    _uv=${BAT_VOLT:-$(read_voltage_uv)}
    _ma=$(watt_to_ma "$_w" "$_uv")
    _ma=$(device_current_cap_ma "$_ma")
    _ma=$(power_closed_loop_ma "$_tier" "$_ma")
    _ma=$(device_current_cap_ma "$_ma")
    _lv=$(ctrl_level "$_w")
    _th=0
    _sig="${_tier}|${_th}|${_lv}|${_ma}"
    _chk="$_ma"
  fi

  _before=$_ma
  _ma=$(power_thermal_limit_ma "$_ma") || { power_publish_target "" failed; return 1; }
  if [ "$_ma" != "$_before" ]; then
    _thermal_active=1
    rm -f "$BT_STATE/inf_settled" "$BT_STATE/inf_node_capped" "$BT_STATE/inf_settle_fail" 2>/dev/null
    _th=0
    _chk=$_ma
    _sig="${_tier}|${_th}|${_lv}|${_ma}|thermal"
  fi
  _prev_target=$(cat "$BT_STATE/power_target_ma" 2>/dev/null)
  if [ "$_thermal_active" = 1 ]; then
    printf '%s' 1 > "$BT_STATE/power_thermal_active.tmp" 2>/dev/null &&
      mv -f "$BT_STATE/power_thermal_active.tmp" "$BT_STATE/power_thermal_active" 2>/dev/null || {
        power_publish_target "$_ma" pending
        return 1
      }
  else
    rm -f "$BT_STATE/power_thermal_active" 2>/dev/null || {
      power_publish_target "$_ma" pending
      return 1
    }
  fi
  power_publish_target "$_ma" pending

  _prev=$(cat "$BT_STATE/power_sig" 2>/dev/null)
  _clamped_curr=$(cat "$WIRED_CURR" 2>/dev/null)
  _clamped_curr2=-
  [ ! -e "$WIRED_CURR2" ] || _clamped_curr2=$(cat "$WIRED_CURR2" 2>/dev/null)
  case "$_clamped_curr" in ''|*[!0-9]*) _clamped_curr= ;; esac
  case "$_clamped_curr2" in -|*[!0-9]*) [ "$_clamped_curr2" = - ] || _clamped_curr2= ;; esac
  case "$_prev" in
    *\|thermal) [ "$_thermal_active" = 1 ] || _chk=$_ma ;;
  esac
  _was_apl=0
  case "$_prev" in inf\|*\|*\|*\|1) _was_apl=1 ;; esac
  _apl_raise=0
  if [ "$_tier" = inf ] && [ "$_apl_active" = 1 ] && [ "$_thermal_active" != 1 ]; then
    IFS='|' read -r _sig_tier _sig_th _sig_level _sig_ma _sig_apl <<EOF
$_prev
EOF
    case "$_sig_ma" in ''|*[!0-9]*) _sig_ma=0 ;; esac
    case "$_prev_target" in ''|*[!0-9]*)
      case "$_sig_tier:$_sig_apl" in inf:1) _apl_base_ma=$_sig_ma ;; *) _apl_base_ma= ;; esac
      ;;
      *) _apl_base_ma=$_prev_target ;;
    esac
    case "$_apl_base_ma" in ''|*[!0-9]*) : ;;
      *) [ "$_ma" -gt "$_apl_base_ma" ] && [ "$_ma" -gt "$_sig_ma" ] && _apl_raise=1 ;;
    esac
  fi
  [ "$_tier" = "inf" ] && [ "$_apl_active" = "0" ] && [ "$_was_apl" = "1" ] && \
    rm -f "$BT_STATE/inf_settled" "$BT_STATE/inf_node_capped" "$BT_STATE/inf_settle_fail" 2>/dev/null
  _need=1
  if [ "$_tier" = inf ] && [ "$_apl_active" = 1 ] && [ "$_thermal_active" != 1 ] &&
     [ "$(nodes_ok "$_th" "$_lv" "$_chk" "$([ "$_thermal_active" = 1 ] && echo 1 || echo 0)")" = 1 ]; then
    _need=0
  fi
  if [ "$_prev" = "$_sig" ] && [ "$(nodes_ok "$_th" "$_lv" "$_chk" "$([ "$_thermal_active" = 1 ] && echo 1 || echo 0)")" = "1" ]; then
    _need=0
    if [ "$_tier" = "inf" ]; then
      # 无 APL 时仅在首次达到可用上限后安顿；APL 运行时始终按目标回读。
      if [ "$_apl_active" = "1" ]; then
        [ -f "$STATE/apl_urgent" ] && _need=1
      elif [ "$_thermal_active" != 1 ] && [ ! -f "$BT_STATE/inf_settled" ] && [ ! -f "$BT_STATE/inf_node_capped" ]; then
        _cur=$(cat "$WIRED_CURR" 2>/dev/null)
        case "$_cur" in ''|*[!0-9]*) _cur=0 ;; esac
        [ "$_cur" -ge 10000000 ] || _need=1
      fi
    fi
  fi
  if [ "$_need" = "0" ] && [ "$_thermal_active" = 1 ] && [ "$_tier" != inf ]; then
    _thermal_target_uv=$((_ma * 1000))
    case "$_clamped_curr" in ''|*[!0-9]*) _need=1 ;; *)
      [ "$_clamped_curr" -le "$_thermal_target_uv" ] || _need=1 ;;
    esac
    case "$_clamped_curr2" in -) : ;; ''|*[!0-9]*) _need=1 ;; *)
      [ "$_clamped_curr2" -le "$_thermal_target_uv" ] || _need=1 ;;
    esac
  fi
  if [ "$_need" = "0" ] && [ -n "$_hard_cap_ma" ]; then
    for _cap_node in "$WIRED_CURR" "$WIRED_CURR2"; do
      [ -e "$_cap_node" ] || continue
      _cap_node_ma=$(cat "$_cap_node" 2>/dev/null)
      case "$_cap_node_ma" in ''|*[!0-9]*) _need=1 ;; *)
        [ "$_cap_node_ma" -le $((_hard_cap_ma * 1000)) ] || _need=1 ;;
      esac
    done
  fi
  if [ "$_need" = "0" ]; then
    printf '%s' "$_sig" > "$BT_STATE/power_sig" 2>/dev/null
    if [ "$_tier" = inf ] && [ "$_apl_active" = 1 ] && [ -f "$STATE/apl_urgent" ]; then
      rm -f "$STATE/apl_urgent" 2>/dev/null
    fi
    [ "$(cat "$BT_STATE/power_applied" 2>/dev/null)" = "$_tier" ] ||
      printf '%s' "$_tier" > "$BT_STATE/power_applied" 2>/dev/null
    power_publish_target "$_ma" applied
    return 0
  fi

  _write_deferred=0
  _cur_write=0
  if [ "$_thermal_active" = 1 ]; then
    _cur_write=1
  elif [ "$_tier" = "inf" ]; then
    if [ "$_apl_active" = "1" ] && [ "$_th" = "1" ]; then
      _cur_write=1
    elif [ "$_th" = "1" ] && [ ! -f "$BT_STATE/inf_settled" ] && [ ! -f "$BT_STATE/inf_node_capped" ]; then
      case "$(cat "${BAT:-/sys/class/power_supply/battery}/status" 2>/dev/null)" in
        *Charging*|Full) _cur_write=1 ;;
      esac
    fi
  else
    _cur_write=1
  fi

  _preflight_failed=0
  if [ -e "$WIRED_TH" ]; then
    _old_th=$(cat "$WIRED_TH" 2>/dev/null)
    case "$_old_th" in ''|*[!0-9]*) _preflight_failed=1 ;; esac
  fi
  if [ -e "$WIRED_CTRL" ]; then
    _old_ctrl=$(cat "$WIRED_CTRL" 2>/dev/null)
    case "$_old_ctrl" in ''|*[!0-9]*) _preflight_failed=1 ;; esac
  fi
  if [ "$_cur_write" = 1 ] && [ -n "$_ma" ]; then
    if [ -e "$WIRED_CURR" ]; then
      _old_curr=$(cat "$WIRED_CURR" 2>/dev/null)
      case "$_old_curr" in ''|*[!0-9]*) _preflight_failed=1 ;; esac
    else
      _preflight_failed=1
    fi
    if [ -e "$WIRED_CURR2" ]; then
      _old_curr2=$(cat "$WIRED_CURR2" 2>/dev/null)
      case "$_old_curr2" in ''|*[!0-9]*) _preflight_failed=1 ;; esac
    fi
  fi
  if [ "$_preflight_failed" = 1 ]; then
    power_publish_target "$_ma" pending
    return 0
  fi

  _hard_cap_reduce=0
  if [ -n "$_hard_cap_ma" ]; then
    for _cap_node in "$WIRED_CURR" "$WIRED_CURR2"; do
      [ -e "$_cap_node" ] || continue
      _cap_node_ma=$(cat "$_cap_node" 2>/dev/null)
      case "$_cap_node_ma" in ''|*[!0-9]*) _cap_node_ma=0 ;; esac
      [ "$_cap_node_ma" -le $((_hard_cap_ma * 1000)) ] || _hard_cap_reduce=1
    done
  fi

  # 同档位（签名不变）但节点被驱动复位时按最小写间隔节流 —— 【仅非 inf】。
  #   inf 档的电流安顿走 cg_gap_ok 全局限流；非 inf 档签名里含闭环算出的 _ma，
  #   签名一变（闭环微调）立即写，不能被 60 秒下限压住，否则功率会偏离目标。
  if [ "$_prev" = "$_sig" ] && [ "$_tier" != "inf" ] && [ "$_thermal_active" != 1 ]; then
    _now=$(date +%s)
    _ts=$(cat "$BT_STATE/power_write_ts" 2>/dev/null)
    case "$_ts" in ''|*[!0-9]*) _ts=0 ;; esac
    _gap=$(cfg_get cg_min_write_gap 60)
    case "$_gap" in ''|*[!0-9]*) _gap=60 ;; esac
    [ $((_now - _ts)) -lt "$_gap" ] && return 0
  fi

  [ ! -f "$BT_STATE/power_orig_curr" ] || _orig_curr_existed=1
  [ ! -f "$BT_STATE/power_orig_curr2" ] || _orig_curr2_existed=1
  [ ! -f "$BT_STATE/power_orig_ctrl" ] || _orig_ctrl_existed=1
  [ ! -f "$BT_STATE/power_orig_th" ] || _orig_th_existed=1
  save_orig_current || { power_publish_target "$_ma" pending; return 0; }
  save_orig_gate || { power_publish_target "$_ma" pending; return 0; }
  _write_failed=0
  _write_th=0 _write_ctrl=0 _write_curr=0 _write_curr2=0

  # ---- 闸门节点（thermal_remove / ctrl_limit）----
  # 【为什么不受 60 秒下限约束】温控总闸翻转要即时生效（高温立即交回 DT 温控表），
  #   拖到 60 秒后就是持续高温充电；且写这两个节点不会触发 PMIC 重协商 PD 契约。
  if [ "$(nodes_ok "$_th" "$_lv" "" "$([ "$_thermal_active" = 1 ] && echo 1 || echo 0)")" = "0" ]; then
    if [ "$_th" = "1" ]; then
      if [ -e "$WIRED_TH" ]; then _write_th=1; wnode "$WIRED_TH" 1 || _write_failed=1; fi
      if [ -e "$WIRED_CTRL" ]; then _write_ctrl=1; wnode "$WIRED_CTRL" 0 || _write_failed=1; fi
    else
      if [ -e "$WIRED_TH" ]; then _write_th=1; wnode "$WIRED_TH" 0 || _write_failed=1; fi
      if [ -e "$WIRED_CTRL" ]; then _write_ctrl=1; wnode "$WIRED_CTRL" "$_lv" || _write_failed=1; fi
    fi
    [ "$_write_failed" = 1 ] || [ "$(nodes_ok "$_th" "$_lv" "" "$([ "$_thermal_active" = 1 ] && echo 1 || echo 0)")" = 1 ] || _write_failed=1
  fi

  # ---- 电流节点 ----
  # 【为什么分档处理】inf 档只做「进入时一次性安顿」：已安顿/已封顶就不再写，
  #   否则每次写都会让 PMIC 重协商 PD 契约（功率锯齿）。其余档按闭环值每拍写。
  #   只有真正充电（Charging/Full）才安顿：拔枪时驱动给的默认值插枪后保不住，落旗会永久卡低功率。
  _ma_written=0
  if [ "$_write_failed" != 1 ] && [ "$_cur_write" = "1" ] && [ -n "$_ma" ]; then
    # 【为什么只有 inf 过全局限流】inf 每次写都触发 PMIC 重协商 PD 契约，必须压住写入频率；
    #   非 inf 的闭环微调靠每 2 拍修正贴住目标，加 60 秒下限会让实际功率明显偏离目标值。
    _may_write=1
    # APL 上调与有效硬cap低于实际节点时立即写；普通降流及同目标驱动夹限仍走原60秒限频。
    if [ "$_tier" = "inf" ] && [ "$_thermal_active" != 1 ] &&
       [ "$_apl_raise" != 1 ] && [ "$_hard_cap_reduce" != 1 ]; then
      cg_gap_ok || { _may_write=0; _write_deferred=1; }
    fi
    if [ "$_may_write" = "1" ]; then
      _write_curr=1
      if wnode "$WIRED_CURR" $((_ma * 1000)); then
        _ma_written=1
      else
        _write_failed=1
      fi
      if [ -e "$WIRED_CURR2" ]; then
        _write_curr2=1
        if wnode "$WIRED_CURR2" $((_ma * 1000)); then
          :
        else
          _write_failed=1
        fi
      fi
    fi
    if [ "$_write_failed" != 1 ] && [ "$_ma_written" = 1 ] && [ "$_tier" = inf ]; then
      cg_note_write
    fi
  fi

  if [ "$_tier" = "inf" ] && [ "$_apl_active" = "1" ] && [ "$_th" = "1" ] && [ "$_ma_written" = "1" ]; then
    _after=$(cat "$WIRED_CURR" 2>/dev/null)
    case "$_after" in ''|*[!0-9]*) _after=0 ;; esac
    _want_uv=$((_ma * 1000))
    _tol_uv=$((_ma * 20))
    [ "$_tol_uv" -lt 100 ] && _tol_uv=100
    _delta=$((_after - _want_uv)); [ "$_delta" -lt 0 ] && _delta=$((0 - _delta))
    if [ "$_delta" -le "$_tol_uv" ]; then
      rm -f "$BT_STATE/apl_target_fail" "$BT_STATE/apl_target_fail_count" "$BT_STATE/apl_target_fail_log" 2>/dev/null
    else
      _failed_target=$(cat "$BT_STATE/apl_target_fail" 2>/dev/null)
      _fail_count=$(cat "$BT_STATE/apl_target_fail_count" 2>/dev/null)
      case "$_fail_count" in ''|*[!0-9]*) _fail_count=0 ;; esac
      if [ "$_failed_target" != "$_ma" ]; then
        _failed_target=$_ma
        _fail_count=0
        rm -f "$BT_STATE/apl_target_fail_log" 2>/dev/null
      fi
      _fail_count=$((_fail_count + 1))
      printf '%s' "$_failed_target" > "$BT_STATE/apl_target_fail" 2>/dev/null
      printf '%s' "$_fail_count" > "$BT_STATE/apl_target_fail_count" 2>/dev/null
      _now=$(date +%s)
      _last=$(cat "$BT_STATE/apl_target_fail_log" 2>/dev/null)
      case "$_last" in ''|*[!0-9]*) _last=0 ;; esac
      if [ "$_last" = "0" ] || [ $((_now - _last)) -ge 60 ]; then
        log "power: APL 目标 ${_ma}mA 回读未生效（节点 ${_after}µA，连续 ${_fail_count} 次）"
        printf '%s' "$_now" > "$BT_STATE/apl_target_fail_log" 2>/dev/null
      fi
    fi
  fi

  if [ "$_tier" = "inf" ] && [ "$_th" = "1" ] && [ "$_ma_written" = "1" ]; then
    if [ "$_tier" = "inf" ] && [ "$_apl_active" = "0" ]; then
      # 无 APL 时才把一次性安顿的回读结果锁定为本次开机状态。
      _after=$(cat "$WIRED_CURR" 2>/dev/null)
      case "$_after" in ''|*[!0-9]*) _after=0 ;; esac
      if [ "$_after" -ge 10000000 ]; then
        rm -f "$BT_STATE/inf_settle_fail" 2>/dev/null
        date +%s > "$BT_STATE/inf_settled" 2>/dev/null
        log "power: inf 安顿成功（节点 ${_after}µA，不再写电流节点）"
      else
        _fn=$(cat "$BT_STATE/inf_settle_fail" 2>/dev/null)
        case "$_fn" in ''|*[!0-9]*) _fn=0 ;; esac
        _fn=$((_fn + 1))
        printf '%s' "$_fn" > "$BT_STATE/inf_settle_fail" 2>/dev/null
        if [ "$_fn" -ge 3 ]; then
          printf '%s' "$_after" > "$BT_STATE/inf_node_capped" 2>/dev/null
          log "power: inf 电流节点上限 ${_after}µA(<10A)，本次开机不再写电流节点"
        else
          log "power: inf 安顿未生效（节点 ${_after}µA），60 秒后重试(${_fn}/3)"
        fi
      fi
    fi
  fi

  if [ "$_write_failed" = 1 ]; then
    _rollback_failed=0
    if [ "$_thermal_active" = 1 ]; then
      power_publish_target "$_ma" pending
      return 1
    fi
    if [ "$_hard_cap_reduce" = 1 ]; then
      if [ "$_thermal_active" != 1 ]; then
        power_rollback_nodes "$_write_th" "$_write_ctrl" 0 0 \
          "$_old_th" "$_old_ctrl" "$_old_curr" "$_old_curr2" || _rollback_failed=1
      fi
      power_publish_target "$_ma" pending
      return 1
    fi
    power_rollback_nodes "$_write_th" "$_write_ctrl" "$_write_curr" "$_write_curr2" \
      "$_old_th" "$_old_ctrl" "$_old_curr" "$_old_curr2" || _rollback_failed=1
    if [ "${_rollback_failed:-0}" = 1 ]; then
      power_publish_target "$_ma" pending
    else
      [ "$_orig_curr_existed" = 1 ] || rm -f "$BT_STATE/power_orig_curr" "$BT_STATE/power_orig_curr.tmp" 2>/dev/null
      [ "$_orig_curr2_existed" = 1 ] || rm -f "$BT_STATE/power_orig_curr2" "$BT_STATE/power_orig_curr2.tmp" 2>/dev/null
      [ "$_orig_ctrl_existed" = 1 ] || rm -f "$BT_STATE/power_orig_ctrl" "$BT_STATE/power_orig_ctrl.tmp" 2>/dev/null
      [ "$_orig_th_existed" = 1 ] || rm -f "$BT_STATE/power_orig_th" "$BT_STATE/power_orig_th.tmp" 2>/dev/null
      power_publish_target "$_ma" failed
    fi
    return 1
  fi
  if [ "$_write_deferred" = 1 ]; then
    power_publish_target "$_ma" pending
    return 0
  fi
  _hard_cap_readback_ok=1
  _thermal_readback_ok=1
  if [ -n "$_hard_cap_ma" ]; then
    for _cap_node in "$WIRED_CURR" "$WIRED_CURR2"; do
      [ -e "$_cap_node" ] || continue
      _cap_node_ma=$(cat "$_cap_node" 2>/dev/null)
      case "$_cap_node_ma" in ''|*[!0-9]*) _hard_cap_readback_ok=0 ;;
        *) [ "$_cap_node_ma" -le $((_hard_cap_ma * 1000)) ] || _hard_cap_readback_ok=0 ;;
      esac
    done
  fi
  if [ ! -e "$WIRED_CURR" ] || [ "$_hard_cap_readback_ok" != 1 ] || [ "$(nodes_ok "$_th" "$_lv" "$_chk" "$([ "$_thermal_active" = 1 ] && echo 1 || echo 0)")" != 1 ]; then
    if [ "$_thermal_active" = 1 ] && [ "$_tier" != inf ]; then
      power_publish_target "$_ma" pending
      return 0
    fi
    _now_uv=$(cat "$WIRED_CURR" 2>/dev/null)
    case "$_now_uv" in
      ''|*[!0-9]*)
        if [ "$_thermal_active" = 1 ]; then
          :
        elif [ "$_hard_cap_reduce" = 1 ]; then
          if [ "$_thermal_active" != 1 ]; then
            power_rollback_nodes "$_write_th" "$_write_ctrl" 0 0 \
              "$_old_th" "$_old_ctrl" "$_old_curr" "$_old_curr2" || :
          fi
        else
          power_rollback_nodes "$_write_th" "$_write_ctrl" "$_write_curr" "$_write_curr2" \
            "$_old_th" "$_old_ctrl" "$_old_curr" "$_old_curr2" || :
        fi
        power_publish_target "$_ma" pending
        return 0 ;;
    esac
    # 节点回读与请求不一致时不宣称已执行；保留请求目标并等待后续重试。
    case "$_ma" in ''|*[!0-9]*) power_publish_target "" pending ; return 0 ;; esac
    if [ "$_tier" != inf ] && [ "$(nodes_ok "$_th" "$_lv" "" "$([ "$_thermal_active" = 1 ] && echo 1 || echo 0)")" = 1 ]; then
      _readback_ok=1 _thermal_target_ok=1
      _want_uv=$((_ma * 1000))
      _tol_uv=$((_ma * 1000 / 50))
      [ "$_tol_uv" -lt 100 ] && _tol_uv=100
      for _p in "$WIRED_CURR" "$WIRED_CURR2"; do
        [ -e "$_p" ] || continue
        _actual=$(cat "$_p" 2>/dev/null)
        case "$_actual" in ''|*[!0-9]*) _readback_ok=0; break ;; esac
        if [ "$_thermal_active" = 1 ] && [ "$_tier" != inf ] && [ "$_actual" -gt "$_want_uv" ]; then
          _thermal_target_ok=0
        fi
      done
      if [ "$_readback_ok" = 1 ] && { [ "$_thermal_active" != 1 ] || [ "$_thermal_target_ok" = 1 ]; }; then
        printf '%s' "$_sig" > "$BT_STATE/power_sig" 2>/dev/null
        date +%s > "$BT_STATE/power_write_ts" 2>/dev/null
        _now_curr=$(cat "$WIRED_CURR" 2>/dev/null)
        _now_curr2=-
        [ ! -e "$WIRED_CURR2" ] || _now_curr2=$(cat "$WIRED_CURR2" 2>/dev/null)
        printf '%s|%s|%s' "$_sig" "$_now_curr" "$_now_curr2" > "$BT_STATE/power_clamped" 2>/dev/null
      elif [ "$_readback_ok" = 1 ] && [ "$_thermal_active" = 1 ]; then
        power_publish_target "$_ma" pending
        return 0
      else
        if [ "$_thermal_active" != 1 ]; then
          power_rollback_nodes "$_write_th" "$_write_ctrl" "$_write_curr" "$_write_curr2" \
            "$_old_th" "$_old_ctrl" "$_old_curr" "$_old_curr2" || :
        fi
        power_publish_target "$_ma" pending
        return 0
      fi
    fi
    power_publish_target "$_ma" pending
    return 0
  fi
  if [ "$_ma_written" = 1 ]; then
    rm -f "$STATE/apl_urgent" 2>/dev/null
  fi
  printf '%s' "$_sig" > "$BT_STATE/power_sig" 2>/dev/null
  printf '%s' "$_tier" > "$BT_STATE/power_applied" 2>/dev/null
  rm -f "$BT_STATE/power_clamped" 2>/dev/null
  power_publish_target "$_ma" applied
  # 非 inf 同签名节流用的时间戳；inf 档不读它（inf 用 cg_last_write_ts）。
  date +%s > "$BT_STATE/power_write_ts" 2>/dev/null
}

power_restore() {
  # ctrl / thermal_remove 还原为原厂值（有有效快照才写，无效不写）——
  #   之前无条件写 0 会把驱动原厂的非 0 限流/温控默认值抹掉。
  restore_gate || { power_publish_target "" failed; return 1; }
  restore_current || { power_publish_target "" failed; return 1; }
  rm -f "$BT_STATE/power_applied" "$BT_STATE/power_sig" "$BT_STATE/power_thermal_ma" \
    "$BT_STATE/power_target_ma" "$BT_STATE/power_target_w" \
    "$BT_STATE/inf_settled" "$BT_STATE/inf_node_capped" "$BT_STATE/inf_settle_fail" \
    "$BT_STATE/closed_loop" "$BT_STATE/cg_last_write_ts" "$BT_STATE/power_clamped" \
    "$BT_STATE/power_thermal_active" "$BT_STATE/power_thermal_active.tmp" 2>/dev/null || return 1
  printf '%s' idle > "$BT_STATE/power_apply_state" 2>/dev/null
}

power_status() {
  echo "tier=$(power_tier)"
  echo "applied=$(cat "$BT_STATE/power_applied" 2>/dev/null)"
  echo "wired_th=$(cat "$WIRED_TH" 2>/dev/null)"
  echo "wired_ctrl=$(cat "$WIRED_CTRL" 2>/dev/null)"
  echo "wired_curr=$(cat "$WIRED_CURR" 2>/dev/null)"
  echo "wireless_curr=$(cat "$WIRELESS_CURR" 2>/dev/null)"
}

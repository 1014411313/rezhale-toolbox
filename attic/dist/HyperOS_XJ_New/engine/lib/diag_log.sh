#!/system/bin/sh
# engine/lib/diag_log.sh — 常驻诊断采样记录器（挂在 xjdaemon 主循环内，无独立进程）。
# 参照 v3.12.9 diag_log.sh 的采样思路，但改为守护内嵌：每拍累积一行轻量采样到内存
# 缓冲，满 DIAG_BUF_MAX 行或距上次落盘 ≥ DIAG_FLUSH_SEC 秒时整段落盘。
# 采样复用 sample() 的全局变量，按需读取充电节点。
# 超过 DIAG_MAX_BYTES 截尾保留末尾（tail -c），防止日志无限增长占满 DATA 分区；
# 按「只留最近 1 天」的裁剪由 lib/retention.sh 每天执行一次。

DIAG_LOG="$LOGDIR/diag_samples.log"
DIAG_NODE_WIRED_CURR=/sys/class/xm_power/charger/charger_thermal/wired_chg_curr
DIAG_USB_SUPPLY=/sys/class/power_supply/usb
DIAG_USB_IBUS=/sys/class/qcom-battery/ibus_total
DIAG_QCOM_SUPPLY=/sys/class/qcom-battery
DIAG_CHARGER_COMMON=/sys/class/xm_power/charger/charger_common
DIAG_BUF_MAX=60          # 缓冲行数上限（3s/拍约 3 分钟、充电 1s/拍约 1 分钟必落一次）
DIAG_FLUSH_SEC=30        # 两次落盘的最小间隔（秒）
DIAG_MAX_BYTES=$((4 * 1024 * 1024))   # 体积上限（约容纳 1 天采样；按天裁剪由 retention.sh 负责）
DIAG_TAIL_BYTES=$((2 * 1024 * 1024))  # 截尾后保留的末尾字节数

DIAG_BUF=""
DIAG_BUF_N=0
DIAG_LAST_FLUSH=0
DIAG_HEADER_DONE=0
# 充电器侧缓列（电压/电流/标称功率）：每 10 拍刷一次，避免每拍 3 次额外 fork
DIAG_CV="-"; DIAG_CI="-"; DIAG_CP="-"

DIAG_WIRELESS_SUPPLY=/sys/class/power_supply/wireless
DIAG_WIRELESS_LAST=""
DIAG_CHARGE_LAST=""
DIAG_SCENE_LAST=""
DIAG_SCENE_AT=-60
DIAG_SCENE_CONFIG=""
DIAG_SCENE_CONFIG_ID=-
DIAG_SCENE_RETRY_AT=-60

diag_scene_tick() {
  local key now mode values field value
  [ "$XJ_READONLY" = 1 ] && return 0
  now=${XJ_NOW:-0}
  [ "$now" -ge "${DIAG_SCENE_RETRY_AT:--60}" ] || return 0
  mode=
  { IFS= read -r mode < "$CONFDIR/current_mode"; } 2>/dev/null
  mode=${mode:--}
  key="$XJ_CONFIG_SIGNATURE|$*|$mode|${USB_PRESENT_RAW:--}:${USB_ONLINE_RAW:--}:${WIRELESS_PRESENT_RAW:--}:${WIRELESS_ONLINE_RAW:--}|$USB_CONNECTED:$WIRELESS_CONNECTED:$IS_CHARGING:${BAT_TEMP_VALID:--}:${MTK_MODE:--}"
  if [ "$key" = "$DIAG_SCENE_LAST" ] && [ $((now - DIAG_SCENE_AT)) -lt 60 ]; then
    return 0
  fi
  if [ "${XJ_CONFIG_SIGNATURE:-}" != "$DIAG_SCENE_CONFIG" ]; then
    DIAG_SCENE_CONFIG_ID=$(printf '%s' "$XJ_CONFIG_SIGNATURE" | cksum)
    DIAG_SCENE_CONFIG_ID=${DIAG_SCENE_CONFIG_ID%% *}
    DIAG_SCENE_CONFIG=$XJ_CONFIG_SIGNATURE
  fi
  values=
  for field in "uptime=$now" "cfg_sig=$DIAG_SCENE_CONFIG_ID" "reason=$1" \
    "selected=$2" "pre_guard=$3" "guarded=$4" "mode=$mode" "apply_rc=$5" "screen=${6:--}" \
    "usb_present=${USB_PRESENT_RAW:--}" "usb_online=${USB_ONLINE_RAW:--}" \
    "wireless_present=${WIRELESS_PRESENT_RAW:--}" "wireless_online=${WIRELESS_ONLINE_RAW:--}" \
    "usb_connected=$USB_CONNECTED" "wireless_connected=$WIRELESS_CONNECTED" "charging=$IS_CHARGING" \
    "temp_0.1C=$BAT_TEMP" "temp_valid=${BAT_TEMP_VALID:--}" "mtk=${MTK_MODE:--}" \
    "default_mode=$(json_get default_mode default)" "charge_mode=$(json_get charge_mode true)" \
    "charge_level=$(json_get charge_level unlimited)" "sleep_level=$(json_get sleep_level '')" \
    "time_start=$(json_get time_start 0)" "time_end=$(json_get time_end 0)" "time_level=$(json_get time_level level_1)"; do
    value=${field#*=}
    case "$value" in '') value=- ;; *[!A-Za-z0-9_.:+-]*) value=invalid ;; esac
    [ "${#value}" -le 96 ] || value=invalid
    values="$values ${field%%=*}=$value"
  done
  DIAG_SCENE_LAST=$key
  DIAG_SCENE_AT=$now
  if ! { printf '%s event=scene%s\n' "$(date '+%F %T')" "$values" >> "$LOGDIR/diag_charge.log"; } 2>/dev/null; then
    DIAG_SCENE_RETRY_AT=$((now + 60))
    return 0
  fi
  DIAG_SCENE_RETRY_AT=-60
  if [ "$(wc -c < "$LOGDIR/diag_charge.log" 2>/dev/null)" -gt 262144 ]; then
    tail -n 500 "$LOGDIR/diag_charge.log" > "$LOGDIR/diag_charge.log.cut.$$" \
      && mv -f "$LOGDIR/diag_charge.log.cut.$$" "$LOGDIR/diag_charge.log" \
      || rm -f "$LOGDIR/diag_charge.log.cut.$$"
  fi
  return 0
}

diag_wireless_read() {
  _dw_value=-
  if [ -r "$1" ] && IFS= read -r _dw_raw < "$1"; then
    case "${_dw_raw#-}" in ''|*[!0-9]*) ;; *) _dw_value=$_dw_raw ;; esac
  fi
}

diag_usb_read_current() {
  DIAG_CI=$(cat "$DIAG_USB_SUPPLY/current_now" 2>/dev/null)
  case "$DIAG_CI" in ''|*[!0-9-]*) DIAG_CI=- ;; esac
  case "$DIAG_CI" in 0|-)
    _di=$(cat "$DIAG_USB_SUPPLY/input_current_now" 2>/dev/null)
    case "$_di" in ''|*[!0-9-]*|0) _di= ;; esac
    if [ -n "$_di" ]; then
      DIAG_CI=$_di
    elif [ -r "$DIAG_USB_IBUS" ]; then
      IFS= read -r _di < "$DIAG_USB_IBUS"
      case "$_di" in ''|*[!0-9]*) ;; *) [ "$_di" -gt 0 ] && DIAG_CI=$((_di * 1000)) ;; esac
    fi
    ;;
  esac
}

diag_wireless_tick() {
  diag_wireless_read "$DIAG_WIRELESS_SUPPLY/online"; _dw_online=$_dw_value
  diag_wireless_read "$DIAG_WIRELESS_SUPPLY/present"; _dw_present=$_dw_value
  case "$_dw_online" in 0|1) ;; *) _dw_online=- ;; esac
  case "$_dw_present" in 0|1) ;; *) _dw_present=- ;; esac
  if [ "$_dw_online:$_dw_present" = '-:-' ]; then
    [ -n "$DIAG_WIRELESS_LAST" ] || return 0
    _dw_key=""
  else
    _dw_key="$_dw_online:$_dw_present:$1:$IS_CHARGING"
  fi
  [ "$_dw_key" != "$DIAG_WIRELESS_LAST" ] || return 0
  diag_wireless_read "$DIAG_WIRELESS_SUPPLY/voltage_now"; _dw_voltage=$_dw_value
  diag_wireless_read "$DIAG_WIRELESS_SUPPLY/current_now"; _dw_current=$_dw_value
  diag_wireless_read "${WIRELESS_CURR:-}"; _dw_limit=$_dw_value
  diag_wireless_read "${WIRELESS_TH:-}"; _dw_thermal=$_dw_value
  diag_wireless_read "${WIRELESS_CTRL:-}"; _dw_control=$_dw_value
  _dw_log="$LOGDIR/diag_wireless.log"
  printf '%s online=%s present=%s charging=%s mode=%s voltage_now_raw=%s current_now_raw=%s wireless_chg_curr_raw=%s wireless_thermal_remove=%s wireless_ctrl_limit=%s\n' \
    "$(date '+%F %T')" "$_dw_online" "$_dw_present" "$IS_CHARGING" "$1" \
    "$_dw_voltage" "$_dw_current" "$_dw_limit" "$_dw_thermal" "$_dw_control" >> "$_dw_log" || return 0
  DIAG_WIRELESS_LAST=$_dw_key
  if [ "$(wc -c < "$_dw_log")" -gt 262144 ]; then
    tail -n 500 "$_dw_log" > "$_dw_log.cut.$$" && mv -f "$_dw_log.cut.$$" "$_dw_log" \
      || rm -f "$_dw_log.cut.$$"
  fi
  return 0
}

diag_charge_tick() {
  _dc_values=""
  for _dc_node in \
    "$DIAG_USB_SUPPLY/online" \
    "$DIAG_USB_SUPPLY/present" \
    "$DIAG_USB_SUPPLY/type" \
    "$DIAG_USB_SUPPLY/real_type" \
    "$DIAG_USB_SUPPLY/voltage_now" \
    "$DIAG_USB_SUPPLY/voltage_max" \
    "$DIAG_USB_SUPPLY/current_now" \
    "$DIAG_USB_SUPPLY/input_current_now" \
    "$DIAG_USB_SUPPLY/current_max" \
    "$DIAG_QCOM_SUPPLY/pd_verifed" \
    "$DIAG_QCOM_SUPPLY/quick_charge_type" \
    "$DIAG_QCOM_SUPPLY/real_type" \
    "$DIAG_QCOM_SUPPLY/usb_real_type" \
    "$DIAG_QCOM_SUPPLY/power_max" \
    "$DIAG_CHARGER_COMMON/power_max"; do
    _dc_value=-
    if [ -r "$_dc_node" ] && IFS= read -r _dc_raw < "$_dc_node"; then
      case "$_dc_raw" in *[!A-Za-z0-9_.+-]*) _dc_value=- ;; *) [ -n "$_dc_raw" ] && _dc_value=$_dc_raw ;; esac
    fi
    _dc_values="$_dc_values ${_dc_node##*/}=$_dc_value"
  done
  _dc_state="$IS_CHARGING:${_m:--}$_dc_values"
  [ "$_dc_state" != "$DIAG_CHARGE_LAST" ] || return 0
  printf '%s charging=%s mode=%s temp_0.1C=%s battery_current_uA=%s%s\n' \
    "$(date '+%F %T')" "$IS_CHARGING" "${_m:--}" "$BAT_TEMP" "$BAT_CUR" "$_dc_values" \
    >> "$LOGDIR/diag_charge.log" 2>/dev/null || return 0
  DIAG_CHARGE_LAST=$_dc_state
  if [ "$(wc -c < "$LOGDIR/diag_charge.log")" -gt 262144 ]; then
    tail -n 500 "$LOGDIR/diag_charge.log" > "$LOGDIR/diag_charge.log.cut.$$" \
      && mv -f "$LOGDIR/diag_charge.log.cut.$$" "$LOGDIR/diag_charge.log" \
      || rm -f "$LOGDIR/diag_charge.log.cut.$$"
  fi
}

diag_log_tick() {
  # 功率 uW = mV × mA（uV/1000 × uA/1000），电量为负值（放电）时结果同为负。
  # 空值字段填 "-" 占位：空字符串会让空格分隔的列错位，离线分析没法对列。
  _uw=$(( (BAT_VOLT / 1000) * (BAT_CUR / 1000) ))
  _wc=$(cat "$DIAG_NODE_WIRED_CURR" 2>/dev/null); [ -n "$_wc" ] || _wc=-
  if [ $((DIAG_BUF_N % 10)) -eq 0 ]; then
    DIAG_CV=$(cat "$DIAG_USB_SUPPLY/voltage_now" 2>/dev/null); [ -n "$DIAG_CV" ] || DIAG_CV=-
    DIAG_CP=$(cat /sys/class/xm_power/charger/charger_common/power_max 2>/dev/null); [ -n "$DIAG_CP" ] || DIAG_CP=-
  fi
  diag_usb_read_current
  _m=$(cat "$CONFDIR/current_mode" 2>/dev/null); [ -n "$_m" ] || _m=-
  diag_wireless_tick "$_m"
  _pa=$(cat "$BT_STATE/power_applied" 2>/dev/null); [ -n "$_pa" ] || _pa=-
  _ps=$(cat "$BT_STATE/power_sig" 2>/dev/null); [ -n "$_ps" ] || _ps=-
  # 电池样本沿用原有列结构，段头记录落盘时间。
  DIAG_BUF="${DIAG_BUF}${BAT_CAP} ${BAT_CUR} ${BAT_VOLT} ${BAT_TEMP} ${_uw} ${IS_CHARGING} ${_wc} ${DIAG_CV} ${DIAG_CI} ${DIAG_CP} ${_m} ${_pa} ${_ps}
"
  DIAG_BUF_N=$((DIAG_BUF_N + 1))
  _due=0
  if [ "$DIAG_BUF_N" -ge "$DIAG_BUF_MAX" ]; then
    _due=1
  else
    _now=${XJ_NOW:-$(date +%s)}
    case "$DIAG_LAST_FLUSH" in ''|*[!0-9]*) DIAG_LAST_FLUSH=0 ;; esac
    [ $((_now - DIAG_LAST_FLUSH)) -ge "$DIAG_FLUSH_SEC" ] && _due=1
  fi
  [ "$_due" = "1" ] || return 0
  {
    # 段头带落盘时间；首次落盘补一行表头，方便离线看列含义
    [ "$DIAG_HEADER_DONE" = "1" ] || {
      printf '# soc cur_uA volt_uV temp_0.1C power_uW charging wired_chg_curr charger_v_uV usb_cur_uA charger_pmax mode applied power_sig\n'
      DIAG_HEADER_DONE=1
    }
    printf '# %s\n' "$(date '+%F %T')"
    printf '%s' "$DIAG_BUF"
  } >> "$DIAG_LOG" 2>/dev/null
  DIAG_BUF=""
  DIAG_BUF_N=0
  DIAG_LAST_FLUSH=${XJ_NOW:-$(date +%s)}
  # 体积控制：超限截尾保留末尾（wc/tail 各一次 fork，仅落盘时发生）
  _sz=$(wc -c < "$DIAG_LOG" 2>/dev/null)
  case "$_sz" in ''|*[!0-9]*) return 0 ;; esac
  if [ "$_sz" -gt "$DIAG_MAX_BYTES" ]; then
    _tmp="$DIAG_LOG.cut.$$"
    tail -c "$DIAG_TAIL_BYTES" "$DIAG_LOG" > "$_tmp" 2>/dev/null \
      && mv -f "$_tmp" "$DIAG_LOG" \
      || rm -f "$_tmp" 2>/dev/null
  fi
  return 0
}

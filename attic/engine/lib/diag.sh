#!/system/bin/sh
# engine/lib/diag.sh — 日志查看与诊断打包。
# 被 xjctl.sh 在 `log` / `diag` 分支内 source；依赖 env.sh 的 MODDIR/CONFDIR/LOGDIR。
# 增补采集：state/、runtime.txt（daemon 存活）、sysfs.txt、thermal_dir.txt、
# module_state.txt、settings_conf.txt、dmesg_tail.txt；新增项同样过滤敏感名、逐项容错。

# 工具箱底层 配置仅输出已知标量；旧 settings.json 沿用敏感键值替换。
diag_sanitize_json() {
  if [ "${3:-}" = k5 ]; then
    awk '
      BEGIN { RS="[,{}\n]"; print "{" }
      /^[[:space:]]*"[a-z0-9_]+"[[:space:]]*:/ {
        key=$0; sub(/^[[:space:]]*"/, "", key); sub(/".*/, "", key)
        value=$0; sub(/^[[:space:]]*"[a-z0-9_]+"[[:space:]]*:[[:space:]]*/, "", value)
        sub(/[[:space:]]*$/, "", value)
        ok=0
        if (key ~ /^(enabled|charge_mode|game_mode|game_bypass|hyperos4|power_on)$/) ok=(value ~ /^(true|false)$/)
        if (key ~ /^(schema|time_start|time_end|game_fps|bypass_temp_on|bypass_temp_off|bypass_level|bypass_current|power_custom_w)$/) ok=(value ~ /^-?(0|[1-9][0-9]*)$/)
        if (key ~ /^(default_mode|charge_level|sleep_level|time_level|game_level|power_mode)$/) ok=(value ~ /^"(default|unlimited|level_[1-5]|inf|custom)"$/)
        if (ok) { printf "%s  \"%s\": %s", (n++ ? ",\n" : ""), key, value }
      }
      END { print "\n}" }
    ' "$1" > "$2"
    return $?
  fi
  awk '
    {
      line = $0
      if (match(line, /^[[:space:]]*"[^"]+"[[:space:]]*:[[:space:]]*/)) {
        key = substr(line, RSTART, RLENGTH)
        sub(/^[[:space:]]*"/, "", key)
        sub(/"[[:space:]]*:[[:space:]]*$/, "", key)
        lk = tolower(key)
        if (lk ~ /(token|secret|password|passwd|credential|api_?key|private|imei|serial|(^|_)sn($|_))/) {
          prefix = substr(line, 1, RSTART + RLENGTH - 1)
          rest = substr(line, RSTART + RLENGTH)
          comma = (rest ~ /,[[:space:]]*$/) ? "," : ""
          line = prefix "\"***\"" comma
        }
      }
      print line
    }
  ' "$1" > "$2"
}

diag_is_sensitive_name() {
  case "$1" in
    *token*|*secret*|*password*|*passwd*|*credential*|*api?key*|*secret_key*|*_private_key*|*.key|*imei*|*serial*) return 0 ;;
  esac
  return 1
}

# 工具箱底层 与旧状态树共享预算；不跟随链接，避免把根目录外的文件带进包。
diag_collect_tree() {
  local src="$1" dest="$2" depth="${3:-0}" mode="${4:-}" f name real size cap copied
  [ "$_diag_stop" -eq 0 ] || return 0
  [ ! -L "$src" ] && [ -d "$src" ] || return 0
  real=$(readlink -f "$src" 2>/dev/null) || return 0
  case "$real/" in "$_diag_root/"*) ;; *) return 0 ;; esac
  if [ "$depth" -ge 32 ]; then
    printf '截断：目录深度达到 32，未采集 %s\n' "$dest" >> "$_diag_notice"
    return 0
  fi
  for f in "$src"/* "$src"/.[!.]* "$src"/..?*; do
    [ ! -L "$f" ] || continue
    name=${f##*/}
    name=$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]')
    case "$name" in *tmp*|*frag*|cloud_quarantine) continue ;; esac
    diag_is_sensitive_name "$name" && continue
    if [ "$mode" = k5_config ]; then
      case "$name" in settings.json|battery.conf|status.json|core.pid|service.pid|.heartbeat|power_state|current_mode|bypass_active) ;; *) continue ;; esac
      [ ! -d "$f" ] || continue
    elif [ "$mode" = k5_log ]; then
      case "$name" in core.log|service.log|battery.log|battery-init.log|core.stdout) ;; *) continue ;; esac
      [ ! -d "$f" ] || continue
    fi
    real=$(readlink -f "$f" 2>/dev/null) || continue
    case "$real" in "$_diag_root/"*) ;; *) continue ;; esac
    if [ -d "$f" ]; then
      diag_collect_tree "$f" "$dest/${f##*/}" "$((depth + 1))" "$mode"
      [ "$_diag_stop" -eq 0 ] || return 0
      continue
    fi
    [ -f "$f" ] && [ -r "$f" ] || continue
    if [ "$_diag_files" -ge "$_diag_max_files" ] || [ "$_diag_bytes" -ge "$_diag_max_bytes" ]; then
      printf '截断：工具箱底层/STATE/BT_STATE 共享上限（文件数 %s，总字节 %s）已达，剩余文件未采集。\n' \
        "$_diag_max_files" "$_diag_max_bytes" >> "$_diag_notice"
      _diag_stop=1
      return 0
    fi
    size=$(stat -c %s "$f" 2>/dev/null)
    case "$size" in ''|*[!0-9]*) continue ;; esac
    cap=$_diag_max_file_bytes
    [ "$cap" -le "$((_diag_max_bytes - _diag_bytes))" ] || cap=$((_diag_max_bytes - _diag_bytes))
    mkdir -p "$dest" 2>/dev/null || continue
    # 即使源文件在 stat 后增长，实际读取仍受剩余预算限制。
    if {
      if [ "$mode" = k5_config ] && [ "$name" = settings.json ]; then
        head -c "$cap" "$f" 2>/dev/null | diag_sanitize_json - "$dest/${f##*/}" k5
      elif [ "$mode" = k5_config ] && [ "$name" = battery.conf ]; then
        head -c "$cap" "$f" 2>/dev/null | awk -F= '
          $1 ~ /^(unlock|fv_guard|pss_disable|pss_low_soc|pss_low_hyst|cycle_fake|power_limit|cloud_guard|freepps|baa_fmt|cg_min_write_gap|cg_disc_min_sec|thermal_ceil|dev_code)$/ && NF == 2 && $2 ~ /^[a-zA-Z0-9_.-]*$/ { print }
        ' > "$dest/${f##*/}"
      else
        head -c "$cap" "$f" > "$dest/${f##*/}" 2>/dev/null
      fi
    }; then
      copied=$(stat -c %s "$dest/${f##*/}" 2>/dev/null)
      case "$copied" in ''|*[!0-9]*) rm -f "$dest/${f##*/}" 2>/dev/null; continue ;; esac
      if [ "$copied" -gt "$cap" ]; then
        rm -f "$dest/${f##*/}" 2>/dev/null
        printf '跳过：%s 脱敏结果超过剩余采集预算。\n' "$f" >> "$_diag_notice"
        continue
      fi
      _diag_files=$((_diag_files + 1))
      _diag_bytes=$((_diag_bytes + copied))
      if [ "$size" -gt "$cap" ] || { [ "$mode" != k5_config ] && [ "$size" -gt "$copied" ]; }; then
        printf '截断：%s 原始 %s 字节，保留 %s 字节（单文件上限 %s，总字节上限 %s）。\n' \
          "$dest/${f##*/}" "$size" "$copied" "$_diag_max_file_bytes" "$_diag_max_bytes" >> "$_diag_notice"
      fi
    else
      rm -f "$dest/${f##*/}" 2>/dev/null
    fi
  done
  return 0
}

diag_collect_k5() {
  local root="$MODDIR/core" dest="$1/core"
  mkdir -p "$dest" 2>/dev/null || return 0
  printf 'backend=k5\nsource=%s\nsettings.json 仅保留运行模式、功率与温控字段，排除游戏包名单；battery.conf 排除备份路径。\n采集的是已有文件快照，不核验进程存活，不代表 工具箱底层 正在运行。\n旧 state/、battery_state/、config/、settings_conf.txt、charge_session.txt、integrity.txt 和 sysfs 中的旧 APL 项属于 legacy/engine，不代表 工具箱底层 当前状态。\n' "$root" > "$dest/backend.txt"
  [ ! -L "$root" ] && [ -d "$root" ] || return 0
  _diag_root=$(readlink -f "$root" 2>/dev/null)
  [ -n "$_diag_root" ] && [ "$_diag_root" != / ] || return 0
  diag_collect_tree "$root/config" "$dest/config" 0 k5_config
  diag_collect_tree "$root/state" "$dest/state"
  diag_collect_tree "$root/log" "$dest/log" 0 k5_log
}

# sysfs 逐项采集：存在才采（输出「标签 = 值」），并把 _sysfs_n 计数加一。
diag_node_line() {
  [ -e "$2" ] || return 1
  _dnv=$(cat "$2" 2>/dev/null)
  echo "$1 = ${_dnv:-<空>}" 
  _sysfs_n=$((_sysfs_n + 1))
}

# 目录全量采集：遍历目录下所有可读属性文件，统一打上「前缀.属性名」标签。
# 机型差异靠它兜底：不同机型节点名与目录结构不一，硬编码清单必然漏采。
# 单值截断 200 字节，避免个别驱动节点输出超长行把包撑大。
diag_walk_dir() {
  [ -d "$2" ] || return 0
  for _wd_f in "$2"/*; do
    [ -f "$_wd_f" ] || continue
    _wd_n=${_wd_f##*/}
    _wd_v=$(timeout 2 head -c 200 "$_wd_f" 2>/dev/null | tr '\n' ' ')
    echo "$1.$_wd_n = ${_wd_v:-<空>}"
    _sysfs_n=$((_sysfs_n + 1))
  done
}

# log/ 下按修改时间取最近的一个文件。
diag_recent_log() {
  [ -d "$LOGDIR" ] || return 1
  _newest=""; _mt=-1
  for _f in "$LOGDIR"/*; do
    [ -f "$_f" ] || continue
    _m=$(stat -c %Y "$_f" 2>/dev/null)
    case "$_m" in ''|*[!0-9]*) continue ;; esac
    if [ "$_m" -gt "$_mt" ]; then _mt="$_m"; _newest="$_f"; fi
  done
  [ -n "$_newest" ] || return 1
  printf '%s' "$_newest"
}

diag_log() {
  _n="${1:-200}"
  case "$_n" in ''|*[!0-9]*) echo "行数必须是数字: $_n"; return 2 ;; esac
  _f=$(diag_recent_log) || { echo "日志目录为空: $LOGDIR"; return 1; }
  echo "== 最近日志: $(basename "$_f")（最后 $_n 行）=="
  echo "路径: $_f"
  tail -n "$_n" "$_f" 2>/dev/null
}

# App 没有 /sdcard 读权限：分享与上传都要用 App 私有目录里的副本。
diag_copy_to_app() {
  _src="$1"
  [ -f "$_src" ] || return 1
  _appfiles=/data/user/0/com.hyperos.xj/files
  _dir="$_appfiles/diag"
  mkdir -p "$_dir" 2>/dev/null || return 1
  cp -f "$_src" "$_dir/" 2>/dev/null || return 1
  _uid=$(stat -c %u "$_appfiles" 2>/dev/null)
  case "$_uid" in ''|*[!0-9]*|0) ;; *) chown -R "$_uid:$_uid" "$_dir" 2>/dev/null ;; esac
  chmod 0644 "$_dir"/* 2>/dev/null
  return 0
}

# 图片已进包，清掉 App 侧待打包图，避免下次诊断重复上传同一批截图。
diag_clear_problem_images() {
  rm -f /data/user/0/com.hyperos.xj/files/diag_pics/* 2>/dev/null
}

# 打包：优先 zip（$.zip），设备无 zip 工具时回退 tar.gz（如实告知扩展名）。
diag_do_zip() {
  _stage="$1"; _out="$2"
  if command -v zip >/dev/null 2>&1; then
    ( cd "$(dirname "$_stage")" && zip -qr "$_out" "$(basename "$_stage")" ) >/dev/null 2>&1 \
      && [ -s "$_out" ] && { echo "zip"; return 0; }
  fi
  for _bb in /data/adb/ksu/bin/busybox /data/adb/magisk/busybox; do
    [ -x "$_bb" ] || continue
    "$_bb" zip --help >/dev/null 2>&1 || continue
    ( cd "$(dirname "$_stage")" && "$_bb" zip -qr "$_out" "$(basename "$_stage")" ) >/dev/null 2>&1 \
      && [ -s "$_out" ] && { echo "busybox zip"; return 0; }
  done
  return 1
}

diag_do_targz() {
  _stage="$1"; _out="$2"
  if command -v tar >/dev/null 2>&1; then
    ( cd "$(dirname "$_stage")" && tar -czf "$_out" "$(basename "$_stage")" ) >/dev/null 2>&1 \
      && [ -s "$_out" ] && { echo "tar"; return 0; }
  fi
  for _bb in /data/adb/ksu/bin/busybox /data/adb/magisk/busybox; do
    [ -x "$_bb" ] || continue
    ( cd "$(dirname "$_stage")" && "$_bb" tar -czf "$_out" "$(basename "$_stage")" ) >/dev/null 2>&1 \
      && [ -s "$_out" ] && { echo "busybox tar"; return 0; }
  done
  return 1
}

diag_pack() {
  _stamp=$(date +%Y%m%d-%H%M%S)
  _stage="/data/local/tmp/rezhale_toolbox_diag_$_stamp"
  rm -rf "$_stage" 2>/dev/null
  mkdir -p "$_stage/log" "$_stage/config" 2>/dev/null \
    || { echo "无法创建临时目录: $_stage"; return 1; }

  {
    echo "热炸了工具箱 诊断包"
    echo "采集时间: $(date '+%F %T')"
    echo "机型    : $(getprop ro.product.model 2>/dev/null) / $(getprop ro.product.device 2>/dev/null)"
    echo "机型代号: $(dev_code 2>/dev/null)"
    echo "模块版本: $(mod_version)"
    echo "内核    : $(uname -r 2>/dev/null)"
    echo "槽位    : $(getprop ro.boot.slot_suffix 2>/dev/null)"
    echo "系统    : Android $(getprop ro.build.version.release 2>/dev/null) (SDK $(getprop ro.build.version.sdk 2>/dev/null))"
  } > "$_stage/device_info.txt" 2>/dev/null

  # ---- images/：App 里选的问题截图，随诊断包一起上传（压缩在 App 侧完成） ----
  _img_n=0
  _img_kb=0
  for _id in /data/user/0/com.hyperos.xj/files/diag_pics "$DATA_DIR/state/diag_pics"; do
    [ -d "$_id" ] || continue
    for _f in "$_id"/*; do
      [ -f "$_f" ] || continue
      mkdir -p "$_stage/images" 2>/dev/null
      cp -f "$_f" "$_stage/images/" 2>/dev/null && _img_n=$((_img_n + 1))
    done
  done
  [ "$_img_n" -gt 0 ] && _img_kb=$(du -sk "$_stage/images" 2>/dev/null | awk '{print $1}')

  _n=0
  for _f in "$LOGDIR"/*; do
    [ -f "$_f" ] || continue
    cp -f "$_f" "$_stage/log/" 2>/dev/null && _n=$((_n + 1))
  done

  # ---- charge_session.txt：从常驻采样日志提炼最近充电会话 ----
  # 采样列（diag_log.sh）：soc cur_uA volt_uV temp_0.1C power_uW charging wired_chg_curr charger_v_uV usb_cur_uA charger_pmax mode applied power_sig
  # 保留窗口：采样日志本身只留最近 1 天（retention.sh），这里取全量即可覆盖一天。
  if [ -s "$LOGDIR/diag_samples.log" ]; then
    tail -n 40000 "$LOGDIR/diag_samples.log" 2>/dev/null | awk '
      /^# [0-9]/ { ts = substr($0, 3); next }
      /^#/ { next }
      NF >= 10 {
        n++
        p = $5 + 0
        if ($6 == 1) {
          cn++
          if (cfirst == "") cfirst = ts
          clast = ts
          if (p > pmax) pmax = p
          if (pmin == "" || p < pmin) pmin = p
          if (prev != "" && prevc == 1) {
            d = p - prev; if (d < 0) d = -d
            if (d >= 2000000) jumps++
          }
        }
        prev = p; prevc = $6
      }
      END {
        printf "samples=%d charging_samples=%d\n", n + 0, cn + 0
        printf "charging_first=%s\ncharging_last=%s\n", (cfirst == "" ? "-" : cfirst), (clast == "" ? "-" : clast)
        printf "power_max_uW=%d power_max_W=%.2f\n", pmax + 0, (pmax + 0) / 1000000
        printf "power_min_uW=%d power_min_W=%.2f\n", pmin + 0, (pmin + 0) / 1000000
        printf "jumps_over_2W=%d\n", jumps + 0
      }
    ' > "$_stage/charge_session.txt" 2>/dev/null
  else
    echo "（无采样日志：需 3.1.54 及以上 daemon，且至少经历一次充电）" > "$_stage/charge_session.txt"
  fi
  [ -s "$_stage/charge_session.txt" ] && _cs=ok || _cs=无

  _cn=0
  for _f in "$CONFDIR"/*; do
    [ ! -L "$_f" ] && [ -f "$_f" ] || continue
    _b=$(basename "$_f")
    if [ "$_b" = "settings.json" ]; then
      diag_sanitize_json "$_f" "$_stage/config/$_b" k5 2>/dev/null && _cn=$((_cn + 1))
      continue
    fi
    diag_is_sensitive_name "$_b" && continue
    cp -f "$_f" "$_stage/config/$_b" 2>/dev/null && _cn=$((_cn + 1))
  done

  # ---- 工具箱底层 与旧状态：递归过滤，共享 512 文件 / 单文件 1 MiB / 总计 8 MiB ----
  _diag_files=0; _diag_bytes=0; _diag_stop=0
  _diag_max_files=512; _diag_max_file_bytes=1048576; _diag_max_bytes=8388608
  _diag_notice="$_stage/state_collection.txt"
  printf '工具箱底层/STATE/BT_STATE 共享采集上限：%s 个文件，单文件 %s 字节，合计 %s 字节；跳过符号链接、敏感名、tmp/frag 和 cloud_quarantine。\n' \
    "$_diag_max_files" "$_diag_max_file_bytes" "$_diag_max_bytes" > "$_diag_notice"
  _k5_before=$_diag_files
  diag_collect_k5 "$_stage"
  _k5n=$((_diag_files - _k5_before))
  mkdir -p "$_stage/state" "$_stage/battery_state" 2>/dev/null
  _diag_before=$_diag_files
  _diag_root=$(readlink -f "$STATE" 2>/dev/null)
  [ -n "$_diag_root" ] && [ "$_diag_root" != / ] && diag_collect_tree "$STATE" "$_stage/state"
  _sn=$((_diag_files - _diag_before))
  _diag_before=$_diag_files
  _diag_root=$(readlink -f "$BT_STATE" 2>/dev/null)
  [ -n "$_diag_root" ] && [ "$_diag_root" != / ] && diag_collect_tree "$BT_STATE" "$_stage/battery_state"
  _bsn=$((_diag_files - _diag_before))
  printf '实际采集：%s 个文件，%s 字节。\n' "$_diag_files" "$_diag_bytes" >> "$_diag_notice"

  # ---- runtime.txt：daemon 存活证据（/proc cmdline 扫描 + pid 核验）与时间基准 ----
  {
    echo "== xjdaemon 进程（/proc cmdline 扫描）=="
    # 读 cmdline 要访问目标进程内存，目标正在退出时可能阻塞；整体套 timeout（bug-121）
    timeout 8 sh -c 'for d in /proc/[0-9]*; do
      cl=$(tr "\0" " " < "$d/cmdline" 2>/dev/null) || continue
      case "$cl" in *xjdaemon.sh*) echo "${d#/proc/}: $cl" ;; esac
    done' 2>/dev/null
    echo "== daemon.pid 核验 =="
    _dp=$(cat "$STATE/daemon.pid" 2>/dev/null)
    case "$_dp" in
      ''|*[!0-9]*) echo "pid: ${_dp:-无}（缺失或非数字，不核验）"; _dp= ;;
    esac
    if [ -n "$_dp" ]; then
      _dpc=$(timeout 3 sh -c 'tr "\0" " " < "/proc/'"$_dp"'/cmdline"' 2>/dev/null)
      [ -n "$_dpc" ] && echo "pid: $_dp 存活 cmdline: $_dpc" \
        || echo "pid: $_dp 无 /proc/$_dp/cmdline（进程已退出）"
    fi
    echo "== 时间基准 =="
    echo "uptime_1: $(cut -d ' ' -f1 /proc/uptime 2>/dev/null)"
    echo "date: $(date '+%F %T')"
  } > "$_stage/runtime.txt" 2>/dev/null
  [ -s "$_stage/runtime.txt" ] && _rt=ok || _rt=失败

  # ---- sysfs.txt：充电/电池/USB/充电器节点与热区 type/temp 配对（存在才采） ----
  _sysfs_n=0
  {
    echo "== 充电节点 =="
    [ -n "${CHARGE_NODE:-}" ] && diag_node_line "charge_node($CHARGE_NODE)" "$CHARGE_NODE"
    diag_node_line "rt_charge_orig($CONFDIR/rt_charge_orig)" "$CONFDIR/rt_charge_orig"
    echo "== power_supply/battery（关键项，供快速比对）=="
    for _pn in temp current_now voltage_now capacity status health charge_full charge_full_design cycle_count; do
      diag_node_line "battery.$_pn" "/sys/class/power_supply/battery/$_pn"
    done
    echo "== power_supply/usb（关键项）=="
    for _pn in voltage_now voltage_max current_now current_max input_power_limit real_type type online present; do
      diag_node_line "usb.$_pn" "/sys/class/power_supply/usb/$_pn"
    done
    if [ -d /sys/class/power_supply/wireless ]; then
      echo "== power_supply/wireless（关键项，驱动原始值）=="
      for _pn in online present status voltage_now current_now voltage_max current_max input_current_limit; do
        diag_node_line "wireless.$_pn" "/sys/class/power_supply/wireless/$_pn"
      done
      diag_node_line "wireless.type_reported" /sys/class/qcom-battery/wireless_type
      for _pn in wireless_chg_curr wireless_ctrl_limit wireless_thermal_remove; do
        diag_node_line "$_pn" "/sys/class/xm_power/charger/charger_thermal/$_pn"
      done
    fi
    echo "== 充电器功率 =="
    diag_node_line "charger_common.power_max" "/sys/class/xm_power/charger/charger_common/power_max"
    echo "== qcom-battery（PD 验证/快充类型/认证）=="
    for _pn in pd_verifed quick_charge_type real_type usb_real_type authentic power_max cid_status soh cycle_count charge_full; do
      diag_node_line "qcom.$_pn" "/sys/class/qcom-battery/$_pn"
    done
    echo "== 充电限流与温控接线 =="
    diag_node_line "wired_chg_curr" "/sys/class/xm_power/charger/charger_thermal/wired_chg_curr"
    diag_node_line "smart_fv" "/sys/class/xm_power/charger/smart_charge/smart_fv"
    echo "== power_supply 全量（按设备遍历，机型无关）=="
    for _ps_d in /sys/class/power_supply/*; do
      [ -d "$_ps_d" ] || continue
      diag_walk_dir "ps_${_ps_d##*/}" "$_ps_d"
    done
    echo "== qcom-battery 全量 =="
    diag_walk_dir qcom_all /sys/class/qcom-battery
    echo "== xm_power 全量 =="
    for _ps_d in /sys/class/xm_power/charger/*; do
      [ -d "$_ps_d" ] || continue
      diag_walk_dir "xm_${_ps_d##*/}" "$_ps_d"
    done
    echo "== Charging_Adapter 全量 =="
    for _ps_d in /sys/class/Charging_Adapter/*; do
      [ -d "$_ps_d" ] || continue
      diag_walk_dir "adapter_${_ps_d##*/}" "$_ps_d"
    done
    echo "== 充电相关 DT 节点（u32）=="
    for _dt in /proc/device-tree/soc/mca_strategy_quick_charge/div_max_curr \
               /proc/device-tree/soc/mca_strategy_buckchg_class/ffc_temp_high \
               /proc/device-tree/soc/mca_strategy_quick_charge/max_vbat; do
      [ -e "$_dt" ] || continue
      printf '%s = %s\n' "${_dt#/proc/device-tree/}" "$(od -An -tu4 -N4 "$_dt" 2>/dev/null | tr -d ' \n')"
      _sysfs_n=$((_sysfs_n + 1))
    done
    echo "== APL 状态 =="
    diag_node_line "apl_state" "$STATE/apl_state"
    diag_node_line "apl_target_ma" "$STATE/apl_target_ma"
    echo "== thermal_zone（type/temp 配对）=="
    for _tz in /sys/class/thermal/thermal_zone*; do
      [ -d "$_tz" ] || continue
      diag_node_line "${_tz##*/}.type" "$_tz/type"
      diag_node_line "${_tz##*/}.temp" "$_tz/temp"
    done
  } > "$_stage/sysfs.txt" 2>/dev/null

  # ---- thermal_dir.txt：热控目录清单 + t_map 尺寸对比（只比 size，不 dump 内容） ----
  if [ -d "$THERMAL_PATH" ]; then
    _th=ok
    {
      echo "THERMAL_PATH: $THERMAL_PATH"
      echo "== ls -l =="
      ls -l "$THERMAL_PATH" 2>/dev/null
      echo "== t_map 尺寸对比（不 dump 内容）=="
      echo "模块内 $MODDIR/t_map: $(stat -c %s "$MODDIR/t_map" 2>/dev/null || echo 无)"
      echo "目录内 $THERMAL_PATH/t_map: $(stat -c %s "$THERMAL_PATH/t_map" 2>/dev/null || echo 无)"
    } > "$_stage/thermal_dir.txt" 2>/dev/null
  else
    _th=无目录
    echo "THERMAL_PATH 不存在: ${THERMAL_PATH:-未设置}" > "$_stage/thermal_dir.txt" 2>/dev/null
  fi

  # ---- module_state.txt：模块/升级暂存/标记与 App 版本三方对账 ----
  {
    echo "== 模块 $MODDIR/module.prop =="
    if [ -f "$MODDIR/module.prop" ]; then cat "$MODDIR/module.prop" 2>/dev/null
    else echo "（缺失）"; fi
    echo "== 升级暂存 /data/adb/modules_update/rezhale_toolbox/module.prop =="
    if [ -f /data/adb/modules_update/rezhale_toolbox/module.prop ]; then
      cat /data/adb/modules_update/rezhale_toolbox/module.prop 2>/dev/null
    else
      echo "（无升级暂存）"
    fi
    echo "== 标记 =="
    [ -e "$MODDIR/update" ] && echo "update: 存在" || echo "update: 无"
    [ -e "$MODDIR/disable" ] && echo "disable: 存在" || echo "disable: 无"
    echo "== App 版本（dumpsys package com.hyperos.xj）=="
    _app=$(dumpsys package com.hyperos.xj 2>/dev/null | grep -E 'versionName|versionCode|lastUpdateTime')
    [ -n "$_app" ] && echo "$_app" || echo "（dumpsys 不可用或未装该包）"
  } > "$_stage/module_state.txt" 2>/dev/null
  [ -s "$_stage/module_state.txt" ] && _mr=ok || _mr=失败

  # ---- procs.txt：高 CPU / 卡死进程（tr、sh 卡在 cmdline 读取之类的问题靠它定位）----
  {
    echo "== top（按 CPU 排序，取头部）=="
    timeout 8 top -b -n 1 2>/dev/null | head -25
    echo "== ps（PID/PPID/STAT/%CPU/ARGS）=="
    timeout 8 ps -A -o PID,PPID,STAT,%CPU,ARGS 2>/dev/null | head -25
    echo "== tr / sh / timeout / xjdaemon 相关进程（含 fd0 指向）=="
    timeout 8 sh -c 'for d in /proc/[0-9]*; do
      [ -r "$d/comm" ] || continue
      c=$(cat "$d/comm" 2>/dev/null) || continue
      case "$c" in tr|sh|timeout|xjdaemon*|busybox) ;; *) continue ;; esac
      st=$(cat "$d/stat" 2>/dev/null)
      stt=$(echo "$st" | awk "{print \$3}")
      pp=$(echo "$st" | awk "{print \$4}")
      echo "${d#/proc/} comm=$c state=$stt ppid=$pp fd0=$(readlink "$d/fd/0" 2>/dev/null)"
    done' 2>/dev/null
    echo "== R/D 状态进程（可能卡住）=="
    timeout 8 sh -c 'for d in /proc/[0-9]*; do
      st=$(cat "$d/stat" 2>/dev/null) || continue
      case "$(echo "$st" | awk "{print \$3}")" in R|D) echo "${d#/proc/} $(cat "$d/comm" 2>/dev/null)" ;; esac
    done' 2>/dev/null | head -30
  } > "$_stage/procs.txt" 2>/dev/null
  [ -s "$_stage/procs.txt" ] && _pr=ok || _pr=失败

  # ---- settings_conf.txt：引擎功能配置（CONFDIR/settings.conf 优先，回退电池 settings.conf；均非密钥） ----
  _sc_src=""
  if [ -f "$CONFDIR/settings.conf" ]; then
    _sc_src="$CONFDIR/settings.conf"
  elif [ -n "${BT_CONF:-}" ] && [ -f "$BT_CONF" ]; then
    _sc_src="$BT_CONF"
  fi
  _sc=无
  if [ -n "$_sc_src" ]; then
    if diag_is_sensitive_name "$(basename "$_sc_src")"; then
      _sc=跳过
    elif cp -f "$_sc_src" "$_stage/settings_conf.txt" 2>/dev/null; then
      _sc=ok
    else
      _sc=失败
    fi
  fi

  # ---- integrity.txt：关键文件/配置完整性 ----
  # 排查「文件被写坏」「配置丢值」类问题靠它：module.prop 全 NUL、settings.conf 键值为空都能一眼看到。
  {
    echo "== module.prop =="
    if [ -f "$MODDIR/module.prop" ]; then
      _mp_bytes=$(stat -c %s "$MODDIR/module.prop" 2>/dev/null)
      _mp_nul=$((${_mp_bytes:-0} - $(tr -d '\000' < "$MODDIR/module.prop" 2>/dev/null | wc -c)))
      echo "bytes: ${_mp_bytes:-?}"
      echo "nul_bytes: ${_mp_nul:-?}"
      echo "md5: $(md5sum "$MODDIR/module.prop" 2>/dev/null | cut -d' ' -f1)"
      [ "${_mp_nul:-0}" -gt 0 ] && echo "警告: 文件含 NUL 字节，已被写坏（重装模块可恢复）"
    else
      echo "（缺失）"
    fi
    echo "== settings.conf 键值（空值显式标注）=="
    if [ -f "$BT_CONF" ]; then
      awk '{
        i = index($0, "=")
        if (i == 0) { if ($0 != "") printf "%s=<无等号>\n", $0; next }
        k = substr($0, 1, i - 1); v = substr($0, i + 1)
        if (v == "") printf "%s=<空值>\n", k
        else printf "%s=%s\n", k, v
      }' "$BT_CONF" 2>/dev/null
    else
      echo "（缺失）$BT_CONF"
    fi
    echo "== 关键运行态文件 =="
    for _if in "$STATE/daemon.pid" "$STATE/apl_state" "$STATE/apl_target_ma" \
               "$BT_STATE/power_sig" "$BT_STATE/power_applied" "$BT_STATE/power_orig_curr" \
               "$BT_STATE/cycle_real" "$BT_STATE/inf_settled" "$BT_STATE/inf_node_capped"; do
      _if_n=${_if#"$DATA_DIR"/}
      if [ -e "$_if" ]; then
        printf '%s = %s\n' "$_if_n" "$(head -c 120 "$_if" 2>/dev/null | tr '\n' ' ')"
      else
        printf '%s = <缺失>\n' "$_if_n"
      fi
    done
    echo "== BAA 载荷与挂载目标 =="
    _baa_src="$MODDIR/battery/baa/payload_BAA_config_$(dev_code 2>/dev/null).json"
    if [ -f "$_baa_src" ]; then
      echo "src: $_baa_src"
      echo "src_bytes: $(stat -c %s "$_baa_src" 2>/dev/null)"
      echo "src_md5: $(md5sum "$_baa_src" 2>/dev/null | cut -d' ' -f1)"
    else
      echo "src: <缺失> $_baa_src"
    fi
    _baa_tgt="/odm/etc/charger/BAA_config_$(dev_code 2>/dev/null).json"
    if [ -f "$_baa_tgt" ]; then
      echo "target: $_baa_tgt"
      echo "target_bytes: $(stat -c %s "$_baa_tgt" 2>/dev/null)"
      echo "target_md5: $(md5sum "$_baa_tgt" 2>/dev/null | cut -d' ' -f1)"
      echo "target_head: $(head -c 24 "$_baa_tgt" 2>/dev/null)"
    else
      echo "target: <不存在> $_baa_tgt"
    fi
  } > "$_stage/integrity.txt" 2>/dev/null
  [ -s "$_stage/integrity.txt" ] && _ig=ok || _ig=失败

  # ---- dmesg_tail.txt：内核日志尾 200 行（无权限时如实标注，不报错） ----
  dmesg 2>/dev/null | tail -n 200 > "$_stage/dmesg_tail.txt" 2>/dev/null
  if [ -s "$_stage/dmesg_tail.txt" ]; then
    _dm=ok
  else
    echo "无权限或无 dmesg 输出" > "$_stage/dmesg_tail.txt" 2>/dev/null
    _dm=无权限
  fi

  # ---- dmesg_charge.txt：内核日志里的充电/PD 协议片段 ----
  # 尾部 200 行在部分机型上会被 audit/drm 噪声满，充电异常的关键行被挤掉，这里单独按关键词过滤。
  dmesg 2>/dev/null | grep -aiE "typec|usbpd|pd_class|apdo|pps|ffc|charg|chg_|battery|mca_|vbus|buck|cp_work" \
    | tail -n 400 > "$_stage/dmesg_charge.txt" 2>/dev/null
  if [ -s "$_stage/dmesg_charge.txt" ]; then
    _dmc=ok
  else
    echo "无匹配或无权读取 dmesg" > "$_stage/dmesg_charge.txt" 2>/dev/null
    _dmc=无匹配
  fi

  dmesg 2>/dev/null | grep -aiE 'wireless|(^|[^[:alnum:]])wls([^[:alnum:]]|$)|qi2' \
    | tail -n 200 | cut -c 1-512 > "$_stage/dmesg_wireless.txt"
  if [ ! -s "$_stage/dmesg_wireless.txt" ]; then
    echo "无匹配或无权读取 dmesg" > "$_stage/dmesg_wireless.txt"
  fi

  # ---- problem.txt：用户在 App 里填写的问题描述，随包一起带给作者 ----
  for _pn in "$DATA_DIR/state/diag_note.txt" /data/user/0/com.hyperos.xj/files/diag_note.txt; do
    if [ -f "$_pn" ] && [ -s "$_pn" ]; then
      cp -f "$_pn" "$_stage/problem.txt" 2>/dev/null && break
    fi
  done

  mkdir -p /sdcard/Download 2>/dev/null
  _zip="/sdcard/Download/rezhale_toolbox_diag_$_stamp.zip"
  _how=$(diag_do_zip "$_stage" "$_zip") || _how=""
  if [ -n "$_how" ]; then
    _sz=$(stat -c %s "$_zip" 2>/dev/null)
    rm -rf "$_stage" 2>/dev/null
    echo "已导出: $_zip"
    diag_copy_to_app "$_zip"
    if [ "$_img_n" -gt 0 ]; then diag_clear_problem_images; fi
    echo "大小: ${_sz:-?} 字节   打包: $_how"
    echo "内容: 日志 $_n 个，配置 $_cn 个（settings.json 已脱敏）图片 $_img_n 张（${_img_kb:-0}KB）"
    echo "采集: 控制后端 / 工具箱底层 $_k5n / legacy_state $_sn / legacy_battery_state $_bsn / runtime ${_rt} / sysfs ${_sysfs_n} 项 / thermal ${_th} / module ${_mr} / settings ${_sc} / integrity ${_ig:-n/a} / session ${_cs:-n/a} / dmesg ${_dm} / dmesg充电 ${_dmc:-n/a} / procs ${_pr:-n/a}"
    return 0
  fi

  # 设备无 zip 工具：回退 tar.gz，并按真实扩展名报告。
  _tgz="/sdcard/Download/rezhale_toolbox_diag_$_stamp.tar.gz"
  _how=$(diag_do_targz "$_stage" "$_tgz") || _how=""
  if [ -n "$_how" ]; then
    _sz=$(stat -c %s "$_tgz" 2>/dev/null)
    rm -rf "$_stage" 2>/dev/null
    echo "已导出: $_tgz"
    diag_copy_to_app "$_tgz"
    if [ "$_img_n" -gt 0 ]; then diag_clear_problem_images; fi
    echo "说明: 设备无 zip 工具，已用 $_how 打包（扩展名 .tar.gz）"
    echo "大小: ${_sz:-?} 字节"
    echo "内容: 日志 $_n 个，配置 $_cn 个（settings.json 已脱敏）图片 $_img_n 张（${_img_kb:-0}KB）"
    echo "采集: 控制后端 / 工具箱底层 $_k5n / legacy_state $_sn / legacy_battery_state $_bsn / runtime ${_rt} / sysfs ${_sysfs_n} 项 / thermal ${_th} / module ${_mr} / settings ${_sc} / integrity ${_ig:-n/a} / session ${_cs:-n/a} / dmesg ${_dm} / dmesg充电 ${_dmc:-n/a} / procs ${_pr:-n/a}"
    return 0
  fi

  echo "打包失败: 设备无 zip/tar 可用；散装文件保留在 $_stage"
  echo "采集: 控制后端 / 工具箱底层 $_k5n / legacy_state $_sn / legacy_battery_state $_bsn / runtime ${_rt} / sysfs ${_sysfs_n} 项 / thermal ${_th} / module ${_mr} / settings ${_sc} / dmesg ${_dm} / procs ${_pr:-n/a}"
  return 1
}

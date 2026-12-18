#!/system/bin/sh

MODDIR=${MODDIR:-/data/adb/modules/rezhale_toolbox/core}
. "$MODDIR/lib/battery.sh"

show_status() {
  _u=$(cfg_get unlock 1)
  if [ "$_u" = "1" ]; then _us="开启"; else _us="关闭"; fi
  echo "解容开关 : $_us  (settings unlock=$_u)"
  echo "BAA挂载  : $(baa_state_cn)"
  echo "smart_fv : $(cat $FV_NODE 2>/dev/null)  [$(sh $MODDIR/scripts/battery/battery_fv.sh status 2>/dev/null | head -n 1)]"
  echo "PSS服务  : $(pss_state)"
  echo "DTBO:"
  sh $MODDIR/scripts/battery/battery_dtbo.sh status 2>/dev/null | grep '^ *dtbo_' | sed 's/^/  /'
}

do_on() {
  local failed=0
  cfg_set unlock 1 || return 1
  log "unlock: ON"
  echo "-> 1/3 挂载 BAA 配置..."
  baa_refresh_src >/dev/null 2>>"$BTLOG" || failed=1
  sh $MODDIR/scripts/battery/battery_baa.sh mount
  _rc=$?
  _st=$(sh $MODDIR/scripts/battery/battery_baa.sh check 2>/dev/null)
  if [ "$_rc" = "0" ] && [ "$_st" = "active" ]; then echo "   OK: BAA已挂载(sha256+label校验通过) [$(baa_use_fmt)载荷]"
  elif [ "$_rc" = "0" ] && [ "$_st" = "skipped" ]; then echo "   -: 系统BAA为空(魔改包特征)，已跳过挂载、保持系统原样"
  else failed=1; echo "   ! mount返回码=$_rc,状态=$_st (也可重启后由service自动处理)"; fi
  echo "-> 2/3 启动 smart_fv 守护..."
  sh $MODDIR/scripts/battery/battery_fv.sh start || failed=1
  if [ -n "$(cfg_get cycle_fake '')" ]; then
    sh $MODDIR/scripts/battery/battery_cycle.sh start || failed=1
  fi
  echo "-> 3/3 低电量锁容服务(PSS)..."
  if [ "$(cfg_get pss_disable 1)" = "1" ]; then
    if [ "$(pss_state)" != "disabled" ]; then
      if echo 1 > "$MODDIR/state/pss_disabled_by_module" 2>/dev/null &&
         pm disable "$PSS" 2>/dev/null && [ "$(pss_state)" = "disabled" ]; then
        echo "   OK: 已禁用"
      else failed=1; echo "   ! 禁用失败"; fi
    else echo "   OK: 已是禁用状态"; fi
  else
    echo "   跳过(pss_disable=0，保留电池健康度显示)"
  fi
  setprop ctl.restart batteryantiaging 2>/dev/null && log "unlock: batteryantiaging restarted" || true
  if [ -f "$MODDIR/scripts/charge_power.sh" ]; then
    sh "$MODDIR/scripts/charge_power.sh" apply >/dev/null 2>&1 || failed=1
  fi
  echo
  [ "$failed" = "0" ] || { echo "部分操作失败，请检查上述状态后重试。"; return 1; }
  echo "完成。建议重启手机以完全生效。"
}

do_off() {
  local failed=0
  cfg_set unlock 0 || failed=1
  log "unlock: OFF"
  echo "-> 1/5 卸载 BAA 挂载..."

  _uout=$(sh $MODDIR/scripts/battery/battery_baa.sh umount 2>&1); _urc=$?
  _ust=$(sh $MODDIR/scripts/battery/battery_baa.sh check 2>/dev/null)
  if [ "$_urc" = "0" ] && { [ "$_ust" = "inactive" ] || [ "$_ust" = "skipped" ]; }; then
    echo "   OK: BAA 已卸载 (状态=$_ust)"
  else
    failed=1
    echo "   ⚠ umount 返回码=$_urc，当前状态=$_ust"
    echo "$_uout" | tail -n 3 | sed 's/^/     /'
    echo "     若状态仍为 active，说明本 ROM 缺 nsenter 或挂载在别的 namespace；"
    echo "     重启后系统会自行读回官方配置。"
  fi

  echo "-> 2/5 关闭循环计数伪装..."

  _cf_before=$(cfg_get cycle_fake '')
  if [ -n "$_cf_before" ]; then
    if cfg_set cycle_fake ''; then
      echo "   已清除 cycle_fake（原值 $_cf_before）→ 重启后不再伪装"
    else failed=1; echo "   ! 清除 cycle_fake 失败"; fi
  else
    echo "   -: cycle_fake 本就为空，无需清除"
  fi

  echo "-> 3/5 停止守护进程..."
  sh $MODDIR/scripts/battery/battery_fv.sh stop || failed=1
  sh $MODDIR/scripts/battery/battery_cycle.sh stop 2>/dev/null || failed=1

  _cg_stop=$(sh $MODDIR/scripts/battery/battery_charge.sh stop 2>&1); _cs_rc=$?
  if [ "$_cs_rc" = "0" ]; then
    echo "   OK: charge_guard 已停止"
  else
    failed=1
    echo "   ⚠ charge_guard 停止失败: $(echo "$_cg_stop" | tail -n 1)"
  fi

  echo "-> 4/5 恢复节点为系统默认..."

  if [ -f "$MODDIR/scripts/charge_power.sh" ]; then
    if sh "$MODDIR/scripts/charge_power.sh" off >/dev/null 2>&1; then
      echo "   OK: 已交回系统默认档位"
    else failed=1; echo "   ! 节点恢复失败，保留恢复记录以便重试"; fi
  fi

  echo "-> 5/5 恢复低电量锁容服务（如曾被本模块禁用）"

  if [ "$(cat "$MODDIR/state/pss_disabled_by_module" 2>/dev/null)" = "1" ]; then
    if pm enable "$PSS" 2>/dev/null && [ "$(pss_state)" = "enabled" ] &&
       cfg_set pss_disable 0 2>/dev/null &&
       rm -f "$MODDIR/state/pss_disabled_by_module" 2>/dev/null; then
      echo "   OK: 已重新启用 PowerSaveService（电池健康度恢复显示）"
    else failed=1; echo "   ! PSS恢复失败，保留恢复标记以便重试"; fi
  else
    echo "   -: PSS 未被本模块禁用，保持原状（当前 $(pss_state)）"
  fi

  [ "$failed" = "0" ] || { echo "部分恢复失败，请检查上述状态后重试。"; return 1; }
  echo "-> 恢复完成"
  echo "   dtbo 分区内容未改动；如需彻底恢复请用 DTBO 工具刷回原版。"
  echo
  echo "完成。建议重启手机以完全恢复官方充电策略。"
  echo "（重启后不会再自动开启：unlock=$(cfg_get unlock 0)、cycle_fake=$(cfg_get cycle_fake '(空)')）"
}

do_sync() {
  log "unlock: SYNC"
  echo "-> 重同步 BAA挂载..."
  baa_refresh_src >/dev/null 2>>"$BTLOG"
  sh $MODDIR/scripts/battery/battery_baa.sh mount

  if [ "$(getprop init.svc.batteryantiaging 2>/dev/null)" = "running" ]; then
    setprop ctl.restart batteryantiaging 2>/dev/null && log "unlock: SYNC -> batteryantiaging restarted" || true
  fi
  echo "-> 重启 smart_fv 守护..."
  sh $MODDIR/scripts/battery/battery_fv.sh stop >/dev/null
  sh $MODDIR/scripts/battery/battery_fv.sh start
  [ -n "$(cfg_get cycle_fake '')" ] && sh $MODDIR/scripts/battery/battery_cycle.sh start >/dev/null 2>&1
  echo "OK"
}

do_pss() {

  case "$1" in
    on)
      pm enable "$PSS" 2>/dev/null
      cfg_set pss_disable 0 2>/dev/null
      rm -f "$MODDIR/state/pss_disabled_by_module" 2>/dev/null
      echo "PSS now: $(pss_state)  (pss_disable=0，重启后保持；电池健康度可显示)"
      ;;
    off)
      pm disable "$PSS" 2>/dev/null
      cfg_set pss_disable 1 2>/dev/null
      echo 1 > "$MODDIR/state/pss_disabled_by_module" 2>/dev/null
      echo "PSS now: $(pss_state)  (pss_disable=1，重启后保持；⚠ 电池健康度将不显示)"
      ;;
    *) echo "用法: unlock.sh pss on|off" ;;
  esac
}

do_cycle() {
  _v="$1"
  if [ -z "$_v" ]; then
    echo "系统当前值: $(cat $CYCLE_NODE 2>/dev/null)"
    echo "开机维持值(cycle_fake): $(cfg_get cycle_fake '(空=不干预)')"
    echo "真实循环值(权威)  : $(cycle_real_read)   [来源 $(basename $CYCLE_REAL_NODE)]"
    echo "真实值记录文件    : $(cat $CYCLE_REAL_FILE 2>/dev/null || echo '(未记录)')"
    echo "其它节点交叉核对:"
    echo "  battery/cycle_count  = $(cat $CYCLE_NODE2 2>/dev/null)"
    echo "  qmax_cyclecount      = $(cat $CYCLE_REAL_NODE 2>/dev/null)"
    echo "循环守护  : $(sh $MODDIR/scripts/battery/battery_cycle.sh status 2>/dev/null)"
  elif [ "$_v" = "clear" ]; then

    _rv=$(cycle_real_read)
    _rec=$(cat $CYCLE_REAL_FILE 2>/dev/null)
    case "$_rec" in ''|*[!0-9]*) _rec="" ;; esac
    cfg_set cycle_fake ""
    sh $MODDIR/scripts/battery/battery_cycle.sh stop >/dev/null 2>&1
    if [ -n "$_rv" ]; then

      if [ "$_rec" != "$_rv" ]; then
        mkdir -p $MODDIR/state 2>/dev/null
        echo "$_rv" > $CYCLE_REAL_FILE 2>/dev/null
      fi
      chmod 666 $CYCLE_NODE 2>/dev/null
      echo "$_rv" > $CYCLE_NODE 2>/dev/null

      if [ -n "$CYCLE_NODE2" ] && [ "$CYCLE_NODE2" != "$CYCLE_NODE" ]; then
        chmod 666 "$CYCLE_NODE2" 2>/dev/null
        echo "$_rv" > "$CYCLE_NODE2" 2>/dev/null
      fi
      _now=$(cat $CYCLE_NODE 2>/dev/null)
      _now2=$(cat "$CYCLE_NODE2" 2>/dev/null)
      echo "已清除循环伪装，并恢复真实值: $_rv（节点=$_now / 第二节点=$_now2）"
      log "cycle: cleared, restored real=$_rv (node=$_now node2=$_now2)"
    else
      echo "已清除循环伪装设置（未能读到真实值，重启后由 FG 自动恢复）"
    fi
  else
    case "$_v" in
      *[!0-9]*) echo "数值无效: $_v"; return 1 ;;
    esac

    if [ "$_v" = "0" ]; then
      echo "数值无效: 0（FG 不接受 0，会立刻写回真实值）"
      echo "  循环伪装请填 1 ~ 9999；要取消伪装请用「清除」（unlock.sh cycle clear）"
      return 1
    fi

    case "$_v" in
      [1-9]) ;;
      [1-9][0-9]) ;;
      [1-9][0-9][0-9]) ;;
      [1-9][0-9][0-9][0-9]) ;;
      *) echo "数值超出范围（1~9999）: $_v"; return 1 ;;
    esac

    _rv=$(cycle_real_read)
    _rec=$(cat $CYCLE_REAL_FILE 2>/dev/null)
    case "$_rec" in ''|*[!0-9]*) _rec="" ;; esac
    if [ -n "$_rv" ] && [ "$_rec" != "$_rv" ]; then
      mkdir -p $MODDIR/state 2>/dev/null
      echo "$_rv" > $CYCLE_REAL_FILE 2>/dev/null
      log "cycle: real value captured before disguise: $_rv (prev record=[$_rec])"
    fi
    cfg_set cycle_fake "$_v"
    chmod 666 $CYCLE_NODE 2>/dev/null
    echo "$_v" > $CYCLE_NODE 2>/dev/null

    [ -e "$CYCLE_NODE2" ] && { chmod 666 "$CYCLE_NODE2" 2>/dev/null; echo "$_v" > "$CYCLE_NODE2" 2>/dev/null; }
    sh $MODDIR/scripts/battery/battery_cycle.sh start >/dev/null 2>&1
    _now=$(cat $CYCLE_NODE 2>/dev/null)
    echo "已设置循环伪装值: $_v（当前节点=$_now）"
    if [ -n "$_rv" ]; then
      echo "真实循环值已记录: $_rv（关闭伪装或点「清除」可恢复）"
    else
      echo "! 未能读到真实循环值，请先关闭伪装并重启后重新设置，以免丢失原始值"
    fi
  fi
}

do_fv() {
  case "$1" in
    on)
      cfg_set fv_guard 1
      sh "$MODDIR/scripts/battery/battery_fv.sh" start
      ;;
    off)
      cfg_set fv_guard 0
      sh "$MODDIR/scripts/battery/battery_fv.sh" stop
      ;;
    *) echo "用法: battery_unlock.sh fv on|off" ;;
  esac
}

do_pssguard() {
  case "$1" in
    on)
      echo 1 > "$BTSTATE/pss_disabled_by_module" 2>/dev/null || return 1
      pm disable "$PSS" 2>/dev/null || return 1
      [ "$(pss_state)" = "disabled" ] || return 1
      cfg_set pss_disable 1 || return 1
      echo "低电量锁容处理已开启（电池健康度可能不显示）"
      ;;
    off)
      pm enable "$PSS" 2>/dev/null || return 1
      [ "$(pss_state)" = "enabled" ] || return 1
      cfg_set pss_disable 0 || return 1
      rm -f "$BTSTATE/pss_disabled_by_module" 2>/dev/null || return 1
      echo "低电量锁容处理已关闭（电池健康度恢复显示）"
      ;;
    *) echo "用法: battery_unlock.sh pssguard on|off" ;;
  esac
}

case "$1" in
  status) show_status ;;
  on) do_on ;;
  off) do_off ;;
  sync) do_sync ;;
  pss) do_pss "$2" ;;
  cycle) do_cycle "$2" ;;
  fv) do_fv "$2" ;;
  pssguard) do_pssguard "$2" ;;
  *) echo "用法: unlock.sh status|on|off|sync|pss on|off|cycle [N|clear]"; exit 9 ;;
esac

# 引擎 API

入口：

```sh
sh /data/adb/modules/rezhale_toolbox/engine/xjctl.sh <命令> [参数]
```

App 通过 `su -c` 调用；页面不直接拼 root 命令，统一走 `Engine` 对象。

当前正在迁移到 K5 后端，实施与验证状态见 `项目记忆.md` 最新记录。温控、功率、电池命令由模块 `core/` 执行，命令返回成功只表示该次调用成功，不替代硬件回读或真机验收。

## 状态

### `status`

输出平铺 JSON（所有值都是字符串）：

```json
{
  "backend": "k5",
  "ready": "1",
  "battery_supported": "1",
  "cap": "64",
  "status": "Charging",
  "temp": "375",
  "curr": "1800000",
  "volt": "4480000",
  "cell": "4480000",
  "full": "4680000",
  "design": "5000000",
  "cycle": "128",
  "health": "2",
  "thermal_mode": "level_3",
  "thermal_default": "default",
  "power_tier": "inf",
  "unlock": "1",
  "freepps": "0",
  "cloud_guard": "1",
  "pss_disable": "0",
  "apl_enable": "0",
  "cycle_fake": "",
  "bypass_manual": "0",
  "rearscreen": "0",
  "module_version": "3.1.94",
  "date": "2026-11-08",
  "device_name": "Xiaomi ...",
  "device_code": "...",
  "os_version": "...",
  "base_firmware": ""
}
```

`ready` 表示控制配置完整性，`battery_supported` 单独表示电池能力支持情况；不支持电池不等于温控或背屏不可用。`power_tier` 是配置目标，不代表已测得瓦数。`apl_enable` 是 K5 运行状态，不能用旧版独立开关修改。

单位：

- `temp`: 0.1℃
- `curr`: µA
- `volt` / `cell`: µV
- `full` / `design`: µAh

### `sysinfo`

四行：机型名 / 代号 / 系统 / 底包。

### `read`

KV 行，实时节点原始值。

### `detect`

重扫详细节点，写 `cache/detail.list` / `cache/ps.cache`。

## 功率

```sh
xjctl.sh power get
xjctl.sh power set inf|<5-120>
xjctl.sh power status
xjctl.sh power restore
```

- `inf`：K5 全速模式，不能用数字 120 代替。
- K5 内部 `fast/mid/slow` 对应 40/25/10W，App 的写入接口使用明确数字。
- 数字：5–120W 的自定义功率；120W 保持有限功率，范围外输入返回错误。
- K5 的主配置是 `core/config/settings.json` 中的 `power_on`、`power_mode`、`power_custom_w`；`charge_power.sh` 据此更新电池控制配置。不能仅修改 `battery.conf` 的 `power_limit` 来保存 App 选择。

## 温控

```sh
xjctl.sh thermal get
xjctl.sh thermal set default|unlimited|level_1..level_5
xjctl.sh thermal status
```

`thermal set` 更新 `settings.json` 的 `default_mode`，调用 K5 温控入口应用；场景优先级仍由 K5 决定。

## 设置

```sh
xjctl.sh setting get <key>
xjctl.sh setting set <key> <value>
xjctl.sh setting dump
```

`set` 按键名校验布尔值、数字或字符串。支持的设置键：

`enabled, default_mode, charge_mode, charge_level, sleep_level, time_start, time_end, time_level, game_mode, game_level, game_apps, game_fps, game_bypass, bypass_temp_on, bypass_temp_off, bypass_level, bypass_current, hyperos4`

`setting dump` 增加 `backend=k5`。`game_apps` 允许空字符串；时间为 0–23 点。旧 `charge_gov`、`joyose_clean`、截止电压/电流和充电计划等不支持项返回非零，不保存为可用设置。

## 电池

```sh
xjctl.sh battery unlock on|off
xjctl.sh battery pps on|off|restore|status
xjctl.sh battery cloud on|off
xjctl.sh battery pss on|off|status
xjctl.sh battery cycle <N|clear|get>
xjctl.sh battery status
```

- `unlock` 调用 K5 BAA 解容入口，挂载与恢复由 K5 处理。
- `pss` 单独设置 K5 PSS 防护开关，不与 BAA 开关混为同一状态。
- `pps` 调用 K5 FreePPS 入口；不得操作独立安装的 FreePPS 模块。
- `cloud`、`cycle` 分别调用 K5 电池云控与循环计数入口。
- APL 由 K5 充电控制自动管理，旧独立开关返回非零。

`battery status` 返回 K5 电池入口的状态文本；App 统一从顶层 `status` 获取平铺字段。停止与恢复使用模块生命周期入口，不沿用旧版 `battery restore`。

## 旁路

```sh
xjctl.sh bypass on|off|status
```

写/删 `core/config/bypass_manual`；由 K5 温控循环读取并应用。

## 背屏

```sh
xjctl.sh rear on|off|status
```

- `on`：安装/确认主 App，写 `rear.conf`，向 `com.hyperos.xj.rear.ControlReceiver` 发广播。
- `off`：写 `enabled=0`，发广播；hook 2 秒内隐藏。
- `status`：设备/APK/on/mode/conf/service。

## DTBO

所有写入都要求 root；App 先预检并显示固定对象摘要，再将独立的 snapshot token 交给引擎确认。摘要供人核对，64位 snapshot token 用于绑定本次预检并仅能在5分钟内消费一次；两者不是同一个值。预检不是刷入，批准代码修改也不代表批准在设备上刷写。

```sh
xjctl.sh dtbo status
xjctl.sh dtbo resolve
xjctl.sh dtbo backup [目录]
xjctl.sh dtbo backups
xjctl.sh dtbo download [--ack-os-unknown]
xjctl.sh dtbo preflight <镜像> [--ack-os-unknown]
xjctl.sh dtbo flash <镜像> --confirm <snapshot_token> [--ack-os-unknown]
xjctl.sh dtbo preflight --restore <备份路径>
xjctl.sh dtbo restore <备份路径> --confirm <snapshot_token>
```

- 不接受未知或矛盾槽位、不可确认的分区大小，以及缺少可信机型/大小/SHA256 记录的镜像；`local.img` 与手动选择镜像使用相同校验。
- 系统版本范围缺失时标记兼容性未知，用户额外确认后显式使用 `--ack-os-unknown`；范围明确不兼容时拒绝。
- `dtbo backup` 需用户显式执行；开机/安装流程不自动备份 DTBO。用户主动发起刷写或恢复时，引擎会自动保存操作前的当前分区快照，用于失败回滚；设备分区可能已被第三方修改，任何备份均仅代表采集时内容，不得称为原厂镜像。备份优先 `/sdcard/Download/dtbo_backup`，不可用时回退 `/data/adb/rezhale_toolbox/battery/state/dtbo_backup`。只有实际备份文件的槽位、大小与 SHA256 均核验通过才可复用，manifest 记录不单独代表备份有效。
- 确认后的镜像或分区身份变化时拒绝执行；短镜像补齐至已知分区大小后写入，并按整个分区回读校验。写入或校验失败时尝试恢复本次验证过的备份，恢复结果单独报告。
- 不自动重启，不在卸载时自动选择历史镜像刷回；备份只代表某时刻的分区内容，不能据“最早”或文件名断言是原厂镜像。

## 自检

```sh
su -c 'sh /data/adb/modules/rezhale_toolbox/engine/xjctl.sh selfcheck'
```

旧版自检绑定自研控制引擎，不能证明 K5 已生效。迁移阶段该入口明确提示 `SKIP` 并返回非零，不将旧版检查结果沿用为 K5 验收。K5 控制桥、启动恢复和打包须分别执行对应隔离回归，真机挂载、驱动写入与重启恢复另行验收。

## 单次应用

```sh
xjctl.sh apply
```

调用 K5 温控入口执行一次 `tick`。背屏维护与安装、卸载恢复由各自生命周期入口负责。

## 退出码

- `0`：成功
- `2`：非法参数或不支持的旧控制项
- `3`：当前自检入口无法提供 K5 验收结果
- `9`：用法错误
- K5 子命令失败向调用方传播；调用方应按非零处理失败，不依赖旧引擎的细分错误码。

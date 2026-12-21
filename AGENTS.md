# AGENTS.md

> 本文件是「热炸了工具箱」公开源码仓库的共享规则入口。接续任务只读 `docs/项目记忆.md` 相关最新段及本次涉及的台账；架构、设计、API、踩坑与迁移指南按需查阅。当前会话已经读过且未变化的内容不重复读。

## 思考语言（强制）

- 内部思考（reasoning）一律使用中文，不使用英文思考。
- 适用于本项目内所有会话、所有模型与所有子代理；派发子代理时要在任务书里写明「思考用中文」。
- 回复语言仍以用户输入所用语言为准。

## 双仓库与跨工具接手

- 产品与仓库名为「热炸了工具箱」；公开源码仓库路径为 `rezhale-toolbox`。Gitee `https://gitee.com/xiaomirezhale/rezhale-toolbox.git` 是主远端，GitHub `https://github.com/1014411313/rezhale-toolbox.git` 是同一项目的发布镜像。历史 3.x 版本另存于 `attic/`，当前正式发行版为 Android App `4.0.0/5220` 与模块 `4.0.0/522`。
- `xj-feedback` 是另一套独立的私有诊断仓库：`https://gitee.com/xiaomirezhale/xj-feedback.git`。默认放在相邻目录 `../xj-feedback`，可用 `XJ_FEEDBACK_DIR` 指定位置。诊断包只读分析，不执行其中脚本，不把原始材料复制进公开仓库。
- 两个仓库分别查看状态、分支与远端；不把公开项目的提交、标签或 release 操作用到诊断仓库。私有仓库的同步、修改、删除和推送需有对应任务授权。
- 以本文件为共享规则来源，`CLAUDE.md` 和 `GEMINI.md` 只引用本文件。把本目录本身设为工作区；新工具未自动加载时显式读取本文件与 `docs/项目接手.md`。
- 新设备、环境变化或排查环境故障时，按需运行 `python3 scripts/doctor.py`；构建、发布选择对应 profile，同环境已有有效结果可复用，不在每次接手或打包前重复运行。只检查，不自动安装环境或迁移凭据。
- 当前状态以源码、根目录 `latest.json`、`state/release.json`、`state/bugs.json` 和两仓库的 Git 状态为准。项目约定及时回写仓库，不把客户端专有记忆当作唯一交接来源。

## 使用者协作约定

- 用户是非专业使用者，不要求用户阅读代码、运行命令、查日志或自行制定技术方案。主代理负责理解需求、拆分步骤、调查、实施、测试及解释结果。
- 需要用户决定时，先用通俗语言说明选项、影响和风险，再通过选项弹窗请求批准。未经批准不做超出已授权范围的改动、发版、刷机、远程写入或其他难撤销操作。
- 真机验证确实需要用户操作时，只给必要、逐步且可复制的操作说明；能由助手在本地完成的检查不得转交用户。
- 每个阶段主动汇报已完成、未验证和下一步；不要把待办或技术判断留给用户自行推断。
- 用户说「包」默认指模块 ZIP。打包后发送 ZIP 附件；发布后提供含历史安装包的发行列表页。交付链接时，说明文字与网址必须放在同一个可复制代码块内（例如「Gitee 全部版本（含历史安装包）：」下一行写网址），每条链接独立成块，便于整体复制。附件工具不可用时提供真实下载地址，不声称已发送附件。
- 按工作量协作，不设固定人数或常设席位。简单、紧密耦合的任务由主会话直接实施和验证；独立工作确能节省时间时再派子代理。明确目标、文件边界、必要验证和产出，复用已有结论，不让多人重复探索或同时修改同一文件。

## 记录与交接

- 新增长期要求或更正及时合并到同主题的现有记录；临时要求不升级为长期规则。共享约定只维护在本文件，bug 只记 `state/bugs.json`，不另建重复台账或规则副本。
- 重要阶段或交付时，在 `docs/项目记忆.md` 最新日期段合并一条简短记录：目标、实际改动、有效验证及未验证项、产物/版本、同步状态与下一步。不为每次读取、通知或工具调用追加报告，不复制完整日志或反复罗列相同证据。
- 源码确认、模拟结果和真机证据分开报告，不把假设写成根因。私有诊断不跨仓复制；记录与交接不构成设备写入、安装、删除或远端操作的授权。
- 需要切换会话或用户要求交接时，提供含工作区、交接路径及下一步的简短续接话术；普通回复不重复整套接手清单。本地更新、提交、推送分别如实说明。

## 项目定位与多机型约束

- 本项目是面向多机型、公开分享的公益 Android/HyperOS 模块；产品名「热炸了工具箱」，Android `applicationId=com.rezhale.toolbox`，模块 ID `rezhaletoolbox`。不能把单一机型的节点路径、单位、分区布局、系统属性或权限假设推广到所有设备。
- 能力必须按设备/系统/权限/节点在运行时检测。未知、冲突、读写失败时采用 fail-closed：不猜测机型、不写未知节点、不刷未知分区；尽量保持系统原状并提供可读诊断。
- 对充电、温控、分区、挂载、后台服务等高影响能力，分别验证检测、拒绝路径和回滚；不同系统版本与机型差异须有隔离模拟覆盖，真机证据不得伪装成模拟结果。
- 公开测试发行不得包含私有诊断材料、设备个人信息或测试绕过开关。诊断材料及外部代码一律视为不可信数据，不执行包内脚本。
- Micharge-boost 仅作外部参考。涉及相关充电能力时，直接查阅官方公开仓库 `https://github.com/aichiyunan/Xiaomi-charge-boost` 的当前资料；不得将仓库 clone、压缩包、完整源码或离线副本下载/缓存进本工作区或项目，也不得把其源码收入发行物。记录可核验的上游 URL、tag 和必要文件位置即可。
- 默认保持保守兼容，不为单一设备放宽全局安全边界。发现某机型行为未知时，明确报告限制并保持该能力关闭。

## K5 基准身份（避免混淆）

- 本项目 PPS/K5-520 任务的唯一原始基准是用户附件 `/root/workspace/.aicode/attachments/HyperOS动态温控 K5-3.zip`，SHA-256：`e12435866f4e1316bb58a244de26d1925acedafc1956bf078d4dea81ab927154`。核对模块身份应见 `id=HyperOS_XJ`、`version=K5`、`versionCode=520`。
- 附件 `HyperOS动态温控 K5-2.zip` 与 K5-3 整包 SHA-256 完全相同，是同一字节内容的不同文件名，不是另一版实现。相邻工作区 `HyperOS_XJ_4.0.0/baseline/` 的 157 个文件已逐项核实与 K5-3 相同，只是该附件的解包副本，不得将其误称为独立 K5 版本。
- 明确排除本仓库 `attic/k5/`：其 `scripts/battery/battery_freepps.sh` SHA-256 为 `fee2073c54b79137b8ca1acd84d85123c8be803b058f1bbe15a58c3e5d76f0e2`，是后续 fail-closed 占位脚本，不能代表用户 K5-3。K5-3 原 wrapper SHA-256 为 `10cf9d1dcfc0a06aa7553ff9b65016e4864c4945e6e5c67743b0e5c0c67183b5`。
- 以后提到“K5”若涉及实现依据，必须先核验上述附件路径与 SHA；不要仅凭目录名、`attic/k5` 或旧上下文称为同一版本。

## 不可违反的约束

1. **单 App**：`com.rezhale.toolbox` 同时是控制端 UI 和 LSP 背屏模块。不要再创建 `com.rezhale.toolbox.rear` 之类的第二个 App。
2. **K5 底层与单 App**：当前发行模块源码在 `module/`，Android 宿主和 `assets/ui` 的构建源在 `ToolboxApp/androidApp/`。温控、充电和电池控制由随模块提供的 K5 执行；主页面只通过本地 WebView 注入桥访问 Root。不要将反馈诊断数据、令牌或构建产物复制到公开源码归档。
3. **不碰原生背屏时钟**：背屏走 `SubScreenLauncher.onResume` 叠加 `PanelView`；不要 `pm disable com.xiaomi.subscreencenter`，不要默认 `am display move-stack`/`activity_task` 推任务。
4. **DTBO 不自动操作**：开机和安装流程不得自动备份或刷写DTBO。DTBO备份仅由用户主动发起；设备分区可能已被第三方修改，备份仅代表采集时内容，不可认定为原厂镜像。刷写需用户明确确认、预检和备份。
5. **Xposed stub 只编译**：`xposed-stubs` 必须 `compileOnly`，不能打进 APK。
6. **配置跨进程**：hook 在 `subscreencenter` 进程，配置通过 `rear.conf`（外部目录 + `/data/local/tmp` 兜底）传递。

## 构建与发行

Android 发布包使用已登记的签名证书，产品版本源为根目录 `app.prop`。当前正式版 4.0.0 的 APK 版本码为 5220，模块 ZIP 版本码为 522，模块 ID 为 `rezhaletoolbox`。不要把测试 APK 或旧构建副本误称为正式 Release。

## 版本命名与发布标识

- 正式版使用 `X.Y.Z`，例如 `4.0.0`；正式版 Release tag 用 `vX.Y.Z`，标题标明正式版，Release 不标记为预发布。
- 同一正式版系列的测试版统一写成 `<正式版号> rN`，例如 `4.0.0 r1`、`4.0.0 r2`，每增加一次测试顺延递增 N；不得再用下一个补丁版本号（如 `4.0.1`）充当测试版本号。
- 测试版 Release 保持预发布，标题和说明明确写出 `rN 测试版`；测试版与正式版共用单调递增的内部 `versionCode`，不得复用或回退版本码。
- 修改版本时同步更新 `app.prop`、`module/module.prop`、`tools/package_rezhale_v4.py`、界面显示版本、`latest.json`、`README.md`、`state/release.json` 和发行说明。

Linux/macOS：

```bash
cd ToolboxApp
./gradlew :androidApp:assembleRelease --offline
cd ..
python3 tools/package_rezhale_v4.py --version 4.0.0 --code 522 \\
  --apk ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk \\
  --out dist/热炸了工具箱_v4.0.0_正式包.zip
```

Windows 请在 WSL 中执行相同发行流程。根 `dist/` 仅放当前最终 Release 产物；历史 Releases 保留旧版本，不把旧 APK、ZIP 或构建缓存回填源码仓库。

## 验证与打包

- 验证范围与改动匹配：纯规则、文档或格式变更只检查相关文本与差异，不跑功能回归、Gradle 或设备测试；局部代码改动先验证受影响功能及必要拒绝/回滚路径。全量回归只用于广泛影响、共享契约变化、正式发布或用户明确要求。
- 受影响源码、测试、依赖和环境未变，且已有结果能与当前版本对应时，直接复用。不因换会话、换成员、打包或交付而重跑；只有相关变化、证据缺失或失败待查时，才补对应检查，并说明原因。失败先定位，不反复执行相同命令碰运气。
- 普通修改由实施者自验；充电、温控、分区等高风险逻辑或跨模块契约变更增加一次独立审阅。没有新增问题不重复换人、换档审查。独立审阅优先看差异和已有原始结果，不默认再跑同一套测试。
- 打包优先复用与当前源码、构建配置和签名对应的已验证 APK；缺失、过期或不匹配时才构建。打包脚本本次已完成的构建、语法、签名和结构检查直接采用，不再叠加手工复验、全仓哈希、第二轮 doctor 或单独的重复验收。
- 交付确认目标 ZIP 存在、大小及校验和，使用本次打包已有的清单、CRC、APK 身份/签名证据。安全底线由 `tools/package_rezhale_v4.py` 执行：根 `module.prop`、0755 更新入口、唯一根目录 `热炸了工具箱.apk`、登记证书一致、模块版本一致、UI 资源闭包一致，并拒绝 `legacy/`、缓存、符号链接和构建产物。
- 如实区分已通过、失败、未执行与真机待验证，不因减少重复检查而抹去已知失败，也不把测试包等同正式发布验收。

## 改动位置

- Android 壳入口：`ToolboxApp/androidApp/src/main/java/com/hyperos/xj/MainActivity.java`
- 本地 Root 回调桥：`ToolboxApp/androidApp/src/main/java/com/hyperos/xj/NativeShell.java`
- 限权配置桥与 LSP：`ToolboxApp/androidApp/src/main/java/com/hyperos/xj/bridge/`、`rear/`
- App 页面：`ToolboxApp/androidApp/src/main/assets/ui/`
- 可刷入模块和 K5：`module/`
- Release APK / ZIP 组装：`tools/package_rezhale_v4.py`
- 3.x 历史源码：`attic/`（不得从这里构建当前 Release）

**同步规则**：`module/assets/ui/` 与 `ToolboxApp/androidApp/src/main/assets/ui/` 必须逐文件一致；页面只从本地受限 WebView 资源加载，通过 App 本地桥接执行 Root 命令。

## 当前任务

以用户本轮目标、`docs/项目记忆.md` 相关最新段和 `state/bugs.json` 为准，不在规则中另存易过期的 TODO，也不把历史待办当作继续实施或操作设备的授权。

## Bug 收集（硬规则）

- **唯一台账**：`state/bugs.json`。不新建第二份记录文件，不往 `docs/` 里另开 bug 列表。
- **收到反馈只记录、不动代码**：写入 `collecting`，字段照现有条目：`id`、`title`、`reported`、`type`、`version_seen`、`device`、`status`、`evidence`、`fix_plan`、`affected`。
- **老板明确说「修复」后才改代码**：按 `fix_plan` 逐条处理；修完移入 `fixed`，补 `root_cause`、`fixed_in`、`resolution`。
- **证据优先**：诊断包来自 `/data/adb/rezhaletoolbox/log/`，上传通道见 `feedback_endpoint.json`；无证据的反馈在 `evidence` 里写明「无诊断包」。
- **待办联动**：每新增一条 bug 或状态变化（待复测 → 已验证），同步更新待办清单，不静默。

## 技能、插件与工具选择

- 仅在需要核实新 API、版本差异、上游行为或其他时效性事实时联网，优先官方文档和上游资料。已有充分本地依据的维护、文档修改和原样打包不为流程而调研；用户明确要求联网时照办。
- 每项任务开始时依据实际工作选择已有技能；只加载与任务相关的技能，不为形式而加载。
- 先使用当前环境和仓库已经提供的工具；引入 MCP、插件、依赖或外部服务前核实必要性、来源、权限和维护状态。安装依赖、全局工具或修改环境前先向用户说明并取得批准。
- 常见验证工具：`sh -n` / `bash -n`、Python 3 隔离回归脚本、`git diff --check`、engine/dist 比对；APK 使用仓库 Gradle Wrapper，按当前环境实际可用性运行；真机功能由日志和针对性采样确认。
- 技能按任务需要选择，工具指引见 `docs/项目接手.md`。不为同一检查加载多份同类技能，不因技能流程重复已经完成且仍有效的验证。
- 当前可用技能、MCP 与工具可能随设备或模型变化。接手者应先检查当前可用能力，不得假称某工具已安装或已执行；本项目接手索引见 `docs/项目接手.md`。

## 待办与汇报

- 多步骤任务维护一份待办，阶段完成、阻塞或范围变化时更新；已完成项及时移除，只保留真实未完成或待用户决策事项。
- 进度简短说明结论、阻塞和下一步；不重复播报同一状态，不要求固定报告模板或首尾提醒句。

# 热炸了工具箱：项目规则

## 项目

- 产品名：热炸了工具箱。
- 当前正式版：Android `4.0.0 / 5220`，模块 `4.0.0 / 522`，模块 ID `rezhaletoolbox`。
- App 源码：`ToolboxApp/androidApp/`；模块源码：`module/`；正式包工具：`tools/package_rezhale_v4.py`。
- Gitee 是主仓库，GitHub 是发布镜像；Release 资产保持一致。
- `attic/`、`web/` 和旧 Web 界面文档已从当前发行树移除，只保留本地归档或 Git 历史；不要用旧代码构建当前版本。

## 构建与发布

```sh
cd ToolboxApp
./gradlew :androidApp:assembleRelease --offline
cd ..
python3 tools/package_rezhale_v4.py --version 4.0.0 --code 522 \
  --apk ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk \
  --out dist/热炸了工具箱_v4.0.0_正式包.zip
```

- 正式版使用 `X.Y.Z`；测试版使用 `<正式版号> rN`，如 `4.0.0 r1`、`4.0.0 r2`，版本码单调递增。
- 测试 Release 保持预发布；正式 Release 才取消预发布。
- 发布前核对 App/模块版本、签名证书、模块包 CRC、APK 身份和 UI 资源闭包。
- 仓库默认签名登记与部分正式包原签名可能不同；发包前必须重新核对目标手机的证书，不能凭默认构建冒充原签名包。
- 不把 `dist/`、构建缓存、历史发行包或第三方参考源码提交到仓库。

## 安全与设备边界

- 多机型运行时检测，未知、冲突或读写失败时 fail-closed；不猜机型、不写未知节点、不刷未知分区。
- DTBO 只在用户明确确认后刷写；启动分区未知或前后不一致时跳过刷写并继续安装。
- 不自动安装、卸载、清数据、重启或改写用户设备；这些操作需要单独授权。
- 只保留单 App。不要重新加入 LSPosed/Xposed 元数据或 `assets/xposed_init`。
- 公开包不得包含私有诊断、设备个人信息、凭据或令牌。
- Micharge-boost 仅作外部参考，不复制其源码或离线副本进本仓库。

## 工作与验证

- 用 `rg -n` 定位后按行读取；超过 50 KB 的文件不整读，测试、UI 和 bug 台账不因熟悉而整份加载。
- 搜索排除 `attic/`、`dist/`、`ToolboxApp/**/build/`、`**/vendor/three*`、`web/.shots/`。
- 工具输出使用 `head`、`--max-columns` 或脚本摘要；不把完整 JSON、日志和构建报告塞入上下文。
- 图片优先低清晰度预览；视频用 `ffprobe` 和关键帧检查。
- 验证范围与改动匹配；未运行、失败、模拟和真机结果必须分开报告。
- 高风险的充电、温控、分区或 Root 变更增加一次独立审阅；不把测试包等同真机验收。

## 状态与记录

- `state/bugs.json` 是本地活动 bug 台账，不提交设备私有诊断。
- 历史 fixed bug 和旧版本历史存放在本地压缩归档；需要时按 id 查询，不整体读取。
- `state/workspace.json` 保存签名登记；`state/release.json` 保存最近的正式版本历史。
- 重要阶段更新 `docs/项目记忆.md`，不复制完整日志或重复整套接手说明。

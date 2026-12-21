# 热炸了工具箱

面向 HyperOS 多机型的独立 Android App 与 Root 模块，提供电池信息、K5 温控/充电和背屏卡片能力。当前产品版本为正式版 4.0.0。

- Android App：`com.rezhale.toolbox`，版本 `4.0.0`，版本码 `5220`
- Root 模块：`rezhaletoolbox`，版本 `4.0.0`，版本码 `522`
- 正式版安装包：`rezhale_toolbox_v4.0.0.zip`。包含界面材质与返回键修复、气泡连续修复，以及 DTBO 识别 22 款、公版 PPS 集成和卸载恢复。启动分区未知或前后不一致时跳过 DTBO 刷入。
- 测试版命名：正式版 `4.0.0` 对应的测试版使用 `4.0.0 r1`、`4.0.0 r2` 顺延编号，不再使用 `4.0.1` 作为测试版号；内部版本码单调递增，测试版 Release 保持预发布。
- APK 源码：`ToolboxApp/androidApp/`
- Android WebView 页面：`ToolboxApp/androidApp/src/main/assets/ui/`
- 可刷入模块源码：`module/`
- 3.x 历史源码：`attic/`；旧版本 Release 继续保留在版本历史中。

Linux/macOS 离线构建：

```sh
cd ToolboxApp
./gradlew :androidApp:assembleRelease --offline
```

将构建的 APK 与根 `module/` 组装并校验：

```sh
cd ..
python3 tools/package_rezhale_v4.py \
  --version 4.0.0 --code 522 \
  --apk ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk \
  --out dist/热炸了工具箱_v4.0.0_正式包.zip
```

`state/workspace.json` 登记发布签名证书 SHA-256。4.0.0 为正式版；原版测试包保留模块 ID `rezhaletoolbox`。真机安装、Root 节点、温控、充电或分区操作须另行授权，离线测试不等同于真机验收。公开发布不得包含设备私有诊断材料或凭据。

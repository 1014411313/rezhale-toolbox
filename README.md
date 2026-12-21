# 热炸了工具箱

面向 HyperOS 多机型的独立 Android App 与 Root 模块，提供电池信息、K5 温控/充电和背屏卡片能力。当前产品版本为 4.0.1。

- Android App：`com.rezhale.toolbox`，版本 `4.0.1`，版本码 `5210`
- Root 模块：`rezhaletoolbox`，版本 `4.0.1`，版本码 `521`
- 测试版安装包：`rezhale_toolbox_v4.0.1.zip`。DTBO 识别 22 款，软件层电池控制名单仍为 15 款。启动分区未知或前后不一致时跳过 DTBO 刷入。
- APK 源码：`ToolboxApp/androidApp/`
- Android WebView 页面：`ToolboxApp/androidApp/src/main/assets/ui/`
- 可刷入模块源码：`module/`
- 3.x 历史源码：`attic/`；旧版本 Release 继续保留在版本历史中。

Linux/macOS 离线构建：

```sh
cd ToolboxApp
./gradlew :androidApp:assembleRelease --offline
```

将构建的测试 APK 与根 `module/` 组装并校验：

```sh
cd ..
python3 tools/package_rezhale_v4.py \
  --version 4.0.1 --code 521 \
  --apk ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk \
  --out dist/热炸了工具箱_v4.0.1_测试包.zip
```

`state/workspace.json` 登记发布签名证书 SHA-256。当前 4.0.1 是测试版，不是正式版；原版测试包保留模块 ID `rezhaletoolbox`。真机安装、Root 节点、温控、充电或分区操作须另行授权，离线测试不等同于真机验收。公开测试 Release 不得包含设备私有诊断材料或凭据。

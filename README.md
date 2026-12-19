# 热炸了工具箱

面向 HyperOS 多机型的独立 Android App 与 Root 模块，提供电池信息、K5 温控/充电和背屏卡片能力。当前产品版本为 4.0.0。

- Android App：`com.rezhale.toolbox`，版本 `4.0.0`，版本码 `5200`
- Root 模块：`rezhaletoolbox`，版本 `4.0.0`，版本码 `520`
- 模块安装包：`/root/workspace/HyperOS_XJ_4.0.0/dist/20261218_205500/热炸了工具箱_4.0.0.zip`（原版测试包）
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
  --version 4.0.0 --code 520 \
  --apk ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk \
  --out dist/热炸了工具箱_v4.0.0_测试包.zip
```

`state/workspace.json` 登记发布签名证书 SHA-256。当前 4.0.0 是测试版，不是正式版；原版测试包保留模块 ID `rezhaletoolbox`。真机安装、Root 节点、温控、充电或分区操作须另行授权，离线测试不等同于真机验收。公开测试 Release 不得包含设备私有诊断材料或凭据。

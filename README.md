# 热炸了工具箱

面向 HyperOS 多机型的 Android App 与 Root 模块，提供电池信息、温控、充电和背屏能力。

当前正式版：`4.0.0`，App 版本码 `5220`，模块版本码 `522`。
最新测试版（预发布）：`4.0.0 r4`，App 版本码 `5231`，模块版本码 `524`；使用独立新签名，不能直接覆盖旧签名 App。

- Android App：`com.rezhale.toolbox`
- Root 模块 ID：`rezhaletoolbox`
- 正式包：`rezhale_toolbox_v4.0.0.zip`
- 测试版命名：`4.0.0 r1`、`4.0.0 r2`、`4.0.0 r3`、`4.0.0 r4` 顺延；测试版保留预发布状态
- 旧版源码与旧界面原型不在当前树中，历史版本请查看 Git 标签和 Releases

## 源码结构

```text
ToolboxApp/androidApp/                 Android App 与 WebView 资源
module/                                可刷入模块、脚本和 DTBO 资源
tools/package_rezhale_v4.py            当前正式包组装与校验
state/workspace.json                   发布签名证书登记
```

## 构建

```sh
cd ToolboxApp
./gradlew :androidApp:assembleRelease --offline
```

## 组装模块包

先按发布要求签名 APK，再执行：

```sh
cd ..
python3 tools/package_rezhale_v4.py \
  --version 4.0.0 --code 522 \
  --apk ToolboxApp/androidApp/build/outputs/apk/release/androidApp-release.apk \
  --out dist/热炸了工具箱_v4.0.0_正式包.zip
```

正式包必须使用与原发布一致的签名证书。安装、Root 写入、DTBO 刷写和真机充电验证均需另行确认。

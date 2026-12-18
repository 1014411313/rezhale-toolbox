# 诊断包接收 Worker（可选备用路径）

App 直传授权与上传方式保持现状，本 Worker 仅控制 Cloudflare 备用中转路径，不涉及或改变 App 授权配置。

---

## 部署（约 3 分钟，手机也能做）

1. 为目标私有仓库创建 GitHub Fine-grained token：GitHub → Settings → Developer settings → **Fine-grained tokens** → Generate new token
   - Repository access：只选专门存放诊断包的私有仓库
   - Permissions → Repository permissions：**Contents: Read and write**（只要这一项）
   - 将 token 配置为 Cloudflare Worker Secret `GH_TOKEN`；不要把它写入 Worker 脚本或仓库文件

2. Cloudflare：`dash.cloudflare.com` → **Workers & Pages → Create → Workers → Start with Hello World!**
   - 名字填 `xj-feedback` → **Deploy**
   - 点 **Edit code**，清空示例代码，粘贴本目录 `worker.js` 全文 → **Deploy**

3. 同一 Worker → **Settings → Variables and Secrets → Add**：
   - `GH_TOKEN`：类型 **Secret**，值为第 1 步的 token
   - `GH_REPO`：类型 **Variable**，填写目标私有仓库的 `owner/repo`，例如 `private-owner/feedback-box`（替换为实际私有仓库）
   - 目标必须是专用私有仓库，不能填写公开源码仓库 `1014411313/HyperOS_XJ`；缺少或格式错误时 Worker 会报告配置失败
   - 保存后按提示 **Deploy** 一次

   （命令行可用 `wrangler secret put GH_TOKEN` 设置 Secret；`GH_REPO` 在 Worker Variables 中显式配置，再运行 `wrangler deploy`。）

4. 部署完页面会给出地址，形如 `https://xj-feedback.<子域>.workers.dev`，填进仓库根目录 `feedback_endpoint.json`：

   ```json
   { "url": "https://xj-feedback.<子域>.workers.dev" }
   ```

   留空则 App 只生成本地包、不上传；App 从 jsDelivr / Gitee / GitHub raw 依次读这个文件，改完不用重新发版。

## 上传后的样子

- `feedback/<时间戳>_rezhale_toolbox_diag_xxx.tar.gz`：诊断包本体
- `feedback/<时间戳>_rezhale_toolbox_diag_xxx.txt`：机型、上传时间、你在 App 里写的问题描述

作者读完、修完后会把这些文件从仓库删掉。

## 限额

- 单包上限由 `wrangler.toml` 的 `MAX_BYTES` 配置，默认 8 MiB；Worker 强制封顶 8 MiB，调大配置也不会放宽。
- GitHub Contents API 单文件建议 ≤ 25 MiB；诊断包一般 1–3 MiB。

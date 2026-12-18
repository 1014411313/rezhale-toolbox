# web/ — 界面入口

- `index.html`：**唯一入口**，直接来自设计稿 `热炸了工具箱_网页设计预览.html`（1:1 保留排版、组件、文案与 WebGL 折射），末尾挂载三支脚本做真实数据绑定：
  - `js/core/api.js` 原生桥 / mock
  - `js/core/state.js` device / config / draft 状态层
  - `js/adapter.js` 把设计稿的开关与下拉接到 config + apply
- `app-v1.html`（已移入 `.archive/`）：主代理此前自绘的版本，布局与设计稿不一致，仅作留档，不参与构建。
- `css/`、`js/core/{ui,router,glass,background,util}.js`、`js/pages/*`：上一版自建界面使用，当前入口不引用；确认不再需要后可删除。
- `.shots/`：验收截图。

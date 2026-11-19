# MirLOCI 前端 UIUX 全面升级接力执行文档（Workbench v3 落地指南）

- **文档版本**：v1.0.0（2026-11-18）
- **定稿原型基准（唯一视觉与交互真源）**：
  - 本地可交互 HTML 原型：[design-previews/workbench-v3/index.html](../design-previews/workbench-v3/index.html)
  - 原型完整样式表：[design-previews/workbench-v3/preview.css](../design-previews/workbench-v3/preview.css)
  - 原型完整结构与状态逻辑：[design-previews/workbench-v3/preview.js](../design-previews/workbench-v3/preview.js)
  - 原型自动化几何与动效校验脚本：[design-previews/workbench-v3/inspect.mjs](../design-previews/workbench-v3/inspect.mjs)（验证结果见 [validation.json](../design-previews/workbench-v3/validation.json)，`passed: true`）
  - 16 张定稿实拍截图：[design-previews/workbench-v3/screenshots/](../design-previews/workbench-v3/screenshots/)
- **配套设计规范**：
  - [MirLOCI UI 美化参考选集（第 10 节）](MirLOCI-UI美化参考选集.md)
  - [MirLOCI UIUX 设计说明](MirLOCI-UIUX设计说明.md)
  - [MirLOCI UI 组件开发规范](MirLOCI-UI组件开发规范.md)

---

## 1. 任务目标与总原则（接手 Agent 必读）

本任务旨在将已通过用户确认的 **Workbench v3 高级极简 UIUX 原型**（融合 `BoardUI`、`Bencho.dev`、`HeroUI · HeroSpace`、`DesignBookmark Motion`、`Detail.design` 五大参考站设计范式）完整落地到 MirLOCI 的生产前端代码库（`packages/ui-kit`、`apps/desktop`、`plugins/mirloci.{assets,fonts,notes,artifacts}`）中，并完成开发版与 MSI 包内原生回归验收。

### 1.1 严禁破坏的业务与架构边界
1. **只改前端 UIUX 与共享组件，不破坏 Core / Rust / SQLite 权威契约**：
   - 保持现有 `@mirloci/sdk` 的 IPC 命令、数据不可变版本（`r1`、`r2`…）、文件租约释放、幂等发送、表单草稿守卫（`formPersistence.ts`）与 Test/Release 渠道隔离逻辑 100% 不变。
   - 四个领域插件（`plugins/mirloci.assets`、`plugins/mirloci.fonts`、`plugins/mirloci.notes`、`plugins/mirloci.artifacts`）继续通过 `@mirloci/sdk` 与公开的 `@mirloci/ui-kit` 工作，禁止绕过 SDK 或引入私有跨包导入。
   - **不启动 M07 延期画板（`mirloci.board`）**，阶段完成数保持 `6/6`。
2. **以 `design-previews/workbench-v3/` 为像素级实现参照**：
   - 实现每个模块前，先对照 `design-previews/workbench-v3/preview.css` 与 `preview.js` 中对应的 DOM 层次、CSS 变量和交互行为，不得凭空退回旧版粗框线或顶部占位筛选栏。

---

## 2. 全局应用壳与设计系统改造清单（Phase 1：`@mirloci/ui-kit` & `apps/desktop` 壳层）

### 2.1 升级全局语义 Token 与全域无底槽滚动条
- **目标文件**：
  - [packages/ui-kit/src/tokens.css](../packages/ui-kit/src/tokens.css)
  - [packages/ui-kit/src/workbench.css](../packages/ui-kit/src/workbench.css)
  - [apps/desktop/src/shell.css](../apps/desktop/src/shell.css)
- **具体实施要求**：
  1. **表面色阶（Tonal Hierarchy）**：
     - **亮色模式（HeroSpace + Bencho 柔和色阶）**：
       - `--mirloci-bg-sidebar: #f3f3f5`（左侧 `48px` 导航轨、`220px` 次级侧栏、右侧 `40px` 第一层上顶栏共用底座色）
       - `--mirloci-bg-canvas: #f4f4f6`（次级底槽，用于设置页 `16px` 圆角外槽、二级页顶栏、看图舞台）
       - `--mirloci-bg-surface: #ffffff`（内嵌画布 `.workspace-body`、卡片与设置内嵌行表面）
       - `--mirloci-bg-selected: #ffffff`（侧栏与导航轨激活项纯白浮起底色）
       - `--mirloci-text-primary: #18181b`、`--mirloci-text-secondary: #52525b`、`--mirloci-text-muted: #8e8e93`
       - `--mirloci-border-subtle: rgb(24 24 27 / 0.06)`、`--mirloci-border-strong: rgb(24 24 27 / 0.12)`
       - `--mirloci-shadow-pill: 0 1px 2.5px rgb(0 0 0 / 0.06), 0 0 0 0.5px rgb(0 0 0 / 0.04)`
     - **暗色模式（DesignBookmark 四级微明度阶梯）**：
       - `--mirloci-bg-sidebar: #0c0c0e` → `--mirloci-bg-canvas: #131316` → `--mirloci-bg-surface: #1b1b1f` → `--mirloci-bg-elevated: #242429`
       - `--mirloci-border-subtle: rgb(255 255 255 / 0.065)`，卡片与浮层配 `inset 0 1px 0 rgb(255 255 255 / 0.05)` 顶边微高光。
  2. **全域无底槽主题化滚动条（Themed Minimal Scrollbars）**：
     - 定义 `--mirloci-scrollbar-thumb: #84848d`（暗色 `#6c6c76`，确保与背景对比度 ≥ 3:1）与 `--mirloci-scrollbar-track: transparent`；
     - 在所有滚动容器上设置 `scrollbar-width: auto; scrollbar-color: var(--mirloci-scrollbar-thumb) var(--mirloci-scrollbar-track);`（**严禁对 `scrollbar-color` 添加 `transition` 以免触发 WebKit 闪烁 Bug**）；
     - 附带 `@media (prefers-contrast: more)` 的黑白高对比度覆盖（`#000000` / `#ffffff`），以及 `@supports not (scrollbar-color: auto)` 下的 `::-webkit-scrollbar`（`8px` 宽、圆角胶囊滑块、透明轨道）回退。
  3. **圆点微胶囊徽标（`.badge`）与物理按压反馈**：
     - 将 `.badge` 升级为 `border-radius: 999px; font-variant-numeric: tabular-nums;`，状态类（`success` / `warn` / `danger`）通过 `::before` 渲染 `6px × 6px` 语义色圆点；
     - 为所有可交互 `<button>` 添加 `:active:not(:disabled) { scale: 0.97; }` 与微光主按钮渐变（`--mirloci-accent-gradient`）。

### 2.2 落地“左侧栏通高 + 两层顶栏（按需克制） + 外框内画布 + 右侧并排停靠栏”骨架
- **目标文件**：
  - [packages/ui-kit/src/workbench.tsx](../packages/ui-kit/src/workbench.tsx)
  - [packages/ui-kit/src/workbench.css](../packages/ui-kit/src/workbench.css)
  - [apps/desktop/src/App.tsx](../apps/desktop/src/App.tsx)
  - [apps/desktop/src/shell.css](../apps/desktop/src/shell.css)
  - [apps/desktop/src/ShellTools.tsx](../apps/desktop/src/ShellTools.tsx)
- **具体实施要求（对照原型 `preview.js` 第 415–790 行 & `preview.css` 第 220–850 行）**：
  1. **左侧栏通高与 HeroSpace 纯白微浮起激活态**：
     - 左侧 `48px` 主导航轨与 `220px` 次级侧栏从顶到底通高（`100%`），不受右侧第二层工具栏影响；
     - 次级侧栏头部（`SidebarHeader`）定高 `40px`，去掉底部分割硬线；侧栏滚动体（`.ml-sidebar-body`）与检视栏滚动体上下边缘应用 `mask-image: linear-gradient(to bottom, transparent 0, #000 8px, #000 calc(100% - 10px), transparent 100%)` 渐进羽化；
     - 激活态（`.active` / `[aria-current="page"]` / `[aria-current="true"]`）采用 `--mirloci-bg-selected` + `--mirloci-shadow-pill` 纯白微浮起胶囊，去掉左侧粗黑竖条。
  2. **第一层上顶栏（`.upper-topbar`，定高 `40px`）——最左 `< >` + 按需模式胶囊 + 去右侧栏按钮**：
     - 最左侧固定放置 **`<`（后退 `ChevronLeft`）、`>`（前进 `ChevronRight`）两个页面历史操作图标**（**彻底移除全部上箭头 `↑`**）；
     - **按需配置主模式切换胶囊（`.page-mode-pill`）**：
       - **仅多主视图页面**在 `< >` 右侧渲染 `.page-mode-pill`：
         - 素材页：`[ 📁 源文件 | 🥞 整理素材 ]`（纯图标胶囊 `icon-only`）
         - 知识页：`[ 审阅流 | 框架对齐 | 局部脉络 ]`
         - 字体页：`[ 字库浏览 | 等条件比较 ]`
         - 项目与成品页：`[ 项目与集合 | 成品库 ]`
         - 任务与系统中心：`[ 任务 | 通知 | 全局搜索 ]`
       - **单主视图页面（`Chat`、`笔记`、`设置`）严禁在上顶栏渲染模式切换胶囊**，`< >` 右侧保持大片纯净拖拽留白！
     - **移除上顶栏右侧的右侧栏开关按钮**，上顶栏最右端仅保留原生窗口控制按钮 `WindowControls`（`— □ ×`）。
  3. **外框内画布（`.workspace-body`）与第二层下顶栏（`.sub-toolbar`，定高 `38px`）**：
     - `.workspace-body` 采用 `background: var(--mirloci-bg-surface); border-start-start-radius: 10px; box-shadow: -1px -1px 0 var(--mirloci-border-subtle), 0 4px 20px rgb(0 0 0 / 0.03); overflow: clip;`，内部并排容纳左侧 `.center-column`（`flex: 1`）与右侧 `.docked-inspector`（`360px`）；
     - `.sub-toolbar`（高 `38px`）位于 `.center-column` 顶部，与右侧 `.inspector-head`（高 `38px`）水平齐平；
     - `.sub-toolbar` 左侧标题采用 `HeroUI` 双色调排版（`600` 字重主标题 + `#8e8e93` 轻量计数）；搜索框 `.search-slot` 采用无框圆角胶囊槽配 `<kbd class="kbd-hint">⌘F</kbd>`，`:focus-within` 从 `164px` 平滑展开至 `210px`。
  4. **右侧停靠检视栏（`.docked-inspector`，`360px`）同位切换图标与 240ms 阻尼动效**：
     - 将 `.inspector-head` 最右侧的 `×` 关闭按钮替换为**收起/打开右侧栏切换图标**（常态显示右侧实心分栏 `PanelRightSolid`，悬停显示向右收起箭头 `PanelRightClose`）；
     - 点击收起时，`.docked-inspector` 通过 CSS 过渡（`flex-basis` 与 `inline-size` 从 `360px` 过渡至 `0px`，时长 `240ms cubic-bezier(0.22, 1, 0.36, 1)`，内部包裹 `360px` 定宽 `.docked-inspector-inner` 防止文字挤压重排，并在 `prefers-reduced-motion: reduce` 下设为 `0ms`）平滑收起；
     - 当右侧栏收起时，在 `.sub-toolbar` 最右侧的 `.sub-toolbar-inspector-slot`（**同一 38px 行最右端相同屏幕坐标**）平滑显现打开右侧栏图标（常态 `PanelRight`，悬停 `PanelRightOpen`）！
     - **右侧栏内部去框线化**：`.docked-inspector` 内部详情段落（`.insp-card`）移除四周边框与独立白盒背景，改用无框透明背景 + `1px solid var(--mirloci-border-subtle)` 底部细横线分隔。

### 2.3 所有筛选与试字面板全面改为下拉菜单式 Popover（零顶部空间占用）
- **目标文件**：
  - [packages/ui-kit/src/workbench.tsx](../packages/ui-kit/src/workbench.tsx)（`ToolPopover` 组件）
  - [plugins/mirloci.assets/src/filters.tsx](../plugins/mirloci.assets/src/filters.tsx)
  - [apps/desktop/src/KnowledgePage.tsx](../apps/desktop/src/KnowledgePage.tsx)
  - [plugins/mirloci.fonts/src/workbench.tsx](../plugins/mirloci.fonts/src/workbench.tsx)
- **具体实施要求（对照原型 `preview.js` 第 522–635 行 & `preview.css` 第 645–710 行）**：
  - **彻底移除在页面上方撑开一长条的筛选条件栏（`.filter-strip`）与字体试字通栏（`.specimen-popover`）**；
  - 所有页面的「筛选 `▾`」与字体的「试字与轴 `▾`」统一使用原生 `<div popover="auto" className="dropdown-popover">` 锚定在触发按钮正下方（`@supports (position-area: block-end)` 下使用 `position-area: block-end span-inline-end; position-try-fallbacks: flip-block, flip-inline, flip-block flip-inline;`，并保留 `beforetoggle` 的 `getBoundingClientRect()` 坐标回退）；
  - 打开筛选下拉菜单时，下方 `.center-scroll` 画布的 `top` 坐标必须保持完全不变（零布局挤压）。

---

## 3. 分模块工作台精细升级清单（Phase 2：内置页面与四大领域插件）

### 3.1 Chat 工作台（`apps/desktop/src/Chat*.tsx`、`ContextMeter.tsx`、`chat.css`）
1. **上顶栏与右侧预览栏精简**：
   - 上顶栏最左仅保留 `<` `>`，不渲染 `[当前对话 | 资料与上下文]` 胶囊；
   - 右侧预览栏头部（`.inspector-head`）**去掉 `Pin`（固定）与 `Maximize2`（独立窗口展开）两个图标**，在预览标签页（`.inspector-tabs`）右侧紧跟一个 **`+`（添加预览标签页）按钮**，最右侧仅保留收起右侧栏图标。
2. **所有二级界面全部改为原生 `<dialog>` Modal 弹窗，严禁切换 Chat 主界面**：
   - **选择本轮资料与知识（Scope）**、**管理工作文件夹（Folders）**、**上下文预算与历史压缩（Context）**、**会话归属文件夹（Session Folder）** 全部使用原生 `<dialog closedby="any">` + `showModal()` 在半透明微模糊遮罩（`backdrop-filter: blur(4px)`）上弹出，底下始终保留完整的 Chat 消息流与双层输入舱；
   - 为 `dialog:modal` 与 `dialog::backdrop` 设置 `overscroll-behavior: contain`（且 `dialog::backdrop` 设 `overflow: hidden`），防止滚轮穿透滚动底层页面。
3. **Bencho.dev 同款分段式上下文用量仪表（`ContextMeter.tsx`）**：
   - 在上下文弹窗与资料选择弹窗中，实现带 `4px` 间隙的圆角分段进度条（`.bencho-segments`）+ 大号等宽数字（如 `23.4K of 128K tokens`）+ 圆角方点胶囊图例（`.bencho-legend-chip`）；
   - 输入舱 `<textarea>` 应用 `field-sizing: content; resize: vertical;`。

### 3.2 素材工作台（`apps/desktop/src/SourcesPage.tsx`、`AssetModule.tsx`、`plugins/mirloci.assets/`）
1. **双层顶栏分工**：
   - 第一层上顶栏：`<` `>` + `[ 📁 | 🥞 ]`（源文件浏览 `SourcesPage` / 整理素材库 `mirloci.assets` 切换胶囊）；
   - 第二层下顶栏：当前目录名与计数 + 胶囊搜索框（`⌘F`）+ `筛选 ▾`（下拉 Popover）+ `[图墙 | 瀑布 | 列表]` + 缩略图密度滑块 + `多选` + `+ 导入`；
2. **画廊卡片与底部批量栏**：
   - 保持自适应原比例图墙（方案 B），图片卡片增加 `inset 0 0 0 1px rgb(0 0 0 / 0.04)` 内描边与柔和底部渐晕；
   - 批量操作栏（`.batch-bar-wrap`）仅在显式多选且有选中项时出现在 `.center-column` 底部，绝不横跨遮挡右侧停靠检视栏；
   - 原位看图舞台與素材组编排（`[A, B, A, C]` 独立出现 ID）作为 `.center-column` 内部的中央二级表面呈現，右侧停靠检视栏保持联动。

### 3.3 知识工作台（`apps/desktop/src/Knowledge*.tsx`、`knowledge.css`）
1. **双层顶栏分工**：
   - 第一层上顶栏：`<` `>` + `[ 审阅流 | 框架对齐 | 局部脉络 ]`；
   - 第二层下顶栏：当前队列/焦点名与计数 + 胶囊搜索框 + `筛选 ▾`（下拉 Popover）+ `批量` + `+ 新建知识`；
2. **Detail.design 静止态大减负（Calm Resting State）与 Bencho 无框嵌套 / 点阵脉络图**：
   - **审阅流卡片（`.k-card`）**：去掉底部分割横线，次要操作按钮组（`.calm-actions`：标记已回顾、编辑等）默认 `opacity: 0`，仅在 `:hover`、`:focus-within` 或当前激活焦点卡（`.active`）上平滑显现；
   - **框架对齐视图（`.framework-row`）**：采用 `#F4F4F6`（暗色 `#131316`）`16px` 圆角底槽包裹 `#FFFFFF` `12px` 圆角挂载卡片；
   - **局部脉络视图（`.graph-three-cols`）**：采用确定性一跳三列布局，背景应用 `18px` 点阵径向画布底纹（`radial-gradient`）。

### 3.4 字体工作台（`apps/desktop/src/Font*.tsx`、`plugins/mirloci.fonts/`）
1. **双层顶栏与下拉试字菜单**：
   - 第一层上顶栏：`<` `>` + `[ 字库浏览 | 等条件比较 ]`；
   - 第二层下顶栏：`[家族 | 逐 Face]` + 胶囊搜索框 + `筛选 ▾`（下拉 Popover）+ `试字与轴 ▾`（下拉 Popover，不在页面顶部撑开通栏）+ 字号滑块 + `系统计划` + `+ 添加字体`；
2. **样张卡片静止态减负**：
   - 样张卡（`.font-card`）去掉底部分割横线，右下角「加入比较 / 系统操作」按钮组归入 `.calm-actions`（悬停/聚焦/激活时显现），缺字字符继续以虚线占位框如实标明，不拿系统回退字体冒充。

### 3.5 笔记工作台（`apps/desktop/src/DocumentModule.tsx`、`plugins/mirloci.notes/`）
- 第一层上顶栏：**仅保留 `<` `>`**（不放模式切换胶囊）；
- 第二层下顶栏：目录路径 / 笔记标题 + `● 已保存 rN` 圆点微胶囊 + `插入引用` + `历史` + `送入全局会话` + `保存版本`；
- 中央连续写作画布保持无干扰排版与段落侧边微露手柄（`.note-block-gutter`），AI 改写建议以原位 Diff 卡片挂载在对应段落下方，右侧停靠栏承载去框线化的「文档 Chat | 引用 | 属性与历史」。

### 3.6 项目与成品工作台（`plugins/mirloci.artifacts/`、`apps/desktop/src/ExportTasks.tsx`）
- 第一层上顶栏：`<` `>` + `[ 项目与集合 | 成品库 ]`；
- 项目成员表采用 `BoardUI` 同款**无框极简表格（`.compact-table-wrap`）**：去掉深灰表头背景框，仅用 `1px solid var(--mirloci-border-subtle)` 极细横线分隔，保护 `[A, B, A]` 重复出现成员的独立出现 ID。

### 3.7 设置与管理中心（`apps/desktop/src/SettingsPage.tsx`、`settings.css`）
- 第一层上顶栏：**仅保留 `<` `>`**（左侧次级侧栏已是完整四分组导航，严禁在顶栏重复渲染设置分组胶囊）；
- 第二层下顶栏：当前设置分类名与作用域 + 唯一设置搜索框 + 表单草稿状态圆点徽标 + `恢复已保存值` + `保存设置`；
- 中央表单区采用 `Bencho.dev` 同款 **4px-Seam 无框色阶嵌套（`.setting-group-card`）**：外层 `16px` 圆角浅灰底槽（`padding: 5px; gap: 4px; background: var(--mirloci-bg-canvas)`）包裹内层 `12px` 圆角纯白设置行（`.setting-row`），彻底取消刺眼的 `1px` 贯穿分割线。

---

## 4. 实施步骤与门禁验收命令（Step-by-Step Execution Plan）

接手 Agent 请严格按以下 4 个阶段推进，每完成一步运行对应检查：

1. **Step 1：升级 `@mirloci/ui-kit` 与全局应用壳（`App.tsx` / `shell.css`）**
   - 移植 `design-previews/workbench-v3/preview.css` 中的 Token、滚动条、双层顶栏、外框内画布（`.workspace-body`）、右侧停靠栏 240ms 阻尼过渡与 `ToolPopover` 下拉定位样式；
   - 更新 `PageToolbar` / `App.tsx`，落实最左 `< >`、单/多主视图按需模式胶囊、以及右侧栏右上角切换图标与 `.sub-toolbar` 最右端同位重开图标。
2. **Step 2：升级内置工作台（`ChatPage`、`KnowledgePage`、`SourcesPage`、`SettingsPage`、`TasksPage`）**
   - 落实 Chat 右侧栏精简（去 `Pin`/`Maximize2`，留标签 `+`）、全二级界面 Modal 化与 `Bencho` 分段进度条；
   - 落实知识页与设置页的无框色阶嵌套、下拉筛选 Popover 与静止态减负（`.calm-actions`）。
3. **Step 3：升级四个领域插件包（`mirloci.assets`、`mirloci.fonts`、`mirloci.notes`、`mirloci.artifacts`）**
   - 将各插件顶部工具栏接入第 2 层 `38px` `.sub-toolbar`，把素材和字体的筛选/试字面板改为下拉 Popover，落实字体卡静止态减负与项目无框极简表。
4. **Step 4：运行全量构建、类型检查与原生桌面回归验证**
   - 执行静态与单元门禁：
     ```powershell
     pnpm check
     cargo test --workspace
     ```
   - 执行原型几何对齐基准核对：
     ```powershell
     node design-previews/workbench-v3/inspect.mjs
     ```
   - 执行桌面端构建与包内原生回归（验证双层顶栏对齐、单主视图顶栏无冗余胶囊、下拉筛选零挤压、Chat Modal 保留背景、右侧栏 360px↔0px 丝滑切换及 Test/Release 存储隔离），并将最终结果追加至 [LOG.md](../LOG.md)。

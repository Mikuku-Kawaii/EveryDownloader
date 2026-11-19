# MirLOCI 前端视觉层次与组件扩展规范

| 项目 | 内容 |
| --- | --- |
| 文档版本 | 1.1.0 |
| 日期 | 2026-11-19 |
| 适用范围 | `packages/ui-kit`、`apps/desktop`、`plugins/mirloci.{assets,fonts,notes,artifacts}` 及后续新增工作台模块 |
| 核心代码入口 | `packages/ui-kit/src/tokens.css`、`packages/ui-kit/src/workbench.css`、`packages/ui-kit/src/workbench.tsx` |
| 关联规范 | [UI 组件开发规范](MirLOCI-UI组件开发规范.md)、[UIUX 设计说明](MirLOCI-UIUX设计说明.md)、[前端 UIUX 升级接力文档](MirLOCI-前端UIUX升级接力文档.md) |

本规范沉淀 MirLOCI 桌面端 **Crisp Layered Craft（清透分层工艺）** 设计系统，用于彻底杜绝“输入框与背景粘连”、“白底贴无边白卡没有层次”、“应用壳分割线杂乱”以及“侧栏收起后无法原位丝滑恢复”等界面退化问题。后续修改样式或新增模块、弹窗、筛选器与表单时，直接遵循本规范的层级配对与组件模板。

---

## 1 核心设计原则

1. **禁止同色无边平铺（No Same-Tone Flat Merging）**：任何卡片、分组块或输入控件，必须与其所在父容器具备**可感知的明度阶梯反差**，并配合清晰的 `1px` 结构细边与微投影。严禁在 `#ffffff` 画布上直接放置 `border: 0` 的 `#ffffff` 卡片。
2. **输入控件拥有最高边界识别度（Crisp Input Isolation）**：输入框、下拉框、搜索槽与多行输入舱是用户的核心操作落点，严禁做成低对比度的无框灰块。所有输入容器必须同时具备：**独立高对比描边（`--mirloci-border-input`）+ 上下文反差底色 + 内凹微阴影（`--mirloci-shadow-input`）+ 柔和三层聚焦光环（`--mirloci-focus-ring`）**。
3. **外框浑然一体，内嵌薄片刀锋分离（Seamless Shell, Crisp Inset Sheet）**：`48px` 主导航轨、`220px` 次级侧栏与 `40px` 第一层顶栏共享同一套无内部竖线割裂的 L0 外框底座（`--mirloci-bg-shell`）；右下方主工作区 `.workspace-body` 作为左上 `10px` 圆角的内嵌薄片，通过外轮廓投影自然切分空间。
4. **左右双栏对称丝滑停靠（Symmetric Docked Motion）**：左侧 `220px` 次级侧栏与右侧 `360px` 检视栏均采用冻结内层宽度（防止文字在收起途中折行挤压）+ `240ms cubic-bezier(0.22, 1, 0.36, 1)` 物理缓动 + 原位槽位反向浮现 + 焦点无缝移交。

---

## 2 L0–L4 五级物理表面阶梯与配对规则

所有颜色与阴影统一从 `packages/ui-kit/src/tokens.css` 消费 `--mirloci-*` 语义变量，不在业务页面或插件中硬编码十六进制色值。

### 2.1 五级表面 Token 对照表

| 层级 | 语义角色 | CSS Token | 亮色参考值 | 暗色参考值 | 典型承载区域 |
| --- | --- | --- | --- | --- | --- |
| **L0** | 应用壳外框底座 | `--mirloci-bg-shell` / `--mirloci-bg-sidebar` | `#ececf0` | `#0b0b0e` | `48px` 图标轨、`220px` 次级侧栏、`40px` 上顶栏、窗口控制区 |
| **L1** | 工作区画布底槽 | `--mirloci-bg-canvas` | `#f5f5f8` | `#121216` | 知识、字体、素材、项目、设置、Chat 对话流等中央滚动背景 |
| **L1.5** | 托盘深槽 | `--mirloci-bg-tray` | `#e8e8ee` | `#0e0e12` | 顶栏模式切换外槽、设置分组外托盘、知识框架外槽、Chat 输入舱外托盘 |
| **L2** | 工具栏与检视栏 | `--mirloci-bg-toolbar` / `--mirloci-bg-inspector` | `#ffffff` / `#f2f2f6` | `#17171d` / `#101015` | `38px` 动作工具栏、右侧 `360px` 停靠检视栏 |
| **L3** | 抬升内容卡片 | `--mirloci-bg-surface` | `#ffffff` | `#1b1b22` | 知识卡、字体样张卡、项目编辑器、素材组编排面板、Chat 内层输入盒 |
| **L4** | 模态与浮层 | `--mirloci-bg-elevated` | `#ffffff` | `#22222b` | `<Dialog>` 模态框、`<ToolPopover>` 下拉面板、右键菜单 |

### 2.2 边界与阴影阶梯 Token

| 用途 | 边界 Token | 配套阴影 Token | 适用对象 |
| --- | --- | --- | --- |
| 内部弱分隔 | `--mirloci-border-subtle` | 无 | 卡片内部分割线、列表行底边、徽章内描边 |
| 工具栏与外框切分 | `--mirloci-border-shell` | `0 1px 2px rgb(15 15 23 / 0.025)` | `.workspace-body` 外沿、`.sub-toolbar` 底边、`.docked-inspector` 左边 |
| 独立业务卡片 | `--mirloci-border-card` | `--mirloci-shadow-card` | `.knowledge-card`、`.font-card`、`.project-editor`、`.asset-flow` |
| 次级操作按钮 | `--mirloci-border-button` | `--mirloci-shadow-button` | 内容区与弹窗内的 `.ml-button:not(.primary)` |
| 表单与搜索输入 | `--mirloci-border-input` | `--mirloci-shadow-input` | 所有 `<input>`、`<select>`、`<textarea>`、`.search-slot` |
| 浮层与模态框 | `--mirloci-border-overlay` | `--mirloci-shadow-overlay` | `.ml-dialog`、`.dropdown-popover`、`.ml-action-menu` |

### 2.3 容器配对铁律

- **卡片页配对**：中央滚动区使用 `var(--mirloci-bg-canvas)`（L1），业务卡片使用 `var(--mirloci-bg-surface)`（L3）+ `1px solid var(--mirloci-border-card)` + `var(--mirloci-shadow-card)`。
- **托盘组配对（Tonal Group）**：当一组配置项或章节行需要收纳在一起（如设置分组 `.settings-card`、知识框架行 `.knowledge-framework-row`）时，外槽使用 `background: var(--mirloci-bg-tray); border-radius: 16px; padding: 5px; gap: 4px; border: 0; box-shadow: inset 0 0 0 1px var(--mirloci-border-subtle);`，内部子项使用 `background: var(--mirloci-bg-surface); border-radius: 12px;`。
- **选中态反馈**：卡片选中态不使用裸露刺眼的单线 `outline`，统一使用 `border-color: var(--mirloci-border-selected); box-shadow: 0 0 0 3px var(--mirloci-selection-ring), var(--mirloci-shadow-card);`。

---

## 3 输入控件高隔离规范

### 3.1 自动上下文底槽机制（已在 `tokens.css` 全局生效）

1. **在 L0 侧栏、L1 画布或 L2 检视栏上**：`<input>`、`<select>`、`<textarea>` 默认采用 `--mirloci-bg-input`（亮色 `#ffffff` 亮白浮出，暗色 `#111116` 深邃内凹）+ `1px solid var(--mirloci-border-input)` + `--mirloci-shadow-input`。
2. **在 L3 纯白卡片、L4 模态框或下拉面板内部**：CSS 自动将其底色切换为 `--mirloci-bg-input-well`（亮色 `#f7f7fa` 清透微凹槽，暗色 `#101015`），从而在纯白背景上依然保持清晰的底色反差；当控件获得焦点（`:focus` / `:focus-visible`）时，底色提亮为 `--mirloci-bg-surface`，边框切换为 `--mirloci-border-focus`，并呈现 `0 0 0 3px var(--mirloci-focus-ring)` 聚焦光环。
3. **无障碍要求**：禁止移除焦点指示器而不提供替代方案；在 `@media (forced-colors: active)` 下必须保留系统 `Highlight` 轮廓；文本输入在 `Enter` 提交前必须检查 `event.nativeEvent.isComposing` 以保护中文输入法组合输入。

### 3.2 四种标准输入形态选型

| 输入场景 | 标准组件 / 类名 | 规范要点 |
| --- | --- | --- |
| **表单字段** | `<Field label="..." hint="...">` | 标签置于控件上方，组内间距（`0.35rem`）小于字段组间距（`12px–16px`），遵循格式塔邻近律 |
| **顶栏搜索** | `<Workbench topSearch={<ToolbarSearch>...</ToolbarSearch>}>` | 统一置于 `40px` 第一层顶栏右侧（`120px` 窗口三键左侧，`-webkit-app-region: no-drag`），自带放大镜、`Ctrl F` 键帽提示（聚焦或窄容器下自动隐退防截断）、`Ctrl+F` 快捷键聚焦与 `:focus-within` 宽度平滑展开；内部 `<input>` 不重复加内框 |
| **侧栏搜索** | `.ml-sidebar-body input[type="search"]` | 仅用于特殊局部检索；各工作台主搜索统一上移至 `40px` 顶栏 |
| **双层对话输入舱** | `fieldset.composer` > `.composer-outer-bar` + `.composer-inner` | 外层托盘（`18px` 圆角，`6px` 内距）与内层白盒（`12px` 圆角，严格满足 `R_outer = R_inner + padding` 同心圆角公式）承载无框自动增高 `textarea` 与底部胶囊工具条 |
| **全链路骨架加载** | `<AppLaunchSkeleton>` / `<PageSkeleton variant="...">` | 启动首帧（`index.html`）、主包懒加载、插件挂载与页内首屏统一呈现完整 L0–L3 骨架屏，严禁裸露单行纯文字加载提示；自动尊重 `prefers-reduced-motion` |

---

## 3.5 VibeDesign 微观工艺契约（Micro-Craft Rules）

1. **微立体按钮与等层按压过渡**：`.ml-button` 采用顶部 `1px` 内高光渐变与底部微阴影，`:active` 按压态保持相同层数的 `inset` 阴影并下沉 `0.5px`，强制 `white-space: nowrap` 严禁按钮文字折成两行；表单/Grid 内的独立提交按钮须设 `justify-self: start` 防止被拉成 100% 满宽长条。
2. **无箭头悬浮胶囊细滚动条**：`:root` 严禁声明标准 `scrollbar-color`（否则现代 Chromium/WebView2 会跳过 `::-webkit-scrollbar` 并回退为带上下黑三角箭头的系统粗滚动条）；保留 `--mirloci-scrollbar-thumb` 与 `--mirloci-scrollbar-track` 变量，通过 `::-webkit-scrollbar` + `::-webkit-scrollbar-button { display: none }` 实现全站统一的 `4px` 视觉宽度无箭头圆角细滑块。
3. **中西文混排与等宽数字**：全局启用 `text-autospace: normal`、`text-spacing-trim: trim-start`、标题 `text-wrap: balance`、正文 `text-wrap: pretty`，所有计数徽章、表格、尺寸与时间戳统一启用 `font-variant-numeric: tabular-nums`。
4. **集合叠层隐喻与暗色样张护眼反色**：项目卡片、素材组卡片等“多成员集合”采用 `--mirloci-shadow-stack` 顶部双层叠纸边隐喻；暗色模式下黑白字体样张位图采用深石板底座配合 `invert(0.915) hue-rotate(180deg)` + `mix-blend-mode: lighten` 柔和反色，消除纯白眩光块。
5. **模态弹窗统一右对齐底栏**：所有 `<Dialog>` 底部动作统一包裹于 `.ml-dialog-footer`（次要/取消居左，单一 `primary` 主操作居最右）；目录路径选择等辅助按钮与输入框组合进同行 `.input-action-row`。

---

## 4 应用壳与新模块扩展模板

### 4.1 布局骨架几何不变量

修改或新增工作台时，必须保持以下桌面几何契约（由 `pnpm test:workbench` 实机自动断言）：

- **主导航轨 `.app-nav`**：通高 `100dvh`，固定宽 `48px`，与 `.upper-topbar` 共享 `--mirloci-bg-sidebar` 且右侧零边框（`border-inline-end: 0`）。
- **次级侧栏 `.ml-workbench-sidebar`**：通高 `100dvh`，展开宽 `220px`，右侧零边框（`border-inline-end: 0`），头部 `.ml-sidebar-header` 高度严格为 `40px` 并包含折叠按钮。
- **第一层顶栏 `.upper-topbar`**：固定高 `40px`，右侧预留 `120px` 给窗口控制按钮。最左端为侧栏收起时自动平滑展开的 `.upper-sidebar-slot`（`'展开侧栏'`，快捷键 `Ctrl+B`），其右为 `< >` 历史按钮；**仅当页面存在 2 个及以上平级主视图时**才渲染 `.page-mode-pill`（单画布页如 Chat、笔记、设置严禁塞入冗余单胶囊）；中间为可拖动空白区；右端（窗口控制区左侧）为各页统一的 `topSearch` 胶囊搜索槽（`-webkit-app-region: no-drag`）。
- **第二层动作工具栏 `.sub-toolbar` 与检视栏头 `.inspector-head`**：固定高 `38px`（底边对齐 `y = 78px`），带 `1px solid var(--mirloci-border-shell)` 底边，按「左上下文与计数 → 中高频控制 → 右主要操作」分布。工具栏最右端固定为 `.sub-toolbar-inspector-slot`（当右侧检视栏收起时平滑浮现 `'打开右侧栏'` 按钮）。
- **停靠检视栏 `.docked-inspector`**：展开宽 `360px`（`< 1120px` 自动转为绝对定位抽屉并支持 `Escape` 关闭）。

### 4.2 新增领域工作台标准模板

绝大多数工作台直接复用 `@mirloci/ui-kit` 的 `<Workbench>`，自动获得无缝双顶栏、双向丝滑停靠侧栏／检视栏、`Ctrl+B` 与 `Ctrl+F` 快捷键：

```tsx
import {
  Workbench,
  SideGroup,
  ViewSwitcher,
  ToolbarTitle,
  ToolbarSearch,
  ToolPopover,
  Field,
  Button,
} from '@mirloci/ui-kit';
import { SlidersHorizontal, Plus } from 'lucide-react';

export function ExampleWorkbench() {
  return (
    <Workbench
      title="模块名称"
      leadingTools={
        /* 仅在有 2+ 主模式时传入；单画布页面省略此属性 */
        <ViewSwitcher
          label="主视图切换"
          value="list"
          onChange={() => {}}
          options={[
            { value: 'list', label: '列表视图' },
            { value: 'compare', label: '对比视图' },
          ]}
        />
      }
      sidebarAction={<Button icon={Plus} aria-label="新建条目" />}
      sidebar={
        <SideGroup title="分类导航">
          <Button aria-pressed={true}>全部条目</Button>
          <Button aria-pressed={false}>已归档</Button>
        </SideGroup>
      }
      toolbar={
        <>
          <ToolbarTitle detail="24 项">当前集合</ToolbarTitle>
          <ToolbarSearch>
            <input type="search" aria-label="搜索条目" placeholder="搜索名称…" />
          </ToolbarSearch>
          <ToolPopover label="筛选" icon={SlidersHorizontal}>
            <div className="form-stack">
              <Field label="排序方式">
                <select defaultValue="updated">
                  <option value="updated">最近更新</option>
                  <option value="name">名称升序</option>
                </select>
              </Field>
            </div>
          </ToolPopover>
        </>
      }
      actions={
        <Button primary icon={Plus}>
          新建
        </Button>
      }
      inspectorLabel="条目详情"
      inspector={<section><p>选择条目查看固定版本与元数据。</p></section>}
    >
      {/* 中央滚动区默认已是 --mirloci-bg-canvas，内部直接放置纯白卡片 */}
      <article className="example-card">...</article>
    </Workbench>
  );
}
```

若页面因特殊自定义布局需直接组合底层 `<WorkspaceFrame>`（如 `ChatPage`、`SettingsPage`、`SourcesPage`），**必须**搭配 `<WorkbenchSidebar>` 并传入 `sidebarOpen`、`expandButtonRef`、`onExpand`、`onCollapse`，不得使用 `hidden={!open}` 或条件卸载导致侧栏丢失过渡动效与焦点恢复。

### 4.3 新增筛选器与二级界面的选型准则

1. **所有筛选参数一律收纳进 `38px` 工具栏的 `<ToolPopover>`**：禁止在主内容区上方常驻铺开多行筛选表单挤压首屏内容。`<ToolPopover>` 使用原生 `popover="auto"` 与 CSS Anchor Positioning（带视口碰撞回退），打开时绝不推挤下方内容区 `top` 坐标。
2. **局部聚焦流程优先使用 `<Dialog lightDismiss>` 模态框**：如选择资料、管理目录、查看上下文预算等短平快辅助流程，使用带 `backdrop-filter: blur(4px)` 与 `closedby="any"` 的原生 `<dialog>` 模态框，不打断底层草稿状态。
3. **静止态卡片操作减负（`.calm-actions`）**：卡片上的低频次要操作组添加 `.calm-actions` 类，静止态默认隐藏，在卡片 `:hover`、`:focus-within`、激活态或触屏／高对比度模式下自动显现。

---

## 5 提交前视觉与工程自检清单

每次修改前端样式或新增界面后，按以下清单逐项核验：

- [ ] **输入隔离检查**：亮色与暗色模式下，所有 `<input>`、`<select>`、`<textarea>`、`.search-slot` 和底部输入舱是否都有清晰可辨的 `1px` 边界与底色层次？聚焦时是否有柔和光环且无双重边框冲突？
- [ ] **表面对比检查**：是否存在 `#ffffff` 背景上直接放置无边框 `#ffffff` 卡片的情况？
- [ ] **双栏收放检查**：点击左上角 `'折叠侧栏'` 后，侧栏是否以 `240ms` 平滑收起且 `'展开侧栏'` 按钮在 `40px` 顶栏最左端平滑浮现并获焦？再次点击或按 `Ctrl+B` 能否平滑恢复？右侧检视栏同理？
- [ ] **顶栏纯净度检查**：次级侧栏与 `40px` 顶栏之间是否保持零竖线割裂？`38px` 工具栏在 `1280px` 宽屏下是否零横向溢出（`toolbarOverflow <= 1`）？
- [ ] **插件同步与自动化门禁**：修改 `packages/ui-kit` 或 `plugins/*` 后，执行 `pnpm check` 与 `pnpm test:workbench`（若涉及安装包分发同步执行 `pnpm build:msi`），并亲自审阅 `test-results/` 下的亮暗实拍图。

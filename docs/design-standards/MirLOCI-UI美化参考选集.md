# MirLOCI UI 美化参考选集

整理日期：2026-11-17。状态：**仅供挑选，未实施**。

按用户指定的四个站点收集 15 项参考，记录具体入口、值得借鉴的部分及 MirLOCI 中的落点。下文的适配与优先级是本次设计判断，不是原站结论，也不构成新的产品规范或开发排期。本轮未修改应用代码、依赖、Token、Figma 或安装包。

## 截图速览 · 15 项缩略图

截图日期：2026-11-17。以下为原站公开预览的实际截图，裁取组件区域并等比缩小；**点击缩略图可查看大图**。也可打开[一张图对比全部 15 项](assets/ui-references-20261117/overview.jpg)。编号对应下文的来源、适用页面与取舍。

| 参考 1 | 参考 2 | 参考 3 |
| --- | --- | --- |
| **B01 · 紧凑列表**<br>[![B01 紧凑表格及选择、状态标签](assets/ui-references-20261117/B01-thumb.jpg)](assets/ui-references-20261117/B01.jpg)<br>Compacto 密度 | **B02 · 导航侧栏**<br>[![B02 普通侧栏的图标、名称与徽标](assets/ui-references-20261117/B02-thumb.jpg)](assets/ui-references-20261117/B02.jpg)<br>完整侧栏，点击放大 | **B03 · 阶段清单**<br>[![B03 展开的已完成阶段清单](assets/ui-references-20261117/B03-thumb.jpg)](assets/ui-references-20261117/B03.jpg)<br>站点演示的完成状态 |
| **N01 · 上下文用量**<br>[![N01 总量、分段用量条及类别标签](assets/ui-references-20261117/N01-thumb.jpg)](assets/ui-references-20261117/N01.jpg)<br>分类用量详情 | **N02 · 选区动作条**<br>[![N02 高亮文本下的短动作胶囊](assets/ui-references-20261117/N02-thumb.jpg)](assets/ui-references-20261117/N02.jpg)<br>文本选区及就近动作 | **N03 · 可调分栏**<br>[![N03 侧栏与内容的分隔边界](assets/ui-references-20261117/N03-thumb.jpg)](assets/ui-references-20261117/N03.jpg)<br>双栏公开预览 |
| **H01 · 分段标签**<br>[![H01 Overview 标签选中](assets/ui-references-20261117/H01-thumb.jpg)](assets/ui-references-20261117/H01.jpg)<br>Usage 示例的当前项 | **H02 · 动作菜单**<br>[![H02 展开菜单及危险动作颜色](assets/ui-references-20261117/H02-thumb.jpg)](assets/ui-references-20261117/H02.jpg)<br>默认菜单展开 | **H03 · 可移除标签**<br>[![H03 默认与自定义移除按钮](assets/ui-references-20261117/H03-thumb.jpg)](assets/ui-references-20261117/H03.jpg)<br>With Remove Button 示例 |
| **H04 · 滚动边缘**<br>[![H04 文字区域底部渐隐提示](assets/ui-references-20261117/H04-thumb.jpg)](assets/ui-references-20261117/H04.jpg)<br>底部尚有内容 | **D01 · 复制反馈**<br>[![D01 Copy 按钮变为 Copied](assets/ui-references-20261117/D01-thumb.jpg)](assets/ui-references-20261117/D01.jpg)<br>自动演示的 Copied 状态 | **D02 · 完成反馈**<br>[![D02 Loading to success 的 Sent 状态](assets/ui-references-20261117/D02-thumb.jpg)](assets/ui-references-20261117/D02.jpg)<br>自动演示的 Sent 状态 |
| **D03 · 分段切换**<br>[![D03 Week 选中及相应内容](assets/ui-references-20261117/D03-thumb.jpg)](assets/ui-references-20261117/D03.jpg)<br>自动演示的 Week 选中态 | **D04 · 命令面板**<br>[![D04 pro 查询及命令结果列表](assets/ui-references-20261117/D04-thumb.jpg)](assets/ui-references-20261117/D04.jpg)<br>自动演示的展开状态 | **D05 · 文件拖放**<br>[![D05 brief.pdf 悬入投放区](assets/ui-references-20261117/D05-thumb.jpg)](assets/ui-references-20261117/D05.jpg)<br>自动演示，未上传文件 |

静态截图用于比较形状、间距、层级与状态；动效节奏请通过下文原站链接查看。B03 和 D01–D05 的状态来自站点演示，不是 MirLOCI 的任务回执。N02、N03 截取的是公开预览，未据此认定其完整交互能力。未裁切的页面截图及来源、裁切范围记录保存在[截图目录](assets/ui-references-20261117/)和[采集清单](assets/ui-references-20261117/captures.json)。

## 1. 建议的整体方向

建议采用“中性表面、清晰选择态、紧凑控件、局部轻动效”：用对齐、边界、文字主次和反馈改善精致度，把动态集中在用户刚刚操作的位置。现有的内容密度和窗口骨架继续作为基础。

| 站点 | 最适合参考什么 | 本次取舍 |
| --- | --- | --- |
| [BoardUI](https://www.boardui.com/pt-br) | 工作台列表、侧栏行、可折叠任务信息 | 借鉴控件组合与信息层级，适配现有桌面密度 |
| [Bencho](https://bencho.dev/) | 选区操作、用量解释、分栏微交互 | 挑局部交互，降低形变和装饰强度 |
| [HeroUI](https://heroui.com/) | 菜单、标签、页签、滚动边界 | 优先作为共享控件的视觉与状态参考 |
| [DesignBookmark Motion](https://designbookmark.com/motion) | 复制反馈、分段切换、命令面板、文件拖入 | 按卡片名称定位；只取能表达操作结果的动效 |

最值得先看的五项：**H02 分组菜单、H03 紧凑标签、B01 紧凑列表、N02 选区动作条、D01 复制反馈**。它们覆盖日常高频操作，可以分别应用到已有控件。

## 2. BoardUI：工作台的层级与密度

### B01 · Data Table：紧凑列表与状态标签

来源：[Data Table / Tabela de dados](https://www.boardui.com/pt-br/components/data-table)。定位：预览区及下方的 `Normal / Compacto` 密度切换。本次查看了实际页面并切换了 Compacto。

- **参考点**：行内容按稳定列对齐，选择框、名称、状态、时间和操作分工清楚；浅边界与小状态标签让密集内容仍能快速扫描。
- **适用位置**：素材列表视图、字体 Face 列表、项目成品列表、任务抽屉。
- **适配建议**：统一名称列与元数据列的对齐，主要名称用正文色、次要信息降一档；状态标签只保留必要的颜色和文字。行尾低频动作收进现有菜单，键盘聚焦时也能发现。
- **取舍**：借鉴行组织，不照搬示例上方独立筛选行、常驻全选区和底部分页。素材页继续遵循唯一顶栏、连续视口及选中后才出现的底部批量栏。

### B02 · Sidebar：目录行与层级连接

来源：[Sidebar / Barra lateral](https://www.boardui.com/pt-br/components/sidebar)。定位：普通侧栏及 `Variante de chat de IA` 示例；已核对官方说明，截图展示普通侧栏。

- **参考点**：导航行把图标、名称和徽标分列；Chat 变体用树形连接与时间标签表达目录和会话的关系。
- **适用位置**：会话文件夹、素材目录、笔记目录、项目集合。
- **适配建议**：主要借鉴缩进、图标基线、轻量连接线和行尾元数据；当前行使用连续的浅选中底，避免每个目录节点都包成卡片。
- **取舍**：原例是较宽的悬浮圆角侧栏。MirLOCI 保留 48px 图标轨与 220px 次级侧栏，不引入侧栏内广告卡、账户卡或重复搜索框。

### B03 · Agent Progress：可收起的阶段清单

来源：[Agent Progress / Progresso do agente](https://www.boardui.com/pt-br/components/agent-progress)。已核对官方预览和计时参数说明，截图展示清单展开后的演示完成态；页面标注为 Pro。

- **参考点**：阶段清单可展开，收起后仍能保留当前工作概况，适合减少长任务的常驻占高。
- **适用位置**：Chat 工具执行摘要、接收文件任务、导出和备份任务。
- **适配建议**：收起态显示“当前阶段＋真实计数”；展开后列出阶段与实际回执。完成项降低强调，失败项保留可读错误及恢复入口。
- **取舍**：示例说明含按时间推进阶段及完成回调的机制。只借鉴呈现；MirLOCI 的进度与完成必须由 Core 回执驱动。未知进度不显示假百分比，也不把展开内容命名为模型的隐藏思考过程。

## 3. Bencho：局部交互的精致感

### N01 · Context Meter：用量的渐进解释

来源：[Context Meter](https://bencho.dev/blocks/context-meter)。本次查看了实时预览：总用量、分段用量条，以及 Chat、Files、Tools 等类别标签。

- **参考点**：先给整体占用，再按类别解释组成；一条图形与一组标签相互对应，比常驻多行数字更易扫描。
- **适用位置**：Chat 已有上下文用量入口打开后的详情。
- **适配建议**：保留现有紧凑圆环入口，把分段条作为按需展开的解释；同时提供数值和类别文字，不能只凭颜色辨认。没有真实分类统计时，不补造分类占比。
- **取舍**：不再增加第二个常驻用量卡片。示例的 Compact 操作、点阵形态、声音和大号数字不直接沿用；上下文压缩也不能作为纯视觉按钮接入。

### N02 · Selection Actions：靠近文本选区的短动作条

来源：[Selection Actions](https://bencho.dev/blocks/selection-actions)。官方说明展示了句子下方的胶囊动作条、改写及展开便签；已截取公开预览中的文本选区与动作条，未完整操作改写流程。

- **参考点**：操作出现在目标附近，默认仅显示少量动作，需要更多内容时再展开。
- **适用位置**：笔记正文选区、知识依据摘录、文档预览中的有效文本选区。
- **适配建议**：先考虑“复制、引用、添加到草稿”等已有动作，使用浅边框、小圆角和稳定锚点；更多操作沿用现有菜单。对象版本与选区位置由业务状态冻结，不能从弹层位置反推选区。
- **取舍**：不照搬文字从模糊中出现的效果；不因选中文字自动调用 AI。改写仍走建议、差异和接受流程，正文保持可读、可选择。

### N03 · Resizable Panels：清晰的分栏边界

来源：[Resizable Panels](https://bencho.dev/blocks/resizable-panels)。官方说明包含侧栏／内容／详情的分栏、拖动与最小宽度边界；已截取双栏公开预览，未将静态截图作为拖动边界验收。

- **参考点**：细分隔线与明确的拖动反馈，让用户知道哪里可以调整空间，而不用常驻粗把手。
- **适用位置**：已有可调宽度的 Inspector、字体比较区域、笔记辅助区。
- **适配建议**：默认低对比细线，悬停或键盘聚焦时提高对比；拖动过程即时响应，结束时保留稳定布局。与现有折叠按钮共同表达空间变化。
- **取舍**：本次只记录分隔线和反馈方式，不新增任意拖动的全局布局。原例越过阈值折叠的行为需要另行判断，不能让拖动误触收起未保留的编辑。

## 4. HeroUI：共享控件优先参考

### H01 · Tabs：清楚的当前项与溢出入口

来源：[Tabs](https://heroui.com/en/docs/react/components/tabs)。定位：`Overflow`、`Secondary Variant`、`With Separator`；已核对官方文档，截图采用 `Usage` 示例的 Overview 选中态。

- **参考点**：实心选中指示与轻量下划线各自适应不同层级；溢出时用边缘提示和滚动按钮保持可发现性。
- **适用位置**：Chat 来源／生成内容标签、字体浏览／比较、项目／成品切换。
- **适配建议**：顶栏视图切换用紧凑选中底；辅助面板标签可用更轻的下划线。切换反馈发生在指示器，正文立即响应；沿用现有 28px 工具尺度。
- **取舍**：不通过增加第二条顶栏解决溢出，也不把所有筛选器都改成 Tab。页签选中、对象多选与键盘焦点应保持各自含义。

### H02 · Dropdown：菜单中的图标、文字与快捷键

来源：[Dropdown](https://heroui.com/en/docs/react/components/dropdown)。定位：`With Icons`、`With Sections`、`With Keyboard Shortcuts`、`With Disabled Items`。本次打开了默认菜单预览，并核对这些文档示例。

- **参考点**：轻浮层、柔和阴影和紧凑菜单项；图标、动作名、快捷键、子菜单指示分别对齐，危险动作有明确语义色。
- **适用位置**：各页右键菜单、更多操作、会话操作、素材卡片菜单。
- **适配建议**：统一现有菜单的列宽、分组间距、分隔线和焦点高亮；仅在需要解释时显示第二行。把“打开／查看”“整理”“危险操作”组织成可扫描分组。
- **取舍**：重点是同一菜单内的秩序，不增加菜单外层装饰。禁用原因、目标快照、多选口径、Escape 与关闭后的焦点回到哪里，继续按右键菜单规范执行。

### H03 · TagGroup：紧凑且可操作的标签

来源：[TagGroup](https://heroui.com/en/docs/react/components/tag-group)。定位：`Sizes`、`With Prefix`、`With Remove Button`、`Interactive States`；已核对官方文档，截图展示默认与自定义移除按钮。

- **参考点**：同一组标签拥有统一高度，前缀与移除动作有稳定位置；选中、按下、禁用和键盘焦点分别表达。
- **适用位置**：Chat 资料标签、素材分类／标签、字体比较候选、知识筛选条件。
- **适配建议**：沿用已有单行资料标签尺度，以类型图标、短名称和轻边界组织；删除入口在悬停和键盘聚焦时均可发现，长名称有完整阅读入口。
- **取舍**：移除资料标签只影响它所属的草稿／候选集合，不删除原件；页面标签选中也不自动加入 Chat Scope。不要用连续跳动或弹跳表达每次增删。

### H04 · ScrollShadow：让可滚动边界可见

来源：[ScrollShadow](https://heroui.com/en/docs/react/components/scroll-shadow)。定位：`Orientation`、`Shadow Size`、`Scroll-Driven Fade`；已核对官方文档，截图展示 `Usage` 示例的底部渐隐。

- **参考点**：仅在还有未显示内容的方向出现轻微边缘渐隐，提示内容可以继续滚动。
- **适用位置**：顶栏横向工具槽、资料标签行、长目录或 Inspector 中的局部列表。
- **适配建议**：渐隐范围保持很窄，不影响当前行文字；滚动到边界时去掉对应提示。滚动条和键盘可达性继续保留。
- **取舍**：不直接复制示例的默认渐隐尺寸。官方文档提醒遮罩可能建立新的层叠及固定定位包含块，不能把整个应用壳和浮层宿主一并罩进去；实际采用时需核对 WebView2 与 Portal。

## 5. DesignBookmark Motion：选取克制的动效

这些站内卡片本次未确认有稳定独立详情地址，统一保留[原始 Motion 页面](https://designbookmark.com/motion)，用下表的英文名称定位，不编造深链。目录也收录第三方作品；本组只选择标注为 DesignBookmark 的卡片。

| 编号／名称与定位 | 可借鉴点 | MirLOCI 适用位置与建议 | 本次核对程度 |
| --- | --- | --- | --- |
| D01 · **Copy button**；Buttons | 复制动作在原按钮位置给出结果反馈 | 消息、代码、路径复制：成功后在原位短暂显示勾或“已复制”，保持按钮宽度，减少重复 Toast；失败保持可重试提示 | 已截图浅色自动演示的 Copied 状态 |
| D02 · **Loading to success**；Buttons | 同一动作位置承接等待和完成两个状态 | 保存／导出按钮：先响应操作，再按真实回执更新图标和文字；任务仍在后台时保留任务入口 | 已截图浅色自动演示的 Sent 状态 |
| D03 · **Segmented control**；Navigation | 同一条轨道内清楚表达当前段，减少独立按钮的碎片感 | 素材视图、字体浏览／比较、项目／成品：选中底轻量移动，文字和内容即时更新，取消明显弹性回弹 | 已截图浅色自动演示的 Week 选中态 |
| D04 · **Command palette**；Navigation | 简洁的搜索触发与快捷键提示 | Ctrl+K 全局搜索：参考入口和轻量浮层层级，结果按对象类别分组；继续按需呼出，不增加常驻搜索行 | 已截图浅色自动演示输入 pro 后的命令列表 |
| D05 · **File drop**；Inputs | 拖入过程可集中给出接受区域与状态反馈 | 素材接收、Chat 添加资料：仅拖入时强调有效区域，离开立即恢复；文件加入、读取和发送保持明确阶段 | 已截图浅色自动演示的文件悬入状态，未上传文件 |

表中的具体业务行为仍是 **MirLOCI 适配建议**；截图和自动演示不能证明原示例已经具备真实持久回执、失败恢复或完整键盘能力，也未测量动画时长。

## 6. 按页面快速查找

| 页面／区域 | 建议先看 | 主要希望改善的观感 |
| --- | --- | --- |
| 全局壳与侧栏 | B02、H01、H04、D04 | 行对齐、当前项识别、溢出可发现性 |
| Chat | N01、H01、H03、D01 | 资料标签整齐、辅助标签清楚、用量按需解释、复制反馈安静 |
| 素材 | B01、H02、H03、D05 | 列表密度、菜单分组、标签秩序、拖入反馈；不替换在途原比例图墙方案 |
| 字体 | B01、N03、H03 | Face 信息易扫描、比较候选紧凑、参数与样张边界清楚 |
| 笔记与知识 | N02、H02、H04 | 选区动作靠近目标、正文保持连续、引用与菜单层级清楚 |
| 项目与成品 | B01、H01、H02 | 项目／成品视图一致、版本与输出状态易辨认 |
| 设置、任务与通知 | B03、H02、D02 | 动作分组一致、阶段可收起、等待和成功在原位承接 |

## 7. 当前不建议搬入的效果

| 原站可找到的方向 | 本次判断 |
| --- | --- |
| Bencho 的 Image trail、Dust delete、Magnetic letters 等装饰效果 | 不适合高频资料工作台；会干扰路径、列表顺序或阅读，先不列入候选实施 |
| DesignBookmark 的 Goo menu、Rubber dock、Jelly slider、Scramble text | 可作展示灵感；菜单形变、目标位移和文字扰动不适合作为日常默认操作反馈 |
| BoardUI 的大幅悬浮侧栏、营销 Hero、多彩环绕输入框 | 只参考局部层级；不恢复多级标题条，不增加持续装饰动画 |
| HeroUI 首页的整套 Pro 展示、玻璃主题或整页模板 | 不据此更换已有 UI Kit、系统字体、导航骨架或品牌；组件细节比整页照搬更合适 |

以上是本项目的适配判断，并非对原作品质量的否定。原站条目分别可从 [Bencho 目录](https://bencho.dev/)、[Motion 目录](https://designbookmark.com/motion)、[BoardUI 首页](https://www.boardui.com/pt-br)及 [HeroUI 首页](https://heroui.com/)查找。

## 8. 采用时沿用的项目约束

参考项如果后续被选中，仍使用现有 `--mirloci-*` Token、Lucide 图标和 Windows 系统字体。唯一 40px 顶栏、28px 顶栏控件、48px 导航轨、220px 次级侧栏保持现有契约；页签、菜单、标签也不因此获得新的业务权限。

动效按现行规范使用约 120–180ms 的轻量过渡；选择与内容状态即时更新。减少动态效果时关闭非必要位移、模糊和形变，失败、结果未知、待授权与恢复入口持续可找。本文没有把站点动画的具体时长当作测量结果，也未审计其全部键盘、无障碍或性能表现。

对应依据：[UIUX](MirLOCI-UIUX设计说明.md)第 3–5、19、21 章，[组件规范](MirLOCI-UI组件开发规范.md)的 Token、菜单及弹层章节，[交互执行规范](MirLOCI-交互行为视觉效果与文案执行规范.md)，以及[右键菜单规范](MirLOCI-右键菜单规范.md)。这些文件继续作为权威设计契约。

## 9. 来源与核对边界

- 四个指定站点均已在线访问；15 项均已保存公开预览截图、组件裁切图及 360×240 缩略图，另有一张总览图。已逐项核对图中组件与编号，具体截图状态见速览和采集清单；静态截图不替代完整交互验收。
- 本文是针对具体视觉与交互手法的参考选集，未复制组件源码，也未下载、安装或连接这些站点的组件包、CLI、MCP、Skills。
- BoardUI 的 Agent Progress 页面标注 Pro；HeroUI 组件目录区分普通组件与 Pro；Bencho 也有免费与 Pro 内容。公开预览不自动代表全部源码可以直接纳入项目。真正选择复用源码时，再核对该项的具体版本与许可。
- 未修改原有设计规范、TODO 阶段状态或其他聊天的在途实现。当前阶段的完成数量与本选集无关。

---

## 10. 2026-11-18 五大参考站（含 Detail.design）高级极简美化落地档案

基于 `https://www.boardui.com/pt-br`、`https://bencho.dev/`、`https://heroui.com/`、`https://designbookmark.com/motion` 与新增的 `https://detail.design/` 五个站点实测采集，已在可交互 HTML 原型 [design-previews/workbench-v3/index.html](../design-previews/workbench-v3/index.html) 中完成全部视觉与交互细节落地并通过自动化验证（[validation.json](../design-previews/workbench-v3/validation.json)）。所有已确认细节记录如下：

### 10.1 全局应用壳与两层顶栏细则（按需克制 + 外框内画布）
1. **左侧栏通高不受影响**：
   - 第一列 `48px` 主导航图标轨（`.rail`）与第二列 `220px` 次级侧栏（`.sidebar`）从顶到底完整贯通，共用统一底色（亮色 `#F3F3F5` / 暗色 `#0C0C0E`），不被第二层工具栏截断。
   - **纯白微浮起激活态（对标 `HeroUI · HeroSpace`）**：侧栏当前激活行（`.side-row.active`）与主导航轨当前项（`.nav-link.active`）摒弃深灰块与左侧粗竖条，采用浮起胶囊态（亮色 `#FFFFFF` / 暗色 `#28282E` + `0 1px 2.5px rgba(0,0,0,0.06)` 微阴影），右侧计数采用 `#8E8E93` `tabular-nums` 等宽数字。
2. **第一层上顶栏（`.upper-topbar`，高 `40px`，与 `.sidebar-head` 底边严丝合缝对齐）**：
   - **最左侧固定为 `<`（后退）、`>`（前进）两个历史操作图标**（已移除全部上箭头 `↑`）；
   - **主模式切换胶囊（`.page-mode-pill`）严格按需配置，不在每个页面硬塞**：
     - **多主视图页面保留胶囊**（紧挨在 `<` `>` 右侧）：
       - **素材页**：`[ 📁 | 🥞 ]`（源文件 / 整理素材纯图标微胶囊）；
       - **知识页**：`[ 审阅流 | 框架对齐 | 局部脉络 ]`；
       - **字体页**：`[ 字库浏览 | 等条件比较 (3) ]`；
       - **项目与成品页**：`[ 项目与集合 | 成品库 ]`；
       - **系统中心页**：`[ 任务 | 通知 | 全局搜索 ]`。
     - **单主视图页面（`Chat`、`笔记`、`设置`）彻底移除上顶栏切换胶囊**：上顶栏左侧仅保留 `<` `>` 两个图标，中部与右侧保持大片纯净留白，最右端仅保留窗口控制三键 `— □ ×`（上顶栏右侧不放置右侧栏切换按钮）。
3. **外框内画布架构（Inset Canvas，对标 `HeroSpace` + `Bencho.dev`）**：
   - 第一层上顶栏与左侧导航栏融为统一外框底座；下方 `.workspace-body`（包含中央主列 `.center-column` 与右侧停靠栏 `.docked-inspector`）作为左上角带 `10px` 圆角（`border-start-start-radius: 10px`）、带 `-1px -1px 0 var(--mirloci-border-subtle)` 微描边与柔和阴影的内嵌画布浮起。
4. **第二层下顶栏（`.sub-toolbar`，高 `38px`，仅位于 `.center-column` 顶部）**：
   - 与右侧停靠栏的 `38px` 页签头（`.inspector-head`）水平贯通对齐；
   - **双色调标题（对标 `HeroUI`）**：左侧视图名称采用 `#18181B`（暗色 `#F4F4F5`）`600` 字重，紧随其后的计数/版本采用 `#8E8E93` 轻量数字，去除多余竖线；
   - **胶囊搜索框与键帽提示（对标 `BoardUI` + `HeroSpace`）**：`.search-slot` 采用无框圆角胶囊槽（`border-radius: 999px`），右侧内嵌 `<kbd class="kbd-hint">⌘F</kbd>`，默认宽 `164px`，`:focus-within` 以 `180ms cubic-bezier(0.22, 1, 0.36, 1)` 平滑舒展至 `210px`。

### 10.2 所有筛选（及字体试字面板）全部改为下拉菜单式 Popover（零顶部空间占用）
- **彻底废除页面上方占位的 `.filter-strip` 与 `.specimen-popover` 顶部通栏**；
- 素材、知识、字体的「筛选 `2` `▾`」与字体的「试字与轴 `▾`」全部采用原生 `<div popover="auto" class="dropdown-popover">` + CSS Anchor Positioning（`position-area: block-end span-inline-end; position-try-fallbacks: flip-block, flip-inline, flip-block flip-inline;`），点击后直接在按钮正下方以 `backdrop-filter: blur(14px)` 毛玻璃与 `linear()` 弹性曲线展开，下方画布零位移、零挤压。

### 10.3 右侧真实停靠检视栏（Docked Inspector，360px）与视频同款动效
1. **去框线化呼吸分段（Borderless Editorial Sections）**：
   - 右侧检视栏内部的 `.insp-card` 移除四周边框与独立白盒背景，改为透明底色 + `1px solid var(--mirloci-border-subtle)` 底部细横线分隔，彻底消除“窄栏内大框套小框”的拥挤感。
2. **右上角收起/打开右侧栏图标与同位丝滑切换**：
   - 右侧栏头部（`.inspector-head`，`38px`）最右侧的 `×` 替换为**右侧栏切换图标**（常态为右侧实心分栏 `PanelRightSolid`，悬停切换为向右收起箭头 `PanelRightClose`）；
   - **Chat 页面专属精简**：在 Chat 页面，右侧栏头部**去掉 `Pin`（图钉）与 `Maximize2`（独立窗口展开）两个图标**，在标签页（`.inspector-tabs`）右侧紧跟一个 **`+`（添加预览标签页）按钮**，最右端仅保留收起右侧栏图标；
   - **240ms 阻尼收起/展开动效**：点击收起时，`.docked-inspector` 以 `240ms cubic-bezier(0.22, 1, 0.36, 1)` 从 `360px` 过渡至 `0px`（内部包裹 `360px` 定宽 `.docked-inspector-inner` 防止文字重排抖动）；收起后，在第 2 层 `38px` 下顶栏（`.sub-toolbar`）最右端**同一水平坐标原位**无缝浮现打开右侧栏图标（常态 `PanelRight`，悬停 `PanelRightOpen`）。

### 10.4 Chat 页面所有二级界面全部改为原生 `<dialog>` Modal 弹窗
- Chat 页面绝不通过切换中央画布进入二级页面；
- **选择本轮资料与知识（Scope）**、**管理工作文件夹（Folders）**、**上下文预算与历史压缩（Context）**、**会话归属文件夹（Session Folder）** 四个二级流程全部使用原生 `<dialog id="chat-modal" closedby="any">` + `showModal()` 在半透明微模糊遮罩（`backdrop-filter: blur(4px)`）上弹出，底下完整保留当前 Chat 对话流与双层输入舱；
- **分段式上下文用量仪表（对标 `Bencho.dev` · N01 Context Meter）**：在 Modal 内采用大号等宽数字 `23.4K of 128K tokens (18.2%)` 搭配 `4px` 间隙圆角分段进度条（`.bencho-segments`）与圆角方点胶囊图例（`.bencho-legend-chip`）。

### 10.5 五大参考站核心视觉细节映射表

| 来源站点 | 提取的具体细节模式 | 在 MirLOCI 中的落地位置与 CSS/交互规范 |
| :--- | :--- | :--- |
| **Detail.design** (`detail.design`) | **静止态大减负（Calm Resting State）** 与同心圆角（Concentric Radii） | 知识卡（`.k-card`）与字体样张卡（`.font-card`）移除底部横线，次要操作按钮组（`.calm-actions`）默认 `opacity: 0`，仅在 `:hover`、`:focus-within` 或 `.active` 焦点卡上以 `150ms` 浮现；内外嵌套容器严格遵循 `R_outer = R_inner + Padding`（`16px = 12px + 4px`）。 |
| **Bencho** (`bencho.dev`) | **无框色阶嵌套（4px-Seam Tonal Nesting）**、点阵径向画布、分段上下文条 | 设置页（`.setting-group-card`）与知识框架页（`.framework-row`）使用 `#F4F4F6`（暗色 `#131316`）`16px` 圆角底槽包裹 `#FFFFFF`（暗色 `#1B1B1F`）`12px` 圆角行卡片，行间仅留 `4px` 底槽缝隙，无 `1px` 硬分割线；局部脉络图（`.graph-three-cols`）采用 `18px` 点阵径向背景。 |
| **HeroUI** (`heroui.com` · HeroSpace) | **纯白浮起侧栏激活行**、双色调标题、圆点微胶囊状态标 | 侧栏选中行采用纯白浮起胶囊；全系统 `.badge` 升级为 `border-radius: 999px` 圆润微胶囊，`.success` / `.warn` / `.danger` 通过 `::before` 渲染 `6px` 语义色圆点。 |
| **BoardUI** (`boardui.com/pt-br`) | **无框极简表格**、滚动边缘渐进羽化（Progressive Fade） | 项目成员表与 Chat 回答表格（`.compact-table`）移除深色表头框，仅用 `1px solid rgba(24,24,27,0.06)` 极细横线分隔；`.sidebar-body` 与 `.inspector-body` 上下边缘应用 `mask-image` 渐隐羽化。 |
| **DesignBookmark** (`designbookmark.com/motion`) | **四级暗色明度阶梯**、弹性下拉与物理按压反馈 | 暗色模式采用 `#0C0C0E`（侧栏）→ `#131316`（底槽）→ `#1B1B1F`（画布/卡片）→ `#242429`（浮层）四级阶梯并配 `inset 0 1px 0 rgba(255,255,255,0.05)` 顶边微高光；所有按钮具备 `:active { scale: 0.97 }` 按压反馈。 |
| **全域滚动条与原生 UI 主题化** | **无底槽悬浮胶囊滚动条**、高对比度自适应、自适应文本框 | 全站滚动容器（`.sidebar-body`、`.center-scroll`、`.inspector-body`、`.modal-body`、`.sub-toolbar`、`.inspector-tabs`）统一使用 `--mirloci-scrollbar-thumb`（亮色 `#84848D` / 暗色 `#6C6C76`，对比度 ≥ 3:1）与 `--mirloci-scrollbar-track: transparent` 消除原生粗底槽与箭头；提供 `@media (prefers-contrast: more)` 黑白高对比度覆盖与 `@supports not (scrollbar-color: auto)` WebKit 圆角胶囊回退。 |

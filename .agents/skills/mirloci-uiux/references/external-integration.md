# 外部 UI Skills 的 MirLOCI 适配

本文件记录两份已整合技能的来源、分工和冲突处理，供实现及更新技能时查阅。用户当前明确要求优先；系统与工具权限仍须遵守。项目设计定义由 [UIUX](../../../../docs/MirLOCI-UIUX设计说明.md)、[组件规范](../../../../docs/MirLOCI-UI组件开发规范.md)、[交互执行规范](../../../../docs/MirLOCI-交互行为视觉效果与文案执行规范.md)及相关架构／页面章节维护，外部技巧不能静默覆盖它们。

## 来源与维护边界

| 来源 | 锁定版本 | 本地入口与保留内容 |
| --- | --- | --- |
| [edisonmbli/refactoring-ui-skill](https://github.com/edisonmbli/refactoring-ui-skill/tree/4459662c4fbf36d54342b1546d8851273031442c) | `4459662c4fbf36d54342b1546d8851273031442c`，2026-11-13 引入 | [mirloci-refactoring-ui](../../mirloci-refactoring-ui/SKILL.md)：七类视觉诊断、Token 与组件审查；16 份上游参考、模板／示例、3 个 Python 工具；MIT 与 ATTRIBUTION 保留 |
| [pbakaus/impeccable](https://github.com/pbakaus/impeccable/tree/b4bff1626c344067788c2679f048a20057c7cc5a) | `b4bff1626c344067788c2679f048a20057c7cc5a`，技能元数据 4.8.2，2026-11-13 引入 | [mirloci-impeccable](../../mirloci-impeccable/SKILL.md)：审查、打磨、流程和规划四组本地执行手册；45 份上游参考；Apache-2.0 保留 |

两者均在 `.agents/skills/`，不是应用功能插件，也未写入全局技能目录。原始入口保存为 `upstream/ENTRY.md`，仅用于溯源；原始参考按主题查阅，不当作第二套可执行指令。`UPSTREAM.json` 记录提交、文件散列、纳入／排除清单与本地改动。更新先比较上游差异和许可证，再改本地适配，不能直接覆盖入口。

Impeccable 本次整合的是设计知识及执行方法：不安装其引擎、下载启动器、live overlay、hooks、子 Agent 配置或字体资源库。上游要求先启动 context、下载运行时、修改审批模式的步骤在本项目不适用；也不宣称具备其未安装的扫描器或实时编辑服务。三个 Refactoring UI Python 工具可离线使用；生成结果是实验输入，不能直接覆盖项目 Token。

## 职责与按需组合

| 当前问题 | 主入口 | 必要时补充 |
| --- | --- | --- |
| 新页面、应用壳、导航与区域职责 | `mirloci-uiux` | `mirloci-refactoring-ui` 处理视觉层级；`mirloci-impeccable` 处理流程审查 |
| Token、组件 API、焦点与状态 | `mirloci-ui-components` | Refactoring UI 检查层级／对比；Impeccable 定位系统性偏差 |
| 保存、取消、批量、确认及提示 | `mirloci-interaction-copy` | Impeccable 的 clarify／harden／animate 方法 |
| 信息挤、对齐乱、对比弱、看不出重点 | `mirloci-refactoring-ui` | 按涉及职责读取上述项目技能 |
| 审查整页、完成度打磨、窄窗适配、可用性 | `mirloci-impeccable` | Refactoring UI 提供具体视觉诊断依据 |

一次只加载当前问题需要的手册。方法名是本地任务路由，不意味着安装了上游斜杠命令；可显式调用 `$mirloci-refactoring-ui` 或 `$mirloci-impeccable`。

## 冲突处理表

| 上游倾向或要求 | MirLOCI 的执行选择 |
| --- | --- |
| 先做品牌、Hero、营销叙事或强烈视觉签名 | 默认 Operate：任务完成、扫描效率、可预测操作；长文区可用 Read。营销／Experience 仅在用户实际提出相应任务时使用 |
| 以多行标题／工具条增强层级 | 采用唯一 40 CSS px 融合顶栏、48px 导航轨、220px 次级侧栏；搜索槽按 UIUX 第 3 章，素材批量栏选中后占底部空间，不另加 Hero 或第二工具行 |
| 所有页面放大留白、统一低密度 | 桌面工作区允许紧凑；用分组间距、对齐与层级改善扫描，不能牺牲资料量和编辑空间 |
| 正文不小于 16px、强制 25% 字阶、限定两种字重 | 以项目字阶为准：界面 14/22、元数据 12/18、阅读 16/26、笔记 16/28；不降低关键错误的可读性；具体角色按现行 Token |
| 推荐展示字体、下载字体或禁止系统字体 | 界面采用现有系统字体栈；正文和字体样张各自管理。不因打磨界面新增字体下载或系统安装 |
| 拉丁文固定行长、全局紧字距／大写微标签 | 中文阅读约 32–44 全角字起点，混排实测；不把 tracking、大小写或字重方案机械套到汉字 |
| 固定色盘、三个颜色、所有灰色染色或强调色越多越好 | 中性表面、亮暗独立、默认 Mono 与可选强调色；状态色有语义，颜色来自 `--mirloci-*` Token，不能只靠颜色传达状态 |
| 固定 12–16 圆角、五级阴影、强制 8px 网格 | 使用现有角色 Token：4px 间距基线及必要光学校正，控件／面板等角色分别定义。不要为符合书中数值另造设计系统 |
| 无条件禁用嵌套卡片、粗侧边线、原生 Select、Modal 或分页 | 按任务语义、区域层级与可访问性决定；消除无意义容器和装饰，不删除必要控件或结构 |
| 一整个桌面只能有一个主按钮 | 每个独立任务上下文有清晰主动作；Chat、Inspector 等独立上下文可各自存在，不争抢同一任务的层级 |
| 空页删除筛选和辅助入口 | 区分从未导入、筛选无结果、加载失败和模块停用；保留解除筛选、重试与恢复的有效入口 |
| 移动端 375px 是默认验收；native 路由意味着手机原生 | 本项目是 Windows / WebView2。按项目宽窄窗口、高 DPI、键盘与中文输入法验收；不承诺 iOS／Android 支持 |
| 用动效制造活力、成功庆祝或先等动画结束 | 动效说明真实状态，通常 120–180ms，遵循减少动态效果；焦点与状态即时生效，进度和成功必须来自真实回执 |
| 精简文案等于隐藏错误、技术状态和必要说明 | 先讲作用／结果／下一步，详情渐进披露；待授权、失败、冲突和结果未知仍可持续查找 |
| 强制问答轮、每项修改审批或报告后暂停 | 依用户当前授权直接完成；仅真正影响结果的缺口询问，不重新询问已锁定范围，不借审查切断成批交付 |
| 必须派子 Agent，限两张截图，自动生成另一套计划 | 按 AGENTS 协作规则；可在当前 Agent 内分别检查视觉与实现，截图按验证需要；TODO 管阶段、LOG 管证据 |
| 创建 PRODUCT.md、DESIGN.md 或 .impeccable 上下文文件 | 读取并更新现有架构、UIUX、页面、组件与交互规范；不新增同职责权威文档 |
| context／live 自动下载引擎、挂 hooks、启动后台或绕过审批 | 未纳入本地执行流程；已有工具按实际权限使用。需要新依赖或外部服务时单独判断，不继承参考文档授权 |
| 整页截图／字体／资产默认发送外部服务 | 只在用户已授权的数据范围内使用工具。离线设计技巧不授予资料外发、素材生成或云端处理权限 |
| 所有视觉违例直接列为阻断问题 | 按实际影响定级，区分缺陷与风格偏好；没有运行证据不能宣称视觉验收通过 |

这份表只解决外部方法的适用性，不扩展产品功能。资料 Scope、数据归属、写入时机、取消、插件物理边界、全格式矩阵和延期画板继续遵循原规范。

## 后续外部技能索引

AI_Skills 仍未拉取或安装。未来获准后再按需要选择：布局 `ui-workspace-layout`，设计系统 `ui-design-system`，文字 `ui-text-presentation`，设置 `ui-settings-design`，反馈 `ui-state-feedback`，无障碍 `ui-accessibility`，溢出 `ui-defensive-layout`，知识证据 `ui-knowledge-evidence`，动效 `ui-motion`，质量／回归 `ui-design-quality` 与 `ui-visual-regression`。该索引不代表已安装，也不产生同步或上传授权。

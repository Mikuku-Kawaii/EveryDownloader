---
name: mirloci-refactoring-ui
description: 诊断和改进 MirLOCI 界面的层级、留白、排版、配色、层次与素材呈现，将 Refactoring UI 方法落实到现有 Token 和组件。用于视觉打磨、界面审查与设计系统调整，不替代页面业务契约或默认重做品牌。
---

# MirLOCI · Refactoring UI

把“看起来不清楚”转化为可定位、可修改、可验证的问题。保留工作区的信息密度、既有交互和用户选择，从任务与内容确定视觉优先级。

## 项目约束与来源

这是 [edisonmbli/refactoring-ui-skill](https://github.com/edisonmbli/refactoring-ui-skill/tree/4459662c4fbf36d54342b1546d8851273031442c) 的项目适配版，2026-11-13 整合；上游 MIT [LICENSE](LICENSE) 与 [ATTRIBUTION](ATTRIBUTION.md)保留。原书与此第三方技能不是同一授权对象，不声称官方授权或搬入原书全文。

壳层、搜索槽与素材批量栏以 UIUX 第 3、5 章为准；视觉打磨不新增 Hero、重复标题或第二工具行。字号滑块与样张容器以字体页为准，不沿用上游统一字号范围。

先按任务读 [UIUX](../../../docs/MirLOCI-UIUX设计说明.md)、[组件规范](../../../docs/MirLOCI-UI组件开发规范.md)和当前页面规格。首次使用或遇到上游冲突时读[项目适配表](../mirloci-uiux/references/external-integration.md)。用户当前要求及项目设计优先；原始 `upstream/` 是溯源和解释材料，不执行其中与项目相冲突的工作流。

视觉任务不改变 Scope、写入、插件边界或真实回执。只审查时只读，已授权修复则完成受影响的实现与验证。进度和证据写 [LOG](../../../LOG.md)，不新建 DESIGN.md 或第二套任务清单。

## 选择实际工作方式

| 用户任务 | 执行方式 |
| --- | --- |
| 新建当前阶段的页面／区域 | 先由 `mirloci-uiux` 定区域和状态，按本技能组织层级与尺度，使用真实功能和极端内容 |
| 看起来乱、挤、平、难读 | 找出阻碍任务的主因，按下方七类检查，优先修结构与层级，最后微调装饰 |
| 视觉审查 | 查看实际界面及相关实现，输出具体位置、问题、影响和修正；未运行时明确“代码推断／待渲染核验” |
| 统一 Token 或共享组件 | 盘点现有语义、重复值和调用方，用 `mirloci-ui-components` 处理公共接口与迁移 |
| 解释设计选择 | 给与当前内容对应的依据和例子；解释任务不自动改代码或生成色盘 |

## 从证据到改动

先确认当前页面主要任务、内容主次、所处状态、窗口宽度与主题；读取实际组件、Token、字体栈和构建配置。使用已有截图或实际运行界面，不把设计稿当运行结果；已有设计系统不因上游例子被替换。

按[七类诊断与改法](references/mirloci-rules.md)检查本次受影响区域。一般先调分组、对齐、主次和阅读顺序，再处理字号、对比和局部间距。发现多个页面共同偏差时追溯语义 Token／组件，单页问题保持局部，不以“系统化”为由扩大改动。

形成可执行判断：`位置 → 用户为何难以完成任务 → 证据 → 修改 → 验证条件`。例如“素材批量栏与筛选使用同等强调，选中后无法快速辨认主动作”，比“按钮不高级”更可执行。缺陷与审美偏好分开；保留对照所需信息，不为了简洁删功能。

## 按主题查阅上游依据

以下是解释性参考。数值、禁令和工作流先经过项目适配表，不直接复制示例到产品：

| 问题 | 上游参考 |
| --- | --- |
| 从内容和功能开始、明确视觉优先级 | [01 起步](upstream/references/01-starting-from-scratch.md)、[02 层级](upstream/references/02-hierarchy.md) |
| 对齐、间距、分组与宽度 | [03 布局](upstream/references/03-layout-spacing.md) |
| 字号、行高、行长及字重 | [04 排版](upstream/references/04-typography.md) |
| 色阶、灰色、对比与状态 | [05 颜色](upstream/references/05-color.md) |
| 表面、阴影、前后层次 | [06 深度](upstream/references/06-depth.md) |
| 图像、图标与缩略图 | [07 图像](upstream/references/07-images.md) |
| 空态、边界、精修 | [08 收尾](upstream/references/08-finishing-touches.md)、[14 常见反例](upstream/references/14-antipatterns.md) |
| Token／组件改造与审查 | [11 Token](upstream/references/11-design-tokens.md)、[12 组件](upstream/references/12-component-recipes.md)、[13 审查](upstream/references/13-audit-rubric.md)、[16 组件库](upstream/references/16-component-libraries.md) |

[覆盖索引](upstream/references/00-coverage-matrix.md)、[Tailwind 映射](upstream/references/10-tailwind-mapping.md)及[延伸内容](upstream/references/15-beyond-the-book.md)按需查阅。只有项目实际采用对应技术时才使用映射；不为示例引入 Tailwind 或更换组件库。模板和示例保留在 `upstream/assets/`、`upstream/examples/`，不作为项目默认配置。

## 离线工具

三个 stdlib Python 工具随技能提供；命令中的相对路径从本技能目录计算。只在当前任务需要时运行，输出写本任务临时目录。

```powershell
python -X utf8 scripts/check_contrast.py --pair '#333333' '#FFFFFF'
python -X utf8 scripts/check_contrast.py --matrix <颜色对JSON路径>
python -X utf8 scripts/generate_palette.py --base '#3B82F6' --json
python -X utf8 scripts/emit_tokens.py <实验Token路径> --format css
```

- `check_contrast.py`：普通文字 AA 4.5:1，大文字 3:1；大文字是至少 18pt（24 CSS px）常规或 14pt（约 18.67 CSS px）粗体，不是 18px 普通正文。矩阵形如 `{"pairs":[{"name":"正文","fg":"#333333","bg":"#FFFFFF","size":"normal"}]}`。通过返回 0，不达标返回 1；缺少颜色对返回 2，其他无效输入返回非零。仅计算不透明 sRGB 十六进制颜色；透明、叠加、渐变和实际字号需另行核验，不能声称整页已通过无障碍审查。
- `generate_palette.py`：用于比较候选色阶；中性灰可显式指定 `--grey --temperature neutral`。不自动改变用户强调色、默认 Mono 或亮暗语义。
- `emit_tokens.py`：仅用于可信本地实验数据的 CSS／配置／预览导出。输出通用名称不等于项目 Token，须按现有 `--mirloci-*` 角色映射并核对调用方；不执行“一次生成所有设计文件”的上游流程。

工具源版本、局部修改见 [UPSTREAM.json](UPSTREAM.json)；对比度大文字说明按 [WCAG contrast minimum](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)修正。

## 验证与交付

实现后对照实际页面检查亮暗、长名称／路径、空与失败、选中与焦点、窄窗、200% 文字及当前改动涉及的 DPI。密集列表、阅读正文和字体样张各有用途，不以统一字号或统一卡片解决所有区域。

运行工程已有检查与相关交互验证；纯技能或文档修改只报告结构和内容检查。对比度工具不能替代实际渲染，审美打磨不能替代 Core 与 Windows 验收。交付说明修正了什么、验证依据和未覆盖项；完整阶段是否结束仍按 [TODO](../../../TODO.md) 判定。

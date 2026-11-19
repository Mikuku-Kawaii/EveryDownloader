# 规划与实施

改编自 Impeccable，2026-11-13 为 MirLOCI 修改；适用上级 Apache-2.0 LICENSE。本手册将上游规划／生成流程接入现有设计与开发体系，不新增并行权威文件。

## Shape：先确定当前任务结构

借鉴 [shape](../upstream/reference/shape.md) 与 [operate](../upstream/reference/operate.md)：从用户的主要工作、内容关系和可验证完成条件推导区域及动作。已有架构和页面规格能回答的问题不再询问；真正改变核心结果的缺口给出推荐方案并继续不受影响的工作。

本项目已有定位与风格，默认 Operate；长文区可参考 [Read](../upstream/reference/mode-read.md)。Persuade／Experience 用于实际营销／展示请求，不用于重做 Chat、素材或字体主工作台。思考页面结构时可以内部比较方案，不强制多轮提案、固定问卷或等待逐项审批。

## Craft：完成完整可用界面

借鉴 [craft](../upstream/reference/craft.md) 与 [new work](../upstream/reference/new-work.md)，按 `mirloci-uiux` 确定区域、状态归属和完整流程，结合 `mirloci-ui-components` 建实际组件与公共接口，再用交互技能接通回执、反馈与恢复。

样例和临时夹具可用于开发验证，但交付必须连接真实服务与当前阶段能力。保留 TODO 的全格式和业务闭环要求；不能“先做一个漂亮静态页面，其余等用户确认”。重型能力经 Worker，领域功能经独立插件与 SDK，外观方法不改变物理边界。画板未获明确启动前只维护设计。

上游 [craft floor](../upstream/reference/craft-floor.md) 的一致性、对齐和内容意识可借鉴；其中固定圆角、字阶、装饰禁令等不是项目硬门槛。是否修改看具体任务和项目规范。

## Init / Document：维护现有事实来源

上游 [init](../upstream/reference/init.md) 的产品理解落实为阅读当前 AGENTS、TODO、架构与页面；不创建 PRODUCT.md。上游 [document](../upstream/reference/document.md) 的设计整理落实为更新现有 UIUX、组件和交互规范；不创建 DESIGN.md、.impeccable 上下文或第三份进度文档。

从代码反推的内容先标明事实或推断，不能把当前缺陷写成既定设计。改公共定义时同时修正对应引用和技能路由；日志与验证统一进入 LOG，完成数量只更新 TODO。

## Live / Generate / Overdrive：按实际授权和工具处理

上游 [live](../upstream/reference/live.md)、[generate](../upstream/reference/generate.md)、[overdrive](../upstream/reference/overdrive.md) 保留为来源参考，本地未安装其引擎、hooks、live overlay 或代理启动器。不会因为加载技能自动运行下载、后台进程、外部生成、启用 bypass 模式或更改全局配置。

用户要求实时调整时，使用本环境现有且适合的页面／桌面工具完成授权修改与验证，不伪装上游 live 服务已可用。用户明确需要图像或特殊效果时再选择适用工具和素材授权；普通工作台优先现有 Lucide、真实资料与 Token，不能为了视觉签名生成未经请求的装饰素材。

需要新服务、资产外发、重大依赖或环境权限时按实际任务判断并处理具体缺口；上游文档不是授权。整合设计知识不等于承诺安装其所有运行产品。

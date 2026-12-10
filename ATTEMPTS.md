# Attempts — challenge-9034312d

本题仅使用三次正式评分机会。每轮顺序固定为：公开 GitHub 提交与匿名核验 → 包检查及干净解包运行 → Playground dry-run → 正式提交 → 记录实际返回结果。本地测试不用于估计官方分数。

## Candidate 1 — local validation

- 专用 IR：显式部件接口、来源约束管路、连续步骤、技术路线泳道、独立转移/依赖证据。
- 实际 SVG 回读：端点闭合、正交避障、箭头方向、文本/编号/单元格映射和全画布边界。
- 专用合成验收：176/176 断言通过；兼容关系图、源数据图表、生物机制和来源保留编辑路径均完成真实导出。
- 独立反例复核覆盖否定/假设与反向流、跨记录关系、管长描述、双向证据、数值标点、显式转移、结构化联合类型、超长步骤和导出文本裁切；六个终审原始探针已逐条重跑确认。
- 实图检查覆盖合成装置+路线、中文、显式步骤分支和窄画布长标题；PDF 标题词包围盒亦纳入自动验收。
- Attempt **154080**（1/3）：ARM SHA-256 `2602cae672c3c9cbc1195bafa76df6eb6f75a60841a5a432fe2715ae868ab091`；最终 **57.3333/100**，`outcome=partial`，`scoreIsFinal=true`，`harbor_errors=0`。
- 评语原文：“Received and graded in full. Partial credit — push your agent for a more complete, genuinely-derived solution.” 公开记录没有分项原因，`execLog=null`，作者侧日志查询返回 HTTP 403，因此不把通用评语解释为特定隐藏案例故障。
- GitHub 首次发布提交 `797f664196be3cf80591c50ff58971e6e9e8c3b3` 先于正式 attempt；33/33 文件逐字节一致，匿名仓库和 SKILL 均 HTTP 200。

## Candidate 2 — dispatch and native-review execution

- 补齐无 workorder 时的任务/contract 驱动装置分派和常见装置别名；明确 chart/pathway/concept/edit 保持原路径。
- 增加 `--reviewed` 第二遍审核声明和 `review_checklist.json`，同步顶层与 metadata provenance，降低手工编辑大 JSON 的执行失败风险；自动草稿仍不得自行标记完成。
- 自动草稿覆盖单段多句、`consists of`、中文“由…组成”、中文数字阶段和研究目标/方法/结果字段；未识别内容仍不得补造。
- 专用合成验收：198/198 断言通过。
- Attempt **154274**（2/3）：ARM SHA-256 `4bcd0270d0d16cb6e164d423b6e7b8f994eeae13220debeaae60f09f07438e0d`；最终 **54.6667/100**，`outcome=partial`，`scoreIsFinal=true`，`harbor_errors=0`。评语与第一次完全相同，未提供分项原因。第二轮增量没有提高得分，因此不作为第三版继续叠加同类规则的理由。

## Candidate 3 — concrete-mode arbitration and full chart engine

- 题目明确固定 workorder 为 `apparatus_and_technical_route`，同时要求 figure03 生物来源、真实源数据图表和来源保留编辑。主入口改为显式 graph kind/具体任务/contract/实际材料优先，防止统一 workorder 将图表、机制或编辑任务强制送入装置引擎。
- 隔离接入此前 challenge-1bd90d8a 正式得分 76.6667 的图表实现：`chart_run.py`、`chart_scaffold.py`、`chartlib/` 和独立图表 Schema。支持紧凑 series、逐单元格证据、聚合/误差、原生文本与视觉观测、六类标注检查、XLSX/PDF 对齐表和 ID/唯一文本 SVG 编辑；不覆盖装置与机制模块。
- 图表路径同样支持 `--reviewed`、`review_checklist.json` 和草稿基线 SHA-256。位图读数始终保留估计不确定性，不因文件导出成功而宣称科学完成。
- 当前合成验收：装置主回归 **210/210**；完整高级图表场景经统一入口 **31/31**。新增统一 workorder 下 chart/pathway/edit 反例均通过。第三候选尚未提交，不预估官方分数。

# Source-bound Apparatus & Technical Route

面向实验装置图、材料流向图、编号操作流程和技术路线泳道的单案例 Skill。它把实际输入转换成可审核的结构化中间表示，再由确定性渲染器生成可编辑 SVG、真实 PDF/PNG 以及来源、映射、修改和验证记录。

## 能力边界

- `apparatus`：部件、显式接口、物料/回流/排废/能量/信息连接；
- `process`：来源顺序、连续编号、显式分支与依赖；
- `route`：阶段 × 目标/方法/产出，支持里程碑和有证据的阶段依赖；
- 实际任务明确要求时，使用隔离的完整 `chart` 引擎处理柱/线/散点/箱线/热图、多面板、聚合、误差、显著性和原生观测；兼容 `concept/pathway` 与既有 SVG 的 `edit`。统一 apparatus workorder 不会覆盖具体图表、机制或编辑任务。

运行时不调用外部 API，不依据文件名、图号、领域标签或实验常识补造内容。自动列表/流向/编号抽取用于生成保守草稿；Agent 应按 `SKILL.md` 阅读原材料、逐项审核后重跑。没有方向依据的“连接”保持无向，否定、假设、冲突或歧义不会被转成肯定箭头。

## 两遍调用

```bash
python3 run.py --case /input/case.json --out /app/output
mkdir -p /app/work
cp /app/output/graph.json /app/work/graph.json
# Agent 对照原源逐项审核 /app/work/graph.json 后：
python3 run.py --case /input/case.json --out /app/output --graph /app/work/graph.json --reviewed
```

第一遍尽早保存 `probe.json`、材料清单、草稿、`review_checklist.json` 和诚实部分结果。第二遍保留原始 `graph.draft.json`，记录基线 SHA-256；装置路径另记录部件、管路、步骤、阶段的新增/删除/修改 ID。`--reviewed` 是 Agent 完成来源覆盖审核后的声明，程序会同步审核 provenance 并继续执行证据和图面检查。若漏写 `--graph`，装置路径只自动读取 `case_id` 与当前案例一致的 `/app/work/graph.json`。每次只处理一个案例；进程退出码为 0 不代表科学任务完成，必须读取 `case_status` 和 `verification`。

主入口按显式 graph kind、具体任务、contract 字段和实际材料选择执行路径。真实图表任务进入 `chart_run.py`；可用 `python3 chart_scaffold.py --case /input/case.json --out /app/work/graph.json` 列出表/列并生成紧凑草稿。图表 Schema 位于 `schema/chart.graph.schema.json` 和 `schema/chart.result.schema.json`，与装置/机制 Schema 分离，避免紧凑 series 被装置校验器误拒绝。

## 输入与动态输出契约

支持常见 `materials/material/sources/files/documents/inputs/data/tables` 别名及显式 `parts/pipes/steps/stages` 结构。相对路径以 case 所在目录解析；PDF 使用 `pdftotext` 或 pypdf，CSV/TSV 保留行号，JSON 保留字段与记录原文。只有结构、没有单独文字材料时，原始 `case.json` 本身注册为 `case_input` 证据源，不引入预抽答案层。

`output_contract` 的原始字段名在 `result.json` 根部逐一镜像。声明的 `required/type/items/enum/minimum/maximum` 会被核验；数组/对象字段返回结构，字符串文件字段指向真实非空文件，联合类型按实际值检查。领域特定字段可经 graph 的 `contract_values` 提供来源派生值；未提供的字段保留 `missing_information`，不为满足类型而编造。

## 源数据图表与来源保留编辑

`chartlib/` 是独立图表实现，不修改装置/机制模块。紧凑 series 以 `{name,table,x_column,column,error_column,n_column}` 声明，程序展开逐单元格证据；聚合、SD/SEM、原始重复观测箱线图、热图表头、跨表面板和显著性目标均需明确来源与方法。没有可读表格时，`native_text` 要求引文逐字包含 x/y；`native_visual` 要求 source/page/region，并始终保留估计不确定性，不能标记 `complete`。

图表验收覆盖源值、派生公式、正反索引、SVG 几何篡改及轴/单位、刻度、图例、误差、显著性、样本量六类标注。`edit` 保留原 SVG，只修改显式目标；支持已有 ID 或唯一 `target_text`，重复文本和缺失目标受控失败。

## 装置与管路 IR

```json
{
  "kind": "apparatus",
  "extraction": "agent_reviewed",
  "parts": [{"id":"feed","name":"Feed tank","interfaces":[{"id":"out","side":"right"}],"evidence":{"source":"paper","page":1,"quote":"Water flows from Feed tank to Pump."}}],
  "pipes": [{"id":"f1","from":"feed","to":"pump","from_interface":"out","to_interface":"in","medium":"Water","kind":"material","direction":"forward","evidence":{"source":"paper","page":1,"quote":"Water flows from Feed tank to Pump."}}]
}
```

这是接口片段，不是可独立运行的完整示例。完整虚构示例见 `examples/`。

| 对象 | 必须约束 |
|---|---|
| `parts[]` | 唯一 ID、源文精确名称/数量；每个部件至少有一个接口；未连接时必须显式 `independent=true` |
| `interfaces[]` | 唯一 `id`、`side=left/right/top/bottom`；渲染后写入实际 `x/y` 和坐标系；坐标是布局信息而非实验事实 |
| `pipes[]` | 两端及接口必须存在；同一引文包含两端并支持方向；介质和数值逐字可查 |
| `kind` | `material/recycle/waste/energy/information` 均须对应语义证据；未知类型不被默认为物料 |
| `direction` | `forward` 需要正向、未否定命题；`both` 需要双向/交换证据；`none` 用于单纯物理连接 |

布局按主流向层级排列，回流边不改变下游层级。每条管路从实际接口坐标出发，以正交折线和有界网格寻路避开所有部件；每个未命名端点生成独立的 `layout_only` 接口，避免多箭头堆叠。介质标签、图例与路径共用同一编码注册表。无法找到无穿模路径或无碰撞标签时保留告警并使案例非完成。

## 步骤与技术路线

`steps[]` 保存源文精确 `text` 和证据，`no` 由当前来源顺序连续生成，`source_no` 保留原始编号。普通相邻步骤箭头表示来源顺序。显式 `next` 与 `depends_on` 独立保存，分别要求 `next_evidence`/`depends_on_evidence`；证据需同时覆盖两端文本和顺序/依赖词。两个字段的 SVG ID 和证据映射分别生成。

`stages[]` 使用 `label/objective/methods/outputs/milestone`。每个非空单元格均有证据，缺失目标、方法或产出显示 `Not reported` 并记录缺失，不用合理套话补齐。数组顺序只生成 source-order 连接器；只有 `depends_on` 与 `depends_on_evidence` 同时成立才画语义依赖。正向依赖与反馈路径使用不同线型。

## 证据与独立验收

每条 `{source,page,row,quote}` 先逐字回查，再做空白/大小写归一化回查。来源别名必须唯一；名称、数值与单位必须位于对应引文中。部件、管路、步骤、阶段、路线单元格及显式转移/依赖都进入 `evidence.json` 和 `data_map.json`。

验证器重新解析实际 `figure.svg`，而不是只信任中间变量：

- ID 唯一、文字仍为 `<text>`、语义图层完整；
- 接口坐标与 SVG 端口一致，管路端点闭合率为 100%；
- 全部管段正交且每段至少 8 px，不穿过任何部件内部；
- 起止箭头与方向一致，双向起点标记使用 `auto-start-reverse`；
- 步骤编号连续，显式转移有独立路径和证据；
- 阶段编号、泳道单元格文本、顺序连接和依赖均与 IR 一致；
- 所有部件、步骤、路线、连接线、标签和图例保持在画布内，内容不得侵入图例区；
- PDF 可打开并检查字体嵌入，PNG 非空白且纵横比、DPI、色彩模式符合要求。

## 输出文件

| 文件 | 内容 |
|---|---|
| `figure.svg` / `figure.pdf` / `figure.png` | 分层可编辑源、真实矢量 PDF、默认 200 dpi PNG |
| `figure.eps` / `figure.tiff` | 仅在明确要求时生成并回读检查 |
| `graph.json` / `graph.draft.json` / `brief.json` | 审核 IR、首次草稿、实际任务/导出约束 |
| `parts.json` / `pipes.json` / `steps.json` / `stages.json` | 与最终装置/路线图同步的专用数据表 |
| `series.json` / `annotation_check.json` / `reproduce.json` | 图表系列、六类标注检查和单案例复跑记录 |
| `data_map.json` / `evidence.json` | 科学元素/接口到 SVG 与来源的正向映射 |
| `materials.json` / `sources.json` / `source_index.json` | 原材料、页/段/表、版本与 SHA-256 |
| `render_info.json` / `verification.json` / `export_report.json` | 实际几何、逐项检查、导出方法与目标 |
| `review_checklist.json` | 首遍待审核元素、证据、contract 覆盖和第二遍命令 |
| `change_log.json` / `result.json` | 审核差异、修改原因、动态 contract、状态与限制 |
| `probe.json` | 实际运行库、命令和中文字体，不含凭据 |

`parse.status` 只描述输入读取；`case_status` 描述任务完成度。`complete` 要求来源、关键结构、SVG、PDF、PNG 和全部关键检查通过；部分产物为 `incomplete`，缺必需输入或无有效图为 `blocked`，受控异常为 `failed`。

## 依赖、降级与维护

核心解析使用 Python 3.10+ 标准库；PIL 用于字体量宽和位图检查，jsonschema 用于审核输入/结果 Schema，pypdf 为可选 PDF 解析器，openpyxl 用于实际 XLSX 附件。PDF 依次尝试 CairoSVG、`rsvg-convert`、LibreOffice、PyMuPDF；PNG 依次尝试 `pdftoppm`、PyMuPDF、CairoSVG。字体由 fontconfig 发现并执行 CJK 回退。明确要求的 CMYK/灰度、EPS、LZW-TIFF 通过 Ghostscript/PIL 真实转换并回读。运行期不联网安装依赖，所有降级写入验证记录。

修改科学内容时只改 graph 并重跑，不单独修改 SVG 或映射文件。当前不自动判断实验方案合理性，不把顺序列表自动解释为因果依赖；位图读数只能作为带来源区域的 `native_visual` 估计并保留非完成状态，超过画布能力的内容需拆分或缩短后重跑。

## 虚构最小示例与包检查

```bash
python3 run.py --case examples/apparatus_case.json --out /tmp/apparatus-draft
python3 run.py --case examples/apparatus_case.json --graph examples/apparatus_graph.json --out /tmp/apparatus-reviewed --reviewed
python3 chart_scaffold.py --case examples/chart_case.json --out /tmp/chart-work/graph.json --reviewed
python3 run.py --case examples/chart_case.json --graph /tmp/chart-work/graph.json --out /tmp/chart-reviewed --reviewed
python3 check_pack.py .
```

`examples/` 全部明确标为虚构示例，不是正式测评结果。包检查覆盖 frontmatter、60 行限制、文件数量/大小、扩展名白名单、UTF-8、LF、软链与 GitHub URL；它不替代来源审核和实图检查。

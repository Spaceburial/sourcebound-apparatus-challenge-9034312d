# 最小调用示例（全部为虚构）

`apparatus_case.json` 与 `apparatus_graph.json` 只用于说明接口。其中部件、物料、步骤、阶段和数值（若有）均为合成内容，不是正式案例、实验数据或预制答案。

从 Skill 根目录运行第一遍保守草稿：

```bash
python3 run.py --case examples/apparatus_case.json --out /tmp/sourcebound-apparatus-draft
```

该示例的方法文字明确给出 5 个部件、5 条连接（含回流与排废）、3 个步骤和 2 个阶段。第一遍图稿仍保持 `incomplete`，因为自动抽取不能替代原生 Agent 的科学审核。

审核后运行：

```bash
python3 run.py --case examples/apparatus_case.json \
  --graph examples/apparatus_graph.json --out /tmp/sourcebound-apparatus-reviewed --reviewed
```

示意输出包括：

- `figure.svg`、`figure.pdf`、`figure.png`；
- `parts.json`、`pipes.json`、`steps.json`、`stages.json`；
- `graph.json`、`graph.draft.json`、`data_map.json`、`evidence.json`；
- `render_info.json`、`verification.json`、`export_report.json`、`change_log.json`；
- `probe.json` 与镜像所有示例 contract 字段的 `result.json`。

`chart_case.json` 是另一组虚构 CSV 数据，可演示完整图表 scaffold 与逐单元格映射：

```bash
python3 chart_scaffold.py --case examples/chart_case.json --out /tmp/sourcebound-chart-work/graph.json --reviewed
python3 run.py --case examples/chart_case.json --graph /tmp/sourcebound-chart-work/graph.json \
  --out /tmp/sourcebound-chart-reviewed --reviewed
```

正常本地环境中，审核示例应完成真实 PDF 和 200 dpi PNG 导出。若导出器或字体不可用，应读取实际降级记录；不得把进程退出或文件扩展名当作科学完成证据。修改示例时必须同步更新原始材料和审核 graph，再完整重跑。

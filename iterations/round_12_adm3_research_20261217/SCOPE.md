# Scope / 范围说明

## 收录内容

本目录只包含公开安全的 ADM3 研究文档与两个聚合表：

- `README.md`：中文为主、附英文要点的研究说明，覆盖 ADM3 官方可得性、局部样本、ADM2/统计区区分、方法与限制。
- `coverage_summary.csv`：250 个实体按互斥状态码的聚合计数（12 列，10 行状态），不含逐实体明细，不含候选金额。
- `boundary_change_flags.csv`：40 条行政区划变更事件标签（11 列），不含 GDP/GVA 数值、不含边界几何。

## 明确不包含

- 任何 GDP/GVA 候选数值表、原始下载、内部压缩包、内部绝对路径、凭据、受限再分发材料或未公开内部报告。
- 任何对仓库现有数据、清洗表、发布清单、历史提交、标签、发布、测试或 `LICENSE` 的修改。
- 任何从事件标记到地图边界的自动连接或几何数据；本目录不提供 shapefile/GeoPackage。

## 数据结构与口径

### coverage_summary.csv

保留上游覆盖矩阵快照的聚合计数列：状态码、中文状态标签、总数、联合国会员国/观察员/属地/项目实体计数、占 250 实体的百分比，以及证据等级 A–D 计数。去掉了示例 ISO3 列以保持纯聚合计数；状态码含义见 `README.md` 与上游状态码说明（10 类互斥状态：已核验 ADM3 局部样本、普查基准、映射待核、仅 ADM2、仅 NUTS3、仅模型、已查未发现、未确认、受阻、未查）。

### boundary_change_flags.csv

从 15 列简化标记表裁为 11 列：`entity_key`、`iso3`、`level`、`geo_name`、`geo_code`、`change_year`、`change_type`、`comparability_risk_flag`、`confidence`、`source_institution`、`source_url`。裁去的 `before_after`、`affected_years_note`、`source_locator`、`evidence_note` 属叙述性证据字段；保留字段不含金额，`source_url` 为官方来源链接。

层级口径：`level=0` 国家/经济体（含历史实体），`level=1` 一级行政区，`level=2` 简化地方单元桶（非跨国 ADM2 等价证明），`level=-1` 跨国统计分类/聚合口径。`comparability_risk_flag` 与 `confidence` 均为提示性等级，不是数据错误或因果断言。

## 使用与更新

- 覆盖与事件均为 2026-12-16/17 时点快照；“未查”“未确认”“受阻”“已查未发现”不能推断数据不存在。
- 事件表不是穷尽清单，也不是边界几何；跨年拼接、汇总、制图前须回到官方来源核对。
- 更新时重新汇总上游核查结果并人工复核公开安全边界；不要自动覆盖仓库正式数据、发布清单或既有历史。

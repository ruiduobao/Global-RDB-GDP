# Global-RDB-GDP

[English](README.md)

Global-RDB-GDP 是有来源记录的国家及次国家 GDP 与增加值（GVA）数据目录，附部分可复现代码。仓库现已公开。当前数据版本为 **v0.2.0**，**v0.1.0 已被取代**并仅作为历史发布留存。参考清单记录 **16 张按来源清洗的主表**（这一目录只是内部参考目录，不是下载清单），并单列巴西、哥伦比亚市级候选、印度尼西亚 PURR 区县候选（v0.2.0 包含修正后的 v2 固定边界表）、美国 BEA 州/县 GDP 候选与肯尼亚 KNBS 县级 GCP 候选扩展。它不是一套统一协调的全球估计，**尚未格网化**，不覆盖全部辖区、年份或行业，也没有独立网站。

## 获取与授权状态

**能否下载只由 [metadata/distribution.csv](metadata/distribution.csv) 中实际列出的附件行及其对应的 GitHub Release 决定。** 16 表目录和[覆盖表](metadata/coverage.csv)不是可下载性清单：其中的记录或 `true` 标志只表示来源覆盖，不代表提供下载。[发布政策](metadata/release_policy.csv)单独记录权利决定（`allow` 或 `hold`），`hold` 项不可下载。使用前请核对清单中的实际行、版本、附件名和校验值。

[实际清单](metadata/distribution.csv)、[成员清单](metadata/members.csv)和[发布政策](metadata/release_policy.csv)记录 v0.2.0 当前已打包资产、原始 ZIP 成员、权利决定和暂扣项：**33 个附件（26 个直发资产 + 7 个原始 ZIP，共 29 个原始成员）、55 行发布映射**，政策 99 项（55 项 `allow`、44 项 `hold`）。16 表目录和[覆盖表](metadata/coverage.csv)仍只是内部参考目录，不是下载清单。可取得内容区分原始文件、格式转换副本（例如 GSM 经济工作表 XLSX→CSV）、选行子集（单独审核的 77 行 ADB-only 估计子集，并非完整 KIDB）以及清洗/派生表；这些类型不可互换，每个资产均在清单中逐项列明。市级数据的许可仅涉及单独的 DIVIPOLA 地理代码参考，不包含 DANE 市级 GVA 表。v0.2.0 新增修正后的 PURR v2 固定边界表、美国 BEA CAGDP1 现价与 2017 链式不变价表和肯尼亚 KNBS 县级 GCP 表；BEA 与肯尼亚仍属独立扩展候选，不在 16 张主目录表内。内部 CUW/NCL `national_gaps` 表因许可未清不发布。后续清单可能增补或变更资产，始终以实际行判断可下载性。DOSE/GSM 和 Kummu 的共享资产是去除受限字段的精简派生导出，并非内部完整清洗表。详见[来源与发布边界](docs/sources.md)、[DATA_LICENSES.md](DATA_LICENSES.md)和[下载说明](docs/downloads.md)。

本仓库代码目前不额外授予许可。各来源的权利和署名要求见 [DATA_LICENSES.md](DATA_LICENSES.md)、[来源与引用](docs/sources.md) 和 [metadata/sources.csv](metadata/sources.csv)。链接可访问不等于授权证据；数据可公开获取，也不等于允许再分发。

## 建议阅读

- [方法与口径](docs/methods.md)：状态、GDP/GVA、零值与缺失、预测、地理层级、来源重叠及 NZL 58→44 别名示例。
- [来源与引用](docs/sources.md)：逐来源引用格式、官方地址、DOI 或产品编号、版本、证据、权利及文件级与来源级边界。
- [字段字典](docs/field-dictionary.md)：清洗字段、元数据字段和发布清单语义。
- [机器可读表映射](metadata/tables.csv)、[实测覆盖](metadata/coverage.csv)、[来源登记表](metadata/sources.csv)、[发布政策](metadata/release_policy.csv)、[实际发布清单](metadata/distribution.csv)、[成员清单](metadata/members.csv)和[上下游关系](metadata/upstream_edges.csv)。
- [下载与校验](docs/downloads.md)、[独立元数据/数据/发布复测](docs/verification.md)和[维护说明](docs/maintenance.md)。
- [复现说明](docs/reproduce.md)（部分覆盖：六张清洗主表）、[从原始档案重建四张分发表](docs/from-archives.md)、[国家年度宽表](docs/country-tables.md)、[覆盖标志导出](docs/coverage-export.md)、[ADB-only KIDB 子集校验](docs/adb-subset.md)、[印尼 PURR 转换工具](docs/indonesia.md)、[印尼 PURR/BPS 引用](docs/indonesia-sources.md)、[整合流水线](docs/integration.md)、[补充来源清洗模块](docs/additional-sources.md)、[迭代采集解析器](docs/iterations.md)和[维护工具](docs/maintenance-tools.md)。这些组件不能合并理解为完整的一键重建。

## ADM3 可得性说明（2026-12-17）

[纯文档研究快照](iterations/round_12_adm3_research_20261217/README.md) 记录第三级行政区（ADM3）GDP/GVA 的公开安全可得性结论：全球不存在官方 ADM3 面板，已核验的严格 ADM3（或等效）数值仅限局部样本（中国县域、菲律宾 Pateros 与西班牙部分市镇样本）；并区分 ADM2 序列、统计区域（NUTS3/TL3）与行政 ADM3，附聚合计数和行政区划变更风险提示表（不含数值、几何或原始下载）。另见[范围说明](iterations/round_12_adm3_research_20261217/SCOPE.md)。

## 主线快照说明（2026-12-17）

[纯文档快照说明](iterations/round_12_mainline_20261217/README.md) 记录一次已归档内部主线快照（`Global_GDP_1992_2026_mainline_v1_20261217`）的独立复算聚合计数与状态边界，基线覆盖计数见 [coverage_counts.csv](iterations/round_12_mainline_20261217/coverage_counts.csv)，缺口与证据强度见快照说明：**7,805 行国家键网格**（223 实体键 × 35 年，1992–2026；只是网格不是可用性，2026 为预测年）；**1992–2025 分母 7,582 个实体年（非分项口径 7,514 = 221×34）**，其中**任意币种有最终金额 7,346 行、USD 字段非空（含派生）7,345 行**（这是已封存 v1 的字段非空统计，不是原生美元观测数：原生 USD 证据 7,333、派生候选 10、既有 USD 合格候选 2；旧 `gdp_usable_usd` 标志为 7,335，是 USD 可用标志，不得写成任意币种覆盖）；**同源现价三产表 7,064 行** = 7,049 原有 + 15 个新增实体年（TWN 1992–1999 共 8、2025 年 7 个；后者经回读确认为完整日历年、现价、A/I/S 三类互斥），故 2025 三产组为 **161 + 7 = 168**（占 **221 非分项网格**的 168/221，缺 53；封存 v1 三产缺口共 450 个，缺口不表示该数据不会发布）；2025 状态只作定性表述——**部分为初步、状态未声明或后续可修订**，不公布逐实体状态分桶计数；中国按层级作为独立附录存放，2025 地级模型值单独成列并保留官方层级与边界风险；**19 条次国家记录是跨源重叠审计，不是覆盖**。这些计数是内部构建的时点快照，不表示所有日历年已解决、也不表示数值已终核：缺口、发布状态、估算与来源差异仍然存在，USD 合格值与 FX 派生 USD 与源币金额并存，推荐份额一律使用同源 GDP 分母。本仓库不再分发该快照；本分支不加入金额、代码或内部材料，所链接的公开复现/校验入口仅服务本仓库公开产品。

## 重要使用限制

覆盖审计使用 223 个基础统计实体，包含地区、属地等经济体，不是 223 个主权国家。审计窗口为 1992–2026 年，但每张表的实际年份不同。`level=-1` 表示未确证层级或统计/特殊地理单元，不应当作行政层级。GDP、GVA、人均和每就业者指标含义不同；目录中的 2026 年记录是预测，不是统计实绩。同一实体年可能同时有多个来源和多种价格口径：**严禁跨来源、跨价格、跨单位、跨层级或跨行业直接加总或平均**。正式 QA 标记 36,839 条零值复核行（GDP 479 条，GVA 36,360 条）；零值不等于缺失，也不自动等于可用的报告金额。

请引用各数据提供者和实际使用的版本。引用与依据见[来源与引用](docs/sources.md)；本仓库未声明数据 DOI。

# ADM3 次国家级 GDP 可得性研究快照（2026-12-17）

本目录是公开、只读汇总的研究记录：说明截至 2026-12 中旬，全球国家/属地第三级行政区（ADM3，或项目中的局部等效率单位）官方 GDP/GVA 数据的实际可得性。它只收录聚合计数、状态分类和行政区划变更事件标签，**不包含任何 GDP/GVA 候选数值、原始下载、限制再分发材料或内部工作路径**；不修改仓库现有数据、发布清单、测试或许可。

## English key points

- **No global official ADM3 GDP panel exists.** Official ADM3-level GDP/GVA is not available as a harmonised, annual, globally comparable panel.
- Only **local samples** are verified for strict ADM3 (or ADM3-equivalent) GDP/GVA: **China county-level samples** (non-contiguous provinces and years, not a national panel), **Pateros, Philippines** (single municipality, ADM3-equivalent, 2018–2025), and **partial Spanish municipio samples** (Catalonia, Galicia and the Basque Country, partial years). A separate verified benchmark is a census benchmark for one territory, not annual GDP.
- Most official subnational series are **ADM2** (e.g. German Kreis, US county-equivalent, Brazilian município) or **statistical areas** (Eurostat NUTS3, OECD TL3); statistical areas are not automatically administrative ADM3. GVA at basic prices, census output and modelled/downscaled estimates are not market-price GDP.
- Counts are a point-in-time snapshot, not proof that a jurisdiction has no data. `checked_no_publication`, `unverified`, `blocked` and `not_checked` are distinct. Administrative boundary changes are supplied as **risk flags only**, not as geometry or causal claims.

## 数据范围与快照

本记录汇总 Wave3 阶段（快照时间 2026-12-16T18:31Z 附近）对 250 个联合国 M49 国家和地区/项目统计实体的 ADM3 可得性核查，以及 40 条行政区划变更提示。分母包括 193 个联合国会员国、观察员实体、主要属地及项目单列实体；名称与归属仅用于统计，不表达政治或边界立场。

本目录包含三个公开安全文件：

- [`coverage_summary.csv`](coverage_summary.csv)：按最终状态码聚合的计数表（250 个实体、10 类互斥状态及证据等级计数，仅聚合计数）。
- [`boundary_change_flags.csv`](boundary_change_flags.csv)：40 条简化事件标记，仅保留事件标签、层级/年份、可比性风险、置信度、来源机构与官方来源 URL；**不含边界几何，不含任何 GDP/GVA 数值**。
- [`SCOPE.md`](SCOPE.md)：收录范围、剔除内容和复现/更新边界说明。

## 核心结论

### 1. 没有全球官方 ADM3 面板

截至本次快照，全球层面**不存在**官方、口径统一、逐年连续、覆盖所有国家的 ADM3 级 GDP 面板。所谓全球 ADM3 产品主要是模型降尺度、栅格化或研究汇编；这些不能标注为官方统计实绩，也不能回填正式主表。官方性较强的区域账户产品只有 Eurostat NUTS3 与 OECD TL2/TL3 等统计区域序列，覆盖范围有限，且 NUTS3/TL3 是统计/区域分类，不自动等同行政第三级。

### 2. 仅有局部 ADM3 核验样本

在 250 个实体中，状态为“已核验 ADM3 局部样本”的仅 3 个实体（占 1.2%）：

- **中国（CHN）县域样本**：县级 GDP 与三次产业样本已核验，覆盖若干省级单元的抽样县/县级市/旗，年份不连续，且东部样本未纳入市辖区；存在市辖区、特殊行政分支、价格基准和统计用区划代码变更等口径问题。**这是局部抽样候选，不是全国连续面板，也不等同于全部县级行政区。**
- **菲律宾（PHL）Pateros**：2018–2025 年单一市镇 GDP 及多数行业 GVA 已由 PSA OpenSTAT 原件核验；按 PSGC 为第三级（ADM3 等效），但 NCR 无省级父级，严格嵌套层级仍需确认，仅覆盖一个市镇。
- **西班牙（ESP）局部市镇样本**：仅加泰罗尼亚、加利西亚和巴斯克地区的部分 `municipio` 样本（年份因地区而异，非全国面板）；INE 省级序列属 ADM2。

另有 1 个实体为“已核验 ADM3 普查基准”，其数值为普查型、非 GDP、非年度，不能当作年度 GDP 序列。还有 3 个实体（比利时、英国、拉脱维亚）有官方亚国家序列，但严格 ADM3 行政层级/边界映射仍待核。

### 3. 绝大多数是 ADM2、统计区或未发现发布

| 状态类别 | 实体数 | 含义 |
|---|---:|---|
| 已核验 ADM3 局部样本 | 3 | CHN、ESP、PHL；均为局部样本，非全国面板 |
| 已核验 ADM3 普查基准 | 1 | 普查基准、非 GDP、非年度 |
| 亚国家序列已核验、严格 ADM3 映射待核 | 3 | 比利时、英国、拉脱维亚 |
| 仅 ADM2 官方序列 | 12 | 德国 Kreis、美国 county-equivalent、巴西 município 等 |
| 仅 NUTS3 统计区域序列 | 29 | Eurostat NUTS3 等；不自动等同行政 ADM3 |
| 仅模型/非官方估计 | 4 | 降尺度/研究性估计，无官方 ADM3 发布 |
| 已查未发现 ADM3 GDP/GVA 发布 | 106 | “未发现”不等于绝对不存在 |
| 已查但未确认（证据不足） | 40 | 线索待核或仅网页级核查 |
| 访问受阻/原件未取得 | 15 | 403、平台或网络限制等；不能写成无发布 |
| 未查 | 37 | 无归属核查结论，不能推断无数据 |

**ADM2 与 ADM3 的区别**：德国 Kreis、美国县/县级等效单位、巴西 município 等在常见行政层级中通常为第二级或项目地方单元桶；日本的市町村、韩国市/郡等亦为常见第二级地方自治体或项目等效率口径，均不能自动标成严格 ADM3。**统计区与行政区区别**：NUTS3/LAU/TL3 是统计地理分类，可能跨行政边界或按统计目的重划，不能与行政 ADM3 混用。**指标区别**：现价基本价 GVA、普查生产额、模型估计与市场价格 GDP 不可互换，跨来源/层级/价格/单位/行业不得直接相加或平均。

### 4. 行政区划变更提示

[`boundary_change_flags.csv`](boundary_change_flags.csv) 汇总 40 条事件提示（15 条国家/经济体层、15 条 ADM1、4 条简化地方层、6 条跨国统计分类层），置信度 high 36 / medium 3 / low 1，可比性风险 high 20 / medium 19 / low 1。事件包括国家分裂/独立/合并、新省/新州/新县/新市镇、统计分类版本变化、异名归一与非边界类说明等。

使用限制：该表**不是穷尽清单**，没有标记不代表没有区划变化；每条记录只是**跨年拼接、汇总或制图前的风险提示**，不证明数据错误或缺失，也不构成因果结论。该表**不提供边界几何**（无坐标、无 shapefile/GeoPackage），制图前须结合官方地图或官方边界文件核对；事件年份可能是法律通过日、生效日或数据断点年之一。

## 方法与限制

- **汇总方式**：只读汇总既有核查登记与状态分类表，不生成、不插值、不分配任何 GDP/GVA 数值。覆盖表按互斥状态码汇总为计数；事件表从原始 15 列简化标记中裁去叙述性证据字段，仅保留事件标签、层级、年份、风险/置信度、来源机构和官方 URL。
- **证据分层**：证据等级 A/B/C/D 为综合判断的简化标记，不等于对每条 URL 的独立认证；URL 存在不代表该层级数据存在。`not_checked`、`unverified`、`blocked`、`checked_no_publication` 必须区分，“未发现”不是绝对无数据。
- **时点限制**：本记录是 2026-12-16 至 2026-12-17 的快照，核查为规则化筛查与有限复核，未对全部国家重新独立核查行政定义、边界年份和许可；后续更新可能改变分类。
- **许可与再分发**：本记录不授予任何源数据再分发权利，也不包含候选金额或原始文件；引用官方数据时须遵守各来源条款并核对实际发布清单。
- **公开安全边界**：本目录不复制候选金额表、原始下载、内部压缩包、本地绝对路径、凭据或未公开内部报告，不修改历史、标签、发布或 `LICENSE`。

## 复现与更新

本记录为静态文档快照。更新时应先重新审阅上游核查结论、重新汇总计数与事件标签，再人工复核公开安全边界；不要运行自动脚本直接覆盖正式数据或发布清单。仓库验证命令见 [`docs/verification.md`](../../docs/verification.md)。

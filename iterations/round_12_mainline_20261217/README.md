# 内部主线快照聚合覆盖说明（2026-12-17）

本目录是公开、只读的文档快照：说明 2026-12-17 归档的内部主线数据快照（release id `Global_GDP_1992_2026_mainline_v1_20261217`）的聚合覆盖计数、口径边界与方法要点。它只收录**聚合计数与状态分类**，**不包含任何金额或币种数值、原始下载、内部压缩包、内部工作路径、哈希、待核许可材料或凭据**；不修改仓库现有数据、发布清单、测试或许可，也不构成该快照的再分发。第 1 至第 5 节与 [`coverage_counts.csv`](coverage_counts.csv) 对应封存快照。第 6 节记录内部视图。

## English key points

- **Point-in-time snapshot of an internal build.** Except for the final section, every number below counts rows in the archived 2026-12-17 mainline snapshot. They do **not** mean that all calendar years are solved, that gaps are closed, or that values are confirmed final. Publication status, estimates and source differences remain.
- **National panel is a key grid, not "everything available".** 7,805 rows = 223 entity keys × 35 years (1992–2026), one row per `entity_key`+`year`, no duplicate keys. **2026 is a forecast year**, not observed annual GDP.
- **1992–2025 denominators.** 7,582 entity-year rows (223×34); the non-component grid is **7,514 = 221×34** (two UNSD component accounting scopes excluded). A final GDP amount in some currency is present on **7,346** rows; the **USD field `gdp_final_value_usd` is non-null on 7,345 rows (including derived values)** — the single difference is one 2025 row that carries only a source-currency amount. Composition of the 7,345: **7,333 on native-USD evidence, 10 derived candidates and 2 pre-existing USD-qualified candidates** (no further grouping of the 10 is asserted here: their v1 basis labels were not independently confirmed); a non-null USD field is therefore **not** a verified native USD observation and must not be read as one. The older `gdp_usable_usd` flag counts 7,335 for the same window and is a USD-usable flag — it must **not** be quoted as any-currency coverage. The 193-UN-member subset is 6,562 keys, with 6,544 any-currency rows and 6,543 non-null USD-field rows; 2025 has 209 rows with an amount and 208 with a non-null USD field.
- **Sector panel: 7,064 rows = 7,049 base + 15 newly added entity-years** (8 for TWN 1992–1999, plus 7 entities in 2025: BLZ, BMU, COK, PNG, TJK, TLS, TTO). Every row is a same-source, current-price A/I/S triplet with its same-source GDP denominator; no 2026 rows. Independent re-read confirms the seven 2025 additions are **complete calendar years (annual precision), current prices, and three mutually exclusive A/I/S categories** — three ledger cells per entity-year, sectors {A, I, S}.
- **2025 three-sector groups: 161 base + 7 new = 168**, out of the **221-entity non-component grid** (53 of 221 keys missing in 2025) — 2025 three-sector coverage is partial by construction. 2025 status is described only in general terms: **some entries are preliminary, finality-unstated or subject to later revision**; per-entity 2025 status-bucket counts are not published (labels recorded in the archived snapshot need correction).
- **Sealed-v1 sector gaps and evidence strength.** On the 221×34 = 7,514 non-component grid, the sealed-v1 sector table has 7,064 complete same-source current-price A/I/S keys, leaving **450** historical gap keys (including **53** in 2025). Of the 450, **54** have per-key/per-year original-table verification or a per-key exclusion basis, and **396** rest on group-level evidence only (no per-key or whole-year conclusion follows from that evidence). Within the original classification of 341 keys recorded as not yielding a same-definition value in the checked materials, **75** are not found as of the snapshot and **15** are pending check/update (**90** in total); the remaining keys' evidence likewise does not constitute per-key or per-year original-table verification. The "not found as of the snapshot" and "pending check/update" states describe the checking time point only; they do not establish that the data does not exist or will not be published later. These 450 gap keys and the **72** existing rows in `coverage_counts.csv` both correspond to the same sealed-v1 point-in-time snapshot.
- **Subnational: 19 unique curated records are a cross-source overlap audit** (14 exact duplicates + 5 rounding overlaps), not national or global coverage.
- **China RDB-GDP is a separate, tiered appendix**: national/province/prefecture/county layers are kept apart, 2025 prefecture model values are stored in their own columns (main columns empty), and official level and boundary-comparability risks are retained rather than smoothed away.
- **Method.** USD-qualified or FX-derived USD values coexist with source-currency amounts (never overwritten into one column); recommended sector shares use **same-source GDP denominators**. Every USD count here is a **sealed-v1 field-non-null statistic**, not a native USD observation count; rows carrying a currency conversion or an unverified period (the USD audit flags two 2025 derived rows for isolation) are excluded from default comparisons, and unpacked corrections are not announced as published. Where a scenario or basis choice is explained it appears only in this method note: for any entity-year key the priority/published statistic governs and no specific adopted value is committed. Macro risks are stated at the level of statistical concepts only (vintage and revisions, price basis, finality status, source-switch breaks, boundary/statistical-geography changes); no individual pending values are published here.
- **Sector shares and cross-source comparisons.** All 7,064 sets of sector shares in the 2026-12-17 snapshot were verified against their same-source GDP denominators. The legacy diagnostics subtract amounts in different currencies for 38 entity-years. Exclude those differences and relative differences from comparisons. The USD denominator field is blank for 40 rows, including 37 of the 38 affected entity-years. The other three differences use values in the same currency. Interpret them in that currency after checking the price period, valuation, statistical period, source and release status.

## 1. 这是什么、不是什么

- **是**：对一次已归档内部主线快照的聚合复算记录。全部计数由本仓库文档作者对快照发布数据独立重算（行数、唯一键、状态列计数），与快照自带校验结果一致；复算方式逐行写在 [`coverage_counts.csv`](coverage_counts.csv) 的 `basis` 列，可逐项复核。
- **不是**：不是数据发布、不是下载清单、不是覆盖承诺。快照本身为内部研究发布，不附 LICENSE，不授权再分发；本仓库也不因本文档获得任何源数据权利。本目录**不新增代码**：内部代码清单（含本地路径的条目）不复制进公开分支；本分支也不包含、不引用任何内部构建脚本。
- **与本仓库公开复现入口的关系**：仓库已有的[复现说明](../../docs/reproduce.md)、[独立校验说明](../../docs/verification.md)、[`metadata/verify_sources.py`](../../metadata/verify_sources.py) 与 [`tools/download.py`](../../tools/download.py) 服务的是**本仓库公开产品**（16 表参考目录与 v0.2.0 可下载附件）。它们既不能、也不用于重建上述内部主线快照；本分支不声称 GitHub 上的公开仓库可以重建该内部包。
- **计数的时效性**：所有计数对应 2026-12-17 归档批次，是时点快照；后续修复、补充来源或口径变更会改变计数。引用时必须连同"快照收录"状态一起引用，不得表述为"已解决全部日历年"或"已全部终核"。

## 2. 覆盖计数（聚合计数，无金额）

表中的基线覆盖计数见 [`coverage_counts.csv`](coverage_counts.csv)（英文列名，`basis` 列给出重算口径）；封存 v1 三产缺口与证据强度见下文“封存 v1 三产缺口底表”。核心数字：

### National（国家/地区面板，corrected v2）

| 计数 | 值 | 分母/口径 |
|---|---:|---|
| 面板行数 | 7,805 | 223 实体键 × 35 年（1992–2026），主键唯一，0 重复 |
| 列数 | 231 | 原始 162 列逐值保留 + 69 修正/标志列 |
| 实体构成 | 223 | 193 联合国会员国、24 属地/依赖经济体、3 观察员或非会员经济体、2 统计分项口径、1 领土合计 |
| 1992–2025 实体年 | 7,582 | 223 × 34 |
| 非分项网格 | **7,514** | **221 × 34**（排除 2 个 UNSD 分项统计口径，该 2 键无国家合计金额） |
| 有最终金额（任意币种） | **7,346** | 占 7,582；220/223 实体在窗口内至少有一年 |
| USD 字段非空（含派生） | **7,345** | 占 7,582；与上一行差 1（该行为 2025 年仅存源币金额，USD 字段为空） |
| └ 构成 | 7,333 原生 USD 证据 / **10** 派生候选 / **2** 既有 USD 合格候选 | **USD 字段非空 ≠ 原生美元观测**；对这 10 行不再分组或断言其换算依据（其 v1 基础标签未经独立确认）；派生或候选合格值不得当作已核证原生 USD 使用 |
| 193 会员国子集（1992–2025） | 6,562 键；任意币种 6,544；USD 字段非空 6,543 | 193 × 34 |
| 2025 年 USD 字段非空（含派生） | 208 / 223 | 对应 209 行有任意币种金额 |
| 源币非 USD 的最终金额行 | 13（全部 2025）；1992–2026 合计 16 | 混币行不得跨币种直接排序或加总 |
| 层级分布（1992–2025） | strict 7,326 / estimate 16 / preliminary 4 / 无金额 236 | 合计 7,582 |
| 2025 年有金额行 | 209 / 223 | 其中 186 行带 `finality_unstated_flag`（2025 换源断点），不应当作已确认终值 |
| 2026 年行 | 223 | **预测年**，不是统计实绩 |

> **口径警示**：`gdp_usable_usd`（1992–2025 为 7,335）是"USD 可用"旧标志，不是任意币种覆盖；任意币种覆盖为 7,346，USD 字段非空（含派生）为 7,345。三者不可混用，也不可把 7,335/7,514 写成任意币种覆盖；USD 字段非空也不等于该行是原生美元观测。

**实体分类与分母（已核对）**：223 = 193 联合国会员国 + 24 属地/依赖经济体 + 3 观察员或非会员经济体（PSE、TWN、XKX）+ 1 领土合计（**CHI**，Channel Islands，`entity_class=territorial_aggregate`）+ 2 统计分项（UN:835、UN:836，无国家合计金额，不计入 221）；**221 = 193 + 24 + 3 + 1**，193 子集即会员国标记。四类分母与分项计数以本轮 [`coverage_counts.csv`](coverage_counts.csv) 第 8–13 行为准；[docs/methods.md](../../docs/methods.md) 的 “Entity keys and coverage denominators” 只作为实体键与命名背景，不是本轮分母来源。

### Sector（三产面板，current price A/I/S）

| 计数 | 值 | 分母/口径 |
|---|---:|---|
| 行数 | **7,064**（90 列） | 213 实体，1992–2025，主键唯一，**无 2026 行** |
| 构成 | 7,049 原有 + **15 新增** | 7,021 面板基底 + 26 TWN 2000–2025 + 2 OECD 2025；新增 = TWN 1992–1999（8 个实体年）+ 2025 年 7 个实体 |
| 新增 2025 实体 | 7 | BLZ、BMU、COK、PNG、TJK、TLS、TTO |
| 2025 年三产组 | **168 = 161 + 7** | 占 **221 非分项网格**的 168/221（缺 **53**）；2025 三产覆盖按构造即不完整 |
| 2025 状态 | **部分为初步、状态未声明或后续可修订** | 收录计数 168 不变；不再公布快照下单列的 2025 状态分桶计数（原 v1 标签已发现待订正，见下） |
| 价格基准 | 全部 `current_prices`（1 个取值） | 不混入不变价 |
| USD 标准化可用 | 7,024 / 7,064 | 其余 **40 行仅存源币 = 26 行基底 TWN（2000–2025）+ 8 行新增 TWN（1992–1999）+ 6 行新增 2025（BLZ/BMU/COK/PNG/TJK/TTO，TLS 为 USD）**，不做任意汇率换算 |
| 份额推荐表 | 7,064 行，主键唯一 | 分母统一为**同源 GDP**（same-source GDP），不跨源拼分母 |
| 新增证据台账 | 45 单元格 / 15 实体年 | 逐单元记录来源、状态、期间类型（均记为 calendar year）与证据校验结果 |

2025 年新增的 **7 个实体年**经独立回读确认为**完整日历年（annual 精度）、现价、A/I/S 三类互斥**（每个实体年恰好 3 个台账单元，期间 `calendar_year`），2025 收录 **168 组计数不变**；另 8 个 TWN 1992–1999 新增行按各自历史台账与 G1a 校验叙述，不并入本次 7 份复核。状态只作定性表述：**部分为初步、状态未声明或后续可修订**。已发现快照 v1 的逐实体标签需要订正，故不再公布分状态桶计数，例如：**COK 2025 列没有 provisional 印戳**；**TLS 的 final 指该发布包的支出法修订版，生产法行业表的终值应据其本身元数据理解**。引用 2025 三产值时按"快照收录 + 上述定性状态"处理，不得据 v1 标签断定为已终核日历年值，也不得把估算值或财年口径当作日历年值。

**封存 v1 三产缺口底表（仅聚合计数）**

- **范围与口径**：在 1992–2025 非分项网格 **221 × 34 = 7,514** 个实体年键上，封存 v1 的同源现价三产表有 **7,064** 个完整 A/I/S 键，其余 **450** 个键为该底表的历史缺口（其中 **2025 年 53** 个；2025 已收录 168 组，占 221 非分项网格的 168/221）。缺口仅指封存 v1 底表的收录范围，不能据此推断该年无数据或以后不会发布。
- **证据强度**：450 个缺口中，**54** 个有逐键或逐年原件核验，或有逐键排除依据；其余 **396** 个仅有组级证据（组级可行性/覆盖信息），不据此推定逐键或整年结论。
- **原分类 341 的时点说明**：按原分类计为 341 个“已查资料中未取得同口径值”的键中，**75** 个属截至快照暂未找到、**15** 个属待查/待更新（合计 **90** 个）；其余键的现有证据同样不等于逐键或逐年原件已核验。“暂未找到/待查”只描述截至快照的检索时点，不能据此推断该数据不存在或以后不会发布。
- **锚定封存 v1**：上述 450 键缺口计数与 [`coverage_counts.csv`](coverage_counts.csv) 中既有的 **72 行**公开覆盖计数均对应同一封存 v1 时点快照；既有 72 行保持其基线口径。

### China（中国 RDB-GDP，独立分层附录）

| 计数 | 值 |
|---|---:|
| 全国 / 省 / 地级 | 35（1992–2026） / 1,054 / 11,594 |
| 县级 full / 大陆实有 | 74,160 / 73,900 |
| HMT 三层（三值对应三张表，不可互换或相加） | 国家桥接层 **105** 行（1992–2026 年鉴桥接）；HMT 次国家 **2,193** 行（1949–1999）；HMT 次国家 **1,118** 行（2000–2025） |
| 行政代码 crosswalk / 边界事件 / 部门完整性 / 整合列 | 3,242 / 37 / 478 / 43 |
| 地级 2025 | 342 行，名义与不变价**主值列全空**；模型值单独存于 `*_modeled_2025`（341 行有值） |
| 县级 1992–1999 | 仅 8 行（无完整县级面板）；2000–2025 为 73,892 行 |
| 县级 2025 | 2,842 行全部为 `panel_2025_growth_extrapolated`（增长率外推，非观测） |

中国模块按层级作为**独立附录**存放，不替换全球面板中的中国主序列；官方行政层级与边界可比性风险原样保留，港澳台作为独立经济体不并入大陆合计，2019–2024 省级目标值处于隔离状态。

### Subnational（次国家）

- 跨源重复审计 19 行 = **14 条精确重复**（2023 年西班牙三个市镇）+ **5 条舍入先验重叠**（2022 年日本市町村）；去重后 curated 层 **19 条唯一记录**。
- 这 19 条是**重叠审计结果，不是全国覆盖，也不是全球 ADM3 面板**；与 ADM3 可得性研究快照（[`../round_12_adm3_research_20261217/`](../round_12_adm3_research_20261217/README.md)）的结论一致。

## 3. 方法要点与宏观风险（仅统计概念）

- **币种与折算**：USD 合格值（USD-qualified）与经证据 FX 派生的 USD 值并列存放在独立列，源币原值始终保留；不把本币金额写入 USD 列，不做任意汇率换算，不跨币种直接排序或加总。本文所有 USD 计数（7,345 / 7,333 / 10 / 2 等）只应读作**已封存 v1 的字段非空统计**，不是原生美元观测数；美元审计另发现 **2 条 2025 派生值的币制或期间仍需隔离**，因此**凡带币制转换或期间未核的行，应排除在默认比较之外**。情景或口径选择只在本方法节说明：**同一实体年键以优先发布统计为准，不承诺具体采用数**。未打包的修正不预报为已发布，后续出现精确更正版时再更新本快照。
- **份额分母**：推荐三产份额一律使用**同源 GDP 分母**；份额之和可以不等于 1（残差含产品税净额与统计差异），保留原值并加标志，不静默归一化或缩放。
- **份额复算与跨源比较** 封存 v1 的 7,064 组产业份额均已按同源 GDP 分母复算。旧诊断对 38 个实体年直接相减不同币种的金额。比较时应排除这 38 个键的差值与相对差值。40 行的美元分母为空，其中 37 行属于上述 38 个键。其余 3 行的分母和国家 GDP 参考值采用同一币种，可在核对价格时期、估值层次、统计期间、来源与发布状态后按本币解释。
- **状态分层**：reported / compiled / estimate / preliminary / provisional / tentative / forecast / modeled 互不等价；零值不等于缺失；财年或非日历口径不得当作日历年。
- **宏观风险（仅到统计概念层面）**：跨源口径与 vintage 差异、修订与换源断点、价格时期（现价或不变价）和估值方式（基本价或市场价）的差异、终值状态未声明、行政边界与统计地理变更导致的跨年可比性问题。个别实体年的待核数值不在本文档公布。
- **官方来源**：请引用原始数据提供者与其实际使用版本；各来源的官方主页与引用格式集中见 [`docs/sources.md`](../../docs/sources.md)（例如 UNSD、World Bank、IMF、OECD、Eurostat 及各国统计机构的公开主页）。链接可访问不等于授权证据。

## 4. 明确不包含

- 任何 GDP/GVA 金额、币种数值、逐行数据、原始下载、内部压缩包、内部绝对路径、哈希、待核许可材料、凭据或未公开内部报告。
- 任何代码（含内部代码清单条目）、测试、发布清单、标签、历史提交或许可变更。
- 任何"覆盖已完整""全部终值""全部日历年已解决"的断言。

## 5. 复核方式

`coverage_counts.csv` 每行给出 `value`、`denominator` 与 `basis`（重算所用的列与筛选条件）。复核方式：对同一份已归档快照数据，按 `basis` 重新计数并比对 `value`；结果与快照自带校验记录一致。本节的缺口与证据强度计数均对应封存 v1 时点快照：450 = 221×34 − 7,064，2025 缺 53 = 221 − 168；`coverage_counts.csv` 既有 72 行沿用 v1 基线口径。本目录为静态文档快照，更新时应重新汇总计数、人工复核公开安全边界，不得用自动脚本覆盖仓库正式数据或发布清单。

仓库自身的公开校验与复现入口（[`docs/verification.md`](../../docs/verification.md)、[`docs/reproduce.md`](../../docs/reproduce.md)、[`metadata/verify_sources.py`](../../metadata/verify_sources.py)、[`tools/download.py`](../../tools/download.py)）只覆盖本仓库公开产品，不覆盖、也不能重建本快照；本分支不新增代码。

## 6. 2026-12-18 内部只读视图聚合数

2026 年 12 月 18 日的内部只读视图通过了全部 33 项校验。视图覆盖 1992–2025 年，纳入一组明确标为初步的年度三产数据后，共有 7,065 个唯一实体年。2025 年收录 221 个实体中的 169 个，其中联合国会员国收录 193 个中的 164 个。全时段缺口为 7,514 个实体年中的 449 个，2025 年缺口为 221 个实体中的 52 个。

### 2026-12-18 internal read-only view

The 2026-12-18 internal read-only view passed all 33 checks and covers 1992–2025. It incorporates one additional set of annual sector values published as preliminary, bringing coverage to 7,065 unique entity-years. In 2025 the view covers 169 of 221 entities, including 164 of 193 UN member states. There are 449 missing keys out of 7,514 across 1992–2025 and 52 out of 221 in 2025.

**内部份额查询**：该内部份额查询已将封存诊断中跨币种的绝对差值与相对差值置空，原有三产份额按同源分母读取。

### 后续核验补充 / Later verification supplement

**后续核验（较晚）**：第 6 节前段的 33 项校验保留为较早视图的原始检查句，封存 `coverage_counts.csv` 仍按其原口径保留；其后一次只读复核通过 35/35 项校验，聚合计数为非分项网格 7,065 / 7,514、2025 年 169 / 221（其中联合国会员国 164 / 193）、缺口 449 / 52。

**可比性标记**：Barcelona 的比对范围仅为这一个市镇，不外推至其他市镇；Hanau 自 2026-01-01 起依法成为独立县级市（kreisfreie Stadt），跨年比较按各发布版的统计地域处理。

**Later verification**: the 33 checks in the preceding section remain the earlier view's original check sentence, and the sealed `coverage_counts.csv` is kept under its original basis; a later read-only review passed 35/35 checks, with aggregate counts of 7,065 / 7,514 on the non-component grid, 169 / 221 in 2025 (including 164 / 193 UN member states) and gaps 449 / 52.

**Comparability markers**: the Barcelona comparison covers this single municipality only and is not extrapolated; Hanau has been a kreisfreie Stadt (district-free city) by law since 2026-01-01, and cross-year comparison follows the statistical territory of each release.

### 1992–2025 同源现价三产覆盖聚合 / Same-source current-price three-sector coverage, 1992–2025

1992–2025 年间，221 个实体（不含统计分项）共 7,514 个实体年，其中 7,072 个已有同源现价三产覆盖。2025 年覆盖 176 个实体，其中联合国会员国覆盖 171 个（分母 193 个）。1992–2025 年缺口 442 个，2025 年缺口 45 个。这 4 条记录按来源标注的统计年度计入，包含财政年度和截至 3 月的年度。本轮严格自然年覆盖新增 0 条。

For 1992–2025, 221 entities (excluding statistical components) give 7,514 entity-years, of which 7,072 have same-source current-price three-sector coverage. In 2025, 176 of 221 entities are covered, including 171 of 193 UN member states. There are 442 gaps across 1992–2025 and 45 in 2025. These 4 records are counted by the statistical year labeled by the source, including fiscal years and the year ending in March. This round adds 0 to strict calendar-year coverage.

### 次国家分区层聚合 / Subnational regional-layer aggregate

10 个默认区域分区含 365,885 条指标记录，其中 265,564 条有值，涉及西班牙、日本、菲律宾和德国。印尼分区含 4,134 条指标记录，须显式选用。上一版所含的阿斯图里亚斯原表现已接入同一查询入口。各来源的年份、指标和价格基准各有覆盖范围。

The 10 default regional partitions contain 365,885 indicator records for Spain, Japan, the Philippines, and Germany. Of these, 265,564 have values. The Indonesia partition adds 4,134 records when explicitly selected. The Asturias table from the previous version is available through the same query interface. Coverage by year, indicator, and price basis varies by source.

### 历史任意币种与来源年度三产覆盖聚合 / Historical any-currency and source-year three-sector coverage aggregate

历史任意币种 GDP（1992–2025）：7,582 个实体年（223 个实体 × 34 年）中覆盖 7,353 个（上一版 7,346）；本次新增 7 条为本币记录，不增加美元覆盖。至少覆盖 1 年的为 220 个经济体（其中联合国会员国 193 个），覆盖全部 34 年的为 206 个（其中联合国会员国 190 个）；更正后美元覆盖为 7,345 个。2025 年国家层覆盖 209 / 223（其中美元 208 个）。2026 年为预测记录（197 条，其中 194 条有美元值），单独分层，不作为实测值。来源年度三产（1992–2025，按各来源报告年度的现价）：221 个实体（不含统计分项）× 34 年 = 7,514 个实体年中完整覆盖 7,074 个，共 21,222 个三产值；至少覆盖 1 个来源年度的为 213 个经济体（其中联合国会员国 192 个），按全部 34 个来源年度计、覆盖满 34 年的为 178 个经济体（其中联合国会员国 171 个）；就 2025 年单年而言，覆盖 178 / 221（其中联合国会员国 171 / 193）。1992–2025 缺口 440 个，2025 年缺口 43 个。美元标准化完整三产覆盖为 7,026 个（非本次增量）。2025 年两个新增仅按来源报告年度计入，严格 1–12 月口径未验证。

区域与工具口径：工具的 `--list` 共 34 项，是数据的统一内部查询目录（19 项基础 + 5 + 4 + 6），各新增项为显式入口；原 10 个默认区域及其既有覆盖另保原口径。该目录不应称为 34 个默认分区，也不表示此工具已公开或可跨源汇总 ADM3。

Historical any-currency GDP (1992–2025): 7,353 of 7,582 entity-years (223 entities × 34 years) are covered (previous 7,346); the 7 additions this update are local-currency records and add no USD coverage. 220 economies (including 193 UN member states) cover at least one year, and 206 (including 190 UN member states) cover all 34 years; corrected USD coverage is 7,345. In 2025 the national layer covers 209 / 223 (including 208 with USD). 2026 is a forecast layer (197 records, of which 194 have USD values), kept separately and not treated as observed. Source-year three-sector coverage (1992–2025, current-price three-sector by each source's reported year): of 7,514 entity-years for 221 entities (excluding statistical components) × 34 years, 7,074 are complete, with 21,222 three-sector values; 213 economies (including 192 UN member states) cover at least one source year, and across all 34 source years 178 economies (including 171 UN member states) cover all 34; for 2025 alone, coverage is 178 / 221 (including 171 / 193 UN member states). There are 440 gaps across 1992–2025 and 43 in 2025. USD-standardized complete three-sector coverage is 7,026 (not part of this increment). The two 2025 additions are counted by source-reported year only; strict January–December coverage is unverified.

Regions and tool basis: the tool's `--list` has 34 entries forming the data's unified internal query catalog (19 base + 5 + 4 + 6), each addition being an explicit entry; the original 10 default regions and their existing coverage keep the original basis separately. These entries must not be described as 34 default partitions, and do not imply that the tool is public or that ADM3 can be aggregated across sources.

### 区域角色与分类可比性 / Regional roles and classification comparability

本轮新增接入 27 个可显式选择的区域角色，并非区域层总数；现有目录的 34 项已在上文另述。这些角色可包含不同的审计或参考角色；可显式选择不表示每个区域、年份或指标都有事实量覆盖。既有历史覆盖仍按各自来源和原有统计口径理解。跨源使用时须分别核对经济体标识、行政层级和价格基准，不直接混合汇总。来源报告的农业、工业和服务业三组分类，与严格按 ISIC 可比的三产分类应分别识别；严格 ISIC 可比性仍需行业定义与估值证据，三组齐全不自动意味着符合严格可比口径。

This round newly integrates 27 explicitly selectable regional roles; this is not the total number of regional layers. The existing 34-entry catalog is described separately above. These roles may include different audit or reference roles; being explicitly selectable does not imply that every region, year or indicator has factual data coverage. Existing historical coverage retains each source's original statistical basis. Cross-source use requires separate checks of economy identifiers, administrative levels and price bases before combining data. Source-reported agriculture, industry and services groups must be identified separately from three-sector classifications strictly comparable under ISIC; strict ISIC comparability still requires industry-definition and valuation evidence, and three complete groups do not automatically establish strict comparability.

### 2026-12-19 统计更新 / Statistical update, 2026-12-19

内部查询登记了 74 个可显式选择的区域角色。区域覆盖按源表的地理层级和指标可用性核算。另有 733 条内部可查来源组成项，以及 137 条涉及财年 GDP、GNI、GNP 等不同核算概念的参考记录；后者含 1 条预测占位，不进入正式日历面板。两项参考通过显式入口查询。查询按角色支持的定位参数校验。香港 33 条历史记录沿用源报三组，符合严格可比资格的完整标准三产记录为 0 条。源表农业组包含采矿，无法从合组中单独识别标准农业。

1992–2025 年国家 GDP 任意币种覆盖 7,354 / 7,582 个实体年，更正后美元覆盖 7,346；2025 年为 210 / 223，其中美元 209。2026 年单列预测 197 / 223，其中 194 条有美元值。三产来源报告三组均有值的覆盖为 7,077 / 7,514 个实体年，分母为 221 个非统计分项实体乘以 34 年；2025 年为 181 / 221，其中联合国会员国为 173 / 193。三组均有美元值的覆盖为 7,027，2025 年为 164 / 221，其中联合国会员国为 161 / 193。1992–2025 年剩余缺口为 437，2025 年为 40。严格 ISIC 比较须核对源表的行业定义和估值依据。

The internal query registers 74 explicitly selectable regional roles. Regional coverage is assessed by the geographic level and indicator availability of each source table. There are also 733 internally queryable source components and 137 reference records for different accounting concepts, including fiscal-year GDP, GNI and GNP; the latter include one forecast placeholder outside the formal calendar-year panel. Both references are queried through explicit entries. Queries validate locator parameters according to each role's supported capabilities. Hong Kong's 33 historical records retain the three source-reported groups; zero records qualify as a strictly comparable set of three standard sectors. Mining is included in the reported agriculture group, leaving standard agriculture unidentifiable from that group.

For 1992–2025, national GDP coverage in any currency is 7,354 / 7,582 entity-years, with 7,346 under corrected USD coverage. In 2025 coverage is 210 / 223, including 209 with USD. The 2026 forecast is listed separately at 197 / 223, including 194 with USD. Coverage with values for all three source-reported sector groups is 7,077 / 7,514 entity-years; the denominator is 221 entities excluding statistical components, over 34 years. In 2025 coverage is 181 / 221, including 173 / 193 UN member states. Coverage with USD values for all three groups is 7,027; in 2025 it is 164 / 221, including 161 / 193 UN member states. Remaining gaps are 437 for 1992–2025 and 40 for 2025. Strict ISIC comparisons require checks of the source table's industry definitions and valuation basis.

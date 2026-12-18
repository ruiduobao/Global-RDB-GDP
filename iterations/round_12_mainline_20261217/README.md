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
- **宏观风险（仅到统计概念层面）**：跨源口径与 vintage 差异、修订与换源断点、价格基准（现价/不变价、基本价/市场价格）差异、终值状态未声明、行政边界与统计地理变更导致的跨年可比性问题。个别实体年的待核数值不在本文档公布。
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

### 后续核验补充 / Later verification supplement

第 6 节所记“全部 33 项校验”是该只读视图当时的校验事实，予以保留；其后一次复核通过 35/35 项校验，并复算出同一组聚合计数。已验算：7,514 个非分项实体年键中收录 7,065 个、缺 449 个（7,514 − 449 = 7,065）；2025 年 221 个实体中收录 169 个、缺 52 个（221 − 52 = 169），其中联合国会员国 193 个中收录 164 个（缺 29）；非会员国实体 221 − 193 = 28 个，收录 169 − 164 = 5 个，缺 28 − 5 = 23 个（29 + 23 = 52）。前文与 `coverage_counts.csv` 的封存 v1 计数（7,064 收录、450 缺口、2025 年 168 组、53 缺口）依其原发布口径保留，不因后续视图重标；两版差额同为 1，可复算一致（7,064 + 1 = 7,065，450 − 1 = 449，168 + 1 = 169，53 − 52 = 1）。行政可比性边界仅作概念说明：Barcelona 为单个城市键，不外推至其他市镇；Hanau 2026 年法定区划变更仅作跨年可比性警示，不用于解释缺口，也不重标既有年份；旧统计量依其发布口径保留。

The “all 33 checks” recorded in Section 6 is the verification fact for the read-only view at the time and is retained. A later check passed 35/35 checks and recomputed the same aggregate counts. Verified arithmetic: 7,514 non-component entity-year keys contain 7,065 covered and 449 gaps (7,514 − 449 = 7,065); in 2025, 221 entities contain 169 covered and 52 missing (221 − 52 = 169), including 164 of 193 UN member states (29 missing); the non-member entities number 221 − 193 = 28, of which 169 − 164 = 5 are covered, leaving 28 − 5 = 23 missing (29 + 23 = 52). The sealed-v1 counts in the preceding sections and `coverage_counts.csv` (7,064 covered, 450 gaps, 168 groups and 53 missing in 2025) remain under their original publication caliber and are not relabelled by the later view; both versions differ by one and reconcile arithmetically (7,064 + 1 = 7,065, 450 − 1 = 449, 168 + 1 = 169, 53 − 52 = 1). Administrative comparability boundaries remain conceptual only: Barcelona is a single-city key and is not extrapolated to other municipalities; the Hanau 2026 statutory division change is a cross-year comparability warning only, does not explain gaps, and does not relabel earlier years; older statistics keep their publication caliber.

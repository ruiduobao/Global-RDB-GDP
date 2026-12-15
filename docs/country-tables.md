# 国家年度宽表重建与验证 / Country Annual Wide Tables

本目录提供“国家年度宽表”的可分享重建代码：从使用者自备的清洗后源表与实体名录生成四张相互独立的年度宽表，并可独立验证、审计和逐项比较。代码包内不包含任何源数据、金额、实体名录、内部工作路径或第三方代码。

## 范围与输入 / Scope and inputs

支持的表固定为国家统计实体 × 1992—2026 年年度网格，每张表键为 `entity_key, year`：

| 表名 | 来源与单位 | 指标 |
|---|---|---|
| `un_2020_constant_usd` | 自备 UNSD AMA 清洗表，2020 年不变美元 | GDP、总 GVA、A/I/S GVA |
| `un_current_usd` | 自备 UNSD AMA 清洗表，现价美元 | 同上，并含两个残差 |
| `wdi_current_lcu` | 自备 WDI 清洗表，当年本币现价 | GDP、A/I/S GVA |
| `wdi_2021_constant_ppp` | 自备 WDI 清洗表，2021 年不变国际元 PPP | GDP |

输入文件由使用者提供，代码不下载、不内置、不重建原始数据到清洗表的上游处理：

- `--wdi-clean PATH`：WDI 清洗后 Parquet（`source` 为 `WDI`）。只需该文件与实体名录即可直接生成两张完整 WDI 宽表（`--wdi-only` 或 `--sources wdi`）。
- `--unsd-clean PATH`：UNSD AMA 清洗后 Parquet（`source` 为 `UNSD_AMA`），需另行自备；只有显式提供（或使用 `--sources all` 且可在 `--root` 下发现）时才会生成两张 UNSD 表。
- `--catalog PATH`：使用者自备实体名录 CSV，至少包含 `entity_key, iso3, name_en, wb_code, un_code`；实体数量与内容完全由使用者提供，代码不内置名录、不假设固定实体数。
- `--root DIR`：可移植的输入根目录，用于按常见布局发现 `clean/wdi.parquet`、`clean/unsd_ama.parquet` 或 `01_national/clean/...`，以及 `reference/entity_catalog.csv` 等；也可用 `GDP_PANEL_ROOT` / `GDP_ENTITY_CATALOG` 环境变量。任何情况下都可用显式路径覆盖。
- `--out DIR`：独立输出目录，必须位于代码仓库之外，推荐使用专用工作目录。

清洗表的必需列为 `source, level, year, sector, measure, price, unit, value, status, source_geo_code` 及元数据列 `source_geo_name, scope_caution, source_note, source_version, source_updated, native_indicator_code, native_indicator_name, native_unit, currency, scale, sector_native, sector_method, sector_components, status_basis, status_is_inferred, obs_status_native, footnote_flag, additivity_status, overlap_flag, overlap_group, scope_id, scope_relation, is_historical, is_whole_country, price_ref_year, component_proxy_allowed`。

许可与使用限制：WDI 默认适用 CC BY 4.0、世界银行额外条款及可能的第三方指标例外，应署名并核对指标元数据；UNSD AMA 的再分发许可尚未确认，不能由免费访问推断授权。使用者须自行取得合法输入并判断输出是否可以再分发。

## 名录取得 / Obtaining a reproducible entity catalog

外部用户不需要未发布的私有名录。分发附件中可使用：`wdi.parquet`（获准分享的 WDI 清洗表）、`wdi_current_lcu.parquet` / `wdi_2021_constant_ppp.parquet`（及同名 `.csv`，两张 WDI 宽表）、`entity_year_level_coverage_flags.csv`（英文纯覆盖表）、`raw_WDI_b99d117232.zip`（内含 `01_national/downloads/WDI_WBC/data.json`，可作为 WDI 国家目录直接传入，无需解压）。优先使用情形 A：它只需 WDI 清洗表与任一 WDI 宽表即可得到与参考一致的两张完整宽表。

```sh
# 情形 A（优先）：附件原名 wdi.parquet + wdi_current_lcu.parquet（或 wdi_2021_constant_ppp.parquet）
python -I -B pipeline/country_tables/make_country_catalog.py \
  --wdi-clean assets/wdi.parquet \
  --wide assets/wdi_current_lcu.parquet \
  --out WORK/entity_catalog_wdi.csv

# 可选：同时给 WDI 国家目录 zip，可把清洗表无记录的 3 个 WB 代码也补入名录
python -I -B pipeline/country_tables/make_country_catalog.py \
  --wdi-clean assets/wdi.parquet --wide assets/wdi_current_lcu.parquet \
  --wdi-directory assets/raw_WDI_b99d117232.zip \
  --out WORK/entity_catalog_wdi.csv

# 情形 B：英文纯覆盖表 + 压缩包里的 WDI 国家目录（直接用附件原名）
python -I -B pipeline/country_tables/make_country_catalog.py \
  --coverage assets/entity_year_level_coverage_flags.csv \
  --wdi-directory assets/raw_WDI_b99d117232.zip \
  --out WORK/entity_catalog_wdi.csv

# 情形 B 可选开关：仅补齐 6 个缺失统计标签及其中 4 个 ISO3
python -I -B pipeline/country_tables/make_country_catalog.py \
  --coverage assets/entity_year_level_coverage_flags.csv \
  --wdi-directory assets/raw_WDI_b99d117232.zip \
  --fill-statistical-labels --out WORK/entity_catalog_wdi.csv

# 生成名录后可直接仅 WDI 重建两张完整宽表（无需私有名录）
python -I -B pipeline/country_tables/build_country_tables.py \
  --catalog WORK/entity_catalog_wdi.csv --wdi-clean assets/wdi.parquet \
  --wdi-only --out WORK/out_wdi
```

处理规则：宽表/覆盖表只投影身份列 `entity_key, iso3, name_en, wb_code, un_code`（存在时），**绝不读取任何金额/数值列**作为名录或新值；WDI 清洗表也只读取 `source, source_geo_code, source_geo_name, iso3`，不读取金额列。输出按 `entity_key` 排序去重，实体属性冲突会报错而不是静默合并；仅在 WDI 清洗来源码或 WDI 国家目录中确认的代码才写入 `wb_code`，未确认者保留在网格中但 `wb_code` 留空，因此不会错误连接任何来源行。`--wdi-directory` 支持 WBC `data.json`、包含 `WDI_WBC/data.json` 的 zip（含 `raw_WDI_b99d117232.zip`）或 CSV；若目录只有 `iso2Code`，用仓库现有 `pycountry` 依赖转 ISO3。

实测效果（223 实体）：

- 情形 A（`wdi.parquet` + `wdi_current_lcu.parquet`）：223 实体，214 个 `wb_code` 可确认（9 个留空：6 个非 WB 实体 + 清洗表无记录的 GIB/PRK/VGB，均无 WDI 行）；重建 2 张 WDI 表与参考 Parquet/CSV、metadata、coverage 共 6 对象 **0 差异**。追加 `--wdi-directory` 可确认 217 个 `wb_code`，结果仍完全一致。
- 情形 B（`entity_year_level_coverage_flags.csv` + `raw_WDI_b99d117232.zip`）：英文覆盖表无 `name_en/iso3/wb_code/un_code`，目录补齐 217 个 `wb_code` 与 217 个 `name_en`（均与参考一致），并用 `iso2Code` 得到同样匹配参考的 217 个 `iso3`；6 个非 WB 实体（`AIA, COK, MSR, TWN, UN:835, UN:836`）无姓名，其中 `AIA, COK, MSR, TWN` 无 ISO3（`UN:835/836` 参考 ISO3 原本也为空）。全部 223 实体 × 35 年网格保留，不伪造姓名、不引入受限名录；`un_code` 全为空（参考有 212 个非空，但 WDI 构表不使用 `un_code`）。
- 情形 B 与参考的差异仅在身份标签 `iso3`/`name_en` 列：每张表每份文件 `iso3` 差 140 格（4 实体 ×35 年）、`name_en` 差 210 格（6 实体 ×35 年），两张表 Parquet+CSV 合计 1400 格；**所有金额列 0 差异**（`wdi_current_lcu` 31,220 格、`wdi_2021_constant_ppp` 7,805 格，合计 39,025 个金额格），数值符号/状态/状态分类/metadata_id/全零与有效标志、WDI `metadata_dictionary.csv` 1030 行、`coverage_by_year.csv` 70 行均 0 差异；verify/audit 通过，compare 仅因上述身份标签返回差异。若使用者另有可分享的实体字典，可据此补充姓名/ISO3；本包不会自行增加受限名录。
- 情形 B 可选开关 `--fill-statistical-labels`（默认关闭，保留上述原方案 B）：仅当 6 个键在名录中已存在且字段为空时补足 6 个 `name_en` 与 4 个 `iso3`；不覆盖任何已有非空标签、不改动其他实体、不新增未出现的键、不读取目标宽表或任何金额。映射为代码内自编常量 `APPROVED_STATISTICAL_LABELS`，出处仅为已核准的 `wdi_current_lcu.parquet` 与 `wdi_2021_constant_ppp.parquet` 中完全一致的 6 行 distinct 身份元数据，属于**本项目统计口径标签，非 WB 目录提供**：`AIA`=`Anguilla`/ISO3 `AIA`；`COK`=`Cook Islands`/`COK`；`MSR`=`Montserrat`/`MSR`；`TWN`=`Taiwan`/`TWN`（原样保留宽表快照显示名，与 ISO 英文短名 `Taiwan, Province of China` 不同）；`UN:835`=`U.R. of Tanzania: Mainland`/无 ISO3；`UN:836`=`Zanzibar`/无 ISO3。真实英文 flags + 原始 zip 目录 + 清洗 WDI 全量复建实测：补齐 `name_en=6`、`iso3=4`；名录 223 实体 `iso3`/`wb_code`/`name_en` 与参考全一致（`un_code` 仍为空，WDI 构表不使用）；两表 Parquet/CSV、WDI metadata_dictionary、coverage_by_year 共 6 对象 **0 差异**，金额 39,025 格 0 差异。

生成的 WDI 名录不含 UNSD 专用 `un_code`（留空）；如需重建 UNSD 表，仍须由使用者另行提供带 `un_code` 的自备名录与 UNSD 清洗表。

## 命令行 / CLI

所有脚本均使用隔离模式，建议在任意工作目录执行：

```sh
# 仅 WDI：从 WDI 清洗表与自备名录直接生成两张完整宽表
python -I -B pipeline/country_tables/build_country_tables.py \
  --root WORK --catalog WORK/entity_catalog.csv \
  --wdi-clean WORK/wdi.parquet --wdi-only --out WORK/out_wdi

# WDI + 自备 UNSD：生成全部四张表
python -I -B pipeline/country_tables/build_country_tables.py \
  --root WORK --catalog WORK/entity_catalog.csv \
  --wdi-clean WORK/wdi.parquet --unsd-clean WORK/unsd_ama.parquet \
  --sources all --out WORK/out_all

# 独立验证（默认自动识别输出目录中已生成的表）
python -I -B pipeline/country_tables/verify_country_tables.py \
  --root WORK --catalog WORK/entity_catalog.csv \
  --wdi-clean WORK/wdi.parquet --out WORK/out_wdi

# 覆盖与审计检查
python -I -B pipeline/country_tables/audit_country_tables.py --out WORK/out_wdi

# 与参考目录逐字段比较并打印差异（退出码 0 表示无差异）
python -I -B pipeline/country_tables/compare_country_tables.py \
  --reference REF_DIR --actual WORK/out_wdi --report WORK/compare.json
```

`--sources` 可选 `auto`（默认）、`wdi`、`unsd`、`all`。在 `auto` 模式下，仅显式提供 `--wdi-clean` 或仅提供 `--unsd-clean` 时按所给来源生成；只给 `--root` 时自动发现可用的清洗表。`--wdi-only` 等价于 `--sources wdi`。若 `--sources all` 缺少任一必需清洗表，命令会报错退出且不创建输出目录。

输出目录保护：拒绝写入代码仓库内；拒绝覆盖没有本包标记文件的非空目录；拒绝把输出目录设为输入路径或输入文件的祖先目录。输入文件只读。

## 构表口径 / Build method

- 以名录全部实体 × 1992—2026 年生成完整网格，保留缺报为空，不做跨来源、跨年度补值、不调平、不换算货币。
- WDI 按名录 `wb_code`、UNSD 按名录 `un_code` 与清洗表 `source_geo_code` 连接；数字地理码统一为去前导零的整数文本匹配。
- 仅保留 `level == 0`、`is_whole_country == 1`、`is_historical == 0`、年份 1992—2026 且 `price`/`unit` 与表定义一致的行；特殊地域、历史实体、子国家和错误口径行不进入宽表。`is_projection`/`is_forecast` 或状态含 forecast/projection/predicted 的行一律排除，2026 年预测或外推值不会被补入宽表；没有值的年份保持为空，不顺延、不插值。
- 同一实体在清洗表中出现重复 `entity_key/year/measure/sector` 会直接报错，不做静默去重、求和或抵消；比较器与验证器对“同键掉行 + 另一键重复”保持总行数不变的情况仍能同时报告缺失键与重复键。
- 每张表随表输出 `_value`（原值）、`_status`（原状态）、`_status_class`（保守状态分类；零值观测状态归 `zero_value_pending_review`）、`_value_flag`（`positive`/`zero`/`negative`，真实零与负值照录）和 `_metadata_id`（关联 `metadata_dictionary.csv`）。
- 标志列：`all_zero_group`（该行至少一个非缺失且所有非缺失指标均为零）、`valid_gdp`（GDP 大于零且非全零组）、`all_zero_ais`（三产业均非缺失且全为零）、`valid_ais`（三产业均非缺失且不全零）。UNSD 现价表另含 `gdp_minus_gva`、`gva_minus_ais` 两个残差，仅在所需值都存在时计算，不用于平衡或改写数值。
- `metadata_id` 为元数据对象按固定字段、稳定 JSON（排序键、紧凑分隔符）计算的 SHA-256；来源清洗文件 SHA-256 记录在 `source_file_sha256`。`scale` 统一为无小数尾的字符串。
- 每张表输出 CSV（UTF-8 BOM）与 Parquet；另输出 `metadata_dictionary.csv`、`coverage_by_year.csv`、`country_tables_build.json`。审计脚本另输出 `coverage_summary.csv`、`coverage_detailed_by_year.csv`、`output_field_dictionary.csv`、便携版 `source_file_index.csv` / `indicator_field_index.csv`（仅含可由输入与输出推导的事实；原始下载/引用等溯源字段留空，应由使用者自己的来源清单维护）及 `audit_report.json`。

## 验证与比较 / Verification and comparison

- `verify_country_tables.py` 从清洗表和名录独立重算期望网格，逐格核对数值与缺报、状态/分类/符号、元数据字典字段与来源 SHA-256、CSV 与 Parquet 一致性、零值组与有效标志、UNSD 现价残差，并执行四类负向测试（`value_tamper`、`missing_tamper`、`duplicate_key`、`wrong_unit`）。结果写入 `verification.json`（默认在输出目录，可用 `--report` 指定仓库外路径），全部通过返回 0，否则返回 1。
- `audit_country_tables.py` 复核价格参考年、来源与许可状态、全国家/非历史元数据、UNSD 不变价不可加性标记、数值符号、内部缺口不得填补等规则，输出覆盖汇总/逐年明细与五类审计负向测试（`wrong_base_year`、`region_promoted_to_country`、`negative_value_clipped`、`all_zero_sector_group`、`interior_gap_filled`）。
- `compare_country_tables.py` 对参考与实际目录的表 Parquet/CSV、`metadata_dictionary.csv`、`coverage_by_year.csv` 逐键逐字段比较；`--include-audit` 还会比较覆盖汇总/逐年明细及审计检查。发现差异时打印 `DIFF` 行、字段计数及样例行（键、期望值、实际值），并返回非零退出码；无差异打印 `TOTAL differences=0`。

## 测试 / Tests

无数据合成测试仅使用合成实体与合成数值，不读取真实数据，也不访问网络：

```sh
python -I -B -m pytest -p no:cacheprovider tests/country_tables -q
```

测试覆盖：仅 WDI 时从 `--root` 可直接生成两张完整表；提供 UNSD 时生成四张表；`--sources all` 缺 UNSD 会失败；从 WDI 清洗表+宽表或纯覆盖表+WDI 国家目录提取可复算名录且不读取金额列；`--fill-statistical-labels` 默认关闭、仅补空白、不覆盖已有非空冲突标签、不改其他实体、不新增缺键；独立验证与篡改检测；审计覆盖/检查；比较工具打印差异；输出目录保护；名录重复键报错；强化回归（委内瑞拉全零三产业、塞尔维亚 GDP 零与缺失区分、TZA 整体与 UN:835/836 隔离、同键掉行与重复抵消检测、2026 预测不可补入）；包内无数据文件、无本地绝对路径/内部工作路径。

## 依赖与范围 / Dependencies and scope

- 仅使用仓库现有 `requirements.txt` 中的 `pandas`、`numpy`、`pyarrow`、`pycountry`（测试使用 `pytest`），不新增依赖、不执行外来代码；所有命令以 `python -I -B` 运行。
- 路径解析、输出安全、`--root`/`--catalog` 约定与仓库其他流水线一致；清洗表布局与仓库既有 `clean/wdi.parquet` 风格兼容，也可直接传入任意自备路径。
- 本包只读取用户提供的输入并在指定仓库外目录写出结果，不修改输入数据、其他流水线目录、仓库元数据或版本控制状态；上游原始数据到清洗表的处理不在本包范围。

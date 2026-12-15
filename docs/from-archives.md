# 从原始快照离线复现四张分发 Parquet 表

`pipeline/release_inputs/rebuild_from_archives.py` 是一个**免联网、便携**的离线复现入口：仅凭三个原始快照目录（WDI、Eurostat NA、Eurostat regional），使用仓库内可信的原始清洗程序，在外部新工作目录重建四张分发表：

- `wdi.parquet`（`WDI`）
- `eurostat_na.parquet`（`EUROSTAT_NA`）
- `eurostat_regional_gdp.parquet`（`EUROSTAT_nama_10r_3gdp`）
- `eurostat_regional_gva.parquet`（`EUROSTAT_nama_10r_3gva`）

本入口只新增编排与核验代码，**不修改** `pipeline/national/build_clean.py`、`pipeline/eurostat_regional/build_clean.py` 或任何其他原清洗程序，也不把原始数据、下载逻辑或第三方字典复制进代码仓库。

## English quick start

This offline entry point rebuilds the four final package Parquet assets — `wdi.parquet`, `eurostat_na.parquet`, `eurostat_regional_gdp.parquet`, `eurostat_regional_gva.parquet` — from the three required registered raw snapshots (WDI, Eurostat NA, Eurostat regional). It uses no network, copies no raw data or UN M49 table into the repository, and does not modify the original builders.

Inputs: three registered ZIPs (or three independent restored directories from `tools/restore.py`), matching metadata (`distribution.csv`, `members.csv`), and optionally the four attached Parquet files for comparison. Archives are resolved by member signatures, not fixed totals: expanded manifests (e.g. 7 ZIPs / 49 member rows) work when metadata and assets match.

```bash
# A. From the three raw ZIPs (work must be a new/empty directory outside the repo and outside inputs)
python -I -B pipeline/release_inputs/rebuild_from_archives.py \
  --assets-dir /path/to/assets \
  --reference-assets-dir /path/to/assets \
  --distribution /path/to/distribution.csv \
  --members /path/to/members.csv \
  --work /path/to/external_new_work

# B. From three separately restored directories
python -I -B pipeline/release_inputs/rebuild_from_archives.py \
  --restored-wdi /path/to/restored_wdi \
  --restored-eurostat-na /path/to/restored_eurostat_na \
  --restored-eurostat-regional /path/to/restored_eurostat_regional \
  --reference-assets-dir /path/to/assets \
  --distribution /path/to/distribution.csv \
  --members /path/to/members.csv \
  --work /path/to/external_new_work
```

`--distribution`/`--members` default to the repository metadata; pass them explicitly when using an independently matched package metadata/assets pair. Omit `--reference-assets-dir` to rebuild without comparison (if all four attachments are present in `--assets-dir`, they are used automatically).

Offline ISO placeholder lookup: the original national builder expects `downloads/REF_UNSD_M49/overview.html`, but for WDI and Eurostat it only uses ISO2/ISO3 membership/mapping and does not use UNSD numeric codes. The entry point generates this HTML locally from `pycountry` only (no UN table copied): unique synthetic 3-digit placeholder codes are placed in the `M49 Code` column, and the builder's existing explicit rules handle `EL -> GRC`, `XK -> blank`, and `TWN` official membership. The report records the `pycountry` version and lookup SHA256. For the regional builder, a minimal `metadata/source_manifest.json` is generated from verified `members.csv` rows (dataset-keyed `source_id` plus member provenance).

Every archive is checked against `distribution.csv` (outer size/SHA), and every member is checked path-by-path for exact set, size and SHA against `members.csv`; missing/extra/replaced/unsafe/symlink/encrypted members are rejected. Builds run in the external work directory with `python -I -B` using only trusted repository builders. Comparison checks SHA256, columns/schema, the seven keys (`source, geo_id, year, sector, measure, price, unit`), and all values, plus focused ISO mapping checks. Results are written to `<work>/reproduction_report.json`; rebuilt files are copied to `<work>/rebuilt/`.

## 1. 输入与核验

需要随分发附件提供的三个原始 ZIP（或由 `tools/restore.py` 各自还原到独立空目录后的三个目录）：

| 角色 | 分发资产名 | 还原后根目录下的成员路径 |
|---|---|---|
| WDI | `raw_WDI_b99d117232.zip` | `01_national/downloads/WDI_*/data.json`、`WDI_WBC/data.json` |
| Eurostat NA | `raw_EUROSTAT_NA_3b63363609.zip` | `01_national/downloads/EUROSTAT_nama_10_a10/data.json`、`..._gdp/data.json` |
| Eurostat regional | `raw_EUROSTAT_REGIONAL_36c07fd8eb.zip` | `04_eurostat/data/raw/nama_10r_3gdp/data.json`、`..._gva/data.json` |

入口会先用仓库内 `metadata/distribution.csv` 和 `metadata/members.csv` 校验：

1. 外层 ZIP 的文件大小与 SHA256 必须匹配 `distribution.csv`；
2. ZIP 内成员路径集合必须**完全等于** `members.csv` 登记集合，不允许缺失、额外、目录项、重复/大小写冲突、符号链接或加密成员；
3. 每个成员按路径逐一核对字节数与 SHA256（外层已通过也不能免除成员校验）；
4. 已还原目录模式同样逐一核对成员路径、字节数、SHA256，并拒绝任何额外文件或符号链接；
5. ZIP 模式下 `--assets-dir` 顶层出现未登记在 `distribution.csv` 的 `*.zip` 会直接拒绝；
6. 输入核验失败不进入清洗程序。

可用输入方式二选一（不可混用）：

- `--assets-dir DIR`：目录含三个已登记原始 ZIP，通常也含四张附件 Parquet 作为参照；
- `--restored-wdi DIR --restored-eurostat-na DIR --restored-eurostat-regional DIR`：三个独立还原目录，例如由 `tools/restore.py` 对每个 ZIP 分别还原到新空目录得到。

入口按成员签名识别所需的三个归档角色，不写死 ZIP 总数或成员行数；只要 `distribution.csv`、`members.csv` 与资产相互匹配，清单扩展（例如 7 个 ZIP、49 行成员）仍可直接使用。可用 `--distribution`、`--members` 指向独立匹配的 package 元数据（例如新版 package_v2 的元数据与 assets）。

## 2. 运行方式

要求：Python 环境已安装 `pycountry`、`pandas`、`pyarrow`（以及原构建程序已有的依赖，如 `lxml`）。无需联网。

### 方式 A：直接从附件 ZIP 重建并对比

```bash
python -I -B pipeline/release_inputs/rebuild_from_archives.py \
  --assets-dir /path/to/assets \
  --reference-assets-dir /path/to/assets \
  --work /path/to/new_external_work_dir
```

若 `--assets-dir` 中同时存在四张附件 Parquet，可省略 `--reference-assets-dir`，入口会自动用它们作参照。若只有三个 ZIP，则完成重建但不做附件对比（报告中 `reference_check.status = skipped`）。

### 方式 B：从 `tools/restore.py` 还原出的三个独立目录重建

先分别还原到三个独立的新/空目录（每包各自独立，不共享目录）：

```bash
python -I -B tools/restore.py --archive /path/to/assets/raw_WDI_b99d117232.zip \
  --output /path/to/restored/wdi
python -I -B tools/restore.py --archive /path/to/assets/raw_EUROSTAT_NA_3b63363609.zip \
  --output /path/to/restored/eurostat_na
python -I -B tools/restore.py --archive /path/to/assets/raw_EUROSTAT_REGIONAL_36c07fd8eb.zip \
  --output /path/to/restored/eurostat_regional
```

再运行便携入口：

```bash
python -I -B pipeline/release_inputs/rebuild_from_archives.py \
  --restored-wdi /path/to/restored/wdi \
  --restored-eurostat-na /path/to/restored/eurostat_na \
  --restored-eurostat-regional /path/to/restored/eurostat_regional \
  --reference-assets-dir /path/to/assets \
  --work /path/to/new_external_work_dir
```

`--work` 必须是**位于代码仓库之外的新目录或空目录**；已存在且非空、位于仓库内部或源数据树内部都会被拒绝，避免覆盖已有结果或污染仓库。

## 3. 两个生成物（不复制未发布 UN 表）

### 3.1 国家级构建所需的 M49 参考表

原 `pipeline/national/build_clean.py` 会读取 `downloads/REF_UNSD_M49/overview.html`，但 WDI 实际只使用官方 ISO3 集合，Eurostat 实际只使用 ISO2→ISO3 映射；它们都不使用 UNSD 的 M49 数值代码。附件场景没有分发 UN M49 原始表，因此本入口在外部工作目录内生成一个合成查找表：

- 仅从 `pycountry.countries` 取 `alpha_2`、`alpha_3`、`name`；**不复制 UN M49 表**，也不声称这些占位代码是 UN M49 代码；
- `M49 Code` 列填写唯一的三位合成占位符（如 `001`、`002`），以满足原构建程序通过该列去重/取官方 ISO3 集合的逻辑；
- 保持原构建程序自带的显式规则：`EL → GRC`、`XK → 空`、`TWN` 作为官方 ISO3 集合成员加入；不修改构建程序；
- 报告记录 `pycountry` 版本以及生成文件路径/SHA256。不同 `pycountry` 版本如果导致映射或名称变化，会表现为重建结果与附件 SHA/内容不一致并被拒绝，而不是静默通过；
- 每次重建还会强制进行专项映射检查并写入报告：`EL → GRC`、`XK → 空`（工作码 `XKX`）、WDI `XKX`/`CHI` 保持空官方 ISO3、`TWN` 在生成查找表及 `pycountry` 中为 `TW → TWN`；当前 WDI 快照无 `TWN` 数据行时记录为 0 行并保留查找表级校验。

### 3.2 区域级构建所需的 `metadata/source_manifest.json`

原 `pipeline/eurostat_regional/build_clean.py` 缺少分发表内的 `metadata/source_manifest.json`。本入口只依据 `members.csv` 中已核验的原始成员登记生成最小签名/来源信息：

- 键 `sources` 内含 `source_id`、`sha256`、`bytes`、`relative_path`、`asset`、`version`、`license`、`source_url`；
- 其中 `source_id` 使用原构建程序要求的 dataset 名 `nama_10r_3gdp` / `nama_10r_3gva`，同时保留成员清单里的 `members_source_id`（`EUROSTAT_nama_10r_3gdp` / `...gva`）用于溯源；
- 生成文件位于外部工作目录，不写入仓库、不冒充未提供的原始来源清单。

## 4. 构建、输出与比对

入口完成输入核验后，将已核验成员复制到外部工作目录的暂存结构中，再以子进程调用仓库内可信清洗程序（`sys.executable -I -B ... --base ...`）：

- 国家级：`pipeline/national/build_clean.py`，输出 `national/clean/wdi.parquet`、`national/clean/eurostat_na.parquet`；
- 区域级：`pipeline/eurostat_regional/build_clean.py`，输出 `regional/clean/eurostat_gdp_long.parquet`、`regional/clean/eurostat_gva_long.parquet`。

随后自动核对产出与 `distribution.csv` 的字节数/SHA256，并复制到 `<work>/rebuilt/` 下以分发资产名命名。

若提供参照附件目录，逐表比较（任何一项失败则整体失败）：

1. **SHA256**：重建文件与附件文件均须匹配 `distribution.csv`；重建与附件 SHA 相同；
2. **各列/schema**：列名、列顺序与 Arrow schema/dtype 完全一致；
3. **七键**：`source, geo_id, year, sector, measure, price, unit` 均无重复；按七键排序后键集合/顺序完全一致；
4. **数值与所有列**：逐列比较所有值（含空值处理），记录不一致列与样例；
5. 报告写入 `<work>/reproduction_report.json`，包含输入资产名、成员校验明细、生成文件信息、构建命令/可信脚本 SHA、四张输出与参照比对结果。

成功退出时 CLI 打印 JSON 摘要并以 0 退出；输入被拒绝、构建失败或比对不一致时以非 0 退出并写入/指出报告。

## 5. 安全与隔离约定

- 不联网、不下载、不自动提交；
- 不执行、不导入还原/解包目录中的任何文件；只把它们当数据，通过仓库可信脚本读取；
- 临时解包在 `<work>/extracted/<asset_stem>/` 下，每个归档独立目录；暂存副本与生成物全部在外部 `<work>` 内；
- 运行 Python 使用 `-I -B`（隔离模式、不写字节码），原构建程序由 `sys.executable` 以子进程调用；
- 代码仓库与附件目录只读，不向其中写入构建产物；
- `--work` 保护防止覆盖已有数据或写回仓库；若工作/输出路径位于任何输入目录（assets、还原目录、参照目录）内部也会在创建目录前直接拒绝。

## 6. 局限与边界

- 本入口只复现上述四张由 WDI + Eurostat NA + Eurostat regional 支撑的分发表；不分发也不重建其他源/其他表。
- 不内置原始数据或 UN 参考表；使用者需从分发附件获得三个已登记 ZIP（四张附件 Parquet 仅用于核验，不参与构建）。
- 原构建程序仍以仓库内版本为准；本入口不修复、不替换原构建逻辑。
- 数据许可与署名以 `distribution.csv` 及各源许可为准；尤其 Eurostat Kosovo(XK) 行的非商业限制仍然适用。

# Round 08 — candidate integration and documentation update

Date: 2026-12-16.

## Collected candidate package

The new iteration-collection extension (internal panel workspace, outside this repository) is now registered with its own `README.md` and `collection_manifest.json` (29 data/metadata/raw files indexed with SHA-256; the manifest file itself is the 30th file):

| Candidate | Rows | Coverage | Rights/status |
|---|---:|---|---|
| US BEA CAGDP1 (`usa_bea_county`) | 158,184 | 51 level-1 states/DC, 3,127 level-2 counties, 2001–2025, current + chained 2017 USD | US public domain per BEA FAQ 147; internal candidate |
| Kenya KNBS GCP (`kenya_knbs`) | 282 totals + 1,692 activity rows | 47 counties, 2013–2017 current, 2017 constant; 18 native activity labels | HDX `cc-by`; GCP is not GDP |
| Indonesia PURR fixed-boundary repair | 23,691 retained + 51 quarantined | fixed-boundary 361 geo_ids/351 bps codes; same-year alias conflicts removed | internal corrected v2; frozen original/release unchanged |
| National gap candidates | 2 estimates + 17 fiscal-year rows + 258 gap dispositions | CUW 2025, NCL 2025 | internal only: licences not cleared / reproduction restricted |

The extension also stores raw-source copies not included in the original 24-file candidate index: `CAGDP2.zip` (detailed industry reference, not converted), `CAGDP1.zip` and three KNBS XLSX workbooks; the updated manifest indexes these raw files separately from candidate outputs. None are part of the frozen 16-table catalog, 90 release, `93_coverage` totals, or the existing `v0.1.0` attachment manifest.

## Documentation and integration checks

- The internal panel README lists the new extension and its manifest.
- Internal extension registry refreshed to record the corrected A05 summary/script hashes; `extensions_registry.py --check` passes for the 12 original groups.
- Repository `README.md` now links to `docs/iterations.md` (portable parsers and repair tool).
- `metadata/source_id_resolution.json` created and `docs/field-dictionary.md` updated in Round 07.
- All new extensions remain isolated; no automatic merge into frozen v2, no automatic GitHub release. Any future release must explicitly pick the corrected PURR v2 candidate and review the public-domain/CC-by terms and the internal-only national estimates.
- The remaining `95_local_access` query layer still targets the frozen formal v2; exposing these candidates as a separate extension layer is deferred to the next integration version rather than mixing candidate rows into v2 queries.
- Next: full regression and independent review (Round 09), then final archive and merge to `main` (Round 10).

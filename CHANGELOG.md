# Image Grid Viewer — Changelog

## Unreleased

### Phase 1 — 2026-12-16 (passed)
- Independent review found no blockers and one minor regression: clearing an unused ROI discarded the selection. Reproduced with a failing test, added an early return and reviewed the fix. All 12 tests and `git diff --check` passed.
- Remaining limits: very small cells may not fit a readable label. Peak memory exceeded 1 GiB on the largest sample; repeated interactive sessions were not profiled.
- Fit labels using pixel metrics. Use one cell rectangle for selection, preview and export. Reject empty cells and clear obsolete selections.
- Pad odd-sized pyramid levels, preserve 16-bit PNG samples and report failed writes.
- Added regression coverage for labels, ROI reassignment, empty selections, edge tiles, PNG precision and save errors.
- Windows Qt, hidden 900×650 canvas, one fresh process per sample. Verified label pixels in every cell and previewed, exported and reopened the last cell. Times are single runs, not performance guarantees.

| Grid | Labels | Source open (ms) | Tiles ready (ms) | Max event loop gap (ms) | Preview (ms) | Peak working set (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 12×4 | 48 | 4 | 432 | 25 | 6 | 531 |
| 12×16 | 192 | 3 | 413 | 117 | 2 | 323 |
| 52×16 | 832 | 4 | 1202 | 42 | 4 | 1149 |

### Project setup
- Added the [three-phase roadmap](ROADMAP.md) and a mandatory code review at the end of each phase.
- No application code changed.

### Baseline review — `f86696c`
- All five existing grid tests passed (`python -B -m unittest discover -s tests -v`).
- Reproduced missing labels on the 52×16 sample at a 900 px canvas width. At 1100 px, three-digit labels exceeded the available width.
- Reproduced stale ROI selection after changing column count, duplicate pixel regions for empty cells, edge-tile failure and 16-bit PNG conversion to 8-bit.
- These baseline failures motivated Phase 1.

<!-- For each phase, add a dated entry above Project setup: changes, tests and sample results, review findings, fixes, remaining risks, and verdict (passed or changes requested). -->

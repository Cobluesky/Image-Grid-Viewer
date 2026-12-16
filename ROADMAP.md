# Image Grid Viewer — Roadmap

## Phase 1 — Accuracy and stability (complete — review passed)
- [x] Prevent disappearing or clipped cell numbers, especially on the 52×16 grid.
- [x] Keep selection, preview and export in sync after grid or ROI changes. Reject empty cells.
- [x] Fix edge tiles, preserve PNG bit depth and report save failures.
- [x] Measure load time, responsiveness and memory on the 12×4, 12×16 and 52×16 samples. Add regression tests.

## Phase 2 — Inspection workflow (complete — review passed)
- [x] Add a model list to create and reuse crop, ROI, row and column presets.
- [x] Add light/dark themes and a draggable divider between the canvas and controls.
- [x] Double-click a module for a 70% screen view. Esc or Back restores the previous view.
- [x] Fit the entire export in the preview. Add 10% on each side, clipped to image bounds.

## Phase 3 — Strip map integration (pending approval)
- [ ] Validate the 23-character filename prefix and parse the local HTM sample.
- [ ] Confirm dimensions, orientation and status codes before enabling lookup or overlays.

## Required at the end of every phase
Review the full phase diff, run tests and check affected sample workflows. Fix blockers and re-review before marking the phase complete. Record changes, test results, review findings and remaining risks in [CHANGELOG.md](CHANGELOG.md). Keep private samples and internal endpoints out of Git.

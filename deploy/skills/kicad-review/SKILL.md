---
name: kicad-review
description: "Use for KiCad schematic and PCB design reviews, connectivity checks and multilayer high-speed routing reviews, including DDR, USB Type-C, timing and return paths."
---

# KiCad design review

Read and apply the matching pinned KiStack skill and each applicable checklist below. For a board-level review, use both and reconcile the constraints across them.

- [Schematic connectivity and board functions](references/schematic.md) — take the baseline before any authorized redraw or wiring change.
- [PCB paths, timing and returns](references/pcb.md) — check proposed routing before writing and verify the saved result independently.

Keep reviews read-only. Identify the canonical paths, revision, assembly variant and operating mode. Separate live IPC observations from saved-file results. If they disagree, report the mismatch and withhold affected conclusions. For authorized changes follow Backplane's IPC workflow, starting with `kicad_edit`. Never rewrite design files directly.

For each check give the sheet and pin or physical path, requirement and source, observed evidence and verdict. Distinguish **pass**, **conflict**, **pending** (missing evidence), **unchecked** (outside scope or skipped) and **inapplicable** (give reason). List unreviewed sheets, groups and variants. Limit conclusions to verified scope even when a tool reports zero errors.

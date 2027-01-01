# PCB paths, timing and returns

## Reconstruct the assembled paths

Inspect pads, tracks, arcs, vias, filled zones and rules through Backplane's KiCad tools. Compare with the schematic and the fitted BOM. Use one row per receiver, mode and assembly option. Record the source pad, ordered net segments, both pads of each series part, switch state, destination pad, branches and stubs. Exclude unfitted links from conduction and retain their copper stubs. A net's total length can include several receivers or stop at a series resistor.

For USB Type-C, draw separate rows for each plug orientation. Follow actual connector contacts, protection, coupling parts and mux selection to the PHY. Check lane assignment, direction, polarity and unused branches in each state.

## Check each timing group

- Derive limits from the active controller, memory or interface specification. For DDR map each DQ and DM to its own byte's DQS using the package ball map and allowed swaps. Compare address and control to CK at each receiver. Check P/N skew separately for each differential pair including CK and DQS. Report the worst member and margin per group.
- Record length including arcs on each layer, reference plane, width, spacing, impedance target and tolerance. Sum segment length in mm times the layer's propagation delay in ps/mm, plus delay of each traversed via span. Include package and component delays within the specified measurement boundaries exactly once. Compare like endpoints and units. Mark timing pending when stackup, via data or required package models are missing. Keep measured lengths as evidence only.
- Keep a group on the same layer where possible. Flag independent layer changes within a pair or across an interface's TX/RX groups. For exceptions record the constraint, transition geometry, changed reference and resulting skew and loss.

## Inspect the return independently

Trace the adjacent reference copper beneath each segment on the actual fill. Flag slots, split crossings, voids and narrow copper necks between via antipads. At every signal via check the nearest return stitching via and its connection to both reference layers. If the references are different nets, verify a suitable local AC return path without shorting the planes. Report location and detour even if timing passes. Check loaded power branches separately for copper thickness, narrowest width, via capacity, voltage drop and temperature rise.

## Review and readback

1. Before an authorized write, review the candidate against the rows above, clearances and neighboring routes. Shorten detours first. Add length only to remaining short paths using arcs tangent to straight sections. Reject flat-topped meanders. Recheck pair spacing, skew and reference continuity.
2. After IPC save, independently reopen the saved canonical board in a fresh reader without closing the live editor. Verify the path, viewer and history. Reconstruct changed paths and affected neighbors from saved geometry and compare with the candidate. Verify current fills and run KiCad DRC on the saved revision (e.g. `kicad-cli pcb drc -o "$scratch/board.rpt" "$board"`). Record unrouted connections, exclusions and stale fills. Mark unavailable readback pending.
3. Report DRC, impedance, timing, return continuity and current capacity separately. Zero DRC errors establish none of the other results or fabrication readiness.

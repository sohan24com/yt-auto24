# On-screen teaching presentations

Planned by one model call (`explain.plan`), validated per type, scheduled (one heavy board per scene), then drawn.

| Type | Where drawn | Validation (anything unproven is dropped) |
|---|---|---|
| Place/date, callouts, chain, scale | ASS | words/numbers from the narration; scale comparison from a fixed table |
| Timeline | ASS | dates in the narration, chronological order, full date text fitted |
| Chart (bars) / 3D columns (3+ items) | ASS / PNG | 2-4 numbers copied from the narration |
| Maths board | ASS | numbers from the narration, answer computed here, model answer only cross-checked |
| KEY TERM | ASS | narration defines the term; shown when the word is spoken |
| Pie, Line | PNG | shares / points stated in the narration; pie percentages <= 100; line x increasing |
| Q&A | PNG (2 stages) | answer comes from ONE narration sentence |
| Pros & Cons | PNG (2 stages) | both cues in the narration, each phrase grounded |
| Risk analysis | PNG (staged) | grounded; HIGH/MEDIUM/LOW only if the narration says so |
| Cutaway (schematic) | PNG | layers named in the narration in the same order |
| Case File, Evidence Frame, Map | ASS / PNG | see `explain.sanitize_casefile`, `evidence_frame.is_evidence`, `mapview` |
| KEY TAKEAWAYS | ASS | each line grounded; runs alone in a free closing scene |

Layout: 16:9 title-safe area x 96..1824, y 54..1026; text sizes are fitted (`edit.fit_size`), never clipped.
Scheduling: `explain.limit_heavy` keeps one heavy board per scene (priority: takeaways, Q&A, chart, pie, line, pros/cons,
risk, cutaway, timeline, flow, board, map); `edit.right_panel_plan` places map, case file and evidence without overlap.
Live check with the real model: run the `explainers-smoke` workflow.

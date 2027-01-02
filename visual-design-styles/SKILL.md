---
name: visual-design-styles
description: "Curated 11-style non-AI visual design library (Porcelain Editorial, Raycast, Linear, Terminal Grid TUI, Notion, Swiss Bold, Blueprint, Health Report, Lab Notes, Stepflow, Calm Green) with exact tokens, typography, motifs, and medium playbooks. Use when designing or restyling frontend web/app UI, landing pages, HTML-to-MP4 promo/explainer videos, PPT/slide decks, or infographics—especially when picking one or more specific visual styles across mediums."
---

# Visual Design Styles (11 Non-AI Design Systems)

Pick one deliberate visual world from the 11 systems below (or 2–3 complementary styles for a multi-asset campaign), commit completely to its exact surface, ink, accent, typography, radius, and chrome, and prove the rendered artifact visually before shipping.

## 11-Style Selection Matrix

| ID & Style | Polarity | Signature Visual World | Strongest Mediums | Reference |
| :--- | :---: | :--- | :--- | :--- |
| **01 · Porcelain Editorial** | Light | Warm porcelain `#FDFDFB` / pure paper `#FFFFFF` + sky-blue `#97C2EC`/`#345D82` & sand `#F3F1EB` + amber accent dot `#F5A64B` + acoustic dot-matrix vinyl halo (`Switzer` / `Geist` + `Roboto Slab 300`) | App UI, Landing Pages, Product Videos, Brand PPT | [`references/porcelain-style.md`](references/porcelain-style.md) |
| **02 · Raycast** | Dark | Matte charcoal `#07080A` + `#121316` command-palette launcher + single coral `#FF6363` caret & `esc`/`⌘K` keycaps | Dev-Tool Demos, Feature Launches, Product Videos | [`references/style-catalog.md`](references/style-catalog.md#02--raycast) |
| **03 · Linear** | Dark | Near-black `#08090A` + silver-white vertical gradient title + hairline `#0E1013` app window + restrained indigo `#5E6AD2` | Flagship Websites, Benchmarks, Executive Decks | [`references/style-catalog.md`](references/style-catalog.md#03--linear) |
| **04 · Terminal Grid TUI** | Dark | Matte terminal `#17171A` + `0px` box-drawing hairlines + `1 cell = 1 unit` memory grid + tmux status strip + 4 giant bottom KPIs | CLI Tools, Systems Profilers, Infra Videos | [`references/style-catalog.md`](references/style-catalog.md#04--terminal-grid-tui) |
| **05 · Notion** | Light | Pure white `#FFFFFF` doc + `#F7F6F3` warm callout + database table + soft pastel status pills + inline coral code spans | Cheat Sheets, Playbooks, Friendly Explainers | [`references/style-catalog.md`](references/style-catalog.md#05--notion) |
| **06 · Swiss Bold** | Light | Warm poster paper `#F8F7F3` + `0px` corners + thick `2px` black rules + giant grotesque numerals + single vermilion `#E03131` + solid black bottom bar | X/Social Scroll-Stoppers, Keynotes, Data Posters | [`references/style-catalog.md`](references/style-catalog.md#06--swiss-bold) |
| **07 · Blueprint** | Navy | Prussian CAD navy `#132D52` + dual-scale grid + proportional cross-hatched sections + `①②③` elbow leaders + dimension arrows + CAD title block | Architecture Teardowns, Hardware/Perf Deep-Dives | [`references/style-catalog.md`](references/style-catalog.md#07--blueprint) |
| **08 · Health Report** | Light | Warm archival desk `#D9D1C1` framing `#FBF8F1` clinical lab form + SVG barcode + red italic `Rx` + `[HIGH H]` flags + rotated red ink stamp | Bug/Pitfall Warnings, Audits, Diagnosis Stories | [`references/style-catalog.md`](references/style-catalog.md#08--health-report) |
| **09 · Lab Notes** | Light | Editorial magazine cream `#F8F3EB` + double-rule `ISSUE` masthead + serif drop-cap + terracotta `#C2410C` + full-width `#1C1917` dark pull-quote band | Long-Form Reviews, Investigative Tech Pieces | [`references/style-catalog.md`](references/style-catalog.md#09--lab-notes) |
| **10 · Stepflow** | Light | Cool slate-blue `#F3F6FA` + white numbered step cards `①②` + orthogonal pill-labeled flow arrows → solid deep forest-green `#0D3B2E` verdict card | Mechanism Explainers, System Workflows, Docs | [`references/style-catalog.md`](references/style-catalog.md#10--stepflow) |
| **11 · Calm Green** | Light | Warm botanical cream `#F6F4EE` + serif headlines + pine `#2D5A3D` vertical numbered timeline (`01→04`) + sage `#E6EFE8` code pills | Research Essays, Calm Comparisons, Roadmaps | [`references/style-catalog.md`](references/style-catalog.md#11--calm-green) |

## Workflow

Execute every step in order; do not skip reading the chosen style's reference tokens before writing code or slides.

1. **Choose Style & Medium**
   - If the user names one or more styles (e.g., "use Porcelain Editorial", "Swiss Bold + Blueprint"), lock those exact styles immediately.
   - If the user leaves style open: recommend the single sharpest fit from the matrix (or a 2–3 style family for multi-asset sets), state the choice in one line, and proceed unless the choice is high-cost/irreversible.
   - **Done when**: Target style(s), medium (`frontend` | `video` | `ppt`), and register (for `Porcelain Editorial`: Brand/Editorial vs App Workspace) are explicit.

2. **Load Exact Specification**
   - Read [`references/porcelain-style.md`](references/porcelain-style.md) whenever `Porcelain Editorial` is selected.
   - Read the exact style block(s) in [`references/style-catalog.md`](references/style-catalog.md) for any of styles `02–11`.
   - Read the matching section in [`references/medium-playbooks.md`](references/medium-playbooks.md) for medium-specific layout, motion, export, and font-fallback rules.
   - **Done when**: Every surface hex, ink hex, accent hex, font stack, border radius, shadow rule, and signature chrome motif is pulled directly from the reference spec—zero improvised colors or generic dark neon defaults.

3. **Craft With Authentic Restraint**
   - Establish hierarchy through typographic scale, hairline rules (`1px`/`2px`), alignment, and generous whitespace rather than wrapping every item in nested dark rounded cards.
   - Keep accents disciplined: use each style's designated accent strictly for meaning (winner, warning, focus, active state); leave healthy/neutral chrome quiet.
   - Use physical, editorial motion tailored to the style: drafting-pen `stroke-dashoffset` (Blueprint), rubber-stamp thud (Health Report), rule wipes & tabular count-ups (Swiss Bold / Calm Green), cell-by-cell fill (Terminal Grid TUI), spotlight keystrokes (Raycast), still buttons with `2–3px` arrow glide & subtle dot-ripple (Porcelain Editorial).
   - Keep numbers legible for the target viewport (for X/mobile video: key metrics `>= 18–22px`, hero numbers `>= 48px`, `36px` outer safe padding; `font-variant-numeric: tabular-nums`; `font-synthesis-weight: none`).
   - **Done when**: Implementation compiles/renders cleanly with zero placeholder text and zero leaked internal hostnames/IPs/paths (for public assets).

4. **Visual Proof Before Delivery**
   - Render real screenshots of the output (for frontend: desktop + mobile viewports; for video: 5 preview keyframes at `8%, 30%, 55%, 76%, 94%` before full encode + final `thumbnail.png`; for PPT: rendered slide PNGs).
   - Inspect every rendered image directly with your vision/file-read tool to confirm: zero clipping, zero text overlap, crisp font rendering (including CJK when present), authentic fidelity to the chosen style's palette/chrome, and clean contrast. Fix and re-render any defect before finishing.
   - **Done when**: Every rendered frame/viewport/slide has been visually inspected and passed.

## Multi-Style Campaign Pairing Presets

When producing a series of videos, slides, or marketing assets that need visual variety without chaos, pick one cohesive 3-style kit:
- **Porcelain Brand Kit (Default Product + Content)**: `Porcelain Editorial` (hero, web, product demos) + `Stepflow` (architecture/mechanism explainers) + `Swiss Bold` (high-impact data posts).
- **Hardcore Systems / Infra Kit**: `Swiss Bold` (headline data) + `Blueprint` (deep latency/memory teardowns) + `Terminal Grid TUI` (CLI tools & live profiling).
- **Editorial Research Kit**: `Linear` (flagship cross-platform benchmarks) + `Lab Notes` (investigative reviews & myth-busting) + `Calm Green` (methodical essays & timelines).
- **High-Bookmark Utility Kit**: `Health Report` (bug/config pitfall warnings) + `Notion` (copy-paste cheat sheets) + `Raycast` (rapid feature/model inspectors).

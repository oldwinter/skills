# 11-Style Curated Non-AI Visual Design Handbook

Complete token, typography, geometry, chrome, and motion reference for all 11 visual styles. Every style below is a complete, hand-crafted non-AI visual design system engineered to eliminate generic dark-neon dashboard aesthetics.

> **Universal Offline Font Availability (Linux / macOS / Headless Chromium)**
> - **Editorial Serif**: `'P052', 'C059', Georgia, 'Noto Serif CJK SC', serif` (Palatino / Century Schoolbook)
> - **Swiss / Clean Grotesque**: `'Switzer', 'Geist Variable', 'Nimbus Sans', 'Lato', 'PingFang SC', 'Noto Sans CJK SC', sans-serif`
> - **Technical Monospace**: `'JetBrains Mono', 'Ubuntu Mono', 'Liberation Mono', 'Noto Sans Mono CJK SC', monospace`
> - Always set `font-variant-numeric: tabular-nums` on live counters/tables and `font-synthesis-weight: none` to avoid faux bold.

---

## 01 · Porcelain Editorial

**Full specification**: See [`porcelain-style.md`](porcelain-style.md).
- **Quick Summary**: Dual-register human-warm light system — **Brand/Editorial** (`#FFFFFF` paper, `#F5F5F3` cards, `#F3F1EB` warm sand, `#97C2EC`/`#345D82` acoustic sky blue, `#F5A64B` warm amber accent dot, `Switzer 400/500`, concentric dot-matrix vinyl halo, pill bars) and **App Workspace** (`#FDFDFB` warm porcelain, `#F7F8F3` sidebar, `#1A1A16` ink primary CTAs, `Geist` + `Roboto Slab 300`, 11-hue Nature 15%-tint semantic tags, whisper outline shadows).
- **Use for**: Product UI, landing pages, personal-AI decks, benchmark cards, calm product videos.

---

## 02 · Raycast

- **Polarity & Vibe**: Dark developer product launcher — matte, tactile, sharp, action-oriented.
- **Palette**:
  - Canvas `#07080A` · Launcher Window `#121316` · Selected Row `#1E2026` · Hairline `rgba(255,255,255,0.10)`
  - Ink `#F5F5F7` · Muted `#8E929B` · **Single Primary Accent Coral Red `#FF6363`** · Subtle Verified Dot `#34D399` (dot/badge only, zero glow)
- **Typography**: `'Lato', 'Nimbus Sans', 'Noto Sans CJK SC', sans-serif` (bold `700` compact left headline) + `'JetBrains Mono', monospace` inside launcher rows and keycaps.
- **Geometry & Signature Chrome**:
  - Asymmetric 2-column layout: left punchy editorial thesis + bottom subtle bar; right elevated Command Palette window (`12–16px` radius, subtle elevation shadow, no neon bloom).
  - Top search bar with blinking coral `#FF6363` vertical caret + `esc` keycap; split inner body (left selectable item list with muted icon tiles + soft selected-row fill; right detail inspector with clean bars and key-value rows); bottom action bar (`Primary Action ↵ | Actions ⌘ K`).
- **Motion**: Realistic character-by-character search typing → smooth vertical selection-highlight step across rows → crisp right-pane crossfade.
- **Medium Notes**: Web (interactive command-palette hero / docs switcher) · Video (typing query + stepping through 3–4 items in 24–30s) · PPT (left headline + right launcher mockup per slide).

---

## 03 · Linear

- **Polarity & Vibe**: Dark monochrome flagship restraint — museum-grade precision, ideal for official websites and executive benchmarks.
- **Palette**:
  - Canvas `#08090A` · Framed App Panel `#0D0E11` / `#0E1013` · Hairline `rgba(255,255,255,0.08)`
  - Display Title Gradient `linear-gradient(180deg, #FFFFFF 0%, #9BA1A6 100%)` · Secondary `#8A8F98` · Dim `#5F6570`
  - **Restrained Accent Linear Indigo `#5E6AD2`** (primary winner bar / active segment) + neutral silver-white `#E5E7EB` & slate `#4B5563` for secondary bars. Zero neon blur.
- **Typography**: `'Lato', 'Nimbus Sans', 'Noto Sans CJK SC', sans-serif` (weight `600`, tight `-0.025em`) + `'JetBrains Mono', monospace` tabular figures.
- **Geometry & Signature Chrome**:
  - Wide executive header (`03 · Section Label`, silver-gradient headline, concise right-aligned thesis) above 1 or 2 ultra-clean hairline app windows (`10–12px` radius) with subtle segmented toggle pills (`512 Decode | 200K Prefill`), thin row dividers, diagonal-hatched cost/delta bars, and micro status check dots.
- **Motion**: Quiet `350ms` cubic-out bar extensions, crisp segmented-tab switch, subtle opacity reveals.
- **Medium Notes**: Web (flagship product & benchmark portals) · Video (serene multi-dimension hardware tradeoffs) · PPT (board/executive dark keynotes).

---

## 04 · Terminal Grid TUI

- **Polarity & Vibe**: Authentic matte terminal TUI — zero rounded SaaS fluff, high information density, engineered for CLI/infra audiences.
- **Palette**:
  - Canvas `#17171A` · Pane Fill `#1C1C20` · Sharp Border `#303038`
  - Text `#E4E4E7` · Dim `#71717A`
  - Muted TUI Semantic Cells: Lavender `#A78BFA` (active tab / hero emphasis), Steel Blue `#60A5FA` (GPU / primary blocks), Sage `#6EE7B7` (RAM / pass), Amber `#FBBF24` (warning), Rose `#F87171` (bottleneck).
- **Typography**: `'JetBrains Mono', 'Ubuntu Mono', monospace` everywhere inside TUI panes; bold `'Lato'`/`'Nimbus Sans'` for left thesis & 4 giant bottom KPI numerals.
- **Geometry & Signature Chrome**:
  - **`0px` border-radius on every pane and cell**, zero drop shadows.
  - Top 1-line terminal bar (`■ tool-name | 09 · TOPIC` + right legend strip).
  - Iconic **`1 cell = 1 GB` (or `1 unit`) rectangular grid map** filling block-by-block, inner sidebar (`devices` / `pipeline`), tabbed pane header (`[doctor] [watch] [200k-kv]`), tmux-style solid colored status bar at pane bottom, and **4 giant crisp KPI numerals** anchored across the bottom band.
- **Motion**: Cell-by-cell grid lighting, live tab switches, streaming monospace log lines, clean KPI count-ups.
- **Medium Notes**: Web (developer/CLI landing pages, live observability views) · Video (profiler/CLI demos, keep text `>= 14–16px` on video) · PPT (engineering deep-dive talks).

---

## 05 · Notion

- **Polarity & Vibe**: Pure white friendly workspace document — zero intimidation, approachable, highest readability for guides & cheat sheets.
- **Palette**:
  - Page `#FFFFFF` · Callout / Code Fill `#F7F6F3` · Hairline `#E9E9E7`
  - Ink `#37352F` · Secondary `#787774`
  - Authentic Notion Pastel Status Pills: Green `#DBEDDB` (`#1C3829`), Blue `#D3E5EF` (`#183347`), Yellow `#FDECC8` (`#402C1B`), Pink `#FFE2DD` (`#5D1715`); Inline Code `#F1F1EF` with coral text `#EB5757`.
- **Typography**: `'Lato', 'Liberation Sans', 'Noto Sans CJK SC', sans-serif` + `'JetBrains Mono', monospace` for inline code & Shell blocks.
- **Geometry & Signature Chrome**:
  - Top subtle breadcrumb (`Workspace / Playbook / Page`), thin-stroke line-art icon, bold `#37352F` title, warm `#F7F6F3` callout with lightbulb/icon, toggle triangles (`▸` / `▾`), authentic **Notion Database Table** (column property icons, clean horizontal row lines, pastel pill tags), and clean gray Shell code block.
- **Motion**: Toggle disclosures opening cleanly, database rows checking off sequentially, subtle proportional bar shrink/expand.
- **Medium Notes**: Web (docs, onboarding, interactive playbooks) · Video (quick 20–25s practical tips & cheat sheets) · PPT (internal workshops, GTM handbooks).

---

## 06 · Swiss Bold

- **Polarity & Vibe**: International Typographic Style poster — maximum contrast, legible from across a conference hall or tiny mobile timeline.
- **Palette**:
  - Poster Paper `#F8F7F3` · Ink Black `#111111` · Secondary `#4B4B4B` · Muted `#78756E` · Rule `#D6D3CB`
  - **Single Accent Vermilion Red `#E03131`** · Bottom Full-Width Solid Black `#111111` summary band (white text).
- **Typography**: `'Nimbus Sans', 'Lato', 'Noto Sans CJK SC', sans-serif` (ultra-bold `800–900` giant display numerals `72–110px`, tight `-0.03em` tracking) + `'JetBrains Mono', monospace` for crisp `[measured]` black tag stamps and micro-headers.
- **Geometry & Signature Chrome**:
  - **`0px` border-radius everywhere**. Thick `2px` black horizontal dividers, stark solid-black vs vermilion-red shared-scale vertical or horizontal bars (with crisp dashed limit lines), strict column grid, heavy black bottom 4-column summary ticker.
- **Motion**: Crisp left-to-right rule wipes (`clip-path`), bold vertical bar rises, snapping giant numerals, hard red-accent callouts.
- **Medium Notes**: Web (bold announcement pages, launch metrics) · Video (X scroll-stopping data comparisons & contrarian takes) · PPT (keynote main-stage decks).

---

## 07 · Blueprint

- **Polarity & Vibe**: Architectural / mechanical CAD engineering drawing — unmistakable technical authority and visual distinction.
- **Palette**:
  - Prussian Blueprint Navy `#132D52` / `#16325A` · Fine Grid `#1E4172` · Major Grid `rgba(238,245,252,0.12)`
  - Drafting White `#EEF5FC` · Pale Cyan `#93C5FD` · **Critical Dimension Yellow `#F4C430`** · Failure Callout Coral `#FB7185` (sparingly).
- **Typography**: `'JetBrains Mono', 'Ubuntu Mono', monospace` for all CAD annotations, scale stamps, dimensions, and title block + bold `'Nimbus Sans'`/`'Lato'` for top blueprint title.
- **Geometry & Signature Chrome**:
  - Full-canvas dual-scale orthogonal drafting grid + double-line outer frame (`1.5px solid rgba(238,245,252,0.45)`).
  - Top engineering metadata (`DWG. ARCH-01 · SCALE 1 MS = 2.4 PX · REV 2026-12`).
  - Proportional cross-sections filled with **45° diagonal architectural cross-hatching**, **double-headed dimension arrows** (`|← 268.6 ms (54.3%) →|`), **numbered circular leader callouts `① ② ③`** with crisp 90° elbow lines, `DETAIL B` dashed callout insets, and a **6-column CAD Engineering Title Block** pinned across the bottom (`TITLE | PROJECT | HARDWARE | VERDICT | DATE | SHEET`).
- **Motion**: Drafting-pen `stroke-dashoffset` outline & leader drawing, cross-hatch sweep fills, caliper arrow expansion.
- **Medium Notes**: Web (systems architecture docs, interactive hardware diagrams) · Video (millisecond/byte-level performance teardowns) · PPT (technical architecture reviews).

---

## 08 · Health Report

- **Polarity & Vibe**: Physical clinical lab panel & prescription form — high storytelling power, unforgettable for audits, pitfalls, and diagnoses.
- **Palette**:
  - Warm Archival Desk Surround `#D9D1C1` · Clinical Paper Sheet `#FBF8F1` · Paper Edge `#C4B9A6` · Table Tint `#F0EBE1`
  - Ink `#1C1917` · Secondary `#57534E` · Clinical Alert Crimson `#B91C1C` · Clinical Healthy Pine `#2F6F4E` · Amber Caution `#B45309`.
- **Typography**: `'C059', 'Liberation Serif', 'Noto Serif CJK SC', serif` (clinical masthead + red bold italic **`Rx`** prescription emblem) + `'Lato', sans-serif` + `'JetBrains Mono', monospace` for barcode IDs, clinical values, and flags.
- **Geometry & Signature Chrome**:
  - Physical paper sheet inset cleanly inside `#D9D1C1` desk margin with hairline shadow.
  - Real crisp **SVG vertical barcode** top-right (`NO. LAB-04-...`), structured specimen metadata row, numbered clinical panels (`1 · PRESENTING FINDINGS`, `2 · DIAGNOSIS & PRESCRIPTION`) with square status boxes (`[PASS ✓]`, `[HIGH H]`, `[WARN !]`), diagonal-hatched loss bars, and an iconic **rotated circular red rubber ink stamp** (`NO-GO` / `MEASURED` / `VERIFIED`).
  - **Legibility rule (video/PPT)**: Keep clinical form feel while holding primary metrics & findings at `>= 18px` so small table details stay effortless to read on phones/projectors.
- **Motion**: Sequential lab-row reveal → warning flag highlight → physical rubber-stamp thud (`scale 1.38 -> 1.0`, slight rotation settle).
- **Medium Notes**: Web (diagnostic reports, system health audits) · Video (config/bug warning stories & myth-busting) · PPT (postmortems, audit readouts).

---

## 09 · Lab Notes

- **Polarity & Vibe**: Independent print science/tech magazine editorial — opinionated, cultured, authoritative, human.
- **Palette**:
  - Warm Editorial Cream `#F8F3EB` · Ink Charcoal `#1C1917` · Body `#44403C` · Muted `#78716C` · Rule `#D6CEC2`
  - **Signature Terracotta Rust `#B83A18` / `#C2410C`** (giant numbers, drop-caps, italic sub-heds, `WE FOUND` labels) · Deep Pine `#2D5A3D` (for rare pass contrasts)
  - **Full-Width Dark Pull-Quote Band `#1C1917`** along the bottom with terracotta `“` marks and warm cream italic quote.
- **Typography**: `'P052', 'C059', 'Noto Serif CJK SC', serif` (authoritative headlines, italic decks, terracotta drop-caps) + `'Lato', sans-serif` + `'JetBrains Mono', monospace` for square `[MEASURED]` / `[HOLD]` print stamps.
- **Geometry & Signature Chrome**:
  - Top magazine masthead (`LAB NOTES` left / `ISSUE XX · MONTH YEAR` right) above a classic **thick `2px` + thin `1px` double rule**.
  - Editorial 2- or 3-column spread separated by thin vertical hairlines, strikethrough `EXPECTED` vs terracotta `WE FOUND` pairs, crisp horizontal neutral/terracotta bars, and the solid `#1C1917` bottom pull-quote band. Leave generous margins so spreads never feel crammed.
- **Motion**: Clean magazine spread crossfades, strikethrough line draw, dark pull-quote band reveal.
- **Medium Notes**: Web (essays, investigative product comparisons, engineering blogs) · Video (balanced "hype vs reality" deep reviews) · PPT (thought-leadership & research briefings).

---

## 10 · Stepflow

- **Polarity & Vibe**: Crystal-clear instructional mechanism diagram — explains "how and why" faster than any other style.
- **Palette**:
  - Soft Slate-Blue Canvas `#F3F5F9` / `#F3F6FA` · Step Cards `#FFFFFF` (`1px solid #DCE3EE`) · Soft Blue Header Tint `#EFF6FF` · Soft Amber Header Tint `#FFF7ED`
  - Ink `#0F172A` · Muted `#475569` · **Royal Cobalt `#2563EB`** (numbered badges `① ②`, primary path) · Warm Amber `#D97706` (secondary/bottleneck branch)
  - **Signature Solid Deep Forest-Green Hero Result Card `#0D3B2E`** (crisp white text + mint `#6EE7B7` verdict numerals + translucent dark-green inset boxes).
- **Typography**: `'P052', Georgia, serif` or clean `'Lato'` two-tone headline (black + cobalt keyword) + `'Lato', sans-serif` + `'JetBrains Mono', monospace` for flags & metrics.
- **Geometry & Signature Chrome**:
  - Left-to-right visual pipeline: numbered circle badge `①` input/system card → clean orthogonal SVG elbow connectors carrying white rounded pill labels (`2 draft paths`, `paired A/B`) → `②` parallel branch cards → **`3 · RESULT` deep forest-green solid card** on the right.
- **Motion**: Sequential left-to-right step illumination, animated SVG arrow path draw, final deep-green result card reveal.
- **Medium Notes**: Web (how-it-works sections, architecture docs) · Video (algorithmic / pipeline / causal explainers) · PPT (product demos, onboarding, technical sales).

---

## 11 · Calm Green

- **Polarity & Vibe**: Quiet, unhurried, deeply trustworthy editorial note — calm authority where any contrast stands out effortlessly.
- **Palette**:
  - Warm Cream Paper `#F6F4EE` · Ink `#1F2922` · Muted `#5C645E` · Hairline `#DDD8CC`
  - **Botanical Pine Green `#2D5A3D`** (active timeline nodes, headings, positive curves/bars) · Soft Sage `#E6EFE8` (inline code tags & calm wash highlights) · Muted Terracotta `#B84233` (used strictly for one critical warning/cliff).
- **Typography**: `'P052', 'Liberation Serif', 'Noto Serif CJK SC', serif` (two-tone charcoal + pine serif display headlines) + `'Lato', sans-serif` + `'JetBrains Mono', monospace` inside sage pills.
- **Geometry & Signature Chrome**:
  - Generous quiet whitespace, thin top/bottom hairlines, **numbered circular vertical timeline (`01 → 02 → 03 → 04`)** joined by a crisp `1.5px` pine stem, clean botanical SVG curves or ledger tables, sage-tinted inline command/parameter tags.
- **Motion**: Smooth vertical timeline step progression, calm `stroke-dashoffset` curve drawing, subtle opacity settles.
- **Medium Notes**: Web (manifestos, pricing philosophy, research summaries) · Video (scientific findings, calm curve/trend stories) · PPT (strategy reviews, investor/partner narratives).

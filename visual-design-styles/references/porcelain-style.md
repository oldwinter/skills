# 01 · Porcelain Editorial Style Specification

Dual-register light design system pairing pure white editorial paper and acoustic sky-blue/sand accents (Register A) with a warm porcelain application workspace and whisper-soft outline depth (Register B).

## Design Philosophy

1. **Quiet by default**: Chrome carries no loud brand color. A thing that works says nothing; only what needs the user's attention is colored.
2. **Neutral surfaces; signature motifs stay quiet**: Pure white paper and warm porcelain carry the layout. Acoustic dot-matrix patterns (vinyl halo, 4-bar signal LEDs, dotted device links) act as a subtle signature—never a full-page wallpaper grid.
3. **Targets stay physically still**: On hover, buttons and cards do not jump or grow drop-shadows; only directional arrow glyphs glide `2–3px` (`160ms cubic-bezier(.2,.7,.3,1)`).
4. **Human warmth via two restrained accents**: Warm amber accent dot (`#F5A64B` / `#FDA946`) in the optional mark or live pulse + calm acoustic sky blue (`#97C2EC` / `#345D82`) and warm sand (`#F3F1EB` / `#D6D0C2`) for editorial emphasis.

## Optional Brand Mark Pattern (Dark Rounded Tile + Warm Amber Dot)

- Dark rounded app tile (`#141414`), crisp curved warm-ivory monogram (`#F6F5F1`), and a nestled warm amber accent dot (`#FDA946` / `#F5A64B`).
- Wordmark pairing: geometric lowercase wordmark in `#1F1F1F` directly following the dark rounded tile, or dark tile mark + quiet domain label in the footer.

---

## Two Registers (Pick by Medium)

### Register A — Porcelain Brand & Editorial (Landing Pages, X Videos, PPT Decks, Benchmarks)

Best for external storytelling, hero sections, benchmark comparisons, feature explainers, and pitch decks.

#### Color Tokens (`:root`)
```css
:root {
  --porcelain-paper: #FFFFFF;        /* Primary canvas */
  --porcelain-surface: #F5F5F3;      /* Light neutral cards & tables */
  --porcelain-sand-soft: #F3F1EB;    /* Warm stone secondary cards & workspace frame */
  --porcelain-sand: #D6D0C2;         /* Secondary pill buttons, baseline bars, dividers */
  --porcelain-sand-ink: #57544D;     /* Secondary label ink on sand */
  --porcelain-ink: #1F1F1F;          /* Primary headings & body */
  --porcelain-body-soft: #3A3E43;    /* Long-form editorial paragraphs */
  --porcelain-muted: #62676D;        /* Secondary captions & axis labels */
  --porcelain-line: #E4E3DE;         /* Crisp 1px hairlines */

  /* Signature Acoustic Sky-Blue Quartet */
  --porcelain-sky: #97C2EC;          /* Primary pill buttons & highlight bars */
  --porcelain-sky-hover: #82B4E4;
  --porcelain-sky-soft: #E8F1FA;     /* Tinted callouts, hero chips, highlighted column */
  --porcelain-sky-ink: #345D82;      /* Accent headline word, 96px figures, kickers, focus */

  /* Warm Accent Dot & Quiet Material Cues */
  --porcelain-amber: #F5A64B;        /* Tiny mark dot / live status pulse ONLY */
  --porcelain-graph-bg: #F7F7F5;     /* Subtle graph-paper workbench surface */
  --porcelain-blue-wash: #F5F9FB;    /* Subtle cool-paper diagram wash */
}
```

#### Typography (Register A)
- **Primary Web Stack**: `'Switzer', 'Helvetica Neue', Arial, 'PingFang SC', 'Noto Sans CJK SC', sans-serif`
- **Offline Linux / Playwright Fallback**: `'Lato', 'Nimbus Sans', 'Noto Sans CJK SC', sans-serif` (keep `font-weight: 400` or `500` — never heavy `800`/`900` posters; Porcelain Editorial stays calm and airy).
- **Scale & Tracking**:
  - Hero Display: `56–88px`, weight `400–500`, tracking `-0.045em` to `-0.055em`, line-height `1.04–1.08`. Emphasize ONE key word in `--porcelain-sky-ink` (`#345D82`) or dot-matrix text fill.
  - Section Heading: `36–54px`, weight `400–500`, tracking `-0.035em`, line-height `1.12`.
  - Giant Metric Figure: `76–96px`, weight `500`, tracking `-0.06em`, color `--porcelain-sky-ink`, `font-variant-numeric: tabular-nums`.
  - Body: `16px`, weight `400`, line-height `1.6`, color `#3A3E43`.
  - Kicker / Label: `12–13px`, weight `500`, uppercase, tracking `+0.04em`, color `--porcelain-sky-ink` or `--porcelain-muted`.

#### Signature Motifs & Geometry (Register A)
- **Dot-Matrix Acoustic Vinyl Halo**: Concentric radial dot rings (`radial-gradient` / Canvas dots in `#97C2EC` outer + `#D6D0C2` inner label) cropped subtly on the right or left edge of hero/cover frames—never behind dense tables or body paragraphs.
- **Dotted Signal LEDs & Connectors**: 4-to-7 tiny vertical columns of `3px` dots (`#97C2EC`) pulsing gently during active states; `3px` dotted horizontal lines connecting local device nodes to agent nodes.
- **Comparison Bars**: Rounded pill tracks (`height: 12px`, `border-radius: 999px`, `#FFFFFF` track inside `#F5F5F3` card); baseline bars in warm `--porcelain-sand` (`#D6D0C2`), primary/winner bar in `--porcelain-sky` (`#97C2EC`) with `#345D82` tabular number.
- **Card & Pill Radii**: Generous organic roundness—`20–24px` section cards, `28px` workspace frame (`#F3F1EB` padded outer shell around crisp white inner panels), `16px` callouts/accordions, `999px` full-pill buttons & chips (`border: 1px solid #E4E3DE` or borderless `#E8F1FA`).
- **Editorial Callout (`.ed-tldr`)**: `#E8F1FA` background, `1px solid rgba(52,93,130,0.18)`, `4px solid #345D82` left border, `20px` radius.

---

### Register B — Porcelain App & Workspace UI

Best for product UI, web applications, desktop windows, chat/agent interfaces, settings panels, and authentic app screenshots inside videos/slides.

#### Color Tokens (`:root`)
```css
:root {
  --workspace-bg: #FDFDFB;             /* hsl(60 20% 99%) warm porcelain canvas */
  --workspace-surface: #FFFFFF;        /* Pure white cards, modals, composers */
  --workspace-sidebar: #F7F8F3;        /* hsl(75 23% 96.5%) warm parchment sidebar */
  --workspace-muted: #F4F4EE;          /* hsl(60 16% 95%) soft pill/bubble tint */
  --workspace-secondary: #F4F4F6;      /* hsl(240 4.8% 95.9%) subtle control fill */
  --workspace-ink: #1A1A16;            /* hsl(60 8% 9.4%) warm obsidian ink (also primary CTA) */
  --workspace-ink-secondary: #403F38;  /* hsl(53 7% 23.7%) */
  --workspace-muted-ink: #737266;      /* hsl(55 6% 42.5%) */
  --workspace-border: #ECECE8;         /* hsl(72 9% 92%) */
  --workspace-border-hover: #DCDCD5;   /* hsl(72 9% 85%) */

  /* Semantic Status (quiet—used ONLY when attention is required) */
  --workspace-info: #0876CE;           /* hsl(207 92% 42%) links, mentions */
  --workspace-success: #4F842E;        /* hsl(98 48% 35%) */
  --workspace-warning: #C77A00;        /* hsl(37 100% 39%) */
  --workspace-danger: #C63B0C;         /* hsl(14 89% 41%) destructive & unread badge */
  --workspace-voice-end: #E52E3B;      /* Voice call end button */

  /* Nature Palette (15% tint surface + solid ink text for file/category tags) */
  --nature-sun: #D95B31;               /* PDF / warm alert */
  --nature-lavender: #A17CB9;          /* Code */
  --nature-acorn: #B88022;             /* Slides / presentation */
  --nature-bluebell: #698CC7;          /* Document */
  --nature-grass: #5E9662;             /* Sheet / data */
  --nature-butter: #A08E00;            /* Archive */
  --nature-rain: #4E9BA2;              /* Universal / media */
  --nature-lake: #509578;
  --nature-lichen: #839127;
  --nature-fawn: #B07F77;
  --nature-bubblegum: #DF5583;

  /* Whisper-soft outline shadows (no heavy dark drop shadows) */
  --workspace-shadow-outline: 0 0 0 1px rgba(26, 25, 26, 0.05);
  --workspace-shadow-sm: 0 0 0 1px rgba(26, 25, 26, 0.05), 0 1px 3px rgba(0, 0, 0, 0.04);
  --workspace-shadow-md: 0 0 0 1px rgba(26, 25, 26, 0.05), 0 2px 8px rgba(0, 0, 0, 0.06);
  --workspace-shadow-lg: 0 0 0 1px rgba(26, 25, 26, 0.05), 0 4px 16px rgba(0, 0, 0, 0.07);
}
```

#### Typography & Dual-Voice Headlines (Register B)
- **UI Sans**: `'Geist Variable', 'PingFang SC', 'Noto Sans SC Variable', system-ui, sans-serif` (offline fallback: `'Lato', 'Noto Sans CJK SC', sans-serif`)
  - Refined variable weights: normal `400`, medium `470`, semibold `580`, bold `640`; `font-synthesis-weight: none`.
- **Light Slab Serif Accent**: `'Roboto Slab Variable', Georgia, serif` at **`font-weight: 300`** (offline fallback: `'P052', 'C059', Georgia, serif` light/regular).
  - **Signature Auth/Hero Dual-Voice Pattern**: Line 1 in crisp sans `580` (`letter-spacing: -0.04em`), Line 2 directly beneath in light slab `300` (`letter-spacing: -0.03em`) over a faint `2.5rem` white/warm grid (`rgba(26,26,22,0.045)`) that softly fades into pure porcelain paper.
  - Han text inside slab headings uses the same sans Han face (`PingFang SC` / `Noto Sans SC`) so Chinese stays harmonious with the UI.

#### Radii & Motion Physics (Register B)
- **Radii**: Controls `6px`, buttons & list rows `8px`, cards & chat bubbles `12px`, panels/modals/composers `16px`, pills `999px`.
- **Chat & Dialog Grammar**: Plain dialogs = title + one sentence + at most two buttons (no tinted boxes, badges, or bullet clutter). User chat bubble = `#1A1A16` ink with `#FFFFFF` text; Agent bubble = `hsl(60 16% 95% / 0.7)` soft porcelain; Decision/file cards = crisp white `#FFFFFF` with `16px` padding and `--workspace-shadow-md`.
- **Motion**: `150ms cubic-bezier(0.4, 0, 0.2, 1)` micro transitions; `240ms cubic-bezier(0.22, 1, 0.36, 1)` critically-damped zero-overshoot rise; `cubic-bezier(0.16, 1, 0.3, 1)` spring entrance.

---

## Medium Recipes for Porcelain Editorial

### 1. Frontend (Web / App / Landing)
- **Marketing / Docs / Launch Page**: Use Register A (`#FFFFFF` paper, `#F5F5F3` & `#E8F1FA` cards, `#97C2EC` primary pill CTA, `#345D82` accent word & comparison column, right-edge acoustic dot-matrix vinyl halo, `Switzer` 400/500).
- **Interactive App / Dashboard / Console**: Use Register B (`#FDFDFB` canvas, `#F7F8F3` sidebar, `#FFFFFF` main surface with `0 0 0 1px #1a191a0d` outline shadow, `#1A1A16` primary actions, Nature Palette 15% tints for tags, `Geist` + `Roboto Slab 300`).

### 2. 1080p30 Promo / Explainer Video
- **Canvas**: `#FFFFFF` pure paper or `#FDFDFB` warm porcelain with an ultra-subtle fading dot-matrix vinyl ring (`#97C2EC` + `#D6D0C2`) anchored off the right or bottom-right edge (never covering text).
- **Header**: Top-left dark rounded tile + `#F5A64B` amber dot mark (or plain wordmark), top-right soft `#F3F1EB` pill tag with tiny `#F5A64B` dot.
- **Visual Centerpiece**: Rounded `#F5F5F3` / `#E8F1FA` / `#F3F1EB` split cards (`20–24px` radius), giant `#345D82` tabular-nums hero counter (`88–96px`), smooth rounded pill bars (`#97C2EC` vs `#D6D0C2`) filling once with `cubic-bezier(.2,.7,.2,1)`, plus a clean `#F3F1EB` padded workspace window frame when showing live chat/agent flows.
- **Motion Signature**: Gentle dotted signal-bar pulse + single smooth fill of comparison bars + quiet `240ms` upward fade-in (`translateY(14px -> 0)`), zero neon flicker.

### 3. 16:9 PPT / Slide Deck
- **Cover Slide**: Pure `#FFFFFF` paper, left-aligned generous headline (`56–72px`, weight `500`, `-0.045em`) with ONE key concept in `#345D82`, 2-line muted lead (`#62676D`), pill metadata chips along bottom hairline (`#E8F1FA` + `#F3F1EB`), right-edge concentric dot-matrix vinyl graphic (`#97C2EC` / `#D6D0C2`).
- **Data / Benchmark Slide**: 5:7 two-column light-card grid (`#F5F5F3`), giant `#345D82` KPI figure + category pills on left, horizontal pill speed bars (`#97C2EC` vs `#D6D0C2`) on right, plus two soft bottom highlight stat tiles (`#E8F1FA` sky-soft + `#F3F1EB` sand-soft).
- **Comparison Table Slide**: Rounded `#FFFFFF` table (`18px` radius, `1px solid #E4E3DE`), highlighted primary/recommended column in `rgba(232,241,250,0.36)` with `#E8F1FA` / `#345D82` header.

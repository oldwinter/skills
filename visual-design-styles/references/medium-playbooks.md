# Medium Playbooks (Frontend · 1080p Video · 16:9 PPT)

Concrete production rules for applying any of the 11 visual styles across Frontend UI, HTML-to-MP4 Videos, and PPT/Slide Decks.

---

## 1. Frontend (Web Apps, Landing Pages, Dashboards)

### Architecture
- Define the chosen style's exact colors, typography, radii, and shadows in `:root` CSS custom properties FIRST; never scatter raw arbitrary hex values across components.
- Preserve responsive ergonomics (`375px` mobile, `768px` tablet, `1280px+` desktop), keyboard focus rings (`:focus-visible`), `@media (prefers-reduced-motion: reduce)`, and `@media (forced-colors: active)`.
- For **Porcelain Editorial App UI**: follow Register B (warm porcelain workspace); keep settings and chrome colorless when healthy; reserve color strictly for warnings, errors, mentions, or semantic file tags (Nature Palette at 15% tint).
- For **Porcelain Editorial Marketing / Docs**: follow Register A (pure `#FFFFFF` paper, `#F5F5F3`/`#E8F1FA`/`#F3F1EB` cards, `#97C2EC`/`#345D82` sky accents, dot-matrix vinyl edge graphic, still buttons with `2–3px` arrow glide).

### Verification Gate
- Capture and inspect real rendered screenshots at both desktop (`1440×900`) and mobile (`390×844`) viewports; confirm zero horizontal overflow, zero console errors, readable contrast (`>= 4.5:1` body text), and faithful style tokens.

---

## 2. Motion Videos (1920×1080 @ 30fps H.264 MP4)

### Deterministic HTML-to-MP4 Pipeline (Zero Jank, Zero Dropped Frames)
1. Author a self-contained `scene.html` sized to logical `1280×720` (`overflow: hidden; width: 1280px; height: 720px`) rendered at `device_scale_factor=1.5` → crisp **`1920×1080` Full HD**.
2. Drive **every animation deterministically** from `window.__renderFrame(t, duration)` (`t` in seconds, `0..duration`, stepping `1/30s` per frame) using eased math (`easeOutCubic`, `easeInOutCubic`). Avoid wall-clock CSS `@keyframes` or `requestAnimationFrame` for final capture so timing never drifts.
3. Discover Playwright-managed or system Chromium automatically (never hardcode a machine-local browser binary path), and pipe JPEG frames (`quality=93`) straight into `ffmpeg`:
   ```bash
   ffmpeg -y -f image2pipe -vcodec mjpeg -framerate 30 -i - \
     -c:v libx264 -preset fast -crf 18 -pix_fmt yuv420p -movflags +faststart out.mp4
   ```
   (H.264 `yuv420p` + `+faststart` plays cleanly on X/Twitter, iOS, Android, macOS QuickTime, Chrome, Safari, Slack, Discord, and Notion.)

### Pacing & Mobile-Feed Legibility
- **Sweet-spot duration**: `24–34s` for X/social autoplay (3 distinct acts: Hook/Claim → Visual Proof or Twist → Bookmarkable Takeaway Card).
- **Silent readability**: Design for muted autoplay—zero voiceover dependency; every act communicates its point in `<= 3s`.
- **Safe typography floor**: Key metrics `>= 18–22px`, hero numbers `>= 48–96px`, captions `>= 13–14px`, outer safe padding `>= 36px` so platform playback controls never obscure bottom HUD/title blocks.
- **No static dead zones**: Keep subtle purposeful movement alive (counters easing, bars filling once, drafting lines drawing, cursors typing, stamps landing, gentle dot-signal pulse).

### Verification Gate (Mandatory 2-Stage Loop)
1. **Preview Pass**: Render 5 keyframes (`8%, 30%, 55%, 76%, 94%` of duration) FIRST and inspect ALL 5 via vision/image read. Fix any clipping, overlap, cramped table, small text, or style drift.
2. **Full Render & Probe**: Render final 1080p30 MP4 + `thumbnail.png`, verify `ffprobe` (`h264`, `yuv420p`, `1920x1080`, `30/1`), `ffmpeg -v error -i out.mp4 -f null -` (`0` errors), zero console errors, and inspect `thumbnail.png`.

---

## 3. PPT & Slide Decks (16:9 Presentation Exports)

### Authoring Workflow
- **Highest visual fidelity path**: Design each slide as a crisp `1920×1080` HTML canvas rendered via Playwright Chromium (discovered automatically via Playwright or system PATH) at `device_scale_factor=2` → **4K `3840×2160` PNG slides**, then assemble into a standard 16:9 `.pptx` (`13.333 × 7.5 in`) via `python-pptx` (each slide image full-bleed) — OR generate native editable `python-pptx` shapes/text using the exact hex/font tokens from [`porcelain-style.md`](porcelain-style.md) / [`style-catalog.md`](style-catalog.md) when downstream manual text editing in PowerPoint/Keynote is explicitly requested.
- **Slide Density Discipline**:
  - One clear thesis per slide; title states the conclusion, not a generic label ("3.25-bit beats 5.51-bit on 24GB", not "Quantization Results").
  - Preserve generous whitespace (`>= 48px` outer margin at 1080p) and consistent running header/footer chrome across all slides in a deck.
  - Pair each slide's visual layout to its information shape: comparison table (`Notion` / `Porcelain Editorial` / `Linear`), proportional bar/scale chart (`Swiss Bold` / `Porcelain Editorial` / `Blueprint`), step diagram (`Stepflow`), timeline (`Calm Green`), diagnostic audit (`Health Report`), editorial proof + quote (`Lab Notes`).

### Verification Gate
- Visually inspect every exported slide PNG using your vision/file-read tool to confirm clean typography, aligned grids, zero overflow, and crisp contrast before delivering the `.pptx` or PDF.

---

## 4. Public Sanitization Checklist (External Decks, Videos & Web)

Before publishing any external asset, verify zero leaks of:
- Internal hostnames (`gpu-host-01`, `workstation-dev`, etc.) → replace with commercial hardware names (`NVIDIA RTX 4090 24GB`, `Apple Silicon Ultra`, `NVIDIA Workstation GPU`).
- Private LAN IPs (RFC 1918 addresses such as `10.x.x.x` or `172.16.x.x`), local filesystem paths (`/path/to/workspace`, machine-specific home or data mount paths), private Git URLs, internal ticket IDs (`PROJ-123`, `item:*`).
- Generic hype clichés ("game-changer", "revolutionary", "delve", "buckle up", "let's dive in").

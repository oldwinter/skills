#!/usr/bin/env node
// Render slide HTML files to PNG and refuse to screenshot until every
// non-CJK web font face has loaded (Google Fonts can fail silently and the
// Latin text then falls back to a CJK face with no error).
//
//   node render.cjs slide.html [more.html ...]   -> slide.png next to each file
//   node render.cjs --check                      -> verify Playwright + Chromium
//
// Env: PLAYWRIGHT_CORE  module path or name (default "playwright-core")
//      CHROMIUM_PATH    browser executable (default: Playwright's own)
//      SLIDE_W, SLIDE_H CSS viewport (default 1920x1080); SLIDE_SCALE (default 2)
const fs = require('fs');
const path = require('path');
const { pathToFileURL } = require('url');

function positiveNum(raw, fallback, name) {
  if (raw === undefined || raw === '') return fallback;
  const val = Number(raw);
  if (!Number.isFinite(val) || val <= 0) {
    console.error(`render.cjs: invalid ${name}: ${raw}`);
    process.exit(2);
  }
  return val;
}

function positiveInt(raw, fallback, name) {
  const val = positiveNum(raw, fallback, name);
  if (!Number.isInteger(val)) {
    console.error(`render.cjs: invalid ${name} (must be integer): ${raw}`);
    process.exit(2);
  }
  return val;
}

function outputPathFor(inp) {
  return /\.html?$/i.test(inp) ? inp.replace(/\.html?$/i, '.png') : `${inp}.png`;
}

// Match CJK font families without misclassifying Latin small-caps fonts (e.g. "Cormorant SC").
// Kept in sync with vendor_fonts.py `CJK` (verified by test_scripts.py).
const CJK_RE = /\b(CJK|JP|KR|HK)\b|\b(?:Sans|Serif|Mono|Hei|Song|Kai|FangSong|Ming)\s+(?:SC|TC)\b|(?:Source\s+Han|PingFang|Hiragino|Microsoft\s+YaHei|HarmonyOS\s+Sans|WenQuanYi|ZCOOL|LXGW|MiSans|Alibaba|Ma\s+Shan\s+Zheng|Long\s+Cang|Zhi\s+Mang\s+Xing|SimHei|SimSun)/i;

const W = positiveInt(process.env.SLIDE_W, 1920, 'SLIDE_W');
const H = positiveInt(process.env.SLIDE_H, 1080, 'SLIDE_H');
const SCALE = positiveNum(process.env.SLIDE_SCALE, 2, 'SLIDE_SCALE');
const TRIES = positiveInt(process.env.SLIDE_TRIES, 6, 'SLIDE_TRIES');

(async () => {
  const args = process.argv.slice(2);
  if (!args.length) {
    console.error('usage: node render.cjs --check | slide.html [more.html ...]');
    process.exit(2);
  }

  let chromium;
  const modName = process.env.PLAYWRIGHT_CORE || 'playwright-core';
  try {
    ({ chromium } = require(modName));
  } catch (err) {
    console.error(`render.cjs: cannot load ${modName} (set PLAYWRIGHT_CORE): ${err.message}`);
    process.exit(2);
  }

  const opts = process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {};
  let browser;
  try {
    browser = await chromium.launch(opts);
  } catch (err) {
    console.error(`render.cjs: failed to launch Chromium: ${err && err.message || err}`);
    process.exit(1);
  }
  let failed = 0;
  try {
    if (args[0] === '--check') {
      console.log('ok', browser.version());
      return;
    }
    const cjkSource = CJK_RE.source;
    for (const f of args) {
      const inp = path.resolve(f);
      let isFile = false;
      try {
        isFile = fs.statSync(inp).isFile();
      } catch {
        isFile = false;
      }
      if (!isFile) {
        failed++;
        console.error(`${f}: file not found`);
        continue;
      }
      const out = outputPathFor(inp);
      const fileUrl = pathToFileURL(inp).href;
      let done = false;
      for (let i = 1; i <= TRIES && !done; i++) {
        const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: SCALE });
        try {
          await page.goto(fileUrl, { waitUntil: 'networkidle', timeout: 90000 });
          const r = await page.evaluate(async (pattern) => {
            const cjkRe = new RegExp(pattern, 'i');
            await document.fonts.ready;
            const links = [...document.querySelectorAll('link[rel="stylesheet"]')];
            let needsLatinSheet = false;
            for (const link of links) {
              const href = link.getAttribute('href') || '';
              if (href.includes('fonts/')) {
                needsLatinSheet = true;
              } else if (href.includes('fonts.googleapis')) {
                try {
                  const params = new URL(href, location.href).searchParams
                    .getAll('family')
                    .flatMap(raw => raw.split('|'))
                    .filter(Boolean);
                  if (!params.length || params.some(fam => !cjkRe.test(fam.split(':')[0].replace(/\+/g, ' ')))) {
                    needsLatinSheet = true;
                  }
                } catch {
                  needsLatinSheet = true;
                }
              }
            }
            const faces = [...document.fonts];
            const latin = faces.filter(x => !cjkRe.test(x.family));
            await Promise.all(latin.map(x => x.load().catch(() => null)));
            await document.fonts.ready;
            const bad = latin.filter(x => x.status !== 'loaded').map(x => `${x.family} ${x.weight}`);
            return { n: latin.length, fontSheet: needsLatinSheet, bad: [...new Set(bad)] };
          }, cjkSource);
          if ((r.fontSheet && r.n === 0) || r.bad.length) {
            console.log(`${f} try ${i}: fonts missing ${r.n === 0 ? '(stylesheet failed)' : r.bad.join(', ')}`);
          } else {
            await page.waitForTimeout(800);
            await page.screenshot({ path: out });
            console.log(`${f} ok (try ${i})`);
            done = true;
          }
        } catch (e) {
          console.log(`${f} try ${i}: ${String(e && e.message || e).slice(0, 120)}`);
        } finally {
          await page.close();
        }
      }
      if (!done) {
        failed++;
        console.log(`${f} FAILED after ${TRIES} tries; run vendor_fonts.py`);
      }
    }
  } finally {
    await browser.close();
  }
  process.exit(failed ? 1 : 0);
})();

#!/usr/bin/env node
/*
 * Regenerate the screenshots in image/app_data/guide/screenshots/ from a running site.
 *
 * Every screenshot is described in image/app_data/guide/screenshots/shots.json (page, window size, what to
 * click or type first, what to crop to). This script opens each page in headless Chromium
 * (Playwright), does those steps and saves image/app_data/guide/screenshots/<name>.png, then records where
 * and when each one was taken in image/app_data/guide/screenshots/captured.json.
 *
 *   node scripts/docs_screenshots.js                       # every public shot, from the live site
 *   node scripts/docs_screenshots.js --only home,record-map
 *   node scripts/docs_screenshots.js --base-url http://localhost:5000 --auth-only
 *   INVENIO_EMAIL=you@nmt.edu INVENIO_PASSWORD=... node scripts/docs_screenshots.js
 *   node scripts/docs_screenshots.js --list                # names, pages, captions
 *   node scripts/docs_screenshots.js --check               # docs and shots.json agree?
 *
 * Shots marked "auth": true (upload form, dashboard, administration) need an account:
 * INVENIO_EMAIL / INVENIO_PASSWORD, signed in through the site's own login form. "admin": true
 * shots need that account to have the admin role. Without credentials they're skipped.
 * The deployed site signs in through Authentik only (no password form), so take those shots
 * from the local dev instance: --base-url http://localhost:5000 --auth-only.
 *
 * Needs Playwright with Chromium: `npm install --no-save playwright && npx playwright install
 * chromium` in the repository root (or anywhere on NODE_PATH). See image/app_data/guide/screenshots/README.md.
 */
"use strict";

const fs = require("fs");
const { spawnSync } = require("child_process");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const GUIDE_DIR = path.join(ROOT, "image", "app_data", "guide");  // shipped in the image: /help/guide
const SHOT_DIR = path.join(GUIDE_DIR, "screenshots");
const MANIFEST = path.join(SHOT_DIR, "shots.json");
const CAPTURED = path.join(SHOT_DIR, "captured.json");
const DOCS_DIRS = [GUIDE_DIR, path.join(ROOT, "docs")];

function parseArgs(argv) {
  const opts = { only: null, skip: null, baseUrl: null, scale: null, list: false, check: false,
                 authOnly: false, publicOnly: false, headed: false, timeout: 45000 };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    const next = () => {
      if (i + 1 >= argv.length) throw new Error(`${a} needs a value`);
      return argv[++i];
    };
    if (a === "--only") opts.only = next().split(",").map((s) => s.trim()).filter(Boolean);
    else if (a === "--skip") opts.skip = next().split(",").map((s) => s.trim()).filter(Boolean);
    else if (a === "--base-url") opts.baseUrl = next().replace(/\/+$/, "");
    else if (a === "--scale") opts.scale = Number(next());
    else if (a === "--timeout") opts.timeout = Number(next()) * 1000;
    else if (a === "--list") opts.list = true;
    else if (a === "--check") opts.check = true;
    else if (a === "--auth-only") opts.authOnly = true;
    else if (a === "--public-only") opts.publicOnly = true;
    else if (a === "--headed") opts.headed = true;
    else if (a === "-h" || a === "--help") {
      console.log(fs.readFileSync(__filename, "utf8").split("*/")[0].replace(/^#!.*\n\/\*/, ""));
      process.exit(0);
    } else throw new Error(`unknown option ${a} (see --help)`);
  }
  return opts;
}

function loadManifest() {
  const m = JSON.parse(fs.readFileSync(MANIFEST, "utf8"));
  const names = new Set();
  for (const s of m.shots) {
    if (!/^[a-z0-9-]+$/.test(s.name)) throw new Error(`shot name "${s.name}": use a-z, 0-9 and -`);
    if (names.has(s.name)) throw new Error(`shot name "${s.name}" is used twice`);
    names.add(s.name);
  }
  return m;
}

// ----------------------------------------------------------------------------- --check

/** Every guide/docs .md image reference to screenshots/<name>.png must be in shots.json and on
 *  disk; every shot in shots.json should be used somewhere. Exit 1 on a broken reference. */
function check(manifest) {
  const mdFiles = [];
  function walk(dir) {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) { if (p !== SHOT_DIR) walk(p); }  // screenshots/README.md has examples
      else if (e.name.endsWith(".md")) mdFiles.push(p);
    }
  }
  DOCS_DIRS.forEach(walk);
  const used = new Map();
  for (const f of mdFiles) {
    const text = fs.readFileSync(f, "utf8");
    for (const m of text.matchAll(/screenshots\/([a-z0-9-]+)\.png/g)) {
      if (!used.has(m[1])) used.set(m[1], new Set());
      used.get(m[1]).add(path.relative(ROOT, f));
    }
  }
  const known = new Set(manifest.shots.map((s) => s.name));
  let bad = 0;
  for (const [name, files] of used) {
    if (!known.has(name)) { bad++; console.log(`MISSING FROM shots.json  ${name}  (used in ${[...files].join(", ")})`); }
    else if (!fs.existsSync(path.join(SHOT_DIR, name + ".png"))) {
      bad++; console.log(`NOT CAPTURED YET         ${name}  (run: node scripts/docs_screenshots.js --only ${name})`);
    }
  }
  for (const name of known) if (!used.has(name)) console.log(`unused (in shots.json, no doc links it)  ${name}`);
  console.log(bad ? `${bad} broken screenshot reference(s)` : `ok: ${used.size} screenshots referenced, all present`);
  return bad ? 1 : 0;
}

// ----------------------------------------------------------------------------- capture

async function signIn(page, baseUrl, email, password, timeout) {
  await page.goto(baseUrl + "/login/", { waitUntil: "domcontentloaded", timeout });
  if (new URL(page.url()).origin !== new URL(baseUrl).origin || !(await page.locator('input[name="password"]').count())) {
    throw new Error(`${baseUrl} has no password login (Authentik only): take signed-in shots from the dev instance, --base-url http://localhost:5000`);
  }
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', password);
  await Promise.all([
    page.waitForNavigation({ waitUntil: "domcontentloaded", timeout }),
    page.click('form button[type="submit"]'),
  ]);
  if (new URL(page.url()).pathname.startsWith("/login")) {
    throw new Error(`could not sign in to ${baseUrl} as ${email} (wrong password, or the account isn't confirmed)`);
  }
}

/** Steps a shot runs before the screenshot. Each step is an object with one action key. */
async function runSteps(page, steps, timeout) {
  for (const step of steps || []) {
    if (step.click) await page.locator(step.click).first().click({ timeout });
    else if (step.fill) await page.locator(step.fill[0]).first().fill(step.fill[1], { timeout });
    else if (step.press) await page.locator(step.press[0]).first().press(step.press[1], { timeout });
    else if (step.select) await page.locator(step.select[0]).first().selectOption(step.select[1], { timeout });
    else if (step.hover) await page.locator(step.hover).first().hover({ timeout });
    else if (step.waitFor) await page.locator(step.waitFor).first().waitFor({ state: "visible", timeout });
    else if (step.wait) await page.waitForTimeout(step.wait);
    else if (step.scrollTo) await page.locator(step.scrollTo).first().scrollIntoViewIfNeeded({ timeout });
    else if (step.scrollBy) await page.evaluate((y) => window.scrollBy(0, y), step.scrollBy);
    else if (step.scrollTop) {
      // Put an element at the top of the window, [selector, pixels of space above it].
      const [sel, gap] = Array.isArray(step.scrollTop) ? step.scrollTop : [step.scrollTop, 20];
      await page.locator(sel).first().evaluate((el, g) => {
        window.scrollTo(0, el.getBoundingClientRect().top + window.scrollY - g);
      }, gap);
    }
    else if (step.eval) await page.evaluate(step.eval);
    else if (step.highlight) {
      // Draw attention to part of the page: an orange outline, as in the docs' callouts.
      await page.locator(step.highlight).first().evaluate((el) => {
        el.style.outline = "3px solid #e8590c";
        el.style.outlineOffset = "3px";
        el.style.borderRadius = el.style.borderRadius || "4px";
      });
    } else throw new Error(`unknown step ${JSON.stringify(step)}`);
  }
}

async function capture(browser, shot, defaults, opts, storageState) {
  const [w, h] = shot.viewport || defaults.viewport;
  const context = await browser.newContext({
    viewport: { width: w, height: h },
    deviceScaleFactor: opts.scale || shot.scale || defaults.scale,
    storageState: storageState || undefined,
    locale: "en-US",
    timezoneId: "America/Denver",
  });
  const page = await context.newPage();
  try {
    const url = (shot.baseUrl || opts.baseUrl || defaults.baseUrl) + shot.path;
    await page.goto(url, { waitUntil: "domcontentloaded", timeout: opts.timeout });
    // Most pages settle within a few seconds; map tiles and search widgets keep fetching, so
    // don't insist on a fully idle network.
    await page.waitForLoadState("networkidle", { timeout: 15000 }).catch(() => {});
    if (shot.waitFor) await page.locator(shot.waitFor).first().waitFor({ state: "visible", timeout: opts.timeout });
    await runSteps(page, shot.steps, opts.timeout);
    if (shot.hide && shot.hide.length) {
      await page.addStyleTag({ content: shot.hide.join(",") + "{visibility:hidden !important}" });
    }
    await page.waitForTimeout(shot.settle ?? defaults.settle ?? 800);
    const out = path.join(SHOT_DIR, shot.name + ".png");
    const shotOpts = { path: out, animations: "disabled", caret: "hide" };
    if (shot.selector) {
      const el = page.locator(shot.selector).first();
      await el.scrollIntoViewIfNeeded({ timeout: opts.timeout });
      await el.screenshot({ ...shotOpts, timeout: opts.timeout });
    } else if (shot.fullPage) {
      // Long pages get cut at maxHeight (CSS px) so a screenshot stays readable in the docs.
      const height = await page.evaluate(() => document.documentElement.scrollHeight);
      const maxH = shot.maxHeight || defaults.maxHeight || 2400;
      await page.screenshot({ ...shotOpts, fullPage: true,
                              clip: { x: 0, y: 0, width: w, height: Math.min(height, maxH) } });
    } else {
      await page.screenshot(shotOpts);
    }
    compress(out);
    return { url, viewport: [w, h] };
  } finally {
    await context.close();
  }
}

/** Shrink a screenshot ~70% with pngquant (lossy palette; text stays sharp) if it's installed.
 *  Without it the full-size PNG is kept: fine to commit, just bigger. */
let havePngquant = null;
function compress(file) {
  if (havePngquant === null) {
    havePngquant = spawnSync("pngquant", ["--version"]).status === 0;
    if (!havePngquant) console.log("(pngquant not found: saving uncompressed PNGs; `brew install pngquant` or `apt install pngquant`)");
  }
  if (!havePngquant) return;
  spawnSync("pngquant", ["--quality", "70-95", "--speed", "1", "--force", "--skip-if-larger",
                         "--output", file, file]);
}

async function main() {
  const opts = parseArgs(process.argv.slice(2));
  const manifest = loadManifest();
  const defaults = { viewport: [1280, 800], scale: 2, settle: 800, maxHeight: 2400, ...manifest.defaults };
  defaults.baseUrl = (process.env.DOCS_BASE_URL || defaults.baseUrl || "").replace(/\/+$/, "");

  if (opts.check) process.exit(check(manifest));
  if (opts.list) {
    for (const s of manifest.shots) {
      const tag = s.admin ? "[admin]" : s.auth ? "[auth] " : "       ";
      console.log(`${s.name.padEnd(28)} ${tag} ${s.path}\n${"".padEnd(36)} ${s.caption || ""}`);
    }
    return;
  }

  let shots = manifest.shots;
  if (opts.only) {
    const unknown = opts.only.filter((n) => !shots.some((s) => s.name === n));
    if (unknown.length) throw new Error(`not in shots.json: ${unknown.join(", ")}`);
    shots = shots.filter((s) => opts.only.includes(s.name));
  }
  if (opts.skip) shots = shots.filter((s) => !opts.skip.includes(s.name));
  if (opts.authOnly) shots = shots.filter((s) => s.auth);
  if (opts.publicOnly) shots = shots.filter((s) => !s.auth);

  const email = process.env.INVENIO_EMAIL;
  const password = process.env.INVENIO_PASSWORD;
  const needAuth = shots.some((s) => s.auth);
  if (needAuth && !(email && password)) {
    const n = shots.filter((s) => s.auth).length;
    console.log(`skipping ${n} signed-in shot(s): set INVENIO_EMAIL and INVENIO_PASSWORD to take them`);
    shots = shots.filter((s) => !s.auth);
  }
  if (!shots.length) { console.log("nothing to capture"); return; }

  let chromium;
  try {
    ({ chromium } = require("playwright"));
  } catch (e) {
    console.error("Playwright isn't installed. In the repository root:\n" +
                  "  npm install --no-save playwright && npx playwright install chromium");
    process.exit(2);
  }
  const browser = await chromium.launch({ headless: !opts.headed });
  const baseUrl = opts.baseUrl || defaults.baseUrl;
  let storageState = null;
  if (shots.some((s) => s.auth)) {
    const ctx = await browser.newContext();
    const page = await ctx.newPage();
    await signIn(page, baseUrl, email, password, opts.timeout);
    storageState = await ctx.storageState();
    await ctx.close();
    console.log(`signed in to ${baseUrl} as ${email}`);
  }

  const record = fs.existsSync(CAPTURED) ? JSON.parse(fs.readFileSync(CAPTURED, "utf8")) : {};
  let failed = 0;
  for (const shot of shots) {
    const started = Date.now();
    process.stdout.write(`${shot.name.padEnd(28)} `);
    try {
      const { url, viewport } = await capture(browser, shot, defaults, opts, shot.auth ? storageState : null);
      record[shot.name] = { url, viewport, captured: new Date().toISOString().slice(0, 10) };
      console.log(`ok   ${((Date.now() - started) / 1000).toFixed(1)}s  ${url}`);
    } catch (e) {
      failed++;
      console.log(`FAIL ${e.message.split("\n")[0]}`);
    }
  }
  await browser.close();
  const sorted = Object.fromEntries(Object.keys(record).sort().map((k) => [k, record[k]]));
  fs.writeFileSync(CAPTURED, JSON.stringify(sorted, null, 2) + "\n");
  console.log(failed ? `${failed} shot(s) failed; the old image (if any) was kept` : "done");
  process.exit(failed ? 1 : 0);
}

main().catch((e) => { console.error(e.message || e); process.exit(2); });

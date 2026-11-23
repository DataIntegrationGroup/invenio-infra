// Groundwater from the Weaver API (New Mexico Water Data Initiative; integrates the
// Bureau's own monitoring network with other agencies'), for the place report
// (nmbgmr_site/place_report.html) and the record page's "Groundwater in this area since
// publication" panel (templates/nmbgmr/water_now.html). The browser calls Weaver directly
// (CSP connect-src allows it), like the place page.
//
//   import { wellsIn, series, valueNear, hydrograph, distKm } from "/static/nmbgmr/water.js";

export const WEAVER = "https://weaver-api.newmexicowaterdata.org";
export const SERIES_COLOR = "#008f99";   // validated against the rust accent (dataviz checks)
export const INK = "#3b2a25", MUTED = "#8a7a74", GRID = "#eee6e2", MARK_LINE = "#6b5a55";

export const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

export const getJSON = (url) => fetch(url, { headers: { Accept: "application/json" } })
  .then((r) => { if (!r.ok) { throw new Error(r.status); } return r.json(); });

export function distKm(lon1, lat1, lon2, lat2) {
  const rad = Math.PI / 180, dLat = (lat2 - lat1) * rad, dLon = (lon2 - lon1) * rad;
  const a = Math.sin(dLat / 2) ** 2 + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(a));
}

/** Wells with water-level records in a bounding box [minLon, minLat, maxLon, maxLat]:
 *  [{id, lon, lat, name, source, n, first, last, latest, units}] from nm_waterlevels_summary. */
export function wellsIn(bbox, limit = 1000) {
  const q = new URLSearchParams({ bbox: bbox.map((v) => v.toFixed(5)).join(","), limit: String(limit), f: "json" });
  return getJSON(WEAVER + "/collections/nm_waterlevels_summary/items?" + q).then((fc) =>
    (fc.features || []).filter((f) => f.geometry && f.geometry.type === "Point").map((f) => {
      const [lon, lat] = f.geometry.coordinates, p = f.properties || {};
      return {
        id: String(f.id ?? p.feature_id ?? p.id ?? ""), lon, lat, p,
        name: p.name || p.site_name || String(f.id ?? ""), source: p.source || "",
        n: Number(p.nrecords ?? p.n ?? 0),
        first: p.earliest_date ? String(p.earliest_date).slice(0, 10) : null,
        last: p.latest_date ? String(p.latest_date).slice(0, 10) : null,
        latest: p.latest_value != null ? Number(p.latest_value) : null,
        units: p.latest_units || p.parameter_units || p.units || "ft",
      };
    }).filter((w) => w.id));
}

/** One well's measurements, oldest first: {pts: [{t: Date, v}], units}. Weaver's id is
 *  "SOURCE:site"; the time series is queried by the site part and filtered back to it. */
export function series(well) {
  const bare = well.id.slice(well.id.indexOf(":") + 1);
  const q = new URLSearchParams({ id: bare, limit: "10000", f: "json" });
  return getJSON(WEAVER + "/collections/nm_waterlevels_timeseries/items?" + q).then((fc) => {
    let rows = (fc.features || []).map((f) => ({ fid: String(f.id ?? ""), p: f.properties || {} }));
    const own = rows.filter((r) => String(r.p.feature_id || r.fid).startsWith(well.id + ":") ||
                                   (r.p.source && r.p.site_id && r.p.source + ":" + r.p.site_id === well.id));
    if (own.length) { rows = own; }
    let units = well.units || "ft";
    const pts = rows.map(({ p }) => {
      if (p.parameter_units || p.units) { units = p.parameter_units || p.units; }
      return { t: new Date(String(p.datetime || p.date || "").slice(0, 10)), v: Number(p.parameter_value ?? p.value) };
    }).filter((p) => !isNaN(p.t) && isFinite(p.v)).sort((a, b) => a.t - b.t);
    return { pts, units };
  });
}

/** The measurement closest to a date, if one is within maxYears of it. */
export function valueNear(pts, date, maxYears = 2) {
  let best = null;
  for (const p of pts) { if (!best || Math.abs(p.t - date) < Math.abs(best.t - date)) { best = p; } }
  return best && Math.abs(best.t - date) <= maxYears * 365.25 * 864e5 ? best : null;
}

const niceTicks = (a, b, n) => {
  const s = Math.pow(10, Math.floor(Math.log10((b - a) / n)));
  const step = [1, 2, 5, 10].map((k) => k * s).find((k) => (b - a) / k <= n) || s * 10;
  const out = []; for (let v = Math.ceil(a / step) * step; v <= b + 1e-9; v += step) { out.push(+v.toFixed(6)); }
  return out;
};

/** Depth to water over time as an SVG line chart in `el`: 2px line, depth increasing
 *  downward (hydrogeology convention), recessive grid, optional vertical reference line
 *  (e.g. the publication date) and a crosshair tooltip. opts: {units, width, height,
 *  marker: Date, markerLabel, title, small, from: Date, to: Date}. */
export function hydrograph(el, pts, opts = {}) {
  const units = opts.units || "ft";
  const head = opts.title ? '<div class="hg-title">' + esc(opts.title) + "</div>" : "";
  if (!pts.length) { el.innerHTML = head + '<div class="hg-empty">No measurements to plot.</div>'; return; }
  const W = opts.width || 420, H = opts.height || 170, small = !!opts.small;
  const m = { l: small ? 34 : 40, r: 10, t: 8, b: 20 };
  let t0 = +(opts.from || pts[0].t), t1 = Math.max(+(opts.to || pts[pts.length - 1].t), t0 + 864e5);
  if (opts.marker) { t0 = Math.min(t0, +opts.marker); t1 = Math.max(t1, +opts.marker); }
  let v0 = Math.min(...pts.map((p) => p.v)), v1 = Math.max(...pts.map((p) => p.v));
  if (v1 - v0 < 1) { v0 -= 0.5; v1 += 0.5; }
  const pad = (v1 - v0) * 0.08; v0 -= pad; v1 += pad;
  const x = (t) => m.l + (t - t0) / (t1 - t0) * (W - m.l - m.r);
  const y = (v) => m.t + (v - v0) / (v1 - v0) * (H - m.t - m.b);
  const yT = niceTicks(v0, v1, 4);
  const yr0 = new Date(t0).getFullYear(), yr1 = new Date(t1).getFullYear();
  const xT = niceTicks(yr0, yr1 + 1, small ? 3 : 5).filter(Number.isInteger)
    .map((yr) => [yr, +new Date(yr, 0, 1)]).filter(([, t]) => t >= t0 && t <= t1);
  const path = pts.map((p, i) => (i ? "L" : "M") + x(+p.t).toFixed(1) + "," + y(p.v).toFixed(1)).join("");
  const dots = pts.length <= (small ? 15 : 40) ? pts.map((p) => '<circle cx="' + x(+p.t).toFixed(1) + '" cy="' + y(p.v).toFixed(1) +
    '" r="4" fill="' + SERIES_COLOR + '" stroke="#fff" stroke-width="2"/>').join("") : "";
  let marker = "";
  if (opts.marker) {
    const mx = x(+opts.marker).toFixed(1);
    marker = '<line x1="' + mx + '" x2="' + mx + '" y1="' + m.t + '" y2="' + (H - m.b) + '" stroke="' + MARK_LINE + '" stroke-width="1"/>' +
      // Label at the foot of the line, clear of the data (depth increases downward, so the
      // bottom of the plot is the deepest water, which the line reaches last if at all).
      // Left of the line when the line is near the right edge, so the label isn't cut off.
      (opts.markerLabel ? '<text x="' + (+mx > W * 0.65 ? +mx - 4 : +mx + 4) + '" y="' + (H - m.b - 4) + '" font-size="10" fill="' + INK +
        '" text-anchor="' + (+mx > W * 0.65 ? "end" : "start") + '">' + esc(opts.markerLabel) + "</text>" : "");
  }
  el.innerHTML = head +
    '<div class="hg-plot" style="position:relative"><svg viewBox="0 0 ' + W + " " + H + '" width="100%" role="img" aria-label="' +
    esc((opts.title || "Depth to water") + ", " + yr0 + "–" + yr1) + '">' +
    yT.map((v) => '<line x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + y(v) + '" y2="' + y(v) + '" stroke="' + GRID + '"/>' +
      '<text x="' + (m.l - 5) + '" y="' + (y(v) + 3.5) + '" text-anchor="end" font-size="10" fill="' + MUTED + '">' + v + "</text>").join("") +
    xT.map(([yr, t]) => '<text x="' + x(t) + '" y="' + (H - 5) + '" text-anchor="middle" font-size="10" fill="' + MUTED + '">' + yr + "</text>").join("") +
    marker +
    '<path d="' + path + '" fill="none" stroke="' + SERIES_COLOR + '" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>' + dots +
    '<line class="xh" y1="' + m.t + '" y2="' + (H - m.b) + '" stroke="' + INK + '" stroke-width="1" visibility="hidden"/>' +
    '<circle class="xp" r="4" fill="' + SERIES_COLOR + '" stroke="#fff" stroke-width="2" visibility="hidden"/>' +
    '<rect x="' + m.l + '" y="0" width="' + (W - m.l - m.r) + '" height="' + H + '" fill="transparent"/></svg>' +
    '<div class="hg-tip" hidden style="position:absolute;pointer-events:none;background:' + INK +
    ';color:#fff;font-size:.78rem;padding:.2rem .45rem;border-radius:3px;white-space:nowrap;transform:translate(-50%,-130%)"></div></div>';
  const svg = el.querySelector("svg"), xh = svg.querySelector(".xh"), xp = svg.querySelector(".xp"), tip = el.querySelector(".hg-tip");
  svg.addEventListener("mousemove", (e) => {
    const r = svg.getBoundingClientRect(), sx = (e.clientX - r.left) * W / r.width;
    const t = t0 + (sx - m.l) / (W - m.l - m.r) * (t1 - t0);
    let best = pts[0]; for (const p of pts) { if (Math.abs(+p.t - t) < Math.abs(+best.t - t)) { best = p; } }
    const px = x(+best.t), py = y(best.v);
    xh.setAttribute("x1", px); xh.setAttribute("x2", px); xh.setAttribute("visibility", "visible");
    xp.setAttribute("cx", px); xp.setAttribute("cy", py); xp.setAttribute("visibility", "visible");
    tip.hidden = false; tip.textContent = best.t.toISOString().slice(0, 10) + ": " + best.v.toFixed(1) + " " + units;
    tip.style.left = (px * r.width / W) + "px"; tip.style.top = (py * r.height / H) + "px";
  });
  svg.addEventListener("mouseleave", () => { xh.setAttribute("visibility", "hidden"); xp.setAttribute("visibility", "hidden"); tip.hidden = true; });
}

/** Rings of a WKT POLYGON / MULTIPOLYGON as [[lon, lat], ...] arrays. */
export function wktRings(wkt) {
  return [...String(wkt || "").matchAll(/\(\s*(-?\d[^()]*)\)/g)].map((m) =>
    m[1].split(",").map((pt) => pt.trim().split(/\s+/).map(Number)).filter((p) => p.length === 2 && p.every(isFinite)));
}

/** Point in any ring (even-odd), good enough for footprints and county outlines. */
export function inRings(rings, lon, lat) {
  let inside = false;
  for (const ring of rings) {
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [xi, yi] = ring[i], [xj, yj] = ring[j];
      if ((yi > lat) !== (yj > lat) && lon < (xj - xi) * (lat - yi) / (yj - yi) + xi) { inside = !inside; }
    }
  }
  return inside;
}

export function ringsBBox(rings) {
  const xs = rings.flat().map((p) => p[0]), ys = rings.flat().map((p) => p[1]);
  return [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)];
}

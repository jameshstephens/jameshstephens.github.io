/* AI use in arXiv papers: interactive tracker. Reads data.json written by _tracker/arxiv_tracker.py. */
(function () {
  "use strict";

  const DATA_URL = "/assets/arxiv-tracker/data.json";
  const T = { PENDING: 0, NONE: 1, MENTION: 2, WRITING: 3, SUB: 4, UNSCANNABLE: 5 };
  const SERIES = [
    { key: "sub", label: "Substantive AI use", color: "var(--sub)" },
    { key: "wri", label: "Other AI use", color: "var(--wri)" },
    { key: "none", label: "No AI use claimed", color: "var(--none)" },
    { key: "pend", label: "Not yet scanned", color: "var(--pend)", hatch: true },
  ];
  const MODEL_LABELS = { openai: "OpenAI (ChatGPT, GPT, Codex)", anthropic: "Anthropic (Claude)",
    google: "Google (Gemini, Alpha…)", other: "Other named model" };
  const CAT_NAMES = {
    "math.AP": "Analysis of PDEs", "math.CO": "Combinatorics", "math.ST": "Statistics theory",
    "stat.TH": "Statistics theory", "math-ph": "Mathematical physics", "math.MP": "Mathematical physics",
    "math.DS": "Dynamical systems", "math.FA": "Functional analysis", "math.OC": "Optimization & control",
    "cs.LG": "Machine learning", "stat.ML": "Machine learning (stat)", "math.NA": "Numerical analysis",
    "cs.NA": "Numerical analysis (cs)", "cond-mat.stat-mech": "Statistical mechanics",
    "cond-mat.dis-nn": "Disordered systems", "math.CA": "Classical analysis", "math.MG": "Metric geometry",
    "math.DG": "Differential geometry", "math.SP": "Spectral theory", "math.GR": "Group theory",
    "math.NT": "Number theory", "math.LO": "Logic", "math.RT": "Representation theory",
    "math.GT": "Geometric topology", "math.AG": "Algebraic geometry", "math.QA": "Quantum algebra",
    "math.OA": "Operator algebras", "math.CV": "Complex variables", "math.AT": "Algebraic topology",
    "math.IT": "Information theory", "cs.IT": "Information theory", "cs.DM": "Discrete math (cs)",
    "cs.DS": "Data structures & algorithms", "q-fin.MF": "Mathematical finance", "q-fin.PR": "Pricing",
    "q-bio.PE": "Populations & evolution", "quant-ph": "Quantum physics", "stat.CO": "Computation (stat)",
    "stat.ME": "Methodology (stat)", "physics.soc-ph": "Physics & society",
    "econ.TH": "Economic theory", "math.GN": "General topology", "math.HO": "History & overview",
    "math.CT": "Category theory", "math.RA": "Rings & algebras", "math.AC": "Commutative algebra",
    "math.KT": "K-theory", "math.SG": "Symplectic geometry", "math.GM": "General math",
    "nlin.CD": "Chaotic dynamics", "cs.SI": "Social & info networks", "cs.CC": "Computational complexity",
    "eess.SY": "Systems & control", "cs.GT": "Game theory (cs)", "q-fin.RM": "Risk management",
    "q-fin.ST": "Statistical finance", "cs.NE": "Neural & evolutionary computing", "math.PR": "Probability",
  };
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const LIST_PAGE = 25;

  const $ = (id) => document.getElementById(id);
  const svgNS = "http://www.w3.org/2000/svg";
  const el = (tag, attrs, text) => {
    const n = document.createElement(tag);
    if (attrs) for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = text;
    return n;
  };
  const sel = (tag, attrs) => {
    const n = document.createElementNS(svgNS, tag);
    if (attrs) for (const k in attrs) n.setAttribute(k, attrs[k]);
    return n;
  };
  const fmt = (n) => n.toLocaleString("en-US");
  const pct = (a, b) => (b ? (100 * a) / b : 0);
  const pctStr = (a, b) => {
    if (!b) return "–";
    const v = pct(a, b);
    return (v === 0 ? "0" : v < 10 ? v.toFixed(1) : Math.round(v)) + "%";
  };
  // arXiv aliases: the same subject under two names. Count each paper once, under the first name.
  const ALIASES = { "math.MP": "math-ph", "stat.TH": "math.ST", "cs.NA": "math.NA", "cs.IT": "math.IT",
    "q-fin.EC": "econ.GN", "cs.SY": "eess.SY" };

  // ---- dates (all UTC, as ISO strings YYYY-MM-DD) ----
  const DAY = 86400000;
  const toMs = (s) => Date.parse(s + "T00:00:00Z");
  const toIso = (ms) => new Date(ms).toISOString().slice(0, 10);
  const addDays = (s, n) => toIso(toMs(s) + n * DAY);
  const monday = (s) => { const d = new Date(toMs(s)); return addDays(s, -((d.getUTCDay() + 6) % 7)); };
  const bucketKey = (s, gran) => (gran === "day" ? s : gran === "week" ? monday(s) : s.slice(0, 7));
  const nextBucket = (k, gran) => {
    if (gran === "day") return addDays(k, 1);
    if (gran === "week") return addDays(k, 7);
    let [y, m] = k.split("-").map(Number);
    m += 1; if (m > 12) { m = 1; y += 1; }
    return y + "-" + String(m).padStart(2, "0");
  };
  const niceDate = (s, withYear) => {
    const [y, m, d] = s.split("-").map(Number);
    return MONTHS[m - 1] + " " + d + (withYear ? ", " + y : "");
  };
  const bucketLabel = (k, gran) => {
    if (gran === "day") return niceDate(k, true);
    if (gran === "month") { const [y, m] = k.split("-").map(Number); return MONTHS[m - 1] + " " + y; }
    const end = addDays(k, 6);
    return "Week of " + niceDate(k, k.slice(0, 4) !== end.slice(0, 4)) + "–" + niceDate(end, true);
  };

  // ---- state ----
  const state = { range: "365", gran: "week", listing: "all", colist: "", mode: "count",
    selected: null, hover: null, tiers: new Set([T.SUB]), shown: LIST_PAGE };
  let D, papers, latest, incompleteFrom, areaIdx;

  function load() {
    fetch(DATA_URL, { cache: "no-cache" })
      .then((r) => { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(init)
      .catch((e) => { $("trk-hero-label").textContent = "Could not load the data (" + e.message + ")."; });
  }

  function init(data) {
    D = data;
    areaIdx = new Set(D.areas.map((a) => D.cats.indexOf(a)));
    const canon = D.cats.map((c, i) => {
      const a = ALIASES[c];
      if (!a || a === c) return i;
      let j = D.cats.indexOf(a);
      if (j < 0) { D.cats.push(a); j = D.cats.length - 1; }
      return j;
    });
    papers = D.papers.map((r) => ({ id: r[0], d: r[1], cats: [...new Set(r[2].map((c) => canon[c]))],
      tier: r[3], models: r[4], primary: areaIdx.has(r[2][0]) }));
    latest = papers.reduce((m, p) => (p.d > m ? p.d : m), D.start);
    incompleteFrom = addDays(D.generated.slice(0, 10), -3); // arXiv announces with a lag of 1-3 days
    $("trk-updated").textContent = "Last updated " + D.generated + ".";

    // "Also listed in" options: areas co-listed with at least 10 papers.
    const counts = new Map();
    for (const p of papers) for (const c of p.cats) if (!areaIdx.has(c)) counts.set(c, (counts.get(c) || 0) + 1);
    const opts = [...counts].filter(([, n]) => n >= 10).sort((a, b) => b[1] - a[1]);
    for (const [c] of opts) $("trk-colist").appendChild(el("option", { value: D.cats[c] }, catLabel(D.cats[c])));

    $("trk-range").addEventListener("change", (e) => { state.range = e.target.value; state.selected = null; render(); });
    $("trk-gran").addEventListener("change", (e) => { state.gran = e.target.value; state.selected = null; render(); });
    $("trk-listing").addEventListener("change", (e) => { state.listing = e.target.value; render(); });
    $("trk-colist").addEventListener("change", (e) => { state.colist = e.target.value; render(); });
    document.querySelectorAll(".trk-seg button").forEach((b) => b.addEventListener("click", () => {
      state.mode = b.dataset.mode;
      document.querySelectorAll(".trk-seg button").forEach((x) => x.setAttribute("aria-checked", String(x === b)));
      render();
    }));
    $("trk-more").addEventListener("click", () => { state.shown += LIST_PAGE; renderList(); });
    window.addEventListener("resize", () => { clearTimeout(init._t); init._t = setTimeout(renderChart, 120); });

    renderHero();
    renderLegend();
    renderChips();
    render();
    $("tracker").setAttribute("aria-busy", "false");
  }

  const catLabel = (c) => (CAT_NAMES[c] ? c + " · " + CAT_NAMES[c] : c);

  // ---- filtering ----
  function rangeStart() {
    if (state.range === "all") return D.start;
    const s = addDays(latest, -Number(state.range) + 1);
    return s < D.start ? D.start : s;
  }
  function passesFilters(p) {
    if (state.listing === "primary" && !p.primary) return false;
    if (state.listing === "cross" && p.primary) return false;
    if (state.colist) {
      const ci = D.cats.indexOf(state.colist);
      if (!p.cats.includes(ci)) return false;
    }
    return true;
  }
  function inScope(p) {
    // The slice every section below the filters describes: filters + range, or the selected bar.
    if (!passesFilters(p)) return false;
    if (state.selected) return bucketKey(p.d, state.gran) === state.selected;
    return p.d >= rangeStart() && p.d <= latest;
  }
  const emptyCounts = () => ({ sub: 0, wri: 0, men: 0, none: 0, pend: 0, total: 0 });
  function tally(c, p) {
    c.total++;
    if (p.tier === T.SUB) c.sub++;
    else if (p.tier === T.WRITING) c.wri++;
    else if (p.tier === T.PENDING || p.tier === T.UNSCANNABLE) c.pend++;
    else { c.none++; if (p.tier === T.MENTION) c.men++; }
  }
  const scanned = (c) => c.sub + c.wri + c.none;

  // ---- hero: last 30 days, all of the tracked area, independent of the filters ----
  function renderHero() {
    const from = addDays(latest, -29);
    const c = emptyCounts();
    for (const p of papers) if (p.d >= from) tally(c, p);
    const n = scanned(c);
    $("trk-hero-num").textContent = n ? pctStr(c.sub, n) : "–";
    $("trk-hero-label").textContent = n
      ? "of new probability papers in the last 30 days claim substantive use of AI (" + fmt(c.sub) + " of " +
        fmt(n) + " scanned" + (c.pend ? "; " + fmt(c.pend) + " not yet scanned" : "") + ")."
      : "No papers from the last 30 days have been scanned yet.";
  }

  function render() {
    state.shown = LIST_PAGE;
    renderChart();
    renderModels();
    renderAreas();
    renderList();
  }

  // ---- main chart ----
  function buckets() {
    const start = bucketKey(rangeStart(), state.gran), end = bucketKey(latest, state.gran);
    const list = [], byKey = new Map();
    for (let k = start; k <= end; k = nextBucket(k, state.gran)) {
      const b = { key: k, c: emptyCounts() };
      list.push(b); byKey.set(k, b);
    }
    for (const p of papers) {
      if (p.d < rangeStart() || p.d > latest || !passesFilters(p)) continue;
      const b = byKey.get(bucketKey(p.d, state.gran));
      if (b) tally(b.c, p);
    }
    for (const b of list) {
      const lastDay = state.gran === "day" ? b.key : state.gran === "week" ? addDays(b.key, 6)
        : addDays(nextBucket(b.key, "month") + "-01", -1);
      b.incomplete = lastDay >= incompleteFrom;
    }
    return list;
  }

  // Axis scale with 3-5 clean ticks: step is 1, 2 or 5 times a power of ten (never fractional below 1).
  function niceScale(v) {
    v = Math.max(v, 1);
    const raw = v / 4, e = Math.pow(10, Math.floor(Math.log10(raw))), f = raw / e;
    let step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * e;
    step = Math.max(1, step);
    return { step, max: Math.ceil(v / step) * step };
  }

  function renderLegend() {
    const lg = $("trk-legend");
    lg.textContent = "";
    for (const s of SERIES) {
      const item = el("span");
      const sw = sel("svg", { width: 12, height: 12, "aria-hidden": "true" });
      sw.appendChild(sel("rect", { width: 12, height: 12, rx: 2, fill: s.hatch ? "url(#trk-hatch-legend)" : s.color }));
      if (s.hatch) {
        const defs = sel("defs");
        defs.appendChild(hatchPattern("trk-hatch-legend"));
        sw.prepend(defs);
      }
      item.appendChild(sw);
      item.appendChild(document.createTextNode(s.label));
      item.dataset.key = s.key;
      lg.appendChild(item);
    }
  }
  function hatchPattern(id) {
    const pat = sel("pattern", { id, width: 4, height: 4, patternUnits: "userSpaceOnUse", patternTransform: "rotate(45)" });
    pat.appendChild(sel("rect", { width: 4, height: 4, fill: "#efefef" }));
    pat.appendChild(sel("line", { x1: 0, y1: 0, x2: 0, y2: 4, stroke: "var(--pend)", "stroke-width": 1.5 }));
    return pat;
  }

  function renderChart() {
    const share = state.mode === "share";
    state.hover = null;
    document.querySelectorAll("#trk-legend span").forEach((s) => {
      s.hidden = share && (s.dataset.key === "none" || s.dataset.key === "pend");
    });
    const bs = buckets();
    const host = $("trk-chart");
    host.textContent = "";
    const W = Math.max(300, host.clientWidth || 690), H = 260;
    const m = { l: share ? 38 : 40, r: 6, t: 8, b: 26 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const svg = sel("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, tabindex: 0, role: "img",
      "aria-label": (share ? "Share" : "Number") + " of papers claiming AI use per " + state.gran +
        ". Use the arrow keys to read values and Enter to list a period's papers." });
    const defs = sel("defs");
    defs.appendChild(hatchPattern("trk-hatch"));
    svg.appendChild(defs);

    const val = (b) => share
      ? { sub: pct(b.c.sub, scanned(b.c)), wri: pct(b.c.wri, scanned(b.c)), none: 0, pend: 0 }
      : { sub: b.c.sub, wri: b.c.wri, none: b.c.none, pend: b.c.pend };
    const scale = niceScale(Math.max(...bs.map((b) => { const v = val(b); return v.sub + v.wri + v.none + v.pend; })));
    const maxV = scale.max;
    const y = (v) => m.t + ih - (v / maxV) * ih;

    // grid + y ticks
    for (let i = 0; i * scale.step <= maxV + 1e-9; i++) {
      const v = scale.step * i, yy = y(v);
      svg.appendChild(sel("line", { x1: m.l, x2: W - m.r, y1: yy, y2: yy, stroke: i ? "var(--grid)" : "var(--axis)", "stroke-width": 1, "shape-rendering": "crispEdges" }));
      const t = sel("text", { x: m.l - 6, y: yy + 3.5, "text-anchor": "end" });
      t.textContent = share ? v + "%" : v >= 10000 ? v / 1000 + "K" : fmt(v);
      svg.appendChild(t);
    }

    const n = bs.length, band = iw / n;
    const gap = band >= 6 ? 2 : band >= 3 ? 1 : 0;
    const bw = Math.min(24, Math.max(1, band - gap));
    const radius = bw >= 8 ? 4 : bw >= 4 ? 1.5 : 0;

    // x labels: first bucket of each month (day/week) or every k months
    let lastLabelX = -Infinity;
    // Years go on January labels; the first label carries one only if no January is in view.
    const janInView = bs.some((b) => b.key.slice(5, 7) === "01");
    bs.forEach((b, i) => {
      const cx = m.l + band * i + band / 2;
      let label = null;
      if (state.gran === "month") {
        const mo = Number(b.key.slice(5, 7));
        const step = n > 18 ? 3 : n > 9 ? 2 : 1;
        if ((mo - 1) % step === 0) label = MONTHS[mo - 1] + (mo === 1 || (i === 0 && !janInView) ? " " + b.key.slice(0, 4) : "");
      } else {
        const prev = i ? bs[i - 1].key : null;
        const k = state.gran === "week" ? addDays(b.key, 3) : b.key; // a week belongs to the month of its Thursday
        const pk = prev ? (state.gran === "week" ? addDays(prev, 3) : prev) : null;
        // The first bucket gets a label only if it starts its month (else it crowds the next label).
        if (pk ? pk.slice(0, 7) !== k.slice(0, 7) : Number(b.key.slice(8, 10)) <= (state.gran === "week" ? 7 : 3)) {
          const mo = Number(k.slice(5, 7));
          label = MONTHS[mo - 1] + (mo === 1 || (!pk && !janInView) ? " " + k.slice(0, 4) : "");
        }
      }
      const halfW = label ? label.length * 3.3 + 6 : 0;
      if (label && cx - halfW > lastLabelX && cx + halfW < W) {
        const t = sel("text", { x: cx, y: H - 8, "text-anchor": "middle" });
        t.textContent = label;
        svg.appendChild(t);
        lastLabelX = cx + halfW;
      }
    });

    // columns
    const cols = [];
    bs.forEach((b, i) => {
      const x0 = m.l + band * i, cx = x0 + band / 2, v = val(b);
      const g = sel("g", { class: "trk-col" });
      const hl = sel("rect", { x: x0, y: m.t, width: band, height: ih, fill: "transparent" });
      g.appendChild(hl);
      let acc = 0;
      const segs = ["sub", "wri", "none", "pend"].filter((k) => v[k] > 0);
      segs.forEach((k, j) => {
        const s = SERIES.find((q) => q.key === k);
        const top = y(acc + v[k]);
        let bottom = y(acc);
        acc += v[k];
        if (j > 0 && bottom - top > 3) bottom -= 2; // 2px surface gap between stacked segments
        const h = bottom - top;
        if (h <= 0) return;
        const fill = s.hatch ? "url(#trk-hatch)" : s.color;
        const r = j === segs.length - 1 ? Math.min(radius, h) : 0;
        g.appendChild(sel("path", { d: roundedTop(cx - bw / 2, top, bw, h, r), fill, opacity: b.incomplete ? 0.45 : 1 }));
      });
      g.addEventListener("pointerenter", () => setHover(i));
      g.addEventListener("pointerleave", () => setHover(null));
      g.addEventListener("click", () => select(b.key));
      svg.appendChild(g);
      cols.push({ g, hl, b, cx });
    });

    // keyboard: arrows move, Enter selects, Escape clears
    svg.addEventListener("keydown", (e) => {
      const cur = state.hover == null ? (state.selected ? bs.findIndex((b) => b.key === state.selected) : n - 1) : state.hover;
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        setHover(Math.max(0, Math.min(n - 1, cur + (e.key === "ArrowLeft" ? -1 : 1))));
      } else if (e.key === "Enter" || e.key === " ") {
        e.preventDefault(); if (state.hover != null) select(bs[state.hover].key);
      } else if (e.key === "Escape") { select(null); }
    });
    svg.addEventListener("blur", () => setHover(null));

    host.appendChild(svg);
    const tip = el("div", { class: "trk-tip", hidden: "" });
    host.appendChild(tip);

    function paint() {
      cols.forEach((c, i) => {
        c.hl.setAttribute("fill", c.b.key === state.selected ? "rgba(37,125,224,0.14)" : i === state.hover ? "var(--wash)" : "transparent");
      });
    }
    function setHover(i) {
      state.hover = i;
      paint();
      if (i == null) { tip.hidden = true; return; }
      const c = cols[i], b = c.b;
      tip.textContent = "";
      tip.appendChild(el("div", { class: "tt-h" }, bucketLabel(b.key, state.gran) + (b.incomplete ? " (incomplete)" : "")));
      const n2 = scanned(b.c);
      const rows = [["sub", b.c.sub, pctStr(b.c.sub, n2)], ["wri", b.c.wri, pctStr(b.c.wri, n2)]];
      if (!share) rows.push(["none", b.c.none], ["pend", b.c.pend]);
      for (const [k, v, p] of rows) {
        const s = SERIES.find((q) => q.key === k);
        const r = el("div", { class: "tt-r" });
        const key = el("i", { class: "tt-key" });
        key.style.background = s.hatch ? "var(--pend)" : s.color;
        r.appendChild(key);
        r.appendChild(el("b", null, share ? p : fmt(v)));
        r.appendChild(el("span", null, s.label + (!share && p ? " · " + p : "")));
        tip.appendChild(r);
      }
      tip.appendChild(el("div", { class: "tt-f" }, fmt(b.c.total) + " papers, " + fmt(n2) + " scanned · click to list"));
      tip.hidden = false;
      const box = host.getBoundingClientRect(), scale = box.width / W;
      const tw = tip.offsetWidth;
      let left = c.cx * scale + 12;
      if (left + tw > box.width) left = c.cx * scale - tw - 12;
      tip.style.left = Math.max(0, left) + "px";
      tip.style.top = "8px";
    }
    paint();

    // note + table view
    const sel0 = state.selected ? bs.find((b) => b.key === state.selected) : null;
    const note = $("trk-chart-note");
    note.textContent = (share
      ? "Share of scanned papers per " + state.gran + "."
      : "Papers per " + state.gran + " by first-version submission date.") +
      " Faded bars are still filling in. Click a bar to list its papers. ";
    if (sel0) {
      note.appendChild(document.createTextNode("Selected: " + bucketLabel(sel0.key, state.gran) + "."));
      const clr = el("button", { type: "button", class: "trk-clear" }, "Clear selection");
      clr.addEventListener("click", () => select(null));
      note.appendChild(clr);
    }
    renderTable(bs);
  }

  function roundedTop(x, y, w, h, r) {
    if (!r) return `M${x},${y}h${w}v${h}h${-w}Z`;
    return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
  }

  function renderTable(bs) {
    const wrap = $("trk-table-wrap");
    wrap.textContent = "";
    const t = el("table");
    const hr = el("tr");
    ["Period", "Papers", "Scanned", "Substantive", "Other use", "Substantive share"].forEach((h) => hr.appendChild(el("th", { scope: "col" }, h)));
    t.appendChild(el("thead")).appendChild(hr);
    const tb = el("tbody");
    for (const b of bs.slice().reverse()) {
      const r = el("tr");
      const n2 = scanned(b.c);
      [bucketLabel(b.key, state.gran) + (b.incomplete ? " *" : ""), fmt(b.c.total), fmt(n2), fmt(b.c.sub), fmt(b.c.wri), pctStr(b.c.sub, n2)]
        .forEach((v) => r.appendChild(el("td", null, v)));
      tb.appendChild(r);
    }
    t.appendChild(tb);
    wrap.appendChild(t);
  }

  function select(key) {
    state.selected = key && key !== state.selected ? key : null;
    render();
  }

  function scopeLabel() {
    if (state.selected) return "from " + (state.gran === "week" ? "the w" + bucketLabel(state.selected, "week").slice(1) : bucketLabel(state.selected, state.gran));
    return state.range === "all" ? "since Jan 2025" : state.range === "90" ? "in the last 3 months" : "in the last 12 months";
  }

  // ---- which models ----
  function renderModels() {
    const host = $("trk-models");
    host.textContent = "";
    let nSub = 0;
    const counts = new Array(D.models.length).fill(0);
    let unnamed = 0;
    for (const p of papers) {
      if (!inScope(p) || p.tier !== T.SUB) continue;
      nSub++;
      if (!p.models) unnamed++;
      D.models.forEach((_, j) => { if (p.models & (1 << j)) counts[j]++; });
    }
    $("trk-models-sub").textContent = nSub
      ? "Models named in the AI-use statements of the " + fmt(nSub) + " papers claiming substantive use " + scopeLabel() +
        ". A paper can name several."
      : "No papers claiming substantive use " + scopeLabel() + ".";
    if (!nSub) return;
    const rows = D.models.map((m, j) => [MODEL_LABELS[m] || m, counts[j]]);
    rows.sort((a, b) => b[1] - a[1]);
    rows.push(["No model named", unnamed]);
    const max = Math.max(1, ...rows.map((r) => r[1]));
    for (const [label, v] of rows) {
      const row = el("div", { class: "trk-hbar", title: label + ": " + v + " (" + pctStr(v, nSub) + " of papers)" });
      row.appendChild(el("div", { class: "lab" }, label));
      const tr = el("div", { class: "track" });
      const bar = el("div", { class: "bar" });
      bar.style.width = (v / max) * 75 + "%";
      if (!v) bar.style.display = "none";
      tr.appendChild(bar);
      tr.appendChild(el("span", { class: "val" }, fmt(v)));
      row.appendChild(tr);
      host.appendChild(row);
    }
  }

  // ---- by co-listed area ----
  function renderAreas() {
    const host = $("trk-areas");
    host.textContent = "";
    const by = new Map();
    const savedColist = state.colist;
    state.colist = ""; // the table compares areas, so it ignores the area filter itself
    for (const p of papers) {
      if (!inScope(p)) continue;
      for (const c of p.cats) {
        if (areaIdx.has(c)) continue;
        if (!by.has(c)) by.set(c, emptyCounts());
        tally(by.get(c), p);
      }
    }
    state.colist = savedColist;
    const rows = [...by].filter(([, c]) => scanned(c) >= 5).sort((a, b) => scanned(b[1]) - scanned(a[1])).slice(0, 15);
    if (!rows.length) { host.appendChild(el("p", { class: "trk-empty" }, "Not enough scanned cross-listed papers in this selection.")); return; }
    const maxShare = Math.max(1, ...rows.map(([, c]) => pct(c.sub, scanned(c))));
    const t = el("table", { class: "trk-areas" });
    const hr = el("tr");
    ["Also listed in", "Scanned", "Substantive", "Share"].forEach((h) => hr.appendChild(el("th", { scope: "col" }, h)));
    t.appendChild(el("thead")).appendChild(hr);
    const tb = el("tbody");
    for (const [ci, c] of rows) {
      const name = D.cats[ci];
      const r = el("tr", state.colist === name ? { class: "on" } : null);
      const td0 = el("td");
      const btn = el("button", { type: "button", "aria-pressed": String(state.colist === name) }, catLabel(name));
      td0.appendChild(btn);
      r.appendChild(td0);
      r.appendChild(el("td", null, fmt(scanned(c))));
      r.appendChild(el("td", null, fmt(c.sub)));
      const td = el("td");
      const mini = el("span", { class: "mini" });
      mini.style.width = (pct(c.sub, scanned(c)) / maxShare) * 60 + "px";
      td.appendChild(mini);
      td.appendChild(document.createTextNode(pctStr(c.sub, scanned(c))));
      r.appendChild(td);
      const toggle = () => { state.colist = state.colist === name ? "" : name; $("trk-colist").value = state.colist; render(); };
      r.addEventListener("click", toggle);
      btn.addEventListener("click", (e) => { e.stopPropagation(); toggle(); });
      tb.appendChild(r);
    }
    t.appendChild(tb);
    host.appendChild(t);
  }

  // ---- paper list ----
  const TIER_INFO = {
    [T.SUB]: { label: "Substantive use", color: "var(--sub)" },
    [T.WRITING]: { label: "Other AI use", color: "var(--wri)" },
    [T.MENTION]: { label: "Mentions AI only", color: "var(--none)" },
  };
  function renderChips() {
    const host = $("trk-chips");
    for (const t of [T.SUB, T.WRITING, T.MENTION]) {
      const b = el("button", { type: "button", "aria-pressed": String(state.tiers.has(t)) });
      const dot = el("i", { class: "dot" });
      dot.style.background = TIER_INFO[t].color;
      b.appendChild(dot);
      b.appendChild(document.createTextNode(TIER_INFO[t].label));
      b.addEventListener("click", () => {
        if (state.tiers.has(t)) { if (state.tiers.size > 1) state.tiers.delete(t); } else state.tiers.add(t);
        host.querySelectorAll("button").forEach((x, j) => x.setAttribute("aria-pressed", String(state.tiers.has([T.SUB, T.WRITING, T.MENTION][j]))));
        state.shown = LIST_PAGE;
        renderList();
      });
      host.appendChild(b);
    }
  }

  function renderList() {
    const list = papers.filter((p) => inScope(p) && state.tiers.has(p.tier) && D.details[p.id])
      .sort((a, b) => (a.d === b.d ? (a.id < b.id ? 1 : -1) : a.d < b.d ? 1 : -1));
    $("trk-list-title").textContent = "Papers " + scopeLabel() + " (" + fmt(list.length) + ")";
    const ol = $("trk-list");
    ol.textContent = "";
    if (!list.length) ol.appendChild(el("li", { class: "trk-empty" }, "No papers match."));
    for (const p of list.slice(0, state.shown)) {
      const det = D.details[p.id];
      const li = el("li");
      const meta = el("div", { class: "meta" });
      const badge = el("span", { class: "badge" });
      const dot = el("i");
      dot.style.background = TIER_INFO[p.tier].color;
      badge.appendChild(dot);
      badge.appendChild(document.createTextNode(TIER_INFO[p.tier].label));
      meta.appendChild(badge);
      meta.appendChild(el("span", null, niceDate(p.d, true)));
      meta.appendChild(el("span", null, p.cats.map((c) => D.cats[c]).join(", ")));
      const named = D.models.filter((_, j) => p.models & (1 << j)).map((m) => (MODEL_LABELS[m] || m).split(" (")[0]);
      if (named.length) meta.appendChild(el("span", null, "Names: " + named.join(", ")));
      li.appendChild(meta);
      const title = el("div", { class: "title" });
      title.appendChild(el("a", { href: "https://arxiv.org/abs/" + p.id, rel: "noopener" }, det.t));
      li.appendChild(title);
      if (det.q) {
        const q = el("blockquote", null, det.q);
        li.appendChild(q);
        const more = el("button", { type: "button", class: "expand", hidden: "" }, "Show full statement");
        more.addEventListener("click", () => { const o = q.classList.toggle("open"); more.textContent = o ? "Show less" : "Show full statement"; });
        li.appendChild(more);
        requestAnimationFrame(() => { if (q.scrollHeight > q.clientHeight + 2) more.hidden = false; });
      }
      ol.appendChild(li);
    }
    $("trk-more").hidden = list.length <= state.shown;
  }

  load();
})();

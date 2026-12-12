/* Area priority scores and deterioration forecast UI.
   renderForecast(D, live, key) draws one forecast document into #page-body, open on the structure `key` (the
   first one when it is not given). D is window.FORECAST_DATA (the structures forecast in advance, written by
   scripts/build_forecast.py) or the result of a live run on one Method B dataset (live-results.js,
   POST /api/analysis/forecast); both have the same shape. `live` is that run's job, or null. It returns the
   function that shows another structure of the same document.
   The block at the end of this file holds the Dataset menu and resets #page-body before every draw, so
   listeners never pile up. */
function renderForecast(D, live, key) {
  "use strict";

  const $ = (sel, root) => (root || document).querySelector(sel);
  const el = (tag, attrs, children) => {
    const node = document.createElement(tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v; else if (k === "text") node.textContent = v; else if (k === "html") node.innerHTML = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v); else node.setAttribute(k, v);
    }
    (children || []).forEach(c => node.append(c));
    return node;
  };
  const esc = v => String(v).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const svgNS = "http://www.w3.org/2000/svg";
  const s = (tag, attrs, children) => {
    const node = document.createElementNS(svgNS, tag);
    if (attrs) for (const [k, v] of Object.entries(attrs)) {
      if (k === "text") node.textContent = v; else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    (children || []).forEach(c => node.append(c));
    return node;
  };
  const fmtP = p => (p == null ? "–" : p >= 0.995 ? ">99%" : p < 0.005 ? "<1%" : Math.round(p * 100) + "%");
  const fmtN = (n, d = 1) => (n == null ? "–" : Number(n).toFixed(d));
  const cap = str => (str ? str.charAt(0).toUpperCase() + str.slice(1) : "");
  const GRADE_COLORS = [0, 1, 2, 3, 4].map(i => `var(--grade-${i})`);
  const GRADES = D.grades;

  /* ---------------------------------------------------------------- tooltip */
  const tip = $("#tooltip");
  function showTip(evt, html) {
    tip.innerHTML = html; tip.hidden = false;
    const pad = 14, w = tip.offsetWidth, h = tip.offsetHeight;
    let x = evt.clientX + pad, y = evt.clientY + pad;
    if (x + w > window.innerWidth - 8) x = evt.clientX - w - pad;
    if (y + h > window.innerHeight - 8) y = evt.clientY - h - pad;
    tip.style.left = x + "px"; tip.style.top = y + "px";
  }
  const hideTip = () => { tip.hidden = true; };
  const ttRows = rows => rows.map(([k, v]) => `<div class="tt-row"><span>${k}</span><span>${v}</span></div>`).join("");

  /* ----------------------------------------------------------------- header */
  const T = D.totals;
  // Each structure says where its defects come from: Method B rows (inspector's severity code, one
  // inspection) or the earlier Method A library (model-assigned grades, repeat inspections).
  const RS = D.rates_source;
  const num = n => Number(n).toLocaleString("en-US");
  $("#source-line").textContent = live
    ? `Live run on ${live.label} · ${num(T.current_defects)} graded defect rows · computed ${D.generated_at.slice(0, 16).replace("T", " ")} UTC`
    : `${T.assets} structures · ${T.reports} inspection reports · ${num(T.current_defects)} current defects · built ${D.generated_at.slice(0, 16).replace("T", " ")} UTC`;
  const SOURCE_TEXT = {
    method_b: {
      timeline: "Inspector's severity code on every Method B defect row, per report",
      links: "The same element and defect class seen in consecutive reports. This report holds one inspection, so there are none here; the training pairs come from other structures.",
      notice: `This report holds one inspection, so deterioration rates cannot be fitted on it. The rates were fitted on ${T.fit_pairs} linked pairs from ${RS.assets_with_repeat_inspections} other structures and are applied here unchanged. Read the repair years as a what-if under those rates, not as a calibrated forecast for this pier.`,
      defects: year => `Every Method B defect row with a severity code from the ${year} inspection.`,
    },
    // A Method B run made on this site: graded by the inspector's code where a row has one, else the project grade.
    method_b_live: {
      timeline: "Grades of eligible defects in this inspection",
      links: "The same element and defect class seen in consecutive reports. This run holds one inspection, so there are none here; the training pairs come from other structures.",
      // Shown as a warning block while nothing of this structure has been seen at two points in time.
      warning: {
        title: "Warning: this forecast uses deterioration rates learned from other structures",
        body: `Time forecasting learns deterioration rates from observing the same defect over time. This run holds one inspection, so it uses rates learned from ${RS.assets_with_repeat_inspections} other structures (${T.fit_pairs} linked pairs) and applies them unchanged.`,
        advice: ["For more accurate results, ", "this structure needs a second inspection from a different point in time."],
      },
      notice: "Read the repair years as a what-if under those rates, not as a calibrated forecast for this structure. The rows are a draft extraction; how each was graded is in the method notes.",
      defects: year => `Eligible defects from this report (inspection year ${year}).`,
    },
    method_a: {
      timeline: "Method A's model-assigned damage grade for every extracted defect, per report",
      links: "The same element (or named sub-structure) and defect class seen in consecutive reports. These pairs are part of the model's training data.",
      notice: "This is the one structure here with repeat inspections, so the same elements can be followed from year to year. Its defects and grades come from the earlier Method A extraction (model-assigned grades), not from Method B, and its own history is part of what the rates were fitted on.",
      defects: year => `Every defect Method A extracted from the ${year} inspection.`,
    },
  };
  const repeatAssets = D.assets.filter(a => a.coverage && a.coverage.multi_year_tracks > 0);
  const kpis = [
    ["Inspection reports", T.reports, `${T.assets} structures · ${repeatAssets.length} with repeat inspections shown`],
    ["Current defects", num(T.current_defects), D.grading
      ? num(D.source.defect_rows) + " extracted · " + num(D.grading.sources.estimate || 0) + " model estimates used"
      : `${num(T.method_b_defects)} from Method B rows (of ${num(D.source.defect_rows)})`],
    ["Areas scored", D.assets.reduce((n, a) => n + a.areas.length, 0),
      `${D.assets.reduce((n, a) => n + a.areas.filter(x => x.band_key === "immediate").length, 0)} critical now · ${D.assets.reduce((n, a) => n + a.areas.filter(x => x.next_band_key === "immediate").length, 0)} at the next inspection`],
    ["Linked transitions", T.fit_pairs, `used to fit the rates · ${T.pairs} pairs · ${T.pair_outcomes.worsened || 0} worsened, ${T.pair_outcomes.stable || 0} stable`],
    ["Years per grade step", fmtN(D.rates.pooled.median_years_per_step), `pooled median · ${RS ? RS.assets_with_repeat_inspections : repeatAssets.length} structures with repeat inspections`],
  ];
  $("#kpi-row").append(...kpis.map(([l, v, sub]) => el("div", { class: "tile" }, [
    el("div", { class: "label", text: l }), el("div", { class: "value", text: String(v) }), el("div", { class: "sub", text: sub })])));

  /* -------------------------------------------------------- grade legend */
  $("#grade-legend").append(...GRADES.map((g, i) => el("span", { class: "key" }, [
    el("span", { class: "swatch", style: `background:${GRADE_COLORS[i]}` }), el("span", { text: `${i} ${g}` })])));

  /* ------------------------------------------------------------ charts */
  function stackedTimeline(container, asset) {
    container.innerHTML = "";
    const reports = asset.reports.filter(r => r.n_defects > 0);
    if (!reports.length) { container.append(el("p", { class: "empty", text: "No extracted defects for this structure." })); return; }
    const W = 560, H = 240, m = { t: 14, r: 12, b: 44, l: 36 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const maxN = Math.max(...reports.map(r => r.n_defects));
    const unit = maxN > 100 ? 250 : maxN > 50 ? 25 : 5;  // keep the five gridlines on round numbers
    const yMax = Math.ceil(maxN / unit) * unit || 5;
    const y = v => m.t + ih - (v / yMax) * ih;
    const band = iw / reports.length, bw = Math.min(44, band * 0.62);
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Stacked bars of defects by grade per inspection" });
    const grid = s("g", { class: "grid" });
    const ticks = 5;
    for (let i = 0; i <= ticks; i++) {
      const v = (yMax / ticks) * i, yy = y(v);
      grid.append(s("line", { x1: m.l, x2: W - m.r, y1: yy, y2: yy }));
      svg.append(s("text", { x: m.l - 6, y: yy + 4, "text-anchor": "end", text: String(Math.round(v)) }));
    }
    svg.append(grid);
    reports.forEach((r, i) => {
      const cx = m.l + band * i + band / 2;
      let acc = 0;
      const g = s("g");
      r.grade_counts.forEach((n, gi) => {
        if (!n) return;
        const y1 = y(acc + n), y0 = y(acc);
        const h = Math.max(0, y0 - y1 - 2);
        g.append(s("rect", { x: cx - bw / 2, y: y1 + (acc ? 2 : 0), width: bw, height: acc ? h : y0 - y1, rx: 0, fill: GRADE_COLORS[gi] }));
        acc += n;
      });
      // rounded top on the whole bar via clip is overkill; mark the data-end with a small cap
      g.append(s("rect", { x: cx - bw / 2, y: y(acc), width: bw, height: 3, rx: 1.5, fill: GRADE_COLORS[Math.max(0, r.grade_counts.map((n, gi) => n ? gi : -1).reduce((a, b) => Math.max(a, b), 0))] }));
      svg.append(g);
      svg.append(s("text", { x: cx, y: y(acc) - 5, "text-anchor": "middle", class: "direct-label", text: String(r.n_defects) }));
      svg.append(s("text", { x: cx, y: H - m.b + 16, "text-anchor": "middle", class: "axis-label", text: String(r.inspection_year) }));
      if (r.repairs_since_previous === "yes" || r.repairs_since_previous === "partial") {
        svg.append(s("text", { x: cx, y: H - m.b + 30, "text-anchor": "middle", class: "annot", text: r.repairs_since_previous === "yes" ? "repairs ✓" : "partial ✓" }));
      }
      const human = r.human || {};
      const rows = GRADES.map((gname, gi) => [`${gi} ${gname}`, r.grade_counts[gi]]).filter(x => x[1]);
      rows.push(["mean grade", fmtN(r.mean_grade, 2)]);
      if (r.pipeline_action) rows.push(["pipeline action", r.pipeline_action]);
      const htmlTip = `<div class="tt-title">${r.inspection_year} · ${r.filename}</div>${ttRows(rows)}` +
        (human.rating_raw ? `<div class="tt-row" style="margin-top:6px"><span>Human: ${human.rating_raw.slice(0, 160)}${human.rating_raw.length > 160 ? "…" : ""}</span></div>` : "");
      svg.append(s("rect", { class: "hit", x: m.l + band * i, y: m.t, width: band, height: ih,
        onmousemove: e => showTip(e, htmlTip), onmouseleave: hideTip }));
    });
    svg.append(s("line", { class: "baseline", x1: m.l, x2: W - m.r, y1: y(0), y2: y(0) }));
    container.append(svg);
  }

  function outlookChart(container, heroes, asset) {
    container.innerHTML = ""; heroes.innerHTML = "";
    const c = asset.curve;
    if (!c || !c.n_defects) { container.append(el("p", { class: "empty", text: "No inspection-report defects to forecast from." })); return; }
    const y0 = asset.latest_inspection_year;
    const pct = v => `${Math.round((v / c.n_defects) * 100)}%`;
    const i3 = c.years.indexOf(3), i5 = c.years.indexOf(5), i10 = c.years.indexOf(10);
    heroes.append(
      el("div", { class: "hero" }, [el("div", { class: "n", text: `${c.n_now} of ${c.n_defects}` }), el("div", { class: "t", text: `need priority repair now (${y0} inspection)` })]),
      el("div", { class: "hero" }, [el("div", { class: "n", text: `${fmtN(c.mean[i3], 0)}` }), el("div", { class: "t", text: `expected by ${y0 + 3} · ${pct(c.mean[i3])}` })]),
      el("div", { class: "hero" }, [el("div", { class: "n", text: `${fmtN(c.mean[i10], 0)}` }), el("div", { class: "t", text: `expected by ${y0 + 10} · ${pct(c.mean[i10])}` })]),
    );
    const W = 560, H = 220, m = { t: 14, r: 16, b: 34, l: 40 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const top = Math.max(...c.q95), unit = top > 100 ? 250 : top > 50 ? 25 : 5;
    const yMax = Math.max(1, Math.ceil(top / unit) * unit);
    const x = t => m.l + (t / 10) * iw, y = v => m.t + ih - (v / yMax) * ih;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Expected defects needing priority repair over the next ten years" });
    const grid = s("g", { class: "grid" });
    for (let i = 0; i <= 5; i++) {
      const v = (yMax / 5) * i;
      grid.append(s("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }));
      svg.append(s("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end", text: String(Math.round(v)) }));
    }
    svg.append(grid);
    c.years.forEach(t => { if (t % 2 === 0) svg.append(s("text", { x: x(t), y: H - m.b + 16, "text-anchor": "middle", class: "axis-label", text: String(y0 + t) })); });
    const area = c.years.map((t, i) => `${i ? "L" : "M"}${x(t)},${y(c.q95[i])}`).join(" ") + " " +
      [...c.years].reverse().map((t, j) => { const i = c.years.length - 1 - j; return `L${x(t)},${y(c.q05[i])}`; }).join(" ") + " Z";
    svg.append(s("path", { d: area, fill: "var(--series-1-soft)" }));
    svg.append(s("path", { d: c.years.map((t, i) => `${i ? "L" : "M"}${x(t)},${y(c.mean[i])}`).join(" "), fill: "none", stroke: "var(--series-1)", "stroke-width": 2, "stroke-linejoin": "round" }));
    svg.append(s("line", { class: "baseline", x1: m.l, x2: W - m.r, y1: y(0), y2: y(0) }));
    const last = c.years.length - 1;
    svg.append(s("text", { x: x(10) - 4, y: y(c.mean[last]) - 8, "text-anchor": "end", class: "direct-label", text: `${fmtN(c.mean[last], 1)} expected` }));
    svg.append(s("text", { x: x(10) - 4, y: y(c.q95[last]) - 6, "text-anchor": "end", class: "annot", text: "90% band" }));
    // crosshair + tooltip
    const cross = s("line", { x1: 0, x2: 0, y1: m.t, y2: m.t + ih, stroke: "var(--axis)", "stroke-dasharray": "3 3", visibility: "hidden" });
    const dot = s("circle", { r: 4, fill: "var(--series-1)", stroke: "var(--surface-1)", "stroke-width": 2, visibility: "hidden" });
    svg.append(cross, dot);
    svg.append(s("rect", { class: "hit", x: m.l, y: m.t, width: iw, height: ih, style: "fill:transparent",
      onmousemove: e => {
        const rect = svg.getBoundingClientRect();
        const px = ((e.clientX - rect.left) / rect.width) * W;
        const t = Math.max(0, Math.min(10, Math.round(((px - m.l) / iw) * 10)));
        const i = c.years.indexOf(t);
        cross.setAttribute("x1", x(t)); cross.setAttribute("x2", x(t)); cross.setAttribute("visibility", "visible");
        dot.setAttribute("cx", x(t)); dot.setAttribute("cy", y(c.mean[i])); dot.setAttribute("visibility", "visible");
        showTip(e, `<div class="tt-title">${y0 + t}${t ? ` (+${t} y)` : " (latest inspection)"}</div>` + ttRows([
          ["expected needing priority repair", `${fmtN(c.mean[i], 1)} of ${c.n_defects}`],
          ["90% band", `${fmtN(c.q05[i], 1)} – ${fmtN(c.q95[i], 1)}`],
          ["share", pct(c.mean[i])]]));
      },
      onmouseleave: () => { hideTip(); cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); } }));
    container.append(svg);
  }

  function intervalChart(container, rows, opts) {
    container.innerHTML = "";
    if (!rows.length) { container.append(el("p", { class: "empty", text: "No data." })); return; }
    const W = 560, rowH = 30, m = { t: 12, r: 16, b: 30, l: opts.labelWidth || 170 };
    const H = m.t + rows.length * rowH + m.b, iw = W - m.l - m.r;
    const xMax = opts.xMax || Math.max(...rows.map(r => r.hi)) * 1.1;
    const x = v => m.l + (v / xMax) * iw;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": opts.aria || "" });
    const grid = s("g", { class: "grid" });
    const nTicks = 5;
    for (let i = 0; i <= nTicks; i++) {
      const v = (xMax / nTicks) * i;
      grid.append(s("line", { x1: x(v), x2: x(v), y1: m.t, y2: H - m.b }));
      svg.append(s("text", { x: x(v), y: H - m.b + 16, "text-anchor": "middle", text: opts.fmt ? opts.fmt(v) : fmtN(v, 2) }));
    }
    svg.append(grid);
    if (opts.refLine != null) svg.append(s("line", { x1: x(opts.refLine), x2: x(opts.refLine), y1: m.t, y2: H - m.b, stroke: "var(--text-muted)", "stroke-dasharray": "4 3" }));
    rows.forEach((r, i) => {
      const cy = m.t + rowH * i + rowH / 2;
      svg.append(s("text", { x: m.l - 10, y: cy + 4, "text-anchor": "end", class: "axis-label", text: r.label }));
      svg.append(s("line", { x1: x(r.lo), x2: x(r.hi), y1: cy, y2: cy, stroke: "var(--series-1)", "stroke-width": 2, "stroke-linecap": "round" }));
      svg.append(s("circle", { cx: x(r.mid), cy, r: 5, fill: "var(--series-1)", stroke: "var(--surface-1)", "stroke-width": 2 }));
      svg.append(s("text", { x: Math.min(x(r.hi) + 8, W - m.r - 40), y: cy + 4, class: "annot", text: r.note || "" }));
      svg.append(s("rect", { class: "hit", x: 0, y: cy - rowH / 2, width: W, height: rowH,
        onmousemove: e => showTip(e, `<div class="tt-title">${r.label}</div>${ttRows(r.tip)}`), onmouseleave: hideTip }));
    });
    container.append(svg);
  }

  /* ----------------------------------------------------------- tables */
  const gradeBadge = (g, label) => el("span", { class: "grade-badge" }, [el("span", { class: "dot", style: `background:${GRADE_COLORS[g]}` }), el("span", { text: `${g} ${label || GRADES[g]}` })]);
  const statusBadge = (key, label, win) => el("span", { class: `status ${key}` }, [el("span", { class: "ico", "aria-hidden": "true" }), el("span", { text: label }), win ? el("span", { class: "win", text: ` · ${win}` }) : ""]);
  const seq = points => {
    const wrap = el("span", { class: "seq" });
    points.forEach((p, i) => {
      if (i) wrap.append(el("span", { class: "yr", text: "→" }));
      wrap.append(el("span", { class: `g g${p.grade}`, style: `background:${GRADE_COLORS[p.grade]}`, title: `${p.year}: ${p.grade_label} (${p.location || "no location"})`, text: String(p.grade) }));
      wrap.append(el("span", { class: "yr", text: String(p.year).slice(2) }));
    });
    return wrap;
  };

  let showAll = false;
  function defectsTable(asset) {
    const tbody = $("#defects-table tbody"); tbody.innerHTML = "";
    const area = $("#filter-area").value, cls = $("#filter-class").value, minG = Number($("#filter-grade").value), q = $("#filter-search").value.trim().toLowerCase();
    const areaLabel = Object.fromEntries(asset.areas.map(a => [a.key, a.label]));
    let rows = asset.current_defects.filter(r => (!area || r.area_key === area) && (!cls || r.defect_class === cls) && r.grade >= minG &&
      (!q || [r.location, r.defect_type_raw, r.material, r.description, r.defect_class_label].join(" ").toLowerCase().includes(q)));
    const total = rows.length;
    if (!showAll) rows = rows.slice(0, 40);
    rows.forEach(r => {
      const likely = r.repair_now ? el("span", { text: "now" }) :
        el("span", {}, [document.createTextNode(r.median_years_to_repair == null ? "–" : String(Math.round(r.inspection_year + r.median_years_to_repair))),
          el("span", { class: "sub", text: r.q10_years == null ? "" : `10–90%: ${Math.round(r.inspection_year + r.q10_years)}–${Math.round(r.inspection_year + r.q90_years)}` })]);
      tbody.append(el("tr", {}, [
        el("td", { class: "loc" }, [document.createTextNode(r.location || "(location not stated)"), el("span", { class: "sub", text: r.component_key ? `element ${r.component_key}` : (r.system_key ? `sub-structure ${r.system_key}` : "") })]),
        el("td", { text: areaLabel[r.area_key] || "–" }),
        el("td", {}, [document.createTextNode(r.defect_type_raw || "(unnamed)"), el("span", { class: "sub", text: (r.measurement ? r.measurement + " · " : "") + (r.description || "").slice(0, 110) + ((r.description || "").length > 110 ? "…" : "") })]),
        el("td", {}, [document.createTextNode(r.defect_class_label), el("span", { class: "sub", text: `${cap(r.material)}${r.extent ? " · " + r.extent : ""}${r.model_confidence ? " · " + r.model_confidence + " confidence" : ""}` })]),
        el("td", {}, [gradeBadge(r.grade, r.grade_label), r.severity_raw ? el("span", { class: "sub", text: `report: ${r.severity_raw}` }) : ""]),
        el("td", {}, [statusBadge(r.action_key, r.action_now, r.action_window)]),
        el("td", { class: "num" }, r.grade >= 4 ? [el("span", { text: "4 severe" }), el("span", { class: "sub", text: "top grade" })] : [
          gradeBadge(r.next_grade_likely), el("span", { class: "sub", text: `${fmtP(r.p_worse_by_next)} worse than now · mean ${fmtN(r.next_grade_mean, 1)}` })]),
        el("td", { class: "num", text: fmtP(r.p_repair_3y) }),
        el("td", { class: "num", text: fmtP(r.p_repair_5y) }),
        el("td", { class: "num" }, [likely]),
        el("td", { text: (r.pages || []).join(", ") }),
      ]));
    });
    $("#rows-note").textContent = `${rows.length} of ${total} shown · ${asset.current_defects.length} current defects from the ${asset.latest_inspection_year ?? "–"} inspection`;
    $("#show-all").hidden = total <= 40;
    $("#show-all").textContent = showAll ? "Show fewer rows" : `Show all ${total} rows`;
  }
  $("#show-all").addEventListener("click", () => { showAll = !showAll; defectsTable(current()); });
  ["#filter-area", "#filter-class", "#filter-grade"].forEach(id => $(id).addEventListener("change", () => defectsTable(current())));
  $("#filter-search").addEventListener("input", () => defectsTable(current()));

  function tracksTable(asset) {
    const tbody = $("#tracks-table tbody"); tbody.innerHTML = "";
    const tracks = [...asset.tracks].sort((a, b) => b.n_inspections - a.n_inspections || (a.link_level === "element" ? -1 : 1));
    if (!tracks.length) { tbody.append(el("tr", {}, [el("td", { colspan: 4, class: "muted", text: "No element seen in more than one inspection for this structure. Forecasts use population rates." })])); return; }
    tracks.forEach(t => tbody.append(el("tr", {}, [
      el("td", { text: t.link_key }), el("td", { text: D.class_labels[t.defect_class] || t.defect_class }),
      el("td", {}, [seq(t.points)]), el("td", { class: "muted", text: t.link_level === "element" ? "numbered element" : "sub-structure" })])));
  }

  function humanTable(asset) {
    const tbody = $("#human-table tbody"); tbody.innerHTML = "";
    asset.reports.forEach(r => {
      const h = r.human || {};
      tbody.append(el("tr", {}, [
        el("td", {}, [document.createTextNode(String(r.inspection_year)), el("span", { class: "sub", text: r.report_role === "inspection" ? "" : r.report_role })]),
        el("td", {}, [document.createTextNode((h.rating_raw || "–").slice(0, 110) + ((h.rating_raw || "").length > 110 ? "…" : "")), h.rating_scale ? el("span", { class: "sub", text: h.rating_scale.slice(0, 80) }) : ""]),
        el("td", { text: (h.urgency || "–").slice(0, 110) + ((h.urgency || "").length > 110 ? "…" : "") }),
        el("td", {}, [r.pipeline_action_key ? statusBadge(r.pipeline_action_key, r.pipeline_action) : el("span", { class: "muted", text: "–" }), el("span", { class: "sub", text: `${r.n_defects} defects` })]),
        el("td", {}, [document.createTextNode(cap(r.repairs_since_previous)), h.repairs_since_previous ? el("span", { class: "sub", text: h.repairs_since_previous.slice(0, 90) + (h.repairs_since_previous.length > 90 ? "…" : "") }) : ""]),
      ]));
    });
  }

  /* ----------------------------------------------------------- model panel */
  intervalChart($("#grade-rates-chart"), D.rates.by_grade.map(r => ({
    label: `${r.grade} ${GRADES[r.grade]}`, lo: r.q05, hi: r.q95, mid: r.posterior_mean,
    note: `${r.pairs} pairs / ${Math.round(r.exposure_years)} y`,
    tip: [["posterior mean", `${fmtN(r.posterior_mean, 3)} / yr`], ["90% interval", `${fmtN(r.q05, 3)} – ${fmtN(r.q95, 3)}`],
      ["observed", `${r.events} advances in ${Math.round(r.exposure_years)} defect-years`], ["median years in grade", fmtN(r.median_years_in_grade, 1)],
      ["weight on prior", fmtP(r.shrinkage)]],
  })), { labelWidth: 110, fmt: v => fmtN(v, 2), aria: "Advance rate by current grade" });
  intervalChart($("#class-mult-chart"), D.rates.by_class.sort((a, b) => b.multiplier_mean - a.multiplier_mean).map(r => ({
    label: D.class_labels[r.value] || r.value, lo: r.q05, hi: r.q95, mid: r.multiplier_mean, note: `${r.pairs} pairs`,
    tip: [["multiplier", `×${fmtN(r.multiplier_mean, 2)}`], ["90% interval", `${fmtN(r.q05, 2)} – ${fmtN(r.q95, 2)}`],
      ["observed / expected advances", `${r.events} / ${fmtN(r.expected_events, 1)}`], ["weight on prior", fmtP(r.shrinkage)]],
  })), { labelWidth: 200, refLine: 1, xMax: 2.5, fmt: v => "×" + fmtN(v, 1), aria: "Defect class multipliers" });

  const bt = $("#backtest-table tbody");
  D.backtests.forEach(b => bt.append(el("tr", {}, [
    el("td", {}, [document.createTextNode(b.name), el("span", { class: "sub", text: `${b.n_train} training pairs` })]),
    el("td", { class: "num", text: String(b.n_test) }), el("td", { class: "num", text: fmtP(b.observed_rate) }),
    el("td", { class: "num", text: fmtP(b.mean_predicted) }), el("td", { class: "num", text: fmtN(b.brier, 3) }),
    el("td", { class: "num", text: fmtN(b.brier_pooled_rate, 3) }), el("td", { class: "num", text: fmtN(b.brier_climatology, 3) })])));
  if (!D.backtests.length) bt.append(el("tr", {}, [el("td", { colspan: 7, class: "muted", text: "Not enough linked pairs for a hold-out." })]));

  const rt = $("#rules-table tbody");
  D.action_rules.forEach(r => rt.append(el("tr", {}, [
    el("td", {}, [gradeBadge(r.grade)]), el("td", { text: r.extent }), el("td", {}, [statusBadge(r.action, r.label)]), el("td", { text: r.window })])));
  $("#method-notes").append(...D.method_notes.map(n => el("li", { text: n })));
  $("#footer").textContent = `Repair threshold: grade ${D.repair_threshold} (${GRADES[D.repair_threshold]}). Posterior draws: ${D.rates.draws}. Exclusions from fitting: ${Object.entries(T.exclusions).map(([k, v]) => `${k.replace(/_/g, " ")} ${v}`).join(", ") || "none"}.`;


  /* ------------------------------------------------------ area priority scores */
  const SC = D.scoring;
  const NEXT = SC.next_inspection_years, NEXT_I = SC.curve_years.indexOf(SC.next_inspection_years);
  const BAND_COLOR = { monitor: "var(--status-good)", routine: "var(--status-warning)", priority: "var(--status-serious)", immediate: "var(--status-critical)" };
  const W_KEYS = ["worst", "share", "mean"];
  const weightInputs = { worst: $("#w-worst"), share: $("#w-share"), mean: $("#w-mean") };
  const setWeights = w => W_KEYS.forEach(k => { weightInputs[k].value = w[k]; });
  setWeights(SC.weights);
  function weights() {
    const raw = W_KEYS.map(k => Math.max(0, Number(weightInputs[k].value) || 0));
    const sum = raw.reduce((a, b) => a + b, 0) || 1;
    return Object.fromEntries(W_KEYS.map((k, i) => [k, raw[i] / sum]));
  }
  const isDefault = () => W_KEYS.every(k => Math.abs(weights()[k] - SC.weights[k]) < 1e-6);
  const scoreOf = (parts, w) => 100 * (w.worst * parts[0] + w.share * parts[1] + w.mean * parts[2]);
  const bandOf = score => SC.bands.find(b => score >= b.min) || SC.bands[SC.bands.length - 1];
  function scored(area) {
    const w = weights(), def = isDefault();
    const now = def ? area.score_now : scoreOf(area.parts_now, w);
    const curve = def ? area.score_curve.mean : area.parts_curve.map(p => scoreOf(p, w));
    return { now, next: curve[NEXT_I], curve, band: def ? area.score_curve : null };
  }
  $("#band-legend").append(...[...SC.bands].reverse().map(b => el("span", { class: "key" }, [
    el("span", { class: "swatch", style: `background:${BAND_COLOR[b.key]}` }),
    el("span", { text: `${b.label}${b.min ? " ≥ " + b.min : ""}` })])));

  const scoreCell = (score, prev) => {
    const b = bandOf(score);
    const cell = el("div", { class: "score-cell" }, [
      el("span", { class: "score-bar" }, [el("span", { style: `width:${Math.min(100, score)}%;background:${BAND_COLOR[b.key]}` })]),
      el("span", { class: "score-n", text: Math.round(score) }),
      el("span", { class: `status ${b.key}` }, [el("span", { class: "ico", "aria-hidden": "true" }), el("span", { text: b.label })]),
    ]);
    if (prev != null && Math.round(score) > Math.round(prev)) cell.append(el("span", { class: "delta", text: `+${Math.round(score - prev)}` }));
    return cell;
  };
  const gradeStrip = counts => {
    const total = counts.reduce((a, b) => a + b, 0) || 1;
    const wrap = el("span", { class: "grade-strip", title: counts.map((n, g) => n ? `${g} ${GRADES[g]}: ${n}` : "").filter(Boolean).join(" · ") });
    counts.forEach((n, g) => { if (n) wrap.append(el("span", { style: `width:${(n / total) * 100}%;background:${GRADE_COLORS[g]}` })); });
    return wrap;
  };

  let selectedArea = null;
  function areasTable(asset) {
    const tbody = $("#areas-table tbody"); tbody.innerHTML = "";
    const y0 = asset.latest_inspection_year;
    const rows = asset.areas.map(a => ({ a, sc: scored(a) })).sort((p, q) => q.sc.now - p.sc.now || q.sc.next - p.sc.next);
    if (!rows.length) { tbody.append(el("tr", {}, [el("td", { colspan: 6, class: "muted", text: "No defects to score." })])); return rows; }
    rows.forEach(({ a, sc }, i) => {
      const tti = a.intervention_now ? el("span", { class: "status immediate" }, [el("span", { class: "ico" }), el("span", { text: "now" }),
          el("span", { class: "win", text: ` · ${a.units_at_threshold} of ${a.n_units} at grade 3+` })])
        : el("span", {}, [document.createTextNode(String(Math.round(y0 + a.years_to_intervention))),
          el("span", { class: "sub", text: `10–90%: ${Math.round(y0 + a.years_to_intervention_q10)}–${Math.round(y0 + a.years_to_intervention_q90)} · ${fmtP(a.p_new_repair_by_next)} by next inspection` })]);
      const tr = el("tr", { class: "clickable" + (a.key === selectedArea ? " selected" : ""), tabindex: "0",
        "aria-selected": String(a.key === selectedArea),
        onclick: () => selectArea(asset, a.key), onkeydown: e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); selectArea(asset, a.key); } } }, [
        el("td", {}, [el("span", { class: "rank", text: String(i + 1) }), document.createTextNode(a.label),
        ]),
        el("td", { class: "num" }, [document.createTextNode(String(a.n_units)), el("span", { class: "sub", text: `${a.n_defects} rows` })]),
        el("td", {}, [gradeStrip(a.grade_counts), el("span", { class: "sub", text: `worst ${a.worst_grade} ${GRADES[a.worst_grade]}` })]),
        el("td", {}, [scoreCell(sc.now)]),
        el("td", {}, [scoreCell(sc.next, sc.now), sc.band ? el("span", { class: "sub", text: `90%: ${Math.round(a.score_next_q05)}–${Math.round(a.score_next_q95)} · ~${fmtN(a.expected_at_threshold_next, 0)} at grade 3+` }) : ""]),
        el("td", { class: "num" }, [tti]),
      ]);
      tbody.append(tr);
    });
    return rows;
  }

  function areaChart(asset, area) {
    const container = $("#area-chart"); container.innerHTML = "";
    if (!area) { container.append(el("p", { class: "empty", text: "No area selected." })); return; }
    const sc = scored(area), y0 = asset.latest_inspection_year, years = SC.curve_years;
    $("#area-chart-title").textContent = `Projected score · ${area.label}`;
    $("#area-chart-sub").textContent = (sc.band ? "Mean with 90% band" : "Mean (band shown at the default weights only)") +
      ` · no repairs assumed · next inspection taken as ${y0 + NEXT} · click an area to change`;
    const W = 560, H = 250, m = { t: 12, r: 16, b: 32, l: 36 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b, tMax = years[years.length - 1];
    const x = t => m.l + (t / tMax) * iw, y = v => m.t + ih - (v / 100) * ih;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Projected priority score for ${area.label} over ten years` });
    // score bands as faint horizontal regions
    SC.bands.forEach((b, i) => {
      const hi = i ? SC.bands[i - 1].min : 100;
      svg.append(s("rect", { x: m.l, y: y(hi), width: iw, height: y(b.min) - y(hi), fill: BAND_COLOR[b.key], opacity: 0.08 }));
      svg.append(s("text", { x: m.l + 6, y: y(b.min) - 5, class: "annot", text: b.label }));
    });
    const grid = s("g", { class: "grid" });
    [0, 25, 50, 75, 100].forEach(v => { grid.append(s("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v) }));
      svg.append(s("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end", text: String(v) })); });
    svg.append(grid);
    years.forEach(t => { if (t % 2 === 0) svg.append(s("text", { x: x(t), y: H - m.b + 16, "text-anchor": "middle", class: "axis-label", text: String(y0 + t) })); });
    svg.append(s("line", { x1: x(NEXT), x2: x(NEXT), y1: m.t, y2: m.t + ih, stroke: "var(--text-muted)", "stroke-dasharray": "4 3" }));
    svg.append(s("text", { x: x(NEXT) + 4, y: m.t + ih - 6, class: "annot", text: "next inspection" }));
    if (sc.band) {
      const b = sc.band;
      const d = years.map((t, i) => `${i ? "L" : "M"}${x(t)},${y(b.q95[i])}`).join(" ") + " " +
        [...years].reverse().map((t, j) => `L${x(t)},${y(b.q05[years.length - 1 - j])}`).join(" ") + " Z";
      svg.append(s("path", { d, fill: "var(--series-1-soft)" }));
    }
    svg.append(s("path", { d: years.map((t, i) => `${i ? "L" : "M"}${x(t)},${y(sc.curve[i])}`).join(" "), fill: "none", stroke: "var(--series-1)", "stroke-width": 2.5, "stroke-linejoin": "round" }));
    [[0, sc.curve[0], "now"], [NEXT, sc.curve[NEXT_I], "next"]].forEach(([t, v, k]) => {
      svg.append(s("circle", { cx: x(t), cy: y(v), r: 5, fill: "var(--series-1)", stroke: "var(--surface-1)", "stroke-width": 2 }));
      svg.append(s("text", { x: x(t) + (k === "now" ? 8 : -8), y: y(v) - 9, "text-anchor": k === "now" ? "start" : "end", class: "direct-label", text: `${Math.round(v)}` }));
    });
    svg.append(s("line", { class: "baseline", x1: m.l, x2: W - m.r, y1: y(0), y2: y(0) }));
    svg.append(s("rect", { class: "hit", x: m.l, y: m.t, width: iw, height: ih, style: "fill:transparent",
      onmousemove: e => {
        const rect = svg.getBoundingClientRect();
        const t = Math.max(0, Math.min(tMax, Math.round((((e.clientX - rect.left) / rect.width) * W - m.l) / iw * tMax)));
        const i = years.indexOf(t), v = sc.curve[i];
        showTip(e, `<div class="tt-title">${y0 + t}${t ? ` (+${t} y)` : " (latest inspection)"}</div>` + ttRows([
          ["score", `${fmtN(v, 0)} · ${bandOf(v).label}`], ...(sc.band ? [["90% band", `${fmtN(sc.band.q05[i], 0)} – ${fmtN(sc.band.q95[i], 0)}`]] : []),
          ["share of elements at grade 3+", fmtP(area.parts_curve[i][1])]]));
      }, onmouseleave: hideTip }));
    container.append(svg);
  }

  function renderAreas(asset) {
    const rows = areasTable(asset);
    if (!rows.length) { areaChart(asset, null); renderAreaDetail(asset, null); return; }
    if (!asset.areas.some(a => a.key === selectedArea)) selectedArea = rows[0].a.key;
    $("#areas-table tbody").querySelectorAll("tr").forEach((tr, i) => {
      const on = rows[i].a.key === selectedArea; tr.classList.toggle("selected", on); tr.setAttribute("aria-selected", String(on)); });
    areaChart(asset, asset.areas.find(a => a.key === selectedArea));
    renderAreaDetail(asset, asset.areas.find(a => a.key === selectedArea));
    const crit = side => rows.filter(r => bandOf(side(r.sc)).key === "immediate").length;
    $("#areas-subtitle").textContent = `${asset.areas.length} areas · ${crit(sc => sc.now)} ${SC.bands[0].label.toLowerCase()} now, ` +
      `${crit(sc => sc.next)} at the next inspection (${asset.latest_inspection_year + NEXT}). Ranked by score now; click an area for its breakdown and defect-by-defect forecast.`;
    $("#weights-note").textContent = isDefault() ? "Placeholder weights · to agree with Capstone" : "Custom weights (normalised to sum to 1)";
  }
  function selectArea(asset, key) {
    selectedArea = key; adShowAll = false; renderAreas(asset);
    $("#area-detail").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  Object.values(weightInputs).forEach(inp => inp.addEventListener("input", () => renderAreas(current())));
  $("#w-reset").addEventListener("click", () => { setWeights(SC.weights); renderAreas(current()); });
  $("#areas-next-head").textContent = `Score at next inspection (+${NEXT} y)`;
  $("#next-grade-head").textContent = `Grade at next inspection (+${NEXT} y)`;
  $("#strip-severity").textContent = `The grade each defect is expected to have at the next inspection, taken as ${NEXT} years after the latest one.`;


  /* ------------------------------------------------------ area breakdown */
  const PARTS = [
    { k: "worst", label: "Worst grade", color: "var(--part-worst)" },
    { k: "share", label: "Share at grade 3+", color: "var(--part-share)" },
    { k: "mean", label: "Mean grade", color: "var(--part-mean)" },
  ];
  const REPAIRED_GRADE = 1;  // what-if: a repaired element is taken back to grade 1 (minor)
  const TH = 3;               // repair threshold grade
  const partsOfGrades = gs => gs.length ? [Math.max(...gs) / 4, gs.filter(g => g >= TH).length / gs.length, gs.reduce((a, b) => a + b, 0) / gs.length / 4] : [0, 0, 0];
  const pointsOf = (parts, w) => PARTS.map((p, i) => 100 * w[p.k] * parts[i]);
  const unitLabel = u => u.label;
  const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;
  const listNames = (units, k = 3) => units.slice(0, k).map(u => esc(unitLabel(u))).join(", ") + (units.length > k ? ` +${units.length - k} more` : "");

  const probBar = probs => {
    const wrap = el("span", { class: "prob-bar", title: probs.map((p, g) => p >= 0.005 ? `${g} ${GRADES[g]}: ${fmtP(p)}` : "").filter(Boolean).join(" · ") });
    probs.forEach((p, g) => { if (p >= 0.005) wrap.append(el("span", { style: `width:${p * 100}%;background:${GRADE_COLORS[g]}` })); });
    return wrap;
  };

  function decompChart(rows) {
    // rows: [{label, points:[3], total}]
    const W = 560, rowH = 30, m = { t: 18, r: 40, b: 22, l: 128 }, H = m.t + rows.length * (rowH + 12) + m.b;
    const iw = W - m.l - m.r, x = v => m.l + (v / 100) * iw;
    const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Score broken down by component" });
    SC.bands.slice(0, -1).forEach(b => {
      svg.append(s("line", { x1: x(b.min), x2: x(b.min), y1: m.t - 6, y2: H - m.b + 2, stroke: BAND_COLOR[b.key], "stroke-dasharray": "3 3" }));
      svg.append(s("text", { x: x(b.min), y: m.t - 8, "text-anchor": "middle", class: "annot", text: `${b.label} ${b.min}` }));
    });
    rows.forEach((r, i) => {
      const y = m.t + i * (rowH + 12) + 4;
      svg.append(s("text", { x: m.l - 10, y: y + rowH / 2 + 4, "text-anchor": "end", class: "axis-label", text: r.label }));
      let acc = 0;
      r.points.forEach((v, j) => {
        if (v <= 0) return;
        const rect = s("rect", { x: x(acc), y, width: Math.max(0, x(acc + v) - x(acc) - 1), height: rowH, rx: 3, fill: PARTS[j].color,
          onmousemove: e => showTip(e, `<div class="tt-title">${r.label} · ${PARTS[j].label}</div>` + ttRows([["points", fmtN(v, 1)], ["share of score", fmtP(v / (r.total || 1))]])),
          onmouseleave: hideTip });
        svg.append(rect);
        if (x(acc + v) - x(acc) > 26) svg.append(s("text", { x: x(acc + v / 2), y: y + rowH / 2 + 4, "text-anchor": "middle", class: "on-fill", text: Math.round(v) }));
        acc += v;
      });
      svg.append(s("text", { x: x(acc) + 6, y: y + rowH / 2 + 5, class: "direct-label", text: Math.round(r.total) }));
    });
    svg.append(s("line", { class: "baseline", x1: x(0), x2: x(0), y1: m.t - 2, y2: H - m.b + 2 }));
    const legend = el("div", { class: "legend" }, PARTS.map(p => el("span", { class: "key" }, [el("span", { class: "swatch", style: `background:${p.color}` }), el("span", { text: p.label })])));
    return [svg, legend];
  }

  let adShowAll = false;
  function renderAreaDetail(asset, area) {
    const card = $("#area-detail");
    card.hidden = !area;
    if (!area) return;
    const w = weights(), y0 = asset.latest_inspection_year, nextYear = y0 + NEXT;
    const units = area.units, grades = units.map(u => u.grade), N = units.length;
    const defects = asset.current_defects.filter(r => r.area_key === area.key);
    const partsNow = partsOfGrades(grades), ptsNow = pointsOf(partsNow, w), scoreNow = ptsNow.reduce((a, b) => a + b, 0);
    const partsNext = area.parts_curve[NEXT_I], ptsNext = pointsOf(partsNext, w), scoreNext = ptsNext.reduce((a, b) => a + b, 0);
    const bNow = bandOf(scoreNow), bNext = bandOf(scoreNext);

    $("#ad-title").textContent = area.label;
    $("#ad-subtitle").textContent = `${plural(N, "rated element")} · ${plural(defects.length, "defect row")} · inspected ${y0} · next inspection taken as ${nextYear}`;
    const sc = $("#ad-scores"); sc.innerHTML = "";
    [["Score now", scoreNow, null], [`At next inspection (${nextYear})`, scoreNext, scoreNow]].forEach(([lab, v, prev]) => sc.append(
      el("div", { class: "ad-score" }, [el("span", { class: "muted small", text: lab }), scoreCell(v, prev)])));
    $("#ad-band-word").textContent = bNow.label;
    $("#ad-band-word").className = `status ${bNow.key}`;

    // --- why: decomposition + plain-language drivers
    const dec = $("#ad-decomp"); dec.innerHTML = "";
    dec.append(...decompChart([{ label: `Now (${y0})`, points: ptsNow, total: scoreNow }, { label: `Next (${nextYear})`, points: ptsNext, total: scoreNext }]));
    const drivers = $("#ad-drivers"); drivers.innerHTML = "";
    const top = ptsNow.indexOf(Math.max(...ptsNow));
    const worstG = Math.max(...grades), worstUnits = units.filter(u => u.grade === worstG).sort((a, b) => b.rows - a.rows);
    const atTh = units.filter(u => u.grade >= TH), sev = units.filter(u => u.grade >= 4);
    const li = (html, cls = "") => drivers.append(el("li", { class: cls, html }));
    li(`<strong>Main driver: ${PARTS[top].label.toLowerCase()}</strong>, ${Math.round(ptsNow[top])} of ${Math.round(scoreNow)} points.`);
    li(`<span class="swatch-inline" style="background:var(--part-worst)"></span>Worst grade is <strong>${worstG} ${esc(GRADES[worstG])}</strong>, on ${plural(worstUnits.length, "element")} (${listNames(worstUnits)}). One element at this grade is enough for these ${Math.round(ptsNow[0])} points.`);
    li(`<span class="swatch-inline" style="background:var(--part-share)"></span><strong>${atTh.length} of ${N}</strong> elements (${fmtP(atTh.length / (N || 1))}) are at grade 3 or worse now, ${Math.round(ptsNow[1])} points. About ${fmtN(area.expected_at_threshold_next, 0)} are expected by ${nextYear}, ${Math.round(ptsNext[1])} points.`);
    li(`<span class="swatch-inline" style="background:var(--part-mean)"></span>Average element grade is <strong>${fmtN(partsNow[2] * 4, 1)}</strong>, ${Math.round(ptsNow[2])} points.`);
    // what-ifs with the current weights
    const whatIf = (fix, text) => {
      const gs = units.map(u => fix(u) ? REPAIRED_GRADE : u.grade);
      const v = pointsOf(partsOfGrades(gs), w).reduce((a, b) => a + b, 0), b = bandOf(v);
      li(`${text} would bring the score to <strong>${Math.round(v)}</strong> <span class="status ${b.key}"><span class="ico"></span>${b.label}</span> (from ${Math.round(scoreNow)}).`, "what-if");
    };
    if (sev.length) whatIf(u => u.grade >= 4, `Repairing the ${plural(sev.length, "severe element")} (to grade ${REPAIRED_GRADE})`);
    if (atTh.length && atTh.length !== sev.length) whatIf(u => u.grade >= TH, `Repairing all ${plural(atTh.length, "element")} at grade 3+`);
    if (scoreNext - scoreNow >= 1) {
      const gain = ptsNext.map((v, i) => v - ptsNow[i]), gi = gain.indexOf(Math.max(...gain));
      li(`By ${nextYear} the score rises ${Math.round(scoreNext - scoreNow)} points, mostly from <strong>${PARTS[gi].label.toLowerCase()}</strong> (+${Math.round(gain[gi])}), assuming no repairs.`);
    }

    // --- severity table
    const sevBody = $("#ad-severity tbody"); sevBody.innerHTML = "";
    const rowsByGrade = [0, 1, 2, 3, 4].map(g => defects.filter(d => d.grade === g).length);
    [4, 3, 2, 1, 0].forEach(g => {
      if (!area.grade_counts[g] && area.grade_counts_next[g] < 0.05 && !rowsByGrade[g]) return;
      sevBody.append(el("tr", { class: g >= TH ? "hot" : "" }, [
        el("td", {}, [gradeBadge(g)]),
        el("td", { class: "num", text: String(area.grade_counts[g]) }),
        el("td", { class: "num", text: fmtN(area.grade_counts_next[g], area.grade_counts_next[g] < 10 ? 1 : 0) }),
        el("td", { class: "num", text: String(rowsByGrade[g]) }),
      ]));
    });
$("#ad-sev-next-head").textContent = `Next (${nextYear})`;
    $("#ad-sev-note").textContent = `An element counts once, at the worst grade on any of its defect rows. Next-inspection counts are expected values, assuming no repairs.`;

    // --- causes by defect class
    const byClass = {};
    defects.forEach(d => {
      const c = byClass[d.defect_class] ||= { label: d.defect_class_label, rows: 0, sev: 0, adv: 0, units: new Set(), newTh: 0 };
      c.rows++; c.units.add(d.unit_key);
      if (d.grade >= 4) c.sev++; else if (d.grade === 3) c.adv++;
      else c.newTh += d.p_repair_5y == null ? 0 : (NEXT === 5 ? d.p_repair_5y : (d.next_grade_probs || []).slice(TH).reduce((a, b) => a + b, 0));
    });
    const clsBody = $("#ad-classes tbody"); clsBody.innerHTML = "";
    Object.values(byClass).sort((a, b) => (b.sev - a.sev) || (b.adv - a.adv) || (b.rows - a.rows)).forEach(c => clsBody.append(el("tr", {}, [
      el("td", { text: c.label }), el("td", { class: "num", text: String(c.rows) }),
      el("td", { class: "num" + (c.sev ? " strong" : ""), text: String(c.sev) }), el("td", { class: "num", text: String(c.adv) }),
      el("td", { class: "num", text: String(c.units.size) }), el("td", { class: "num", text: c.rows - c.sev - c.adv ? `~${fmtN(c.newTh, c.newTh < 10 ? 1 : 0)}` : "–" }),
    ])));

    // --- elements driving the score
    const ub = $("#ad-units tbody"); ub.innerHTML = "";
    const ranked = [...units].sort((a, b) => b.grade - a.grade || b.p_threshold_next - a.p_threshold_next || b.rows - a.rows);
    const topUnits = ranked.slice(0, 10);
    const classesOn = key => [...new Set(defects.filter(d => d.unit_key === key).map(d => d.defect_class_label))].join(", ");
    topUnits.forEach(u => ub.append(el("tr", {}, [
      el("td", { title: classesOn(u.key) }, [document.createTextNode(unitLabel(u)), el("span", { class: "sub", text: plural(u.rows, "defect row") })]),
      el("td", {}, [gradeBadge(u.grade)]),
      el("td", {}, u.grade >= 4 ? [el("span", { class: "muted small", text: "top grade" })] : [probBar(u.next_grade_probs),
        el("span", { class: "sub", text: `most likely ${u.next_grade_probs.indexOf(Math.max(...u.next_grade_probs))}` })]),
      el("td", { class: "num", text: u.grade >= TH ? "already" : fmtP(u.p_threshold_next) }),
    ])));
    $("#ad-units-note").textContent = N > topUnits.length ? `Top ${topUnits.length} of ${N} elements, by grade now and then by chance of reaching grade 3 by ${nextYear}.` : "";

    adShowAll = adShowAll && card.dataset.area === area.key;
    card.dataset.area = area.key;
    areaDefects(asset, area, defects);
  }

  function areaDefects(asset, area, defects) {
    const mode = $("#ad-sort").value, gf = Number($("#ad-grade").value);
    let rows = defects.filter(d => gf === 0 || (gf > 0 ? d.grade >= gf : d.grade < -gf));
    const ttr = d => d.repair_now ? -1 : (d.median_years_to_repair == null ? 99 : d.median_years_to_repair);
    const sorters = {
      risk: (a, b) => b.grade - a.grade || (b.p_repair_5y || 0) - (a.p_repair_5y || 0) || ttr(a) - ttr(b),
      soonest: (a, b) => (a.repair_now === b.repair_now ? 0 : a.repair_now ? 1 : -1) || ttr(a) - ttr(b) || b.grade - a.grade,
      worsen: (a, b) => (b.p_worse_by_next || 0) - (a.p_worse_by_next || 0) || b.grade - a.grade,
      location: (a, b) => (a.location || "").localeCompare(b.location || "", undefined, { numeric: true }),
    };
    rows = [...rows].sort(sorters[mode]);
    const total = rows.length, limit = 25;
    if (!adShowAll) rows = rows.slice(0, limit);
    const worstG = Math.max(...area.units.map(u => u.grade));
    const worstKeys = new Set(area.units.filter(u => u.grade === worstG).map(u => u.key));
    const tb = $("#ad-defects tbody"); tb.innerHTML = "";
    if (!rows.length) tb.append(el("tr", {}, [el("td", { colspan: 9, class: "muted", text: "No defects match." })]));
    rows.forEach(d => {
      const tti = d.repair_now ? el("span", { class: "status immediate" }, [el("span", { class: "ico" }), el("span", { text: "now" })]) :
        el("span", {}, [document.createTextNode(d.median_years_to_repair == null ? "–" : String(Math.round(d.inspection_year + d.median_years_to_repair))),
          el("span", { class: "sub", text: d.q10_years == null ? "" : `10–90%: ${Math.round(d.inspection_year + d.q10_years)}–${Math.round(d.inspection_year + d.q90_years)}` })]);
      tb.append(el("tr", {}, [
        el("td", { class: "loc" }, [document.createTextNode(d.location || "(location not stated)"),
          worstKeys.has(d.unit_key) && d.grade === worstG ? el("span", { class: "chip", text: "sets worst grade" }) : ""]),
        el("td", {}, [document.createTextNode(d.defect_type_raw || "(unnamed)"), el("span", { class: "sub", text: d.defect_class_label + (d.material ? " · " + cap(d.material) : "") })]),
        el("td", {}, [gradeBadge(d.grade, d.grade_label),
          d.grade_source === "estimate" ? el("span", { class: "chip", text: "Model estimate" }) : null]),
        el("td", {}, [statusBadge(d.action_key, d.action_now, d.action_window)]),
        el("td", {}, d.grade >= 4 ? [el("span", { class: "muted small", text: "4 severe · top grade" })] : [probBar(d.next_grade_probs),
          el("span", { class: "sub", text: `likely ${d.next_grade_likely} ${GRADES[d.next_grade_likely]} · ${fmtP(d.p_worse_by_next)} worse than now` })]),
        el("td", { class: "num", text: fmtP(d.p_repair_1y) }), el("td", { class: "num", text: fmtP(d.p_repair_3y) }), el("td", { class: "num", text: fmtP(d.p_repair_5y) }),
        el("td", { class: "num" }, [tti]),
      ]));
    });
    $("#ad-defects-note").textContent = `${rows.length} of ${total} shown · P(repair) = probability the defect is at grade 3 or worse by then (1 if it already is) · bars: chance of each grade at ${asset.latest_inspection_year + NEXT}`;
    const more = $("#ad-more"); more.hidden = total <= limit; more.textContent = adShowAll ? `Show top ${limit}` : `Show all ${total}`;
  }
  $("#ad-more").addEventListener("click", () => { adShowAll = !adShowAll; const a = current(); renderAreaDetail(a, a.areas.find(x => x.key === selectedArea)); });
  ["#ad-sort", "#ad-grade"].forEach(id => $(id).addEventListener("change", () => { const a = current(); renderAreaDetail(a, a.areas.find(x => x.key === selectedArea)); }));
  $("#ad-next-head").textContent = `Grade at next inspection (+${NEXT} y)`;

  /* ----------------------------------------------------------- render */
  let shown = null;  // the structure on screen
  const current = () => shown;
  function renderAsset(key) {
    const asset = D.assets.find(a => a.key === key) || D.assets[0];
    if (!asset) return;
    shown = asset;
    showAll = false;
    const text = SOURCE_TEXT[asset.source] || SOURCE_TEXT.method_b;
    $("#timeline-sub").textContent = text.timeline;
    $("#links-sub").textContent = text.links;
    const notice = $("#rates-notice");
    // No element of this structure seen in two inspections: its rates are borrowed, and the page says so first.
    const borrowed = !((asset.coverage || {}).multi_year_tracks > 0);
    const warning = borrowed ? text.warning : null;
    notice.hidden = false;
    notice.classList.toggle("notice-warning", Boolean(warning));
    notice.setAttribute("role", warning ? "alert" : "note");
    if (warning) notice.replaceChildren(
      el("strong", { class: "notice-title", text: warning.title }),
      el("p", { text: warning.body }),
      el("p", {}, [el("strong", { text: warning.advice[0] }), warning.advice[1]]),
      el("p", { class: "notice-detail", text: text.notice }));
    else notice.textContent = text.notice;
    $("#human-block").hidden = asset.source !== "method_a";
    $("#asset-title").textContent = asset.name;
    const years = (asset.coverage && asset.coverage.years) || [];
    $("#asset-subtitle").textContent = years.length ? `Inspections: ${years.join(", ")} · forecasts start from the ${asset.latest_inspection_year ?? "–"} inspection` : "No extracted defects.";
    const chips = $("#asset-chips"); chips.innerHTML = "";
    const c = asset.coverage || {};
    [[`${c.defects || 0} defect events`], [`${c.element_keyed || 0} on numbered elements`], [`${c.multi_year_tracks || 0} linked tracks`],
      [`${asset.pairs_summary.fit_eligible} pairs used in fit`]].forEach(([t]) => chips.append(el("span", { class: "chip", text: t })));
    const pc = $("#pairs-chips"); pc.innerHTML = "";
    const ps = asset.pairs_summary;
    [["worsened", ps.worsened], ["stable", ps.stable], ["repaired", ps.repaired], ["improved, unexplained", ps.improved_unexplained]]
      .forEach(([l, v]) => pc.append(el("span", { class: "chip", text: `${v} ${l}` })));

    stackedTimeline($("#timeline-chart"), asset);
    outlookChart($("#outlook-chart"), $("#outlook-heroes"), asset);

    const fa = $("#filter-area"); fa.innerHTML = ""; fa.append(el("option", { value: "", text: "all areas" }));
    asset.areas.forEach(a => fa.append(el("option", { value: a.key, text: a.label })));
    selectedArea = null;
    renderAreas(asset);
    const fc = $("#filter-class"); fc.innerHTML = ""; fc.append(el("option", { value: "", text: "all classes" }));
    const classes = [...new Set(asset.current_defects.map(r => r.defect_class))].sort();
    classes.forEach(k => fc.append(el("option", { value: k, text: D.class_labels[k] || k })));
    $("#filter-grade").value = "0"; $("#filter-search").value = "";
    $("#defects-subtitle").textContent = asset.current_defects.length
      ? `${text.defects(asset.latest_inspection_year)} Grade at next inspection = most likely grade ${NEXT} years on (severity forecast). P(repair) = probability of reaching grade 3 (advanced) by that horizon; time to intervention is the median year it gets there.`
      : "No inspection report with extracted defects for this structure.";
    defectsTable(asset);
    tracksTable(asset);
    humanTable(asset);
  }
  renderAsset(key);
  return renderAsset;
}

/* The Dataset menu. It lists the structures forecast in advance (window.FORECAST_DATA) and, from the server's
   list (GET /api/analysis/datasets), saved reports, this browser's temporary runs and the published Method B
   datasets. A structure forecast in advance shows at once; any other dataset is forecast now by
   live-results.js, and its result replaces #page-body. */
(function () {
  "use strict";
  const byId = id => document.getElementById(id);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = n => Number(n).toLocaleString("en-US");
  const clock = seconds => new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const body = byId("page-body"), menu = byId("datasetSelect");
  const pristine = body.innerHTML;
  const published = window.FORECAST_DATA;
  // Menu sections, in order. "shown" holds the dataset on screen when the list does not have it.
  const GROUPS = [["shown", "Showing now"], ["temporary", "Your temporary runs (this browser)"],
    ["advance", "Structures forecast in advance"], ["published", "Published Method B datasets"],
    ["saved", "Saved reports on this site"]];
  // The structures forecast in advance: those followed across inspections first, then the most defects.
  const structures = published ? [...published.assets].sort((a, b) => {
    const ra = a.coverage?.multi_year_tracks || 0, rb = b.coverage?.multi_year_tracks || 0;
    if (rb !== ra) return rb - ra;
    return (b.coverage?.defects || 0) - (a.coverage?.defects || 0);
  }) : [];
  // shown: id of the dataset on screen. showStructure: shows another structure of the document made in advance
  // while that document is the one drawn; null while a live result is.
  const state = { datasets: [], shown: "", label: "", showStructure: null };
  let live = null;  // the run controls of live-results.js

  // The structure forecast in advance for a dataset id ("published:alameda"), or null: it is then forecast now.
  const advance = id => (id.startsWith("published:") && structures.find(a => a.key === id.slice(10))) || null;
  function structureEntry(asset) {
    const c = asset.coverage || {}, years = c.years || [];
    const span = years.length > 1 ? `${years.length} inspections, ${years[0]} to ${years[years.length - 1]}`
      : years.length ? `1 inspection, ${years[0]}` : "no inspection";
    return { id: `published:${asset.key}`, group: "advance", label: asset.name, available: true, reason: "",
      detail: [`${num(c.defects || 0)} defects`, span, c.multi_year_tracks ? "linked across inspections" : "", "forecast in advance"].filter(Boolean).join(" · ") };
  }
  // Everything the menu lists: the structures forecast in advance, then the server's datasets they do not cover.
  function entries() {
    const now = Date.now();
    return [...structures.map(structureEntry),
      ...state.datasets.filter(d => !advance(d.id) && (d.group !== "temporary" || !d.expires_at || d.expires_at * 1000 > now))];
  }

  function renderDatasets() {
    let list = entries();
    if (state.shown && !list.some(d => d.id === state.shown)) {
      list = [{ id: state.shown, group: "shown", label: state.label, detail: "", available: true, reason: "" }, ...list];
    }
    menu.innerHTML = (state.shown ? "" : `<option value="" disabled hidden>Choose a dataset</option>`)
      + GROUPS.map(([key, label]) => {
        const rows = list.filter(d => d.group === key);
        return rows.length ? `<optgroup label="${esc(label)}">${rows.map(d =>
          `<option value="${esc(d.id)}"${d.available || d.can_explore ? "" : " disabled"}>${esc(d.label)}${d.available ? "" : d.can_explore ? " (estimates available)" : " (not available)"}</option>`).join("")}</optgroup>` : "";
      }).join("");
    menu.value = state.shown;
    const chosen = list.find(d => d.id === state.shown);
    byId("datasetDetail").textContent = [chosen && chosen.detail,
      chosen && chosen.group === "temporary" && chosen.expires_at ? `kept until ${clock(chosen.expires_at)}` : ""].filter(Boolean).join(" · ");
    // A menu cannot say why an entry is greyed out, so the reasons are listed beside it.
    const blocked = list.filter(d => !d.available);
    byId("datasetBlocked").hidden = !blocked.length;
    byId("datasetBlocked").innerHTML = `<summary>${blocked.length} ${blocked.length === 1 ? "dataset" : "datasets"} unavailable with default grades</summary>`
      + `<ul>${blocked.map(d => `<li><b>${esc(d.label)}</b>: ${esc(d.reason)}</li>`).join("")}</ul>`;
  }

  function draw(data, job, key) { body.innerHTML = pristine; return renderForecast(data, job, key); }

  function showAdvance(asset) {
    if (state.showStructure) state.showStructure(asset.key);
    else state.showStructure = draw(published, null, asset.key);
    state.shown = `published:${asset.key}`; state.label = asset.name;
    renderDatasets();
    if (!live) return;
    live.clearAlert();
    live.showPublished();
  }
  // What the page shows before a dataset is chosen, and again when the temporary run on screen expires.
  function showDefault() {
    if (structures.length) { showAdvance(structures[0]); return; }
    state.showStructure = null; state.shown = ""; state.label = "";
    body.innerHTML = "<p style='padding:24px'>The forecasts made in advance are missing. Rebuild them with <code>uv run scripts/build_forecast.py</code>. You can still choose a dataset in the Dataset menu to run the forecast on it now.</p>";
    renderDatasets();
  }

  // The person chose a dataset: show its forecast made in advance, or run the forecast on it now.
  async function choose(id, includeEstimates = false) {
    const asset = advance(id);
    if (asset) {
      showAdvance(asset);
      history.replaceState(null, "", `?${new URLSearchParams({ dataset: id })}`);
      return;
    }
    const chosen = state.datasets.find(d => d.id === id);
    const shown = live ? await live.run(id, chosen ? chosen.label : "", includeEstimates) : false;
    // A run that failed or was stopped leaves the earlier dataset on screen: the menu must say so.
    if (!shown) renderDatasets();
  }

  menu.addEventListener("change", () => choose(menu.value));
  if (window.CoastwiseLive) {
    live = window.CoastwiseLive.mount({
      host: byId("live-bar"), kind: "forecast", noun: "forecast",
      reports: byId("temporary-reports"),
      published: published
        ? "This structure was forecast in advance. Choose another dataset in the Dataset menu to run the forecast on it now."
        : "Choose a dataset in the Dataset menu to run the forecast on it now.",
      onResult: (result, job) => {
        state.showStructure = null;
        draw(result, job);
        state.shown = job.dataset; state.label = job.label;
        renderDatasets();
        window.scrollTo({ top: 0 });
      },
      onReset: showDefault,
      onStop: renderDatasets,
      onDatasets: list => { state.datasets = list; renderDatasets(); },
    });
  }
  // A link opens straight on its dataset: /forecast/?dataset=run:<id> from a run's results page or My Runs.
  const linked = new URLSearchParams(location.search).get("dataset") || "";
  if (advance(linked)) showAdvance(advance(linked)); else showDefault();
  if (linked && !advance(linked)) choose(linked, new URLSearchParams(location.search).get("estimates") === "1");
})();

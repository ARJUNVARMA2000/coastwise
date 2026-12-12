/* My Runs: one row per report run this visitor can open (GET /api/my-runs).
   Each cell is a button to the page that shows that part of the run: the uploaded PDF, the extracted
   dataset, the method's page, and the run's feature importance and forecast results. The list is read from
   the server every time; nothing is kept in the browser. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const KINDS = [["feature-importance", "feature importance"], ["forecast", "forecast"]];
  const LABELS = ["Timestamp", "Run type", "Uploaded PDF", "Extracted dataset", "Method", "Feature importance", "Forecast"];
  const COLUMN = Object.fromEntries(LABELS.map((label, index) => [label, index]));
  const BUSY_MS = 4000, IDLE_MS = 30000;
  let runs = [], show = new URLSearchParams(location.search).get("show") || "all", minutes = 60;
  let shown = "", timer = null;

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value == null || value === false) continue;
      if (key === "class") node.className = value; else if (key === "text") node.textContent = value; else node.setAttribute(key, value);
    }
    (children || []).forEach((child) => child != null && node.append(child));
    return node;
  }
  const number = (n) => Number(n).toLocaleString("en-US");
  const day = (seconds) => new Date(seconds * 1000).toLocaleString([], { year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  // Only ever link inside this site.
  const local = (href) => (typeof href === "string" && href.startsWith("/") && !href.startsWith("//") ? href : null);

  /* One cell: a button to the page that shows this part of the run (or plain text when there is none),
     with a line underneath saying what it holds. */
  function cell(index, { label, href, primary, quiet, newTab, tag, sub, describe }) {
    const target = local(href);
    const button = target
      ? el("a", { class: "mr-btn" + (primary ? " mr-primary" : "") + (quiet ? " mr-quiet" : ""), href: target,
                  target: newTab ? "_blank" : null, rel: newTab ? "noopener" : null, "aria-label": describe, text: label })
      : el("span", { class: "mr-none", text: label });
    return el("td", { "data-label": LABELS[index] }, [
      el("div", { class: "mr-cell" }, [button, tag ? el("span", { class: "tag " + tag[0], text: tag[1] }) : null,
        sub ? el("span", { class: "sub", text: sub }) : null]),
    ]);
  }

  function timestampCell(run) {
    return el("td", { "data-label": LABELS[0] }, [el("div", { class: "mr-cell" }, [
      run.timestamp ? el("time", { class: "mr-time", datetime: new Date(run.timestamp * 1000).toISOString(), text: day(run.timestamp) })
        : el("span", { class: "mr-time", text: "Time not recorded" }),
    ])]);
  }

  /* Temporary run (this browser only, until it expires) or saved library run (the team's shared library). */
  function typeCell(run) {
    const temporary = run.kept === "temporary";
    const kept = !temporary ? "In the team library"
      : run.expires_at ? `Only in this browser · expires ${clock(run.expires_at)}` : "Only in this browser · still processing";
    return el("td", { "data-label": LABELS[1] }, [el("div", { class: "mr-cell" }, [
      el("span", { class: "mr-type " + (temporary ? "is-temporary" : "is-saved"), text: temporary ? "Temporary run" : "Saved library run" }),
      el("span", { class: "sub", text: kept }),
      temporary ? el("button", { type: "button", class: "mr-remove", "data-remove": run.id,
        text: run.dataset.state === "running" ? "Cancel and delete" : "Delete" }) : null,
    ])]);
  }

  function pdfCell(run) {
    const pages = run.pdf.pages ? `${number(run.pdf.pages)} page${run.pdf.pages === 1 ? "" : "s"}` : "";
    return cell(COLUMN["Uploaded PDF"], {
      label: run.pdf.filename, href: run.pdf.href, newTab: true, describe: `Open the PDF ${run.pdf.filename}`,
      sub: run.pdf.href ? pages : [pages, "PDF not on this server"].filter(Boolean).join(" · "),
    });
  }

  function datasetCell(run) {
    const d = run.dataset, name = run.pdf.filename;
    const rows = d.defects == null ? "" : `${number(d.defects)} defect row${d.defects === 1 ? "" : "s"}`;
    const g = run.grades;
    const breakdown = g ? [g.mapped + " inspector", g.graded + " verified", g.estimated + " estimated", g.ungraded + " ungraded"].join(" · ") : "";
    if (d.state === "ready") return cell(COLUMN["Extracted dataset"], { label: "View dataset", href: d.href, primary: true, describe: `View the dataset extracted from ${name}`,
      tag: run.status === "partial" ? ["wait", "Partial"] : null, sub: [rows, breakdown, d.detail].filter(Boolean).join(" · ") });
    if (d.state === "running") return cell(COLUMN["Extracted dataset"], { label: "View progress", href: d.href, describe: `View the progress of ${name}`, tag: ["wait", "Processing"], sub: d.detail });
    if (d.state === "failed") return cell(COLUMN["Extracted dataset"], { label: "See what happened", href: d.href, quiet: true, describe: `See why the run on ${name} did not finish`, tag: ["bad", "No dataset"], sub: d.detail });
    return cell(COLUMN["Extracted dataset"], { label: "Not shown", sub: [rows, breakdown, d.detail].filter(Boolean).join(" · ") });
  }

  function methodCell(run) {
    const m = run.method;
    return cell(COLUMN["Method"], { label: m.label, href: m.href, describe: `${m.label}: open its page`, sub: m.detail + " reader" });
  }

  function analysisCell(run, index, kind, noun) {
    const a = run.analyses[kind], name = run.pdf.filename;
    if (a.state === "ready") return cell(index, { label: "View results", href: a.href, primary: true, describe: `View the ${noun} results for ${name}`,
      tag: ["ok", "Ready"], sub: [a.detail, a.finished_at ? `computed ${clock(a.finished_at)}` : ""].filter(Boolean).join(" · ") });
    if (a.state === "running") return cell(index, { label: "View progress", href: a.href, describe: `View the ${noun} run for ${name}`, tag: ["wait", "Running"], sub: a.detail });
    if (a.state === "failed") return cell(index, { label: "Try again", href: a.href, quiet: true, describe: `Run the ${noun} again for ${name}`, tag: ["bad", "No result"], sub: a.detail });
    if (a.state === "explore") return cell(index, { label: "Run with estimates", href: a.href, quiet: true, sub: a.detail });
    if (a.state === "not_run") return cell(index, { label: "Run now", href: a.href, describe: `Run the ${noun} for ${name}`, sub: a.detail });
    return cell(index, { label: "Not available", sub: a.detail });
  }

  function render() {
    const counts = { all: runs.length, temporary: runs.filter((r) => r.kept === "temporary").length, library: runs.filter((r) => r.kept === "library").length };
    if (!(show in counts)) show = "all";
    for (const [key, count] of Object.entries(counts)) $("count-" + key).textContent = number(count);
    document.querySelectorAll("#filters button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.show === show)));
    const visible = runs.filter((r) => show === "all" || r.kept === show);
    $("filters").hidden = !runs.length;
    $("table-wrap").hidden = !visible.length;
    $("empty").hidden = Boolean(visible.length);
    $("empty-text").textContent = !runs.length ? "No runs yet. Upload a report and it is listed here with its dataset and results."
      : show === "temporary" ? `No temporary run from this browser right now. A temporary run stays here for ${minutes} minutes after it finishes.`
      : "No run has been saved to the team library.";
    $("rows").replaceChildren(...visible.map((run) => el("tr", {}, [
      timestampCell(run), typeCell(run), pdfCell(run), datasetCell(run), methodCell(run),
      ...KINDS.map(([kind, noun], i) => analysisCell(run, COLUMN["Feature importance"] + i, kind, noun)),
    ])));
    $("note").hidden = !runs.length;
    $("note").textContent = `Temporary runs are private to the browser that uploaded them and leave this list when they expire, ${minutes} minutes after processing, or are deleted. `
      + "Saved and temporary reports use inspector codes and verified grades by default. Run with estimates adds unverified model grades for that analysis.";
  }

  $("rows").addEventListener("click", async (event) => {
    const button = event.target.closest("button[data-remove]");
    if (!button) return;
    const id = button.dataset.remove;
    const run = runs.find(r => r.id === id && r.kept === "temporary");
    if (!run || !confirm(button.textContent + " the temporary run for " + run.pdf.filename + "?")) return;
    button.disabled = true;
    try {
      const response = await fetch("/api/runs/" + encodeURIComponent(id), {
        method: "DELETE", headers: {"X-Coastwise-Request": "1"}, credentials: "same-origin",
      });
      if (!response.ok && response.status !== 404) throw new Error();
      sessionStorage.removeItem("coastwise-method-a-" + id);
      runs = runs.filter(r => r.id !== id);
      render();
      await load();
    } catch {
      button.disabled = false;
      $("load-error").textContent = "Could not delete the temporary run. Try again.";
      $("load-error").hidden = false;
    }
  });

  async function load() {
    clearTimeout(timer);
    let busy = false;
    try {
      const response = await fetch("/api/my-runs", { cache: "no-store", credentials: "same-origin" });
      if (response.status === 401) { location.assign("/login"); return; }
      if (!response.ok) throw new Error(`The server answered ${response.status}.`);
      const data = await response.json();
      runs = data.runs; minutes = data.temporary_minutes || minutes;
      const text = JSON.stringify(data) + show;
      // Redraw only when something changed, so a button being read or focused is not replaced under the reader.
      if (text !== shown) { shown = text; render(); }
      $("load-error").hidden = true;
      $("updated").textContent = `Updated ${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" })}`;
      busy = runs.some((r) => r.dataset.state === "running" || KINDS.some(([kind]) => r.analyses[kind].state === "running"));
    } catch (error) {
      $("load-error").hidden = false;
      $("load-error").textContent = `Could not load the runs. ${error.message} Reload the page to try again.`;
    } finally {
      $("loading").hidden = true;
      if (!document.hidden) timer = setTimeout(load, busy ? BUSY_MS : IDLE_MS);
    }
  }

  document.querySelectorAll("#filters button").forEach((button) => button.addEventListener("click", () => {
    show = button.dataset.show; shown = "";
    history.replaceState(null, "", show === "all" ? location.pathname : `?${new URLSearchParams({ show })}`);
    render();
  }));
  // Coming back to the tab, or back from a results page, shows the list as it is now.
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
  window.addEventListener("pageshow", (event) => { if (event.persisted) load(); });
  load();
})();

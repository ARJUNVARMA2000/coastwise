/* Live results on the Model pages (Feature importance, Forecast).
   The person picks a dataset the site already holds: one of their temporary Method B runs in this browser,
   a published Method B report or, on Feature importance, a saved report. The server runs the page's
   analysis on it now (POST /api/analysis/<kind>), this script shows a loading wheel with the server's
   progress, and the page redraws itself with the result. Nothing is stored in the browser.
   Forecast picks in this script's "Run results for this report" dialog; Feature importance has its own
   dataset menu and only uses the run, the wheel and the status bar (picker: false). */
(function () {
  "use strict";
  const POLL_MS = 700;
  const MIN_VISIBLE_MS = 600;  // a result already computed still shows the wheel long enough to register
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const clock = (seconds) => new Date(seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

  // quiet: a refresh nobody asked for must not send the person to the sign-in page.
  async function api(path, body, quiet) {
    const response = await fetch(path, {
      method: body ? "POST" : "GET", cache: "no-store", credentials: "same-origin",
      headers: body ? { "X-Coastwise-Request": "1", "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    if (response.status === 401) { if (!quiet) location.assign("/login"); throw new Error("Sign in to this workspace to run results."); }
    let data = null;
    try { data = await response.json(); } catch (e) { data = null; }
    if (!response.ok) throw new Error((data && typeof data.detail === "string" && data.detail) || `The server answered ${response.status}. Try again.`);
    return data;
  }

  // The datasets the dialog offers, in menu order. The server also lists saved reports (group "saved").
  const GROUPS = [["temporary", "Your temporary Method B runs (this browser)"], ["published", "Published Method B datasets"]];

  /* options: host (element), kind ("forecast" | "feature-importance"), noun (how the page names its result),
     published (sentence describing what the page shows by default), onResult(result, job), onReset(),
     picker (false when the page has its own dataset menu: no dialog, no buttons, no run from the link),
     onStop() (the person stopped waiting for a run).
     Returns run(id, label), which resolves to true once that result is showing; datasets(), every dataset
     the server lists for this analysis; showPublished(sentence), which sets the bar back to published; and
     clearAlert(), which removes the last failure message. */
  function mount(options) {
    const { host, kind, noun } = options;
    const picker = options.picker !== false;
    const uid = `cw-live-${kind}`;
    host.innerHTML = `
      <div class="cw-live-bar">
        <div class="cw-live-text"><strong></strong><span></span><a class="cw-findings-link" hidden>View extracted findings</a></div>
        <button type="button" class="cw-live-reset" hidden>Back to published results</button>
        <button type="button" class="cw-live-run">Run results for this report</button>
      </div>
      <p class="cw-live-alert" role="alert" hidden></p>
      <dialog class="cw-live-dialog" aria-labelledby="${uid}-title">
        <form method="dialog">
          <h2 id="${uid}-title">Run results for this report</h2>
          <p class="cw-live-intro">Choose a dataset Method B has already extracted. The ${esc(noun)} runs now on its defect rows; nothing is uploaded or re-extracted.</p>
          <label class="cw-live-label" for="${uid}-select">Method B dataset</label>
          <select id="${uid}-select" class="cw-live-select" aria-describedby="${uid}-detail"></select>
          <p class="cw-live-detail" id="${uid}-detail"></p>
          <p class="cw-live-hint" hidden></p>
          <p class="cw-live-dialog-error" role="alert" hidden></p>
          <div class="cw-live-actions">
            <button type="button" class="cw-live-cancel">Cancel</button>
            <button type="submit" class="cw-live-go">Run results</button>
          </div>
        </form>
      </dialog>
      <div class="cw-live-overlay" role="status" aria-live="polite" hidden>
        <div class="cw-live-panel">
          <div class="cw-live-spinner" aria-hidden="true"></div>
          <strong class="cw-live-title"></strong>
          <span class="cw-live-dataset"></span>
          <span class="cw-live-stage"></span>
          <progress class="cw-live-progress" max="1" value="0" hidden></progress>
          <span class="cw-live-elapsed"></span>
          <button type="button" class="cw-live-stop">Stop waiting</button>
        </div>
      </div>`;
    const q = (selector) => host.querySelector(selector);
    const bar = q(".cw-live-bar"), heading = q(".cw-live-text strong"), sub = q(".cw-live-text span");
    const runButton = q(".cw-live-run"), resetButton = q(".cw-live-reset"), alertBox = q(".cw-live-alert");
    const dialog = q(".cw-live-dialog"), select = q(".cw-live-select"), detail = q(".cw-live-detail");
    const hint = q(".cw-live-hint"), dialogError = q(".cw-live-dialog-error"), go = q(".cw-live-go");
    const overlay = q(".cw-live-overlay");
    const findings = q(".cw-findings-link"), reports = options.reports;
    const pageTitle = document.title;
    const modelLinks = document.querySelectorAll('.cw-nav a[href="/forecast/"], .cw-nav a[href="/feature-importance/"]');
    let datasets = [], waiting = 0, ticker = null;
    let active = null, expiryTimer = null, loadingDatasets = null;

    function findingsUrl(dataset) {
      const id = dataset.slice(4); // The API identifies a temporary extraction as run:<id>.
      return "/extraction?" + new URLSearchParams({ private: id, inspection: "report:" + id, run: id });
    }
    function reportDetails(report) {
      const count = report.defects;
      return [count == null ? "" : `${count.toLocaleString()} ${count === 1 ? "finding" : "findings"}`,
        `Expires at ${clock(report.expires_at)}`].filter(Boolean).join(" · ");
    }
    function renderReports() {
      if (!reports) return;
      const temporary = datasets.filter(d => d.group === "temporary" && d.expires_at * 1000 > Date.now());
      const current = temporary.find(d => d.id === active?.dataset);
      if (current) sub.textContent = `Temporary report · ${reportDetails(current)}`;
      const others = temporary.filter(d => d !== current);
      reports.hidden = !others.length;
      reports.querySelector("h2").textContent = current ? "Other temporary reports" : "Your temporary reports";
      reports.querySelector("ul").innerHTML = others.map(d => `<li>
        <div><strong>${esc(d.label)}</strong><small>${esc(reportDetails(d))}</small></div>
        <a href="${esc(findingsUrl(d.id))}">View extracted findings</a>
        <a href="?${esc(new URLSearchParams({dataset: d.id}))}">Open forecast</a>
      </li>`).join("");
      clearTimeout(expiryTimer);
      if (temporary.length) {
        const nextExpiry = Math.min(...temporary.map(d => d.expires_at * 1000));
        expiryTimer = setTimeout(() => reconcileReports(), Math.max(0, nextExpiry - Date.now()));
      }
    }
    function reconcileReports() {
      if (reports && active?.dataset.startsWith("run:") &&
          !datasets.some(d => d.id === active.dataset && d.expires_at * 1000 > Date.now())) {
        options.onReset();
        showPublished();
        history.replaceState(null, "", location.pathname);
        fail("This temporary report expired or was deleted.");
      } else {
        renderReports();
      }
    }
    function loadDatasets(quiet = false) {
      if (!loadingDatasets) {
        loadingDatasets = api(`/api/analysis/datasets?${new URLSearchParams({kind})}`, null, quiet).then(data => {
          datasets = data.datasets.filter(d => GROUPS.some(([key]) => key === d.group));
          reconcileReports();
        }).finally(() => { loadingDatasets = null; });
      }
      return loadingDatasets;
    }

    function showPublished(sentence) {
      active = null;
      document.title = pageTitle;
      findings.hidden = true;
      host.classList.remove("cw-showing-report");
      modelLinks.forEach(link => { link.search = ""; });
      bar.classList.remove("is-live");
      heading.textContent = "Published results";
      sub.textContent = sentence || options.published;
      runButton.textContent = "Run results for this report";
      resetButton.hidden = true;
      renderReports();
    }
    function showLive(job) {
      active = job;
      const temporary = job.dataset.startsWith("run:");
      findings.hidden = !temporary;
      if (temporary) findings.href = findingsUrl(job.dataset);
      modelLinks.forEach(link => { link.search = temporary ? new URLSearchParams({dataset: job.dataset}).toString() : ""; });
      document.title = `${job.label} · ${pageTitle}`;
      host.classList.toggle("cw-showing-report", temporary);
      bar.classList.add("is-live");
      heading.textContent = job.label;
      sub.textContent = temporary ? "Temporary report · Available in this browser session"
        : job.dataset.startsWith("saved:") ? "Live results · Saved report" : "Live results · Published dataset";
      runButton.textContent = "Run another dataset";
      resetButton.hidden = !picker;
      renderReports();
    }
    function fail(message) { alertBox.hidden = false; alertBox.textContent = message; }

    function describe() {
      const chosen = datasets.find((d) => d.id === select.value);
      go.disabled = !chosen || !chosen.available;
      if (!chosen) { detail.textContent = ""; return; }
      detail.textContent = chosen.detail
        + (chosen.group === "temporary" && chosen.expires_at ? ` · kept until ${clock(chosen.expires_at)}` : "")
        + (chosen.available ? "" : ` · not available: ${chosen.reason}`);
    }
    function fill() {
      select.innerHTML = GROUPS.map(([key, label]) => {
        const rows = datasets.filter((d) => d.group === key);
        return rows.length ? `<optgroup label="${esc(label)}">${rows.map((d) =>
          `<option value="${esc(d.id)}"${d.available ? "" : " disabled"}>${esc(d.label)}${d.available ? "" : " (not available)"}</option>`).join("")}</optgroup>` : "";
      }).join("");
      const first = datasets.find((d) => d.available);
      if (first) select.value = first.id;
      const temporary = datasets.some((d) => d.group === "temporary");
      hint.hidden = temporary;
      hint.innerHTML = temporary ? "" : 'No temporary Method B run from this browser is available. <a href="/?new=1">Upload a report</a> as a temporary run and it is listed here until it expires, one hour after processing.';
      describe();
    }
    async function open() {
      alertBox.hidden = true; dialogError.hidden = true;
      runButton.disabled = true;
      try {
        await loadDatasets();
        fill();
        if (dialog.showModal) dialog.showModal(); else dialog.setAttribute("open", "");
        select.focus();
      } catch (error) { fail(`Could not list the Method B datasets. ${error.message}`); }
      finally { runButton.disabled = false; }
    }

    function progress(job, started) {
      q(".cw-live-stage").textContent = job ? job.stage + (job.total ? ` · ${job.done} of ${job.total}` : "") : "Starting the analysis";
      const meter = q(".cw-live-progress");
      meter.hidden = !(job && job.total);
      if (job && job.total) meter.value = job.done / job.total;
      q(".cw-live-elapsed").textContent = `${Math.max(0, Math.round((performance.now() - started) / 1000))} s`;
    }
    // Resolves to true once this run's result is showing; false when it failed, was stopped or was overtaken.
    async function run(id, label) {
      const token = ++waiting, started = performance.now();
      alertBox.hidden = true;
      q(".cw-live-title").textContent = `Running the ${noun}…`;
      q(".cw-live-dataset").textContent = label || "";
      progress(null, started);
      overlay.hidden = false;
      let latest = null;
      clearInterval(ticker);
      ticker = setInterval(() => progress(latest, started), 1000);
      try {
        let job = await api(`/api/analysis/${kind}`, { dataset: id });
        if (token !== waiting) return false;
        label = job.label;
        q(".cw-live-dataset").textContent = label;
        // Always read the job back: the answer to starting a run never carries the result itself.
        do {
          if (token !== waiting) return false;
          latest = job; progress(job, started);
          if (job.status === "running") await sleep(POLL_MS);
          job = await api(`/api/analysis/jobs/${encodeURIComponent(job.id)}`);
        } while (job.status === "running");
        if (token !== waiting) return false;
        if (job.status !== "complete") throw new Error(job.error || "The analysis did not finish. Try again.");
        const shown = performance.now() - started;
        if (shown < MIN_VISIBLE_MS) await sleep(MIN_VISIBLE_MS - shown);
        if (token !== waiting) return false;
        const report = datasets.find(d => d.id === id);
        if (report?.expires_at && report.expires_at * 1000 <= Date.now()) throw new Error("The temporary report expired.");
        options.onResult(job.result, job);
        showLive(job);
        history.replaceState(null, "", `?${new URLSearchParams({ dataset: id })}`);
        return true;
      } catch (error) {
        if (token === waiting) fail(`No results for ${label || "this dataset"}: ${error.message}`);
        return false;
      } finally {
        if (token === waiting) { clearInterval(ticker); overlay.hidden = true; }
      }
    }

    runButton.addEventListener("click", open);
    select.addEventListener("change", describe);
    q(".cw-live-cancel").addEventListener("click", () => dialog.close());
    dialog.querySelector("form").addEventListener("submit", (event) => {
      event.preventDefault();
      const chosen = datasets.find((d) => d.id === select.value);
      if (!chosen || !chosen.available) { dialogError.hidden = false; dialogError.textContent = "Choose a dataset that is available."; return; }
      dialog.close();
      run(chosen.id, chosen.label);
    });
    q(".cw-live-stop").addEventListener("click", () => {
      // The server finishes the run and keeps the answer, so asking again later is immediate.
      waiting++; clearInterval(ticker); overlay.hidden = true;
      if (options.onStop) options.onStop();
    });
    resetButton.addEventListener("click", () => {
      waiting++; alertBox.hidden = true;
      options.onReset();
      showPublished();
      history.replaceState(null, "", location.pathname);
    });

    showPublished();
    runButton.hidden = !picker;
    if (reports) {
      const refresh = () => loadDatasets(true).catch(() => fail("Could not refresh your temporary reports. Reload this page to try again."));
      refresh();
      document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
      window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
    }
    // A link from a run's results page opens straight on that run: /forecast/?dataset=run:<id>
    const linked = new URLSearchParams(location.search).get("dataset");
    if (linked && picker) run(linked, "");
    return {
      run, showPublished,
      datasets: async () => (await api(`/api/analysis/datasets?${new URLSearchParams({ kind })}`, null, true)).datasets,
      clearAlert: () => { alertBox.hidden = true; },
    };
  }

  window.CoastwiseLive = { mount };
})();

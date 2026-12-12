/* Live results on the Model pages (Feature importance, Forecast).
   The person picks a dataset the site already holds in the page's Dataset menu: one of their temporary
   Method B runs in this browser, a published Method B report or a saved report.
   The server runs the page's analysis on it now (POST /api/analysis/<kind>), this script shows a loading
   wheel with the server's progress, and the page redraws itself with the result. Nothing is stored in the
   browser. The menu belongs to the page; this script holds the run, the wheel, the status bar and, on
   Forecast, the list of the person's temporary reports. */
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

  /* options: host (element), kind ("forecast" | "feature-importance"), noun (how the page names its result),
     published (sentence describing what the page shows by default), onResult(result, job),
     onStop() (the person stopped waiting for a run), reports (element that lists the person's temporary
     reports), onReset() (the temporary report on screen expired: show the default again) and
     onDatasets(list) (the server's dataset list, each time this script reads it: when the page opens and
     when the person returns to it).
     Returns run(id, label), which resolves to true once that result is showing; datasets(), every dataset
     the server lists for this analysis; showPublished(sentence), which sets the bar back to published; and
     clearAlert(), which removes the last failure message. */
  function mount(options) {
    const { host, kind, noun } = options;
    host.innerHTML = `
      <div class="cw-live-bar">
        <div class="cw-live-text"><strong></strong><span></span><a class="cw-findings-link" hidden>View extracted findings</a></div>
      </div>
      <div class="cw-grade-choice" hidden>
        <div><strong></strong><p></p></div>
        <button type="button"></button>
      </div>
      <p class="cw-live-alert" role="alert" hidden></p>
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
    const alertBox = q(".cw-live-alert"), overlay = q(".cw-live-overlay");
    const findings = q(".cw-findings-link"), reports = options.reports;
    const choice = q(".cw-grade-choice"), modeButton = choice.querySelector("button");
    const pageTitle = document.title;
    function gradeChoice(report, exploratory = false) {
      choice.hidden = !report?.can_explore;
      if (choice.hidden) return;
      const g = report.grades;
      const added = g.exploratory.graded - g.default.graded;
      const label = added.toLocaleString() + (added === 1 ? " model estimate" : " model estimates");
      choice.classList.toggle("is-exploratory", exploratory);
      choice.querySelector("strong").textContent = exploratory
        ? "Exploratory results · Includes " + label
        : report.label + " · " + g.default.graded.toLocaleString() + " eligible without estimates";
      choice.querySelector("p").textContent = (exploratory
        ? "These grades include unverified predictions."
        : "Add " + label + " for an exploratory run on " + g.exploratory.graded.toLocaleString() + " rows.")
        + (kind === "forecast" ? " Estimated grades can change the forecast. Review the evidence before use."
          : " The rankings may reflect how the model assigned grades.");
      modeButton.textContent = !exploratory ? "Include model estimates"
        : report.available ? "Use verified grades only" : "Return to published results";
      modeButton.onclick = () => {
        if (exploratory && !report.available) {
          options.onReset();
          history.replaceState(null, "", location.pathname);
        } else {
          return run(report.id, report.label, !exploratory);
        }
      };
    }
    const modelLinks = document.querySelectorAll('.cw-nav a[href="/forecast/"], .cw-nav a[href="/feature-importance/"]');
    let datasets = [], waiting = 0, ticker = null;
    let active = null, expiryTimer = null, loadingDatasets = null;

    function findingsUrl(dataset) {
      const id = dataset.split(":")[1];
      if (dataset.startsWith("saved:")) return "/extraction?" + new URLSearchParams({inspection: "report:" + id, run: id});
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
      if (active?.dataset.startsWith("run:") &&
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
          datasets = data.datasets;
          if (options.onDatasets) options.onDatasets(datasets);
          reconcileReports();
        }).finally(() => { loadingDatasets = null; });
      }
      return loadingDatasets;
    }

    function showPublished(sentence) {
      waiting++;
      clearInterval(ticker);
      overlay.hidden = true;
      active = null;
      gradeChoice(null);
      document.title = pageTitle;
      findings.hidden = true;
      host.classList.remove("cw-showing-report");
      modelLinks.forEach(link => { link.search = ""; });
      bar.classList.remove("is-live");
      heading.textContent = "Published results";
      sub.textContent = sentence || options.published;
      renderReports();
    }
    function showLive(job) {
      active = job;
      const temporary = job.dataset.startsWith("run:");
      findings.hidden = !temporary && !job.dataset.startsWith("saved:");
      if (!findings.hidden) findings.href = findingsUrl(job.dataset);
      modelLinks.forEach(link => { link.search = !findings.hidden ? new URLSearchParams({dataset: job.dataset}).toString() : ""; });
      document.title = `${job.label} · ${pageTitle}`;
      host.classList.toggle("cw-showing-report", temporary);
      bar.classList.add("is-live");
      heading.textContent = job.label + (job.include_estimates ? " · Exploratory" : "");
      sub.textContent = temporary ? "Temporary report · Available in this browser session"
        : job.dataset.startsWith("saved:") ? "Live results · Saved report" : "Live results · Published dataset";
      renderReports();
    }
    function fail(message) { alertBox.hidden = false; alertBox.textContent = message; }

    function progress(job, started) {
      q(".cw-live-stage").textContent = job ? job.stage + (job.total ? ` · ${job.done} of ${job.total}` : "") : "Starting the analysis";
      const meter = q(".cw-live-progress");
      meter.hidden = !(job && job.total);
      if (job && job.total) meter.value = job.done / job.total;
      q(".cw-live-elapsed").textContent = `${Math.max(0, Math.round((performance.now() - started) / 1000))} s`;
    }
    // Resolves to true once this run's result is showing; false when it failed, was stopped or was overtaken.
    async function run(id, label, includeEstimates = false) {
      const token = ++waiting, started = performance.now();
      let report;
      try {
        if (!datasets.some(d => d.id === id)) await loadDatasets();
        if (token !== waiting) return false;
        report = datasets.find(d => d.id === id);
        if (!report) throw new Error("This report is no longer available.");
        includeEstimates = Boolean(includeEstimates && report.can_explore);
        if (!includeEstimates && !report.available) {
          if (active) {
            options.onReset();
            history.replaceState(null, "", location.pathname);
          }
          gradeChoice(report);
          fail(report.label + " · " + report.reason + ". The results below still show " + heading.textContent + ".");
          return false;
        }
      } catch (error) {
        if (token === waiting) fail(error.message);
        return false;
      }
      alertBox.hidden = true;
      q(".cw-live-title").textContent = `Running the ${noun}…`;
      q(".cw-live-dataset").textContent = label || "";
      progress(null, started);
      overlay.hidden = false;
      let latest = null;
      clearInterval(ticker);
      ticker = setInterval(() => progress(latest, started), 1000);
      try {
        let job = await api(`/api/analysis/${kind}`, { dataset: id, include_estimates: includeEstimates });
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
        if (report?.expires_at && report.expires_at * 1000 <= Date.now()) throw new Error("The temporary report expired.");
        options.onResult(job.result, job);
        showLive(job);
        gradeChoice(report, job.include_estimates);
        history.replaceState(null, "", `?${new URLSearchParams({ dataset: id })}`);
        return true;
      } catch (error) {
        if (token === waiting) fail(`No results for ${label || "this dataset"}: ${error.message}`);
        return false;
      } finally {
        if (token === waiting) { clearInterval(ticker); overlay.hidden = true; }
      }
    }

    q(".cw-live-stop").addEventListener("click", () => {
      // The server finishes the run and keeps the answer, so asking again later is immediate.
      waiting++; clearInterval(ticker); overlay.hidden = true;
      if (options.onStop) options.onStop();
    });
    showPublished();
    if (reports || options.onDatasets) {
      const refresh = () => loadDatasets(true).catch(() => fail("Could not refresh your temporary reports. Reload this page to try again."));
      refresh();
      document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
      window.addEventListener("pageshow", event => { if (event.persisted) refresh(); });
    }
    return {
      run, showPublished,
      datasets: async () => { await loadDatasets(true); return datasets; },
      clearAlert: () => { alertBox.hidden = true; },
    };
  }

  window.CoastwiseLive = { mount };
})();

# Coastwise · Method A

Two PDF readers share this app and its output tables: Method A (native text, used by earlier saved reports) and Method B (layout-aware with OCR, used by every new upload). Each run's `manifest.csv` names its method. The value `method-a-one-shot-1` names the shared table format. A preview or a run that extracts nothing produces no result tables.

## Temporary runs and partial results

Open **My Runs** in the browser that uploaded the file. **Cancel and delete** stops a temporary extraction and removes its files after open downloads finish. **Delete** removes a finished temporary run. A request already sent to the provider may still be billed. Saved reports stay in the team library. If a temporary link expires or the server restarts, upload the PDF again.

The results page and the Excel, CSV and JSON manifests identify skipped scans, low-text pages, failed requests and pages outside your selection. Page numbers count from the first PDF page. Review the listed pages in the source before relying on a partial result.

An HTTP 429 on a model request allows up to two retries for that chunk within the existing time, cost and request limits. The app respects the provider’s wait time or uses a short increasing delay. It does not repeat a request after a connection failure or a billing error.

## Saved Method A reports

**PDF native text → bounded chunks → one extraction-and-grade call per chunk → local validation → defect tables, PDF evidence and exports.**

The current showcase contains eight saved Method A reports: Alameda 2017, Berkeley 2017 and the six Southwest Brooklyn DSNY inspections from 2020 through 2025.

| Report | PDF pages | Provisional records |
| --- | ---: | ---: |
| Alameda 2017 | 381 | 376 |
| Berkeley 2017 | 278 | 778 |
| DSNY 2020 | 12 | 8 |
| DSNY 2021 | 10 | 32 |
| DSNY 2022 | 20 | 42 |
| DSNY 2023 | 52 | 121 |
| DSNY 2024 | 101 | 813 |
| DSNY 2025 | 95 | 427 |

Alameda and Berkeley were restored from their exact saved results without new model calls. Their partial extraction and source-review warnings are preserved. DSNY 2016 remains excluded. The Feature importance page now analyzes the Method B defect rows (one row = one defect, Alameda and Berkeley separately); rebuild its data with `uv run scripts/analyze_defect_importance.py`. The saved October 29 report-level analysis is kept at `/feature-importance/report-level.html`. See [release details](docs/method-a/latest-release.md) for coverage, processing and usage. Method B is maintained by the team.

## Forecast page

`/forecast/` leads with an area priority score, following Capstone's guidance that individual defects are rolled up into a score for each area of the structure rather than forecast one by one. Areas are 10-bent bands for the pile-by-pile reports and the named sub-structure otherwise; each gets a 0–100 score now and at the next inspection (taken as 5 years on), plus a time to intervention. The score weights and bands are placeholders to agree with Capstone and can be changed on the page. Clicking an area opens its breakdown: how the score splits between worst grade, share at grade 3+ and mean grade, now and at the next inspection; what repairing the severe or grade 3+ elements would do to it; elements and defect rows by grade; the defect classes behind it; the elements driving it; and a defect-by-defect forecast (grade at the next inspection, P(repair) at 1/3/5 years, time to intervention). Below it, the page keeps the per-defect severity at the next inspection and time to intervention, from a deterioration and repair-timing forecast for the Method B defect rows (Alameda 2016, Berkeley 2017), using the inspector's severity code as the grade. Rebuild its data with `uv run scripts/build_forecast.py`. Each of those reports holds one inspection, so the rates are fitted on `static/forecast/training_pairs.csv` (72 linked transitions from Southwest Brooklyn, Windmill Hill and Ocean Beach Pier, produced by the team's forecasting pipeline in the shared capstone repo) and applied unchanged; the page states this at the top. The page also shows Southwest Brooklyn (DSNY) 2015–2025, the one structure with repeat inspections, from `static/forecast/brooklyn_method_a.json`: its inspections, 2025 defects and linked tracks as saved from the earlier Method A library (model-assigned grades), with repair timing recomputed from the same rates.

## The Dataset menu on the Model pages

Both Model pages open on the published results and can run their analysis now on a dataset the site already holds. The server runs the page's analysis on the dataset's defect rows, the page shows a loading wheel with the server's progress, and it redraws itself with the result. A temporary run's results page links straight to both analyses (`/forecast/?dataset=run:<id>`, `/feature-importance/?dataset=run:<id>`).

Both pages have the same heading: the title on the left and a **Dataset** menu on the right, with a line about the chosen dataset under it. A dataset is greyed out, with the reason listed under the menu, when the analysis cannot run on it.

Both pages list your temporary runs, saved reports and published Method B datasets. Precomputed results still open immediately.

- **Forecast** needs at least one eligible current defect. Rates for a single inspection come from the existing training pairs.
- **Feature importance** needs at least 30 eligible rows, at least two grades, multiple element groups and a feature with at least ten observations and more than one value.
- **Run with estimates** appears when verified grades alone cannot support an analysis but the existing estimates make it possible. For an eligible report you can also choose **Include model estimates**. These runs are marked exploratory. Neither option makes another model call.

The analyses are the published ones: `coastwise.forecasting` and `coastwise.defect_importance` hold the code, and `scripts/build_forecast.py` and `scripts/analyze_defect_importance.py` call the same modules to rebuild the published files. Each live run is a short-lived child process (`python -m coastwise.live_analysis <kind>`), at most two at a time, stopped after four minutes. A result is kept in memory only. A temporary run's result is tied to the browser that owns the run and is dropped when the run is deleted or expires; the result for a published dataset or a saved report is shared, like the dataset, and is dropped after an hour. Nothing is written to the library and no model is called.

What a live run can and cannot say:

- **Grades** come from a source-backed inspector code or a verified rule. A bare S needs a legend confirming Severe. The marked form box or table rating cell takes precedence over other codes in the row. Historical, repaired and proposed work stays excluded in both modes. The original defect rating can be NR even when there is a project grade. Structure ratings appear separately with their source pages.
- **Downloads** include the default grade and exclusion reason in `analysis_grade` and `analysis_exclusion`. The manifest shows counts for both modes. Unverified estimates are provisional and can bias feature rankings and forecasts. Review the source before using them.
- **Forecast.** One upload is one inspection, so nothing links it to an earlier one. The rates fitted on `static/forecast/training_pairs.csv` are applied unchanged, as for Alameda and Berkeley. The page opens the result with a warning block saying so: the forecast uses deterioration rates learned from other structures, and the structure needs a second inspection from a different point in time for more accurate results. It also shows 0 linked tracks. Uploads are not linked to each other or to saved reports, so a second upload of the same structure is forecast on its own and carries the same warning. An inspection year missing from the report is taken as the current year and noted.
- **Feature importance.** Needs at least 30 graded rows, more than one severity and more than one bent or element; otherwise the page says why there is no result. Live runs use 30 resamples instead of the 200 behind the published reports, so intervals and rank stability are rougher; the page states this.
- **DSNY** is listed but not available: it is a multi-year series and these analyses read one inspection per report.

## My Runs

**My Runs** opens `/my-runs/` and reads `GET /api/my-runs`. The shared library includes the eight Method A release reports and eight published Method B datasets. Alameda and Berkeley each have one Method B entry. Each DSNY entry opens the defects for its inspection year (2020–2025). Signed-in visitors can also open temporary runs from their own browser. The team sign-in can see failed and replaced saved runs.

Each cell is a button to the page that shows that part of the run:

| Column | Opens |
| --- | --- |
| Timestamp | Not a button: when the run started |
| Run type | Not a button: **Temporary run** (this browser only, with its expiry time) or **Saved library run** |
| Uploaded PDF | The PDF itself, in a new tab (`/api/runs/<id>/download/source.pdf?inline=1`) |
| Extracted dataset | The run's results page; a run still processing or failed links to its status instead |
| Method | The Method A or Method B page |
| Feature importance, Forecast | That analysis for the run: **Run now** before it has been run, **View results** with a one-line summary once it has, **Try again** with the reason when it gave no result |

Temporary runs and saved reports show grade counts and eligibility for both analyses. **Run with estimates** opens an exploratory result directly. Nothing is recorded for this list: a temporary run leaves it when the run expires (one hour after processing) or is deleted, and after a server restart only the library rows remain.

## Method B and Answer key pages

The Method B page shows 4,628 reference rows for Alameda, Berkeley and the six DSNY North Fender inspections. The Answer key page shows the labeling rules and 20 original sample records with PDF excerpts. Corrections and splits leave 21 checked Alameda and Berkeley rows. DSNY contributes another 30 checked rows. The remaining rows are drafts. The separate saved library contains the model outputs used for comparison.

## Temporary runs and the team library

Sign in with the team password to browse the full library. Choose **Upload report** and select a PDF. **Temporary run** is the default. Choose DeepSeek V4.1 Flash 1017 or Claude Opus 5.5 and select **Extract and grade defects**. Open a finding’s citation to inspect the PDF page, or use **Download inspection** for CSV, JSON, Excel and ZIP exports. **Preview source** opens the PDF without calling a model.

Temporary uploads use Method B and belong to the uploading browser session. Results expire one hour after processing finishes. **Delete now** ends access immediately and removes the related upload, previews and results once active processing and downloads finish. A server restart discards temporary sessions. To keep a report for the team, choose **Save to team library** before selecting the file. This runs Method B with workspace billing, DeepSeek, high reasoning and a $5 per-report cap. A temporary copy of a library PDF has its own result.

The results show which pages were processed and which model the provider returned. **No pages were extracted** means that no selected page completed extraction. The failed run shows the known cause and has no findings downloads. **No findings found** includes the processed page count. Partial results identify coverage gaps.

Set `MIRA_PILOT_OPENROUTER_API_KEY` for temporary runs and `OPENROUTER_API_KEY` for saved extractions. The [setup guide](../Coastwise-Setup.md) covers the two upload paths and storage settings.

## Run locally

Start in a fresh checkout with Tesseract and English data installed. Read the [setup guide](../Coastwise-Setup.md) before installing into an existing data directory.

```sh
uv sync --frozen --python 3.12
cp -n .env.example .env
uv run --frozen python -m coastwise.method_a_release --data-root .local/runs
uv run --frozen coastwise serve --host 127.0.0.1 --port 8765
```

The saved showcase opens without model calls. The DSNY 2020–2025 high-reasoning runs use DeepSeek V4.1 Flash 1017 through DeepInfra, initially 24,000 native characters per chunk, up to 1,500 adjacent-context characters per side and at most four concurrent requests globally. Seventeen accepted chunks are reused; failed ranges are completed as 6,000-character and 2,000-character recovery chunks with no elapsed-time cutoff. The same $30 ledger retains initial billed/unknown charges and recovery usage.

## Findings and limitations

Each report opens as one report, retaining its physical sections/components, measurements, source-stated ratings, provisional project grades or uncertainty, and exact PDF quotations. CSV, JSON, Excel and ZIP use the same saved records.

Native text cannot interpret image-only pages, photographs or unreliable table reading order. Some appendix text is garbled. Repeated mentions, measurement-kind errors and rating/repair scope errors remain; inspect the source before quantitative use. Each defect's project grade names its source: the inspector's code, a verified rule, or an unverified model estimate, in that order. A row with none of these remains uncertain. Missing or ungraded findings never imply sound condition.

Long pile schedules and laboratory appendices can combine multiple member IDs or include material-test and repair observations. Record counts are not counts of unique damaged members. Publication does not certify extraction or engineering accuracy. No OCR, vision, separate grader/judge or model repair stage is added.

The verified release is packaged in `src/coastwise/method_a_assets/latest.zip`, with exact report identities, checksums and limitations in `latest.json`. Startup validates the complete bundle before replacing the active runtime dataset and rebuilding its report index. Repeated startup with the same release preserves later uploads. Credentials and Git history are outside the replacement scope.

## Checks and deployment

```sh
uv run pytest -q
uv run python scripts/prepare_railway_source.py
```

The password-protected Coastwise service automatically deploys watched application/build changes pushed or merged into `main` in `ARJUNVARMA2000/coastwise`, after GitHub Actions checks pass. Railway builds from `/Method A`. Other branches and documentation-only changes do not update production. See [Railway deployment](docs/railway.md) for the exact watched paths, release steps, persistent storage and manual fallback. Release verification does not require live inference.

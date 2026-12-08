# Coastwise · Method A

Two PDF readers share this app and its output tables: Method A (native text, used by earlier saved reports) and Method B (layout-aware with OCR, used by every new upload). Each run's `manifest.csv` names its method. The value `method-a-one-shot-1` names the shared table format. A preview or a run that extracts nothing produces no result tables.

Extract concise, source-linked findings from native-text PDF inspection reports.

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

- **Feature importance** lists the browser's own temporary Method B runs (complete or partial, until they expire), the published Method B datasets, and the saved reports that the Method A page lists. The published datasets analyzed in advance (Alameda and Berkeley) open at once; choosing any other dataset runs the analysis on it. A saved report needs 30 defect rows with a severity grade and more than one severity.
- **Forecast** lists the browser's own temporary Method B runs, the three structures forecast in advance (Southwest Brooklyn MTS from its saved Method A history, Alameda and Berkeley from their Method B rows) and the published Method B datasets. A structure forecast in advance opens at once; choosing a temporary run forecasts it now. The menu replaces the earlier Structure menu and run button. Saved reports are not listed. Under the status bar the page still lists the person's temporary reports, each with a link to its extracted findings.

The analyses are the published ones: `coastwise.forecasting` and `coastwise.defect_importance` hold the code, and `scripts/build_forecast.py` and `scripts/analyze_defect_importance.py` call the same modules to rebuild the published files. Each live run is a short-lived child process (`python -m coastwise.live_analysis <kind>`), at most two at a time, stopped after four minutes. A result is kept in memory only. A temporary run's result is tied to the browser that owns the run and is dropped when the run is deleted or expires; the result for a published dataset or a saved report is shared, like the dataset, and is dropped after an hour. Nothing is written to the library and no model is called.

What a live run can and cannot say:

- **Grade.** A row's grade is the inspector's code when the row carries one, otherwise the verified project grade. Unverified model estimates are not used. Rows with neither, and rows marked historical, repaired or proposed, are left out and counted on the page.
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

A temporary run offers both analyses. A saved library run offers Feature importance when enough of its rows carry a severity grade (the same rule as the Dataset menu on that page) and says why otherwise; the forecast does not run on saved reports. Nothing is recorded for this list: a temporary run leaves it when the run expires (one hour after processing) or is deleted, and after a server restart only the library rows remain.

## Method B and Answer key pages

`/method-b/` shows Method B rows for Alameda, Berkeley and DSNY North Fender 2020–2025, with a page-level comparison against Method A. `/answer-key/` lists the labelling rules, three open questions for Mira and the 20 spot-checked rows (Alameda, Berkeley). Both are static pages; their `data.json` files and crop images are generated by `dashboard/build_coastwise_pages.py` in the shared capstone repo. DSNY rows are still being checked, and its Method A numbers come from the 11 November run until 2020–2025 is rerun.

The current Method A library is separate from these static snapshots. This release preserves the team pages unchanged; their data is maintained by the team.

## Temporary runs and the team library

Sign in with the team password to browse the full library. Choose **Upload report** and select a PDF. **Temporary run** is the default. Choose DeepSeek V4.1 Flash 1017 or Claude Opus 5.5 and select **Extract and grade defects**. Open a finding’s citation to inspect the PDF page, or use **Download inspection** for CSV, JSON, Excel and ZIP exports. **Preview source** opens the PDF without calling a model.

Temporary uploads use Method B and belong to the uploading browser session. Results expire one hour after processing finishes. **Delete now** ends access immediately and removes the related upload, previews and results once active processing and downloads finish. A server restart discards temporary sessions. To keep a report for the team, choose **Save to team library** before selecting the file. This runs Method B with workspace billing, DeepSeek, high reasoning and a $5 per-report cap. A temporary copy of a library PDF has its own result.

The results show which pages were processed and which model the provider returned. **No pages were extracted** means that no selected page completed extraction. The failed run shows the known cause and has no findings downloads. **No findings found** includes the processed page count. Partial results identify coverage gaps.

On the single-process Railway service, configure `MIRA_PILOT_OPENROUTER_API_KEY` with the existing dedicated OpenRouter key limited to $25 total with no reset. Both temporary model choices share this key, a $5 per-report cap, 48,000 characters per input chunk and up to 48,000 output tokens per call. The server requires high reasoning on initial and follow-up calls. A missing or exhausted pilot key surfaces an error. Existing private-only credentials continue to work. Temporary reports use local session storage and require filesystem hosting. Report text goes to the selected provider during extraction.

## Run locally

```sh
uv sync --frozen
COASTWISE_DATA_DIR=.local/runs uv run python -m coastwise.method_a_release --data-root .local/runs
uv run coastwise serve --host 127.0.0.1 --port 8765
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

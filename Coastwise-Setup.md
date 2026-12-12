# Coastwise setup and handover

The Coastwise repository contains the extraction app, forecast model, feature importance analysis and eight saved reports. The separate testing archive contains the wider PDF collection, reference labels and review notes. The app runs without that archive.

## Run locally

Install **Python 3.12**, **uv** and **Tesseract with English language data**. The Railway Dockerfile already installs Tesseract. From a fresh checkout on macOS or Linux, run the following commands in the same terminal.

```sh
cd "Method A"
uv sync --frozen --python 3.12
cp -n .env.example .env
tesseract --list-langs
uv run --frozen python -m coastwise.method_a_release --data-root .local/runs
uv run --frozen coastwise serve --host 127.0.0.1 --port 8765
```

Use a fresh data directory for the first installation. The release installer can replace existing reports if the release marker is missing or changes. Back up an existing data directory first. A repeated installation with the same marker preserves later uploads.

Open [Coastwise locally](http://127.0.0.1:8765). Confirm that English (`eng`) appeared in the language list and that eight saved reports are visible. Open Alameda 2017, follow a source citation and download the spreadsheet. Saved results, source previews and both analyses on existing data require no provider key.

## Set the OpenRouter keys

In Railway, open **Coastwise → production → coastwise → Variables**. For local use, enter the values in `Method A/.env`. Restart the application after changing them. Keep the values out of Git, screenshots and the testing archive.

| Variable | Used for |
|---|---|
| `OPENROUTER_API_KEY` | New extractions saved to the shared team library |
| `MIRA_PILOT_OPENROUTER_API_KEY` | Temporary extractions, the default upload option |

Mira can put the same OpenRouter key in both variables. Separate keys allow independent spending limits. Changing only the first leaves temporary uploads on the previous key. The app caps each report at $5. Set an overall provider budget separately. A temporary run expires one hour after processing and is lost on restart.

## Keep the Railway service running

Before changing ownership, record the current deployment and back up the **entire persistent volume** while no runs are active. Keep the database, run folders, release marker and client password file together. Temporary runs are outside this volume.

| Setting | Expected configuration |
|---|---|
| Source | Coastwise GitHub repository, branch `main`, root `/Method A`, Dockerfile `Dockerfile` |
| Runtime | One replica, one application process, `COASTWISE_ROLE=web`, `PORT=8080`, health path `/health` |
| Storage | Volume mounted at `/data`, `COASTWISE_DATA_DIR=/data/runs`, `RAILWAY_RUN_UID=0` for volume setup |
| Login | `COASTWISE_AUTH_REQUIRED=1`, a strong `COASTWISE_ACCESS_PASSWORD` and a random `COASTWISE_SESSION_SECRET` of at least 32 characters |
| Site | `COASTWISE_PUBLIC_URL` set to the live HTTPS address, `COASTWISE_ENABLE_LEGACY_QUEUE=0` |

1. Transfer the GitHub repository and Railway project to Mira’s accounts. Recheck the connected repository, deployment branch, domain, billing and existing volume after ownership changes.
2. Apply Mira’s keys to both upload paths. Keep login protection enabled. The team password opens the shared library. A team member can use `/client-access` to issue a private upload login.
3. Check `/health`, sign in and open a saved report. Try **Preview source** with a test PDF. For a paid check, select a short page range on a PDF outside the eight saved reports. Test both storage modes and check usage in Mira’s account before retiring the old keys. A saved run remains visible to the team.
4. If a deployment fails, restore the previous working version. Restore the matching volume backup if the data changed. A code rollback alone cannot recover replaced files.

## Use and check the results

- **Partial extraction** lists the affected PDF pages in the result and download manifest. Review those pages in the source. For a stuck temporary run, choose **My Runs → Cancel and delete**. An expired link requires a fresh upload.
- **NR** means the defect lacks a reported rating. An overall structure rating does not grade every defect. Forecast needs one eligible current grade. Feature importance needs at least 30 eligible rows, varying grades, multiple elements and a usable varying feature. Estimates are optional and labeled separately.
- **HTTP 429** retries only the rejected model request, up to three total attempts. For persistent limits check the provider account. For a billing error check the key for the selected storage mode and its balance before retrying.

The app computes analyses on demand. To rebuild the published examples offline, run these commands from `Method A` in a working copy. They overwrite the generated page data. The forecast fits 44 eligible transitions out of 72 in `src/coastwise/static/forecast/training_pairs.csv`.

```sh
uv run --frozen python scripts/build_forecast.py
uv run --frozen python scripts/analyze_defect_importance.py
```

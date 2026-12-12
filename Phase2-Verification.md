# Coastwise Phase 2 verification

These checks used local application requests, real PDF reading and simulated provider responses. No paid model calls were made. The packaged app used the same eight saved reports as Phase 1.

## Ocean Beach 2023

The test used `2023-ocean-beach-pier-evaluation.pdf` with 357 pages. Its SHA-256 is `eb3c09610312728ccdfc6964ae60561272f469302c8ce0373c5d3d656b51fa15`.

| Check | Observation |
|---|---|
| Temporary upload | The packaged app reported **partial** with 354 processed pages. All ten simulated responses were valid and deliberately contained no findings. This tests coverage and leaves defect accuracy unmeasured. |
| Coverage | PDF pages **191, 204 and 206** fell below the OCR confidence threshold of 0.50. The scores were 0.00, 0.44 and 0.39 respectively. Excel, CSV and JSON contained matching reasons and page lists. |
| Timing | The packaged run took 14.6 seconds with simulated responses. All 44 local health requests succeeded. The 95th percentile was 0.36 seconds and the slowest took 2.20 seconds. |
| Memory | The reader alone peaked at 571 MiB. In the packaged application test the main process peaked at 776 MiB and the largest OCR child at 138 MiB. These peaks were measured separately. They do not establish Railway memory use. |
| Cancellation | During a second run at page 204, My Runs responded in 2.15 seconds. Deletion immediately hid the run. Its files were gone within 0.26 seconds of the delete request. A new test report then completed. |

Large scans use grayscale and a maximum long edge of 3,400 pixels. Normal pages retain the 200 dpi target. Only one layout read runs at a time per app process. Model requests can still overlap. Review fine print on large drawings against the PDF.

## Regression checks

- A simulated HTTP 429 retried only the rejected chunk. Concurrent requests shared a cooldown. Three rejected attempts left an explicit gap on the affected page. The request cap and deadline could stop retries earlier. A rejected attempt released its cost and token reservations.
- HTTP 402, HTTP 503 and interrupted responses were left for review without automatic resubmission. Cancelling an active request cannot guarantee a provider will stop billing for work already sent.
- Cancellation stopped OCR, an active model call and a 60-second retry delay. The run stayed inaccessible to a second browser. An open reader kept its files until release. Repeated deletion, expiry, restart and deleting a rerun preserved unrelated results.
- The packaged app opened eight saved reports. Forecast and feature importance each used 80 Alameda rows by default and 389 Berkeley rows with estimates enabled.
- The configured suites passed 203 Python tests and 28 JavaScript tests. Run `python -m pytest -q` and `node --test tests/*.test.cjs` from the Method A directory. JavaScript syntax checks and the Railway source package build also passed.

## Production checks still open

Railway logs for request `Ag6xTHg_TGSyCifk6WHkDg` were unreachable. Memory pressure remains a possible cause of the interruption. The Docker daemon was unavailable and local port binding was blocked, so the checks used the packaged app through its in-process test client. No release was pushed or deployed. A live run is still needed to check provider behavior, extraction quality and hosting limits.

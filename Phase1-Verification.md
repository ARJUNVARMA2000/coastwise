# Coastwise grading checks

These checks ran locally against the code from [PR #19](https://github.com/ARJUNVARMA2000/coastwise/pull/19) plus the Phase 1 changes. They used saved outputs, local PDF parsing and simulated model responses. No new provider requests were made.

## What the checks established

| Check | Result |
|---|---|
| Windmill Hill 2009 | The layout reader retained “Critical” on page 5 in the text prepared for the model. The inspection record points to that paragraph. A separate test confirms a structure rating alone cannot grade a defect. |
| Human-reviewed table examples | All eight inspector codes matched. Alameda pages 121, 114, 115 and 111 produced MD, MD, MJ and SV. Berkeley pages 176, 150, 204 and 222 produced MJ, MJ, MD and MD. This checks the reader and grade mapping with the reviewed element supplied. |
| Saved Alameda report | Forecast and feature importance each used 80 of 376 rows by default. The sources were inspector codes. The remaining rows comprised 243 without a supported grade, 46 proposed items, six estimates and one uncited estimate. |
| Saved Berkeley report | Both analyses reported zero eligible rows by default. Choosing **Run with estimates** used 389 of 778 rows in each analysis. The other rows comprised 351 without a supported grade, 23 repaired items and 15 uncited estimates. |
| Human-reviewed narrative examples | Of 12 examples, five matched one saved finding by page and normalized quotation. Three matched multiple findings and four had no exact match. None provided a one-to-one comparison of an estimate with a human 1–4 grade. The accuracy of the estimates remains unknown. |
| Export and interface | Checked default grade and exclusion fields across JSON, CSV, Excel and ZIP. Tested grade source labels, analysis choices and separate result caches. |
| Saved report timing | The private-copy test passed five consecutive times with both normal and delayed index writes. The full durable-data comparison remains in place. |
| Packaged application | The Railway source package loaded eight saved reports and passed the analysis checks through the application API. The Docker daemon was unavailable and the workspace blocked local port binding, so the container and browser checks remain open. |

## Reference PDFs

| File | Pages | SHA-256 |
|---|---:|---|
| 2009-windmill-hill-bulkhead-inspection.pdf | 26 | dd90b2b9d9d6da24ef3994544afea96afa825ba2dcc8e808d6d39a880120107c |
| 2012-windmill-hill-bulkhead-inspection.pdf | 28 | 55f74c20b306eeba11cb18d0f3cb48f382eb953fdf4da42ca80a01fad5bc60cd |
| 2023-ocean-beach-pier-evaluation.pdf | 357 | eb3c09610312728ccdfc6964ae60561272f469302c8ce0373c5d3d656b51fa15 |

## Outstanding retest

The original 161-row output and the identity of the 112-row report were unavailable locally. Rerun both original inputs after deployment. Compare grade source counts, exclusions and citations with the original exports. A defect may legitimately retain NR when the report gives only a structure rating. Ocean Beach is listed for identification only.

Run the configured tests from the Method A directory with `python -m pytest -q` and `node --test tests/*.test.cjs`. The local run passed 189 Python tests and 26 JavaScript tests.

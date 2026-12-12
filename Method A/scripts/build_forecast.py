# /// script
# requires-python = ">=3.11"
# dependencies = ["python-dotenv>=1", "numpy>=1.26"]
# ///
"""Rebuild the published Forecast page data.

Run from `Method A/`:  uv run scripts/build_forecast.py

The forecast itself lives in src/coastwise/forecasting.py, which the website also runs on demand for
a single Method B dataset.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from coastwise import forecasting  # noqa: E402

if __name__ == "__main__":
    forecasting.main()

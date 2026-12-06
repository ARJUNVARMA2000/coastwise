# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26"]
# ///
"""Rebuild the published Forecast page data.

Run from `Method A/`:  uv run scripts/build_forecast.py

The forecast itself lives in src/coastwise/forecasting.py, which the website also runs on demand for
a single Method B dataset. It is loaded by file path here, so this script needs numpy only.
"""
import importlib.util
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src/coastwise/forecasting.py"
spec = importlib.util.spec_from_file_location("coastwise_forecasting", SOURCE)
forecasting = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = forecasting
spec.loader.exec_module(forecasting)

if __name__ == "__main__":
    forecasting.main()

# /// script
# requires-python = ">=3.11"
# dependencies = ["python-dotenv>=1", "numpy>=1.26", "pandas>=2.1", "scipy>=1.11", "scikit-learn>=1.4"]
# ///
"""Rebuild the published Feature importance page data.

Run from `Method A/`:  uv run scripts/analyze_defect_importance.py

The analysis itself lives in src/coastwise/defect_importance.py, which the website also runs on demand
for a single Method B dataset (with fewer resamples).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from coastwise import defect_importance  # noqa: E402

if __name__ == "__main__":
    defect_importance.main()

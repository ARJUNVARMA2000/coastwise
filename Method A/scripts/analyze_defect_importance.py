# /// script
# requires-python = ">=3.11"
# dependencies = ["numpy>=1.26", "pandas>=2.1", "scipy>=1.11", "scikit-learn>=1.4"]
# ///
"""Rebuild the published Feature importance page data.

Run from `Method A/`:  uv run scripts/analyze_defect_importance.py

The analysis itself lives in src/coastwise/defect_importance.py, which the website also runs on demand
for a single Method B dataset (with fewer resamples). It is loaded by file path here, so this script
needs only the four packages above.
"""
import importlib.util
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src/coastwise/defect_importance.py"
spec = importlib.util.spec_from_file_location("coastwise_defect_importance", SOURCE)
defect_importance = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = defect_importance
spec.loader.exec_module(defect_importance)

if __name__ == "__main__":
    defect_importance.main()

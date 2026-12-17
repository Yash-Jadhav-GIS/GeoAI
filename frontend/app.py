"""Development shim — the Streamlit app lives in ``geoagent/ui/app.py``.

Run either ``geoagent ui`` (installed package) or
``streamlit run frontend/app.py`` (source checkout); both execute the same app.
"""

from pathlib import Path
import runpy

_REAL_APP = Path(__file__).resolve().parent.parent / "geoagent" / "ui" / "app.py"
runpy.run_path(str(_REAL_APP), run_name="__main__")

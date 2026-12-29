import os
from pathlib import Path

import pytest

os.environ["EEDS_DEMO"] = "1"
os.environ["EEDS_SKIP_ENV_WRITE"] = "1"
os.environ["EEDS_RUNTIME_CONFIG"] = str(Path(__file__).resolve().parent / "_runtime.json")


@pytest.fixture(autouse=True)
def _clean_runtime():
    path = Path(os.environ["EEDS_RUNTIME_CONFIG"])
    if path.exists():
        path.unlink()
    yield
    if path.exists():
        path.unlink()

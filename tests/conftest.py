import os
from pathlib import Path

import pytest

os.environ["EEDS_DEMO"] = "1"
os.environ["EEDS_SKIP_ENV_WRITE"] = "1"
os.environ["EEDS_RUNTIME_CONFIG"] = str(Path(__file__).resolve().parent / "_runtime.json")


@pytest.fixture(autouse=True)
def _clean_runtime():
    path = Path(os.environ["EEDS_RUNTIME_CONFIG"])
    backup = path.with_name(path.name + ".bak")
    if path.exists():
        path.unlink()
    if backup.exists():
        backup.unlink()
    yield
    if path.exists():
        path.unlink()
    if backup.exists():
        backup.unlink()

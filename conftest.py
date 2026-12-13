import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from elyra.data import Dataset  # noqa: E402


@pytest.fixture(scope="session")
def ds():
    try:
        return Dataset()
    except FileNotFoundError:
        pytest.skip("dataset not available (set ELYRA_DATASET_DIR)")

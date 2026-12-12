"""Shared fixtures for the data_access tests."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# make `agent` importable when pytest runs from the repository root
_CODE_DIR = Path(__file__).resolve().parents[1]
if str(_CODE_DIR) not in sys.path:
    sys.path.insert(0, str(_CODE_DIR))

_REPO_ROOT = Path(__file__).resolve().parents[2]

_SQLITE_FILES = [
    "ab_tests.sqlite",
    "ad_limits.sqlite",
    "ads.sqlite",
    "case_scopes.sqlite",
    "delivery_report.sqlite",
    "outcome_reports.sqlite",
    "secondary_reports.sqlite",
    "video_segment_metrics.sqlite",
]


@pytest.fixture(scope="session")
def dataset_dir() -> Path:
    """Dataset directory: DATASET_DIR env var, default <repo>/dataset."""
    default = _REPO_ROOT / "dataset"
    return Path(os.environ.get("DATASET_DIR", str(default)))


@pytest.fixture()
def data_access(dataset_dir):
    """A DataAccess over the real dataset, closed after the test."""
    from agent.data_access import DataAccess

    access = DataAccess(dataset_dir)
    try:
        yield access
    finally:
        access.close()


@pytest.fixture(scope="session", autouse=True)
def dataset_unchanged(dataset_dir):
    """CON-03: the dataset .sqlite files are byte-identical after the session."""
    import hashlib

    def digests():
        return {
            name: hashlib.sha256((dataset_dir / name).read_bytes()).hexdigest()
            for name in _SQLITE_FILES
        }

    before = digests()
    yield
    after = digests()
    assert after == before, "dataset .sqlite files changed during the session"

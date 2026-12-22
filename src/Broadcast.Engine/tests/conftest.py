from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import helpers  # noqa: E402


@pytest.fixture(scope="session")
def avpkg_dir(tmp_path_factory: pytest.TempPathFactory):
    """Gói .avpkg thật (2 state x 50 khung 1920x1080 RGBA ~ 830 MB) dựng MỘT lần cho cả phiên test."""
    d = tmp_path_factory.mktemp("avpkg") / "av_test.avpkg"
    helpers.build_test_package(d)
    yield d
    shutil.rmtree(d.parent, ignore_errors=True)


@pytest.fixture()
def tmp_out(tmp_path: Path) -> Path:
    return tmp_path

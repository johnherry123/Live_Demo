"""Định vị & nạp JSON Schema dùng chung (nguồn sự thật duy nhất ở /shared/contracts/schemas)."""
from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any


@lru_cache(maxsize=1)
def contracts_root() -> Path:
    """Thư mục /shared/contracts. Ghi đè bằng biến môi trường AVLIVE_CONTRACTS_ROOT khi đóng gói."""
    env = os.environ.get("AVLIVE_CONTRACTS_ROOT")
    if env:
        return Path(env)
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "schemas").is_dir() and (parent / "sqlite").is_dir():
            return parent
    raise FileNotFoundError("Không tìm thấy /shared/contracts (đặt AVLIVE_CONTRACTS_ROOT)")


def load_schema(relative: str) -> dict[str, Any]:
    """vd load_schema('ipc.schema.json') hoặc load_schema('db/size-rules.schema.json')."""
    return json.loads((contracts_root() / "schemas" / relative).read_text(encoding="utf-8-sig"))

"""Trình chạy SQLite migration (phía Python — dùng cho tooling/test; Studio.App dùng bản C# tương đương).

Quy tắc bất biến (giống hệt `SqliteMigrator.cs`):
  * Tệp `NNNN_ten.sql`, NNNN liên tục từ 0001, thực thi theo thứ tự, MỖI migration trong 1 transaction.
  * `schema_migrations` lưu sha256 (đã chuẩn hoá CRLF->LF) của từng migration đã áp dụng.
  * Migration đã áp dụng mà nội dung bị sửa  -> MigrationError (không bao giờ sửa migration cũ, hãy thêm mới).
  * DB mới hơn code (version > max) -> MigrationError (chặn downgrade).
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .schemas import contracts_root

_NAME = re.compile(r"^(\d{4})_([a-z0-9_]+)\.sql$")


class MigrationError(RuntimeError):
    """Migration sai (bị sửa sau khi áp dụng, chuỗi không liên tục, DB mới hơn code, hoặc SQL lỗi)."""


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: str
    checksum: str


def compute_checksum(sql: str) -> str:
    return hashlib.sha256(sql.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def discover(directory: Path | None = None) -> list[Migration]:
    directory = directory or contracts_root() / "sqlite" / "migrations"
    found: list[Migration] = []
    for p in sorted(directory.glob("*.sql")):
        m = _NAME.match(p.name)
        if not m:
            raise MigrationError(f"Tên migration không hợp lệ: {p.name}")
        sql = p.read_text(encoding="utf-8-sig")
        found.append(Migration(int(m.group(1)), m.group(2), sql, compute_checksum(sql)))
    for expected, mig in enumerate(found, start=1):
        if mig.version != expected:
            raise MigrationError(f"Chuỗi migration không liên tục: cần {expected:04d}, gặp {mig.version:04d}")
    return found


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), isolation_level=None)  # tự quản transaction
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def apply_migrations(conn: sqlite3.Connection, migrations: list[Migration] | None = None) -> list[int]:
    """Áp dụng các migration còn thiếu. Trả về danh sách version vừa áp dụng."""
    migrations = migrations if migrations is not None else discover()
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        " version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, applied_at INTEGER NOT NULL)"
    )
    applied = {r["version"]: r["checksum"] for r in conn.execute("SELECT version, checksum FROM schema_migrations")}
    latest = max((m.version for m in migrations), default=0)
    if applied and max(applied) > latest:
        raise MigrationError(f"DB ở version {max(applied)} mới hơn ứng dụng ({latest})")
    newly: list[int] = []
    for mig in migrations:
        if mig.version in applied:
            if applied[mig.version] != mig.checksum:
                raise MigrationError(f"Migration {mig.version:04d}_{mig.name} đã bị sửa sau khi áp dụng")
            continue
        now_ms = int(time.time() * 1000)
        script = (
            "BEGIN IMMEDIATE;\n" + mig.sql.rstrip() + "\n"
            f"INSERT INTO schema_migrations(version, name, checksum, applied_at) "
            f"VALUES ({mig.version}, '{mig.name}', '{mig.checksum}', {now_ms});\nCOMMIT;"
        )
        try:
            conn.executescript(script)
        except sqlite3.Error as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise MigrationError(f"Migration {mig.version:04d}_{mig.name} thất bại: {exc}") from exc
        newly.append(mig.version)
    return newly


def open_database(path: str | Path = ":memory:", migrate: bool = True) -> sqlite3.Connection:
    conn = connect(path)
    if migrate:
        apply_migrations(conn)
    return conn

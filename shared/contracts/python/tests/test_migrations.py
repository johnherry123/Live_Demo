"""Kiểm thử SQLite schema migrations (runner Python; bản C# có bộ test tương đương)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from avlive_contracts import migrations as mg
from avlive_contracts.schemas import contracts_root


@pytest.fixture()
def db() -> sqlite3.Connection:
    conn = mg.open_database(":memory:")
    yield conn
    conn.close()


def one(db, sql, *a):
    return db.execute(sql, a).fetchone()[0]


def add_shop(db, uid="shopee_vn_882910", folder="profiles/882910") -> int:
    return db.execute("INSERT INTO shop_profiles(shop_name, shopee_uid, webview_data_dir) VALUES('Shop 1', ?, ?)",
                      (uid, folder)).lastrowid


def test_applies_all_migrations_in_order(db) -> None:
    versions = [r["version"] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version")]
    assert versions == [1, 2, 3]
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"shop_profiles", "avatars", "products_sku", "product_scripts", "comment_logs", "live_sessions",
            "filler_templates", "filler_audios", "guardrail_keywords", "schema_migrations"} <= tables


def test_srs_required_columns_present(db) -> None:
    expected = {
        "shop_profiles": {"id", "shop_name", "shopee_uid", "webview_data_dir", "proxy_uri", "status"},
        "avatars": {"id", "shop_id", "avpkg_path", "engine_type", "voice_ref_wav"},
        "products_sku": {"id", "shop_id", "pin_index", "shopee_item_id", "aliases_json", "live_price",
                         "variants_stock_json", "size_rules_json", "broll_map_json"},
        "product_scripts": {"id", "sku_id", "variant_no", "script_text", "cached_pcm_path"},
        "comment_logs": {"id", "session_id", "viewer_name", "raw_text", "priority_tier", "ai_spoken_reply",
                         "latency_ms", "created_at"},
    }
    for table, cols in expected.items():
        have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
        assert cols <= have, (table, cols - have)


def test_idempotent_rerun(db) -> None:
    assert mg.apply_migrations(db) == []


def test_modified_applied_migration_is_detected(db) -> None:
    tampered = [mg.Migration(m.version, m.name, m.sql + "\n-- hack", mg.compute_checksum(m.sql + "\n-- hack"))
                for m in mg.discover()]
    with pytest.raises(mg.MigrationError, match="đã bị sửa"):
        mg.apply_migrations(db, tampered)


def test_checksum_is_line_ending_agnostic() -> None:
    assert mg.compute_checksum("a\r\nb\r\n") == mg.compute_checksum("a\nb\n")


def test_db_newer_than_code_rejected(db) -> None:
    db.execute("INSERT INTO schema_migrations VALUES (99,'future','x',0)")
    with pytest.raises(mg.MigrationError, match="mới hơn"):
        mg.apply_migrations(db)


def test_failed_migration_rolls_back(tmp_path: Path) -> None:
    conn = mg.connect(tmp_path / "t.db")
    bad = [mg.Migration(1, "bad", "CREATE TABLE ok(x); INSERT INTO nope VALUES(1);",
                        mg.compute_checksum("CREATE TABLE ok(x); INSERT INTO nope VALUES(1);"))]
    with pytest.raises(mg.MigrationError):
        mg.apply_migrations(conn, bad)
    assert one(conn, "SELECT count(*) FROM sqlite_master WHERE name='ok'") == 0
    assert one(conn, "SELECT count(*) FROM schema_migrations") == 0
    conn.close()


def test_migration_sequence_gap_rejected(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("CREATE TABLE a(x);", encoding="utf-8")
    (tmp_path / "0003_c.sql").write_text("CREATE TABLE c(x);", encoding="utf-8")
    with pytest.raises(mg.MigrationError, match="không liên tục"):
        mg.discover(tmp_path)


def test_seeds(db) -> None:
    assert one(db, "SELECT count(*) FROM filler_templates") == 3
    assert {r[0] for r in db.execute("SELECT id FROM filler_templates")} == {
        "filler_check_size_01", "filler_check_price_01", "filler_policy_01"}
    cats = {r[0] for r in db.execute("SELECT DISTINCT category FROM guardrail_keywords")}
    assert cats == {"OFF_PLATFORM_CONTACT", "OFF_PLATFORM_PAYMENT", "ABSOLUTE_CLAIM", "PROMPT_INJECTION"}


def test_seed_regex_patterns_compile_and_work(db) -> None:
    import re
    pats = [r[0] for r in db.execute("SELECT term FROM guardrail_keywords WHERE match_type='REGEX'")]
    assert pats
    for p in pats:
        re.compile(p)
    phone = next(p for p in pats if "84" in p)
    assert re.search(phone, "lien he 0912 345 678 nha")
    assert re.search(phone, "zalo +84 912-345-678")
    assert not re.search(phone, "giá 599000 đồng")
    assert not re.search(phone, "mã 12345")


def test_shop_profile_constraints(db) -> None:
    add_shop(db)
    with pytest.raises(sqlite3.IntegrityError):
        add_shop(db, folder="profiles/other")  # uid trùng
    with pytest.raises(sqlite3.IntegrityError):
        add_shop(db, uid="shopee_vn_1", folder="profiles/882910")  # webview_data_dir trùng -> cô lập cookie
    with pytest.raises(sqlite3.IntegrityError):
        add_shop(db, uid="vn_2", folder="p2")  # sai định dạng uid
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO shop_profiles(shop_name,shopee_uid,webview_data_dir,proxy_uri) "
                   "VALUES('x','shopee_vn_3','p3','ftp://bad')")
    db.execute("INSERT INTO shop_profiles(shop_name,shopee_uid,webview_data_dir,proxy_uri) "
               "VALUES('x','shopee_vn_4','p4','socks5://u:p@10.0.0.1:1080')")


def _avatar(db, shop_id, avatar_id="av_shop01_v3", face="a" * 64):
    db.execute("INSERT INTO avatars(id, shop_id, avpkg_path, face_hash) VALUES(?,?,?,?)",
               (avatar_id, shop_id, "x.avpkg", face))


def test_one_shop_one_unique_avatar(db) -> None:
    s1 = add_shop(db)
    s2 = add_shop(db, "shopee_vn_2", "profiles/2")
    _avatar(db, s1)
    with pytest.raises(sqlite3.IntegrityError):  # shop đã có avatar
        _avatar(db, s1, "av_other_v1", "b" * 64)
    with pytest.raises(sqlite3.IntegrityError):  # cùng khuôn mặt cho shop khác = Shared Avatar Penalty
        _avatar(db, s2, "av_shop02_v1", "a" * 64)
    with pytest.raises(sqlite3.IntegrityError):  # face_hash không phải sha256 hex
        _avatar(db, s2, "av_shop02_v1", "Z" * 64)
    _avatar(db, s2, "av_shop02_v1", "c" * 64)


def test_foreign_keys_enforced_and_cascade(db) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO avatars(id, shop_id, avpkg_path, face_hash) VALUES('av_x_v1', 999, 'p', ?)", ("d" * 64,))
    s = add_shop(db)
    _avatar(db, s)
    sku = db.execute("INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price) "
                     "VALUES(?,3,111,'Polo',599000)", (s,)).lastrowid
    db.execute("INSERT INTO product_scripts(sku_id,variant_no,script_text) VALUES(?,0,'xin chào')", (sku,))
    db.execute("DELETE FROM shop_profiles WHERE id=?", (s,))
    for t in ("avatars", "products_sku", "product_scripts"):
        assert one(db, f"SELECT count(*) FROM {t}") == 0


def test_products_sku_json_checks_and_uniqueness(db) -> None:
    s = add_shop(db)
    ins = ("INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price,{col}) "
           "VALUES(?,1,?,'P',100,?)")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins.format(col="aliases_json"), (s, 1, "not json"))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins.format(col="aliases_json"), (s, 2, '{"a":1}'))  # phải là array
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins.format(col="variants_stock_json"), (s, 3, "[]"))  # phải là object
    db.execute(ins.format(col="size_rules_json"), (s, 4, None))  # size_rules được phép NULL
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins.format(col="size_rules_json"), (s, 4, None))  # trùng (shop_id, shopee_item_id)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price) "
                   "VALUES(?,0,9,'P',100)", (s,))  # pin_index >= 1
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price) "
                   "VALUES(?,1,10,'P',-5)", (s,))


def test_json_defaults_conform_to_contract_schemas(db) -> None:
    from jsonschema import Draft202012Validator
    from avlive_contracts.schemas import load_schema
    s = add_shop(db)
    db.execute("INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price) "
               "VALUES(?,1,1,'P',1)", (s,))
    row = db.execute("SELECT aliases_json, variants_stock_json, broll_map_json FROM products_sku").fetchone()
    for col, schema in zip(row.keys(), ["db/aliases.schema.json", "db/variants-stock.schema.json", "db/broll-map.schema.json"]):
        Draft202012Validator(load_schema(schema)).validate(json.loads(row[col]))


def test_script_variants_bounded_and_unique(db) -> None:
    s = add_shop(db)
    sku = db.execute("INSERT INTO products_sku(shop_id,pin_index,shopee_item_id,product_name,live_price) "
                     "VALUES(?,1,1,'P',1)", (s,)).lastrowid
    for v in range(5):
        db.execute("INSERT INTO product_scripts(sku_id,variant_no,script_text) VALUES(?,?,'t')", (sku, v))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO product_scripts(sku_id,variant_no,script_text) VALUES(?,5,'t')", (sku,))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO product_scripts(sku_id,variant_no,script_text) VALUES(?,0,'t')", (sku,))


def test_comment_logs_rules(db) -> None:
    s = add_shop(db)
    sess = db.execute("INSERT INTO live_sessions(shop_id,status,started_at) VALUES(?, 'LIVE', 1000)", (s,)).lastrowid
    ins = ("INSERT INTO comment_logs(session_id,trace_id,viewer_name,raw_text,priority_tier,latency_ms) "
           "VALUES(?,?,?,?,?,?)")
    db.execute(ins, (sess, "cmt_20261222_00918", "anh_minh_89", "cao 1m75 nặng 72kg mặc size gì", "P0", 1450))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins, (sess, "cmt_20261222_00918", "x", "y", "P0", 1))       # trace_id trùng
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins, (sess, "cmt_2", "x", "y", "P9", 1))                    # tầng ưu tiên sai
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins, (sess, "cmt_3", "x", "y", "P1", -1))                   # latency âm
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("UPDATE live_sessions SET ended_at = 1 WHERE id=?", (sess,))  # ended < started
    assert one(db, "SELECT guardrail_verdict FROM comment_logs WHERE trace_id='cmt_20261222_00918'") == "NOT_EVALUATED"


def test_updated_at_trigger(db) -> None:
    s = add_shop(db)
    db.execute("UPDATE shop_profiles SET updated_at = 1 WHERE id=?", (s,))
    assert one(db, "SELECT updated_at FROM shop_profiles WHERE id=?", s) == 1  # đặt tay thì giữ nguyên
    db.execute("UPDATE shop_profiles SET shop_name='Renamed' WHERE id=?", (s,))
    assert one(db, "SELECT updated_at FROM shop_profiles WHERE id=?", s) > 1_700_000_000_000


def test_filler_audio_duration_bounded(db) -> None:
    s = add_shop(db)
    ins = "INSERT INTO filler_audios(shop_id,filler_id,wav_path,duration_ms,voice_hash) VALUES(?,?,?,?,?)"
    db.execute(ins, (s, "filler_check_size_01", "w.wav", 1000, "h"))
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins, (s, "filler_check_price_01", "w.wav", 9000, "h"))  # filler phải ngắn
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins, (s, "filler_check_size_01", "w2.wav", 1000, "h"))  # unique (shop, filler)
    with pytest.raises(sqlite3.IntegrityError):
        db.execute(ins, (s, "no_such_filler", "w.wav", 1000, "h"))  # FK


def test_contracts_root_has_expected_layout() -> None:
    root = contracts_root()
    for rel in ("schemas/ipc.schema.json", "sqlite/migrations/0001_core_schema.sql", "fixtures/manifest.valid.json"):
        assert (root / rel).is_file(), rel

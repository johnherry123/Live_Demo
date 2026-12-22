"""verify_all.py — CỔNG 2: kiểm định đồng bộ hợp đồng đa ngôn ngữ (C# <-> Python <-> JSON Schema <-> SQLite).

Chạy:  .venv\\Scripts\\python tests\\verify_all.py        (exit 0 = tất cả GATE đạt)

GATE-01  Migration SQLite: DB do Python tạo được C# nhận (checksum khớp) và ngược lại.
GATE-02  Mọi fixture hợp lệ khớp JSON Schema; mọi fixture sai bị schema từ chối.
GATE-03  Mọi thông điệp IPC mẫu round-trip qua pydantic không mất/đổi dữ liệu.
GATE-04  Tên thuộc tính JSON của C# (reflection) == tên trường pydantic cho 21 thông điệp IPC + các kiểu dùng chung.
GATE-05  Header Preview SHM: C# và Python cùng chuỗi byte, đúng kích thước & magic của hợp đồng.
GATE-06  Thông điệp IPC do C# sinh ra hợp lệ với schema + pydantic; thông điệp do Python sinh ra được C# đọc.
GATE-07  Engine thật: handshake, 1 ACK cho mỗi lệnh, mọi khung Engine gửi ra đều khớp schema (skip có ghi rõ nếu thiếu engine).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "shared" / "contracts"
sys.path.insert(0, str(CONTRACTS / "python"))

from avlive_contracts import db_json, ipc, llm, manifest as manifest_mod, migrations, preview  # noqa: E402
from avlive_contracts.schemas import load_schema  # noqa: E402

_CANDIDATE_DLLS = (
    ROOT / "src" / "Studio.App" / "bin" / "Release" / "net8.0" / "Studio.App.dll",
    ROOT / "src" / "Studio.App" / "bin" / "Release" / "net8.0-windows" / "Studio.App.dll",
)
RESULTS: list[tuple[str, bool, str]] = []


def studio(*args: str) -> subprocess.CompletedProcess[str]:
    dll = next((p for p in _CANDIDATE_DLLS if p.is_file()), None)
    if dll is None:
        raise FileNotFoundError(f"Chưa build Release: {_CANDIDATE_DLLS[0]}")
    return subprocess.run(["dotnet", str(dll), *args], capture_output=True, text=True, encoding="utf-8", timeout=120)


def gate(name: str):
    def deco(fn):
        def run() -> None:
            try:
                detail = fn() or "ok"
                RESULTS.append((name, True, str(detail)))
            except Exception as exc:  # noqa: BLE001 — báo cáo mọi lỗi của cổng
                RESULTS.append((name, False, f"{type(exc).__name__}: {exc}"))
        run.gate_name = name  # type: ignore[attr-defined]
        return run
    return deco


def jload(rel: str):
    return json.loads((CONTRACTS / "fixtures" / rel).read_text(encoding="utf-8"))


@gate("GATE-01 migration parity")
def gate01() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="avlive_g1_"))
    try:
        py_db, cs_db = tmp / "py.db", tmp / "cs.db"
        conn = migrations.open_database(py_db)
        n_py = conn.execute("select count(*) from schema_migrations").fetchone()[0]
        conn.close()
        r = studio("--db", str(py_db))
        assert r.returncode == 0, f"C# từ chối DB do Python tạo: {r.stdout}{r.stderr}"
        assert "đã cập nhật" in r.stdout, f"C# lẽ ra không phải áp dụng lại gì: {r.stdout}"
        r = studio("--db", str(cs_db))
        assert r.returncode == 0, r.stderr
        c2 = migrations.connect(cs_db)
        assert migrations.apply_migrations(c2) == [], "Python lẽ ra không phải áp dụng lại gì trên DB do C# tạo"
        c2.close()
        return f"{n_py} migrations, checksum khớp 2 chiều"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@gate("GATE-02 schema vs fixtures")
def gate02() -> str:
    checks = [("avpkg-manifest.schema.json", [jload("manifest.valid.json")]),
              ("llm-sales-reply.schema.json", jload("llm/sales_reply.valid.json")),
              ("ipc.schema.json", jload("ipc/commands.valid.json") + jload("ipc/events.valid.json"))]
    total = 0
    for schema_name, docs in checks:
        v = Draft202012Validator(load_schema(schema_name))
        Draft202012Validator.check_schema(v.schema)
        for d in docs:
            errs = list(v.iter_errors(d))
            assert not errs, f"{schema_name}: {errs[0].message}"
            total += 1
    ipc_v = Draft202012Validator(load_schema("ipc.schema.json"))
    for case in jload("ipc/messages.invalid.json"):
        assert list(ipc_v.iter_errors(case["message"])), f"schema lẽ ra phải từ chối '{case['name']}'"
        total += 1
    cols = jload("db/json_columns.valid.json")
    for key, schema in [("aliases", "db/aliases.schema.json"), ("variants_stock", "db/variants-stock.schema.json"),
                        ("size_rules", "db/size-rules.schema.json"), ("broll_map", "db/broll-map.schema.json")]:
        Draft202012Validator(load_schema(schema)).validate(cols[key])
        total += 1
    return f"{total} tài liệu"


@gate("GATE-03 pydantic roundtrip")
def gate03() -> str:
    n = 0
    for msg in jload("ipc/commands.valid.json"):
        assert ipc.message_to_dict(ipc.parse_command(msg)) == msg, msg["command"]
        n += 1
    for msg in jload("ipc/events.valid.json"):
        assert ipc.message_to_dict(ipc.parse_event(msg)) == msg, msg["event"]
        n += 1
    m = manifest_mod.AvatarManifest.model_validate(jload("manifest.valid.json"))
    assert m.model_dump(mode="json", exclude_none=True) == jload("manifest.valid.json")
    for r in jload("llm/sales_reply.valid.json"):
        llm.SalesReply.model_validate(r)
    cols = jload("db/json_columns.valid.json")
    db_json.VariantsStock.model_validate(cols["variants_stock"])
    db_json.SizeRules.model_validate(cols["size_rules"])
    db_json.BrollMap.model_validate(cols["broll_map"])
    return f"{n} thông điệp IPC + manifest + LLM + cột JSON"


PY_TYPES = {
    "type:SceneOverlay": ipc.SceneOverlay, "type:SizeChartTable": ipc.SizeChartTable, "type:BaseSentence": ipc.BaseSentence,
    "type:PrecacheItem": ipc.PrecacheItem, "type:PrecacheResultItem": ipc.PrecacheResultItem,
    "type:VideoSettings": ipc.VideoSettings, "type:AudioSettings": ipc.AudioSettings, "type:BgmSettings": ipc.BgmSettings,
    "type:ReconnectPolicy": ipc.ReconnectPolicy, "type:AvatarManifest": manifest_mod.AvatarManifest,
    "type:StateClip": manifest_mod.StateClip, "type:VoiceProfile": manifest_mod.VoiceProfile,
    "type:FaceMeshGate": manifest_mod.FaceMeshGate, "type:PackageIntegrity": manifest_mod.Integrity,
    "type:SalesReply": llm.SalesReply, "type:VariantStock": db_json.VariantStock, "type:VariantsStock": db_json.VariantsStock,
    "type:SizeRule": db_json.SizeRule, "type:SizeRules": db_json.SizeRules, "type:NumericRange": db_json.Range,
    "type:BrollEntry": db_json.BrollEntry, "type:BrollMap": db_json.BrollMap,
}


@gate("GATE-04 property-name parity")
def gate04() -> str:
    r = studio("--dump-contracts")
    assert r.returncode == 0, r.stderr
    cs = json.loads(r.stdout)
    py: dict[str, set[str]] = {}
    for cls in (ipc.Handshake, ipc.LoadAvatar, ipc.PrecacheAudio, ipc.SetBaseScript, ipc.StartBroadcast, ipc.StopBroadcast,
                ipc.EnqueueInterruptSpeech, ipc.UpdateScene, ipc.DirectorWhisper, ipc.MicTakeover, ipc.SetBgm, ipc.Ping, ipc.Shutdown):
        py[cls.model_fields["command"].default] = set(cls.model_fields)
    for cls in (ipc.HandshakeOk, ipc.Ack, ipc.EngineState, ipc.EngineStats, ipc.SpeechProgress, ipc.PrecacheResult, ipc.EngineError, ipc.Pong):
        py[cls.model_fields["event"].default] = set(cls.model_fields)
    for key, cls in PY_TYPES.items():
        py[key] = set(cls.model_fields)
    # pydantic: tên Python của States là IDLE_LISTENING...; C# dùng [JsonPropertyName] cùng tên
    mismatches = []
    for key, fields in py.items():
        got = set(cs.get(key, []))
        if got != fields:
            mismatches.append(f"{key}: chỉ C#={sorted(got - fields)} chỉ Python={sorted(fields - got)}")
    extra = sorted(set(cs) - set(py))
    assert not mismatches, "; ".join(mismatches)
    assert not extra, f"C# có kiểu Python không có: {extra}"
    return f"{len(py)} kiểu khớp từng thuộc tính"


@gate("GATE-05 preview header bytes")
def gate05() -> str:
    r = studio("--dump-preview-header")
    assert r.returncode == 0, r.stderr
    cs_hex = r.stdout.strip()
    py_bytes = preview.PreviewHeader(width=4, height=2, slot_count=2, frame_seq=3, frame_pts_ms=120, latest_slot=1).pack()
    assert cs_hex == py_bytes.hex(), f"C#={cs_hex} Python={py_bytes.hex()}"
    assert len(py_bytes) == preview.PREVIEW_HEADER_SIZE == 64
    assert preview.PREVIEW_MAGIC == 0x56505641
    return "64 byte, magic 0x56505641, hex trùng khớp"


@gate("GATE-06 cross-language emit/parse")
def gate06() -> str:
    tmp = Path(tempfile.mkdtemp(prefix="avlive_g6_"))
    try:
        cs_dir, py_dir = tmp / "cs", tmp / "py"
        py_dir.mkdir()
        r = studio("--emit-ipc-samples", str(cs_dir))
        assert r.returncode == 0, r.stderr
        v = Draft202012Validator(load_schema("ipc.schema.json"))
        files = sorted(cs_dir.glob("*.json"))
        for f in files:
            doc = json.loads(f.read_text(encoding="utf-8"))
            errs = list(v.iter_errors(doc))
            assert not errs, f"{f.name}: {errs[0].message}"
            ipc.parse_command(doc)
        # Python -> C#: build message bằng builder, dump bằng ipc.dump_message
        msgs = [
            ipc.Handshake(client_name="t", client_version="1", auth_token="x" * 43, shop_profile_id=1, shopee_uid="shopee_vn_1", data_root="d"),
            ipc.EnqueueInterruptSpeech(trace_id="cmt_1", priority="P0", tts_text_normalized="Dạ vâng", avatar_state="SPEAKING_NORMAL",
                                       scene_overlay=ipc.SceneOverlay(show_size_chart=False)),
            ipc.EngineStats(uptime_s=1, fps_actual=25.0, frame_drift_ms_p99=1.2, frames_dropped=0, base_queue_depth=1,
                            interrupt_queue_depth=0, nvenc_bitrate_kbps=3900.0),
            ipc.SpeechProgress(source="INTERRUPT", phase="STARTED", pin_index=3, latency_ms=600),
            ipc.Ack(ack_msg_id=ipc.new_msg_id(), status="OK"),
            ipc.HandshakeOk(engine_version="0.1", nvenc_available=False, available_engines=["ultralight_onnx"], preview_shm_name="avlive_preview_x"),
        ]
        for i, m in enumerate(msgs):
            (py_dir / f"{i:02d}.json").write_text(ipc.dump_message(m), encoding="utf-8")
        r = studio("--validate-ipc", str(py_dir))
        assert r.returncode == 0, r.stdout + r.stderr
        return f"{len(files)} mẫu C#->Python, {len(msgs)} mẫu Python->C#"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@gate("GATE-07 live engine frames")
def gate07() -> str:
    engine_dir = ROOT / "src" / "Broadcast.Engine"
    if not (engine_dir / "broadcast_engine" / "__main__.py").is_file():
        raise FileNotFoundError("Chưa có broadcast_engine/__main__.py")
    import asyncio
    import websockets  # noqa: PLC0415

    token = "verify_all_token_0123456789abcdef0123456789"
    sink = Path(tempfile.mkdtemp(prefix="avlive_g7_")) / "out.flv"
    env = {**os.environ, "AVLIVE_AUTH_TOKEN": token, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([sys.executable, "-u", "-m", "broadcast_engine", "--port", "0", "--profile", "cpu",
                             "--dry-run-sink", str(sink)], cwd=engine_dir, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    try:
        line = proc.stdout.readline()
        port = json.loads(line)["port"]
        validator = Draft202012Validator(load_schema("ipc.schema.json"))

        async def session() -> int:
            frames = 0
            async with websockets.connect(f"ws://127.0.0.1:{port}/") as ws:
                await ws.send(ipc.dump_message(ipc.Handshake(client_name="verify", client_version="1", auth_token=token,
                                                            shop_profile_id=1, shopee_uid="shopee_vn_882910", data_root=str(sink.parent))))
                ping = ipc.Ping()
                await ws.send(ipc.dump_message(ping))
                got_ok = got_ack = got_pong = False
                for _ in range(20):
                    raw = await asyncio.wait_for(ws.recv(), 5)
                    doc = json.loads(raw)
                    errs = list(validator.iter_errors(doc))
                    assert not errs, f"Engine gửi khung sai schema: {errs[0].message} :: {raw[:200]}"
                    frames += 1
                    ev = doc.get("event")
                    got_ok |= ev == "HANDSHAKE_OK"
                    got_ack |= ev == "ACK" and doc["ack_msg_id"] == ping.msg_id
                    got_pong |= ev == "PONG"
                    if got_ok and got_ack and got_pong:
                        break
                assert got_ok and got_ack and got_pong, (got_ok, got_ack, got_pong)
                await ws.send(ipc.dump_message(ipc.Shutdown(grace_ms=500)))
            return frames

        n = asyncio.run(session())
        proc.wait(timeout=15)
        assert proc.returncode == 0, f"Engine thoát với mã {proc.returncode}"
        return f"{n} khung hợp lệ, SHUTDOWN sạch (exit 0)"
    finally:
        if proc.poll() is None:
            proc.kill()
        shutil.rmtree(sink.parent, ignore_errors=True)


def main() -> int:
    for g in (gate01, gate02, gate03, gate04, gate05, gate06, gate07):
        g()
    width = max(len(n) for n, _, _ in RESULTS)
    for name, ok, detail in RESULTS:
        print(f"{name:<{width}}  {'PASS' if ok else 'FAIL'}  {detail}")
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} gate đạt")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

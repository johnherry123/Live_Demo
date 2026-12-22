"""Kiá»ƒm thá»­ há»£p Ä‘á»“ng: fixtures <-> JSON Schema <-> pydantic (3 nguá»“n pháº£i Ä‘á»“ng thuáº­n tuyá»‡t Ä‘á»‘i)."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from avlive_contracts import db_json, ipc
from avlive_contracts.llm import SalesReply
from avlive_contracts.manifest import AvatarManifest
from avlive_contracts.preview import PREVIEW_HEADER_SIZE, PreviewHeader
from avlive_contracts.schemas import contracts_root, load_schema

FIX = contracts_root() / "fixtures"


def jload(rel: str) -> Any:
    return json.loads((FIX / rel).read_text(encoding="utf-8"))


def strip_nulls(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: strip_nulls(v) for k, v in o.items() if v is not None}
    if isinstance(o, list):
        return [strip_nulls(v) for v in o]
    return o


def validator(name: str) -> Draft202012Validator:
    schema = load_schema(name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def is_valid(v: Draft202012Validator, doc: Any) -> bool:
    return not list(v.iter_errors(doc))


# ------------------------------------------------------------------ meta
@pytest.mark.parametrize("name", [
    "avpkg-manifest.schema.json", "ipc.schema.json", "llm-sales-reply.schema.json",
    "db/aliases.schema.json", "db/variants-stock.schema.json", "db/size-rules.schema.json", "db/broll-map.schema.json"])
def test_schema_is_valid_draft_2020_12(name: str) -> None:
    Draft202012Validator.check_schema(load_schema(name))


# ------------------------------------------------------------------ IPC
COMMANDS = jload("ipc/commands.valid.json")
EVENTS = jload("ipc/events.valid.json")
INVALID = jload("ipc/messages.invalid.json")


@pytest.mark.parametrize("msg", COMMANDS, ids=[m["command"] for m in COMMANDS])
def test_command_fixture_roundtrip(msg: dict) -> None:
    assert is_valid(validator("ipc.schema.json"), msg), list(validator("ipc.schema.json").iter_errors(msg))[:1]
    parsed = ipc.parse_command(json.dumps(msg, ensure_ascii=False))
    assert ipc.message_to_dict(parsed) == msg
    assert ipc.parse_message(msg) == parsed


@pytest.mark.parametrize("msg", EVENTS, ids=[f"{m['event']}-{i}" for i, m in enumerate(EVENTS)])
def test_event_fixture_roundtrip(msg: dict) -> None:
    assert is_valid(validator("ipc.schema.json"), msg)
    parsed = ipc.parse_event(msg)
    assert ipc.message_to_dict(parsed) == msg


@pytest.mark.parametrize("case", INVALID, ids=[c["name"] for c in INVALID])
def test_invalid_messages_rejected_by_schema_and_model(case: dict) -> None:
    msg = case["message"]
    assert not is_valid(validator("ipc.schema.json"), msg)
    parse = ipc.parse_command if case["direction"] == "command" else ipc.parse_event
    with pytest.raises((ValidationError, ValueError)):
        parse(msg)


def test_every_command_and_event_type_has_a_fixture() -> None:
    cmd_types = {c.model_fields["command"].default for c in
                 (ipc.Handshake, ipc.LoadAvatar, ipc.PrecacheAudio, ipc.SetBaseScript, ipc.StartBroadcast,
                  ipc.StopBroadcast, ipc.EnqueueInterruptSpeech, ipc.UpdateScene, ipc.DirectorWhisper,
                  ipc.MicTakeover, ipc.SetBgm, ipc.Ping, ipc.Shutdown)}
    assert cmd_types == {m["command"] for m in COMMANDS}
    ev_types = {c.model_fields["event"].default for c in
                (ipc.HandshakeOk, ipc.Ack, ipc.EngineState, ipc.EngineStats, ipc.SpeechProgress,
                 ipc.PrecacheResult, ipc.EngineError, ipc.Pong)}
    assert ev_types == {m["event"] for m in EVENTS}


def test_srs_section_6_3_payload_is_accepted_with_header() -> None:
    """Payload nguyÃªn vÄƒn trong SRS Â§6.3 + pháº§n header do há»£p Ä‘á»“ng bá»• sung."""
    srs = {
        "command": "ENQUEUE_INTERRUPT_SPEECH", "trace_id": "cmt_20261222_00918", "priority": "P0",
        "filler_wav_id": "filler_check_size_01",
        "tts_text_normalized": "Dáº¡ anh Minh cao má»™t mÃ©t báº£y lÄƒm ...",
        "avatar_state": "SPEAKING_NORMAL",
        "scene_overlay": {"active_pin_index": 3, "broll_media_path": "assets/sku_03/ghitan_closeup.mp4",
                          "show_size_chart": True, "price_badge_text": "599.000Ä‘", "highlight_viewer": "@anh_minh_89"},
    }
    full = {"protocol_version": "1.0", "msg_id": ipc.new_msg_id(), "sent_at_ms": ipc.now_ms(), **srs}
    assert is_valid(validator("ipc.schema.json"), full)
    cmd = ipc.parse_command(full)
    assert isinstance(cmd, ipc.EnqueueInterruptSpeech) and cmd.scene_overlay.active_pin_index == 3


def test_builder_defaults_produce_schema_valid_json() -> None:
    cmd = ipc.EnqueueInterruptSpeech(
        trace_id="cmt_x1", priority="P1", tts_text_normalized="Dáº¡ miá»…n phÃ­ váº­n chuyá»ƒn nha",
        avatar_state="SPEAKING_NORMAL", scene_overlay=ipc.SceneOverlay(show_size_chart=False))
    doc = json.loads(ipc.dump_message(cmd))
    assert is_valid(validator("ipc.schema.json"), doc)
    assert "filler_wav_id" not in doc  # None bá»‹ bá» háº³n


def test_secrets_are_redacted_and_hidden_from_repr() -> None:
    start = ipc.parse_command(next(m for m in COMMANDS if m["command"] == "START_BROADCAST"))
    assert "sk_live" not in repr(start)
    assert ipc.redact(start)["stream_key"] == "***"
    hs = ipc.parse_command(next(m for m in COMMANDS if m["command"] == "HANDSHAKE"))
    assert ipc.redact(hs)["auth_token"] == "***" and "k3Jf9Q" not in repr(hs)


def test_reconnect_policy_order_enforced() -> None:
    with pytest.raises(ValidationError):
        ipc.ReconnectPolicy(min_delay_s=10, max_delay_s=5, max_attempts=3)


def test_size_chart_highlight_out_of_range() -> None:
    with pytest.raises(ValidationError):
        ipc.SizeChartTable(headers=["a"], rows=[["1"]], highlight_row_index=1)


# ------------------------------------------------------------------ manifest
MANIFEST = jload("manifest.valid.json")


def test_manifest_valid_and_roundtrip() -> None:
    assert is_valid(validator("avpkg-manifest.schema.json"), MANIFEST)
    m = AvatarManifest.model_validate(MANIFEST)
    assert m.model_dump(mode="json", exclude_none=True) == MANIFEST


def _mut(fn) -> dict:
    d = copy.deepcopy(MANIFEST)
    fn(d)
    return d


SCHEMA_REJECTED = {
    "bad_shop_id": lambda d: d.update(bound_shop_id="shop_882910"),
    "wrong_resolution": lambda d: d.update(resolution=[720, 1280]),
    "fps_30": lambda d: d.update(fps=30),
    "missing_speaking_state": lambda d: d["states"].pop("SPEAKING_NORMAL"),
    "path_traversal": lambda d: d["states"]["IDLE_LISTENING"].update(frames_bin="../../etc/passwd"),
    "absolute_path": lambda d: d["states"]["IDLE_LISTENING"].update(bboxes_npy="C:/x.npy"),
    "short_clip": lambda d: d["states"]["IDLE_LISTENING"].update(frame_count=10),
    "bad_face_hash": lambda d: d.update(face_hash="xyz"),
    "unknown_field": lambda d: d.update(extra_field=1),
    "unknown_engine": lambda d: d.update(supported_engines=["wav2lip"]),
}


@pytest.mark.parametrize("name", SCHEMA_REJECTED)
def test_manifest_structural_violations_rejected_by_both(name: str) -> None:
    doc = _mut(SCHEMA_REJECTED[name])
    assert not is_valid(validator("avpkg-manifest.schema.json"), doc)
    with pytest.raises(ValidationError):
        AvatarManifest.model_validate(doc)


CROSS_FIELD = {
    "musetalk_without_vae": lambda d: d["states"]["SPEAKING_NORMAL"].pop("vae_latents"),
    "ditto_without_motion": lambda d: d["states"]["IDLE_LISTENING"].pop("motion_npz"),
    "integrity_missing_file": lambda d: d["integrity"]["files"].pop("frames/idle_rgba.bin"),
    "facemesh_gate_failed": lambda d: d["facemesh_gate"].update(passed=False),
    "crossfade_too_big": lambda d: d["states"]["IDLE_LISTENING"].update(frame_count=50, crossfade_frames=25),
}


@pytest.mark.parametrize("name", CROSS_FIELD)
def test_manifest_cross_field_rules_enforced_in_model(name: str) -> None:
    with pytest.raises(ValidationError):
        AvatarManifest.model_validate(_mut(CROSS_FIELD[name]))


def test_manifest_without_optional_cta_falls_back_to_speaking() -> None:
    d = _mut(lambda x: (x["states"].pop("POINTING_CTA")))
    m = AvatarManifest.model_validate(d)
    from avlive_contracts.enums import AvatarState
    assert m.clip_for(AvatarState.POINTING_CTA) is m.states.SPEAKING_NORMAL


# ------------------------------------------------------------------ db json columns
DBJ = jload("db/json_columns.valid.json")


def test_db_json_columns_match_schema_and_models() -> None:
    assert is_valid(validator("db/aliases.schema.json"), DBJ["aliases"])
    db_json.Aliases.validate_python(DBJ["aliases"])
    for key, schema, model in [("variants_stock", "db/variants-stock.schema.json", db_json.VariantsStock),
                               ("size_rules", "db/size-rules.schema.json", db_json.SizeRules),
                               ("broll_map", "db/broll-map.schema.json", db_json.BrollMap)]:
        assert is_valid(validator(schema), DBJ[key]), key
        obj = model.model_validate(DBJ[key])
        assert strip_nulls(obj.model_dump(mode="json")) == strip_nulls(DBJ[key]), key


def test_size_rules_semantic_validation() -> None:
    bad = copy.deepcopy(DBJ["size_rules"])
    bad["rules"][0]["size"] = "XXXL"  # khÃ´ng cÃ³ trong size_order
    with pytest.raises(ValidationError):
        db_json.SizeRules.model_validate(bad)
    bad2 = copy.deepcopy(DBJ["size_rules"])
    bad2["rules"][0]["height_cm"] = {"min": 180, "max": 170}
    with pytest.raises(ValidationError):
        db_json.SizeRules.model_validate(bad2)


def test_negative_stock_rejected() -> None:
    bad = copy.deepcopy(DBJ["variants_stock"])
    bad["variants"][0]["stock"] = -1
    assert not is_valid(validator("db/variants-stock.schema.json"), bad)
    with pytest.raises(ValidationError):
        db_json.VariantsStock.model_validate(bad)


# ------------------------------------------------------------------ llm
REPLIES = jload("llm/sales_reply.valid.json")


@pytest.mark.parametrize("doc", REPLIES, ids=["p0_size", "p2_thanks"])
def test_sales_reply(doc: dict) -> None:
    assert is_valid(validator("llm-sales-reply.schema.json"), doc)
    assert strip_nulls(SalesReply.model_validate(doc).model_dump(mode="json")) == strip_nulls(doc)


def test_sales_reply_chat_limit_and_filler_enum() -> None:
    bad = {**REPLIES[0], "shopee_chat_reply": "x" * 141}
    assert not is_valid(validator("llm-sales-reply.schema.json"), bad)
    with pytest.raises(ValidationError):
        SalesReply.model_validate(bad)
    bad2 = {**REPLIES[0], "filler_wav_id": "filler_hack"}
    assert not is_valid(validator("llm-sales-reply.schema.json"), bad2)
    with pytest.raises(ValidationError):
        SalesReply.model_validate(bad2)


# ------------------------------------------------------------------ preview shm
def test_preview_header_roundtrip_and_layout() -> None:
    h = PreviewHeader(width=360, height=640, slot_count=2, frame_seq=7, frame_pts_ms=280, latest_slot=1)
    raw = h.pack()
    assert len(raw) == PREVIEW_HEADER_SIZE
    assert PreviewHeader.unpack(raw) == h
    assert h.slot_offset(1) == 64 + 360 * 4 * 640
    assert h.total_size == 64 + 2 * 360 * 4 * 640
    with pytest.raises(ValueError):
        PreviewHeader.unpack(b"\x00" * 64)


def test_preview_header_golden_bytes() -> None:
    """Golden: phÃ­a C# pháº£i táº¡o Ä‘Ãºng cÃ¹ng chuá»—i byte nÃ y."""
    raw = PreviewHeader(width=4, height=2, slot_count=2, frame_seq=3, frame_pts_ms=120, latest_slot=1).pack()
    assert raw.hex() == (
        "41565056" "01000000" "04000000" "02000000" "01000000" "10000000" "02000000" "00000000"
        "2000000000000000" "0300000000000000" "7800000000000000" "01000000" "00000000")


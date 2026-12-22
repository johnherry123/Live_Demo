from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import av
import pytest
from avlive_contracts import ipc
from avlive_contracts.enums import AvatarState, EngineType, InterruptPriority
from websockets.asyncio.client import connect

import helpers
from test_controller import Client

ENGINE_DIR = Path(__file__).resolve().parents[1]


def _env(token: str | None = helpers.TOKEN) -> dict[str, str]:
    env = dict(os.environ, PYTHONPATH=str(ENGINE_DIR))
    env.pop("AVLIVE_AUTH_TOKEN", None)
    if token is not None:
        env["AVLIVE_AUTH_TOKEN"] = token
    return env


def _spawn(args: list[str], stderr_path: Path, token: str | None = helpers.TOKEN) -> subprocess.Popen[bytes]:
    errf = stderr_path.open("wb")
    return subprocess.Popen([sys.executable, "-m", "broadcast_engine", *args], cwd=ENGINE_DIR, env=_env(token),
                            stdout=subprocess.PIPE, stderr=errf, stdin=subprocess.DEVNULL)


def _readline_timeout(proc: subprocess.Popen[bytes], timeout: float) -> bytes:
    box: list[bytes] = []
    t = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)  # type: ignore[union-attr]
    t.start()
    t.join(timeout)
    assert box, "Engine không in ENGINE_LISTENING trong thời hạn"
    return box[0]


def test_refuses_to_start_without_token_or_on_non_loopback(tmp_path: Path) -> None:
    p = _spawn(["--port", "0"], tmp_path / "e1.log", token=None)
    assert p.wait(30) == 2
    assert p.stdout.read() == b""                                   # type: ignore[union-attr]
    assert "AVLIVE_AUTH_TOKEN" in (tmp_path / "e1.log").read_text(encoding="utf-8", errors="replace")
    p = _spawn(["--host", "0.0.0.0", "--port", "0"], tmp_path / "e2.log")
    assert p.wait(30) == 2
    p = _spawn(["--port", "0"], tmp_path / "e3.log", token="short")
    assert p.wait(30) == 2


def test_engine_process_smoke_dry_run(tmp_path: Path, avpkg_dir: Path) -> None:
    sink = tmp_path / "smoke.flv"
    err = tmp_path / "stderr.log"
    data_root = tmp_path / "data"
    data_root.mkdir()
    proc = _spawn(["--host", "127.0.0.1", "--port", "0", "--profile", "auto", "--dry-run-sink", str(sink),
                   "--x264-preset", "ultrafast"], err)
    try:
        line = _readline_timeout(proc, 60)
        info = json.loads(line)
        assert list(info) == ["event", "host", "port", "profile", "pid"]
        assert info["event"] == "ENGINE_LISTENING" and info["host"] == "127.0.0.1"
        assert isinstance(info["port"], int) and info["port"] > 0
        assert info["profile"] in ("cpu", "gpu")
        # venv\Scripts\python.exe trên Windows là launcher: tiến trình Engine thật có thể là CON của proc
        # (pid trong dòng JSON là pid THẬT của Engine)
        import psutil
        assert psutil.pid_exists(info["pid"]) and (info["pid"] == proc.pid or psutil.Process(info["pid"]).ppid() == proc.pid)
        assert line.endswith(b"\n") and b" " not in line.strip()    # đúng MỘT dòng JSON gọn

        async def scenario() -> None:
            async with connect(f"ws://127.0.0.1:{info['port']}", max_size=None) as ws:
                c = Client(ws)
                await c.send(helpers.handshake(data_root=str(data_root)))
                hs = await c.wait(lambda f: f.get("event") == "HANDSHAKE_OK")
                assert hs["nvenc_available"] == (info["profile"] == "gpu")
                assert (await c.call(ipc.LoadAvatar(avpkg_path=str(avpkg_dir), engine=EngineType.ULTRALIGHT_ONNX,
                                                    expected_bound_shop_id=helpers.SHOP), 60))["status"] == "OK"
                assert (await c.call(ipc.SetBaseScript(pin_index=1, loop=True, replace_existing=True, sentences=[
                    ipc.BaseSentence(sentence_id="a", text_normalized="Chào cả nhà em giới thiệu mã số ba nè",
                                     est_duration_ms=3000)])))["status"] == "OK"
                start = await c.call(helpers.start_cmd())
                if info["profile"] == "gpu":
                    pytest.fail("máy test không có NVENC; profile gpu không được chọn bởi auto")
                assert start["status"] == "OK", start
                await c.wait(lambda f: f.get("event") == "ENGINE_STATE" and f["broadcast_state"] == "LIVE", 30)
                assert (await c.call(ipc.EnqueueInterruptSpeech(
                    trace_id="smoke_1", priority=InterruptPriority.P0, tts_text_normalized="Dạ có ạ cả nhà ơi",
                    avatar_state=AvatarState.SPEAKING_NORMAL, scene_overlay=helpers.scene())))["status"] == "OK"
                await c.wait(lambda f: f.get("event") == "SPEECH_PROGRESS" and f["source"] == "INTERRUPT"
                             and f["phase"] == "FINISHED", 30)
                await asyncio.sleep(1.0)
                assert (await c.call(ipc.StopBroadcast(), 30))["status"] == "OK"
                assert (await c.call(ipc.Shutdown(grace_ms=3000)))["status"] == "OK"
                await asyncio.wait_for(c.closed.wait(), 20)
                assert not c.schema_errors, c.schema_errors

        asyncio.run(asyncio.wait_for(scenario(), 150))
        assert proc.wait(30) == 0                                     # thoát sạch, mã 0
        rest = proc.stdout.read()                                    # type: ignore[union-attr]
        assert rest == b"", f"stdout có thêm dữ liệu ngoài dòng ENGINE_LISTENING: {rest[:200]!r}"
    finally:
        if proc.poll() is None:
            proc.kill()
    log = err.read_text(encoding="utf-8", errors="replace")
    assert "SECRET_TEST_KEY" not in log and helpers.TOKEN not in log          # bí mật không vào log
    assert "profile=cpu" in log and "TTS đang dùng: SyntheticTts" in log
    assert "SyntheticTts — giọng TEST" in log
    with av.open(str(sink)) as c:
        v, a = c.streams.video[0], c.streams.audio[0]
        assert (v.codec_context.name, v.width, v.height, float(v.average_rate)) == ("h264", 1080, 1920, 25.0)
        assert (a.codec_context.name, a.rate) == ("aac", 44100)
        assert float(c.duration) / 1e6 > 2.0

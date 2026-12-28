"""Tích hợp fal.ai (Kling AI Avatar v2 / ByteDance OmniHuman v2): ảnh MC + giọng đọc -> video MC nói thật (.mp4).

Chỉ trả tiền 1 lần lúc tạo clip; sau đó VPS phát lặp 24/7 (chế độ video_only/video_hybrid) không tốn thêm phí API.
Luồng: TTS (cùng giọng với stream) -> WAV 16kHz mono -> POST queue.fal.run -> poll status -> tải .mp4 vào thư viện media.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import cv2
import numpy as np

from .media_compositor import synthesize_tts_pcm_async
from .settings_store import SettingsStore

log = logging.getLogger("stream_server.fal")

QUEUE_BASE = "https://queue.fal.run"
DEFAULT_PROMPT = (
    "A friendly professional e-commerce live-stream host speaks naturally to the camera, accurate lip sync, "
    "warm smile, natural blinking, subtle head movement and gentle hand gestures near the table. "
    "Tripod-locked static camera, consistent studio lighting, products on the table stay stationary."
)
MAX_AUDIO_SEC = 300.0
UPLOAD_SR = 16000
POLL_INTERVAL_SEC = 4.0
POLL_TIMEOUT_SEC = 30 * 60


@dataclass(frozen=True)
class FalModel:
    key: str
    label: str
    endpoint: str
    usd_per_sec: float
    min_sec: float
    note: str


FAL_MODELS: dict[str, FalModel] = {
    "kling_standard": FalModel(
        "kling_standard", "Kling AI Avatar v2 Standard", "fal-ai/kling-video/ai-avatar/v2/standard", 0.0562, 0.0,
        "Rẻ nhất, đủ tốt cho clip nền & Video Reply",
    ),
    "kling_pro": FalModel(
        "kling_pro", "Kling AI Avatar v2 Pro", "fal-ai/kling-video/ai-avatar/v2/pro", 0.115, 0.0,
        "Chi tiết & biểu cảm tốt hơn Standard",
    ),
    "omnihuman_v2": FalModel(
        "omnihuman_v2", "ByteDance OmniHuman v2", "bytedance/omnihuman/v2", 0.105, 4.0,
        "Cử động tay/thân biểu cảm; audio 4–300 giây",
    ),
}

HttpFn = Callable[..., dict[str, Any]]


class FalError(RuntimeError):
    pass


def _default_http(method: str, url: str, key: str, body: dict[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Authorization": f"Key {key}", "Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        raise FalError(f"fal.ai trả lỗi HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise FalError(f"Không kết nối được fal.ai: {exc.reason}") from exc
    try:
        parsed = json.loads(raw.decode("utf-8") or "{}")
    except json.JSONDecodeError as exc:
        raise FalError("fal.ai trả dữ liệu không phải JSON") from exc
    return parsed if isinstance(parsed, dict) else {"result": parsed}


def _pcm_to_wav16k_mono(pcm_stereo_44k: np.ndarray, min_sec: float) -> tuple[bytes, float]:
    """PCM 44.1kHz stereo -> WAV 16kHz mono (nhẹ <15MB cho 5 phút). Tự đệm im lặng nếu ngắn hơn min_sec."""
    import av

    mono = pcm_stereo_44k.astype(np.int32).mean(axis=1).astype(np.int16).reshape(1, -1)
    frame = av.AudioFrame.from_ndarray(mono, format="s16", layout="mono")
    frame.sample_rate = 44100
    resampler = av.AudioResampler(format="s16", layout="mono", rate=UPLOAD_SR)
    chunks: list[np.ndarray] = []
    for rf in resampler.resample(frame):
        chunks.append(rf.to_ndarray().reshape(-1))
    for rf in resampler.resample(None):
        chunks.append(rf.to_ndarray().reshape(-1))
    samples = np.concatenate(chunks).astype(np.int16) if chunks else np.zeros(0, dtype=np.int16)
    min_samples = int(min_sec * UPLOAD_SR) + UPLOAD_SR // 4
    if len(samples) < min_samples:
        samples = np.concatenate([samples, np.zeros(min_samples - len(samples), dtype=np.int16)])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(UPLOAD_SR)
        wf.writeframes(samples.tobytes())
    return buf.getvalue(), len(samples) / UPLOAD_SR


def _image_to_data_uri(path: Path) -> str:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise FalError(f"Không đọc được ảnh MC: {path.name}")
    h, w = img.shape[:2]
    scale = min(1.0, 1920.0 / max(h, w))
    if scale < 1.0:
        img = cv2.resize(img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    h, w = img.shape[:2]
    ratio = w / h
    if not 0.4 <= ratio <= 2.5:
        raise FalError(f"Tỷ lệ ảnh {ratio:.2f} ngoài khoảng 0.4–2.5 mà fal.ai yêu cầu")
    ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    if not ok:
        raise FalError("Không mã hoá được ảnh MC")
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def estimate_cost(model_key: str, duration_sec: float) -> dict[str, Any]:
    m = FAL_MODELS.get(model_key)
    if m is None:
        raise FalError(f"Model không hỗ trợ: {model_key}")
    billed = max(duration_sec, m.min_sec)
    return {
        "model": m.key,
        "label": m.label,
        "usd_per_sec": m.usd_per_sec,
        "billed_sec": round(billed, 2),
        "cost_usd": round(billed * m.usd_per_sec, 4),
    }


class FalJobManager:
    def __init__(
        self,
        settings: SettingsStore,
        uploads_dir: Path,
        tts_cache_dir: Path,
        jobs_path: Path,
        http: HttpFn | None = None,
        poll_interval: float = POLL_INTERVAL_SEC,
    ) -> None:
        self.settings = settings
        self.uploads_dir = uploads_dir
        self.tts_cache_dir = tts_cache_dir
        self.jobs_path = jobs_path
        self._http: HttpFn = http or _default_http
        self.poll_interval = poll_interval
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.RLock()
        self._load()

    # ------------------------------------------------------------ persistence
    def _load(self) -> None:
        if not self.jobs_path.exists():
            return
        try:
            data = json.loads(self.jobs_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                self._jobs = {j["id"]: j for j in data if isinstance(j, dict) and "id" in j}
        except (OSError, json.JSONDecodeError, KeyError):
            log.warning("Không đọc được %s, bắt đầu danh sách job rỗng", self.jobs_path)

    def _save_locked(self) -> None:
        self.jobs_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.jobs_path.with_suffix(".tmp")
        jobs = sorted(self._jobs.values(), key=lambda j: j.get("created_at", 0))[-60:]
        tmp.write_text(json.dumps(jobs, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.jobs_path)

    def _update(self, job_id: str, **fields: Any) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.update(fields)
            job["updated_at"] = int(time.time() * 1000)
            self._save_locked()

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted((dict(j) for j in self._jobs.values()), key=lambda j: j.get("created_at", 0), reverse=True)

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(job_id)
            return dict(j) if j else None

    # ------------------------------------------------------------ estimate
    def estimate(self, *, model_key: str, script: str, voice_id: str, speed_pct: int, region: str) -> dict[str, Any]:
        """Đo đúng thời lượng giọng đọc (TTS có cache, dùng lại khi tạo job) -> chi phí dự kiến."""
        model = FAL_MODELS.get(model_key)
        if model is None:
            raise FalError(f"Model không hỗ trợ: {model_key}")
        text = (script or "").strip()
        if len(text) < 5:
            raise FalError("Lời thoại quá ngắn")
        pcm = asyncio.run(synthesize_tts_pcm_async(text, voice_id, speed_pct, self.tts_cache_dir, region=region))
        if pcm is None or len(pcm) == 0:
            raise FalError("Không tạo được giọng đọc (TTS) cho lời thoại này")
        dur = len(pcm) / 44100.0
        est = estimate_cost(model_key, dur)
        est["audio_sec"] = round(dur, 2)
        est["too_long"] = dur > MAX_AUDIO_SEC
        return est

    # ------------------------------------------------------------ create
    def create_job(
        self,
        *,
        model_key: str,
        image_path: str,
        script: str,
        voice_id: str,
        speed_pct: int,
        region: str,
        prompt: str = "",
        max_cost_usd: float = 5.0,
        label: str = "",
    ) -> dict[str, Any]:
        key = self.settings.get_fal_key()
        if not key:
            raise FalError("Chưa nhập fal.ai API Key")
        model = FAL_MODELS.get(model_key)
        if model is None:
            raise FalError(f"Model không hỗ trợ: {model_key}")
        text = (script or "").strip()
        if len(text) < 5:
            raise FalError("Lời thoại quá ngắn")
        img = Path(image_path)
        if not img.is_file():
            raise FalError("Không tìm thấy ảnh MC trong thư viện media")

        pcm = asyncio.run(synthesize_tts_pcm_async(text, voice_id, speed_pct, self.tts_cache_dir, region=region))
        if pcm is None or len(pcm) == 0:
            raise FalError("Không tạo được giọng đọc (TTS) cho lời thoại này")
        wav_bytes, dur = _pcm_to_wav16k_mono(pcm, model.min_sec)
        if dur > MAX_AUDIO_SEC:
            raise FalError(f"Lời thoại dài {dur:.0f}s, tối đa {MAX_AUDIO_SEC:.0f}s cho mỗi clip")
        est = estimate_cost(model_key, dur)
        if est["cost_usd"] > max_cost_usd:
            raise FalError(
                f"Chi phí ước tính ${est['cost_usd']:.2f} vượt hạn mức bạn đặt (${max_cost_usd:.2f}). Rút ngắn lời thoại hoặc tăng hạn mức."
            )
        image_uri = _image_to_data_uri(img)
        audio_uri = "data:audio/wav;base64," + base64.b64encode(wav_bytes).decode("ascii")

        job_id = f"fal_{uuid.uuid4().hex[:10]}"
        now = int(time.time() * 1000)
        job: dict[str, Any] = {
            "id": job_id,
            "label": label.strip() or text[:40],
            "model": model.key,
            "model_label": model.label,
            "status": "queued",
            "detail": "Đang gửi lên fal.ai...",
            "audio_sec": round(dur, 2),
            "est_cost_usd": est["cost_usd"],
            "cost_usd": None,
            "request_id": "",
            "status_url": "",
            "response_url": "",
            "video_path": "",
            "error": "",
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            self._jobs[job_id] = job
            self._save_locked()
            snapshot = dict(job)
        body: dict[str, Any] = {"image_url": image_uri, "audio_url": audio_uri, "prompt": prompt.strip() or DEFAULT_PROMPT}
        threading.Thread(target=self._run, args=(job_id, key, model, body), name=f"fal-{job_id}", daemon=True).start()
        return snapshot

    # ------------------------------------------------------------ worker
    def _run(self, job_id: str, key: str, model: FalModel, body: dict[str, Any]) -> None:
        try:
            sub = self._http("POST", f"{QUEUE_BASE}/{model.endpoint}", key, body, timeout=180.0)
            status_url = str(sub.get("status_url") or "")
            response_url = str(sub.get("response_url") or "")
            request_id = str(sub.get("request_id") or "")
            if not (status_url and response_url):
                raise FalError(f"fal.ai không trả status_url/response_url: {str(sub)[:200]}")
            self._update(
                job_id, status="generating", detail="fal.ai đang tạo video MC...",
                request_id=request_id, status_url=status_url, response_url=response_url,
            )
            self._poll_and_finish(job_id, key, model)
        except FalError as exc:
            self._update(job_id, status="error", error=str(exc), detail="Lỗi")
        except Exception as exc:  # noqa: BLE001
            log.exception("fal job %s lỗi không lường trước", job_id)
            self._update(job_id, status="error", error=f"{exc.__class__.__name__}: {exc}", detail="Lỗi")

    def _poll_and_finish(self, job_id: str, key: str, model: FalModel) -> None:
        job = self.get_job(job_id)
        if job is None:
            return
        deadline = time.monotonic() + POLL_TIMEOUT_SEC
        status_url, response_url = job["status_url"], job["response_url"]
        while time.monotonic() < deadline:
            st = self._http("GET", status_url, key, None, timeout=30.0)
            state = str(st.get("status") or "").upper()
            if state == "COMPLETED":
                break
            pos = st.get("queue_position")
            self._update(job_id, detail=f"fal.ai: {state or 'ĐANG XỬ LÝ'}" + (f" (hàng đợi #{pos})" if pos is not None else ""))
            time.sleep(self.poll_interval)
        else:
            raise FalError("Quá thời gian chờ fal.ai (30 phút)")

        result = self._http("GET", response_url, key, None, timeout=60.0)
        video = result.get("video") if isinstance(result.get("video"), dict) else {}
        url = str(video.get("url") or "")
        if not url:
            raise FalError(f"fal.ai hoàn tất nhưng không có video: {str(result)[:200]}")
        self._update(job_id, detail="Đang tải video về VPS...")
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        target = self.uploads_dir / f"mc_{model.key}_{job_id}.mp4"
        tmp = target.with_suffix(".part")
        try:
            with urllib.request.urlopen(url, timeout=180) as resp, tmp.open("wb") as out:
                while chunk := resp.read(1024 * 1024):
                    out.write(chunk)
            if tmp.stat().st_size < 1024:
                raise FalError("Video tải về bị rỗng")
            tmp.replace(target)
        except (urllib.error.URLError, OSError) as exc:
            tmp.unlink(missing_ok=True)
            raise FalError(f"Không tải được video từ fal.ai: {exc}") from exc
        finally:
            tmp.unlink(missing_ok=True)
        dur = float(result.get("duration") or job.get("audio_sec") or 0.0)
        billed = max(dur, model.min_sec)
        self._update(
            job_id, status="done", detail="Hoàn tất", video_path=str(target),
            cost_usd=round(billed * model.usd_per_sec, 4),
        )

    def resume_pending(self) -> int:
        """Sau khi server khởi động lại: tiếp tục poll các job đã gửi lên fal.ai (tránh mất clip đã trả tiền)."""
        key = self.settings.get_fal_key()
        if not key:
            return 0
        n = 0
        for j in self.list_jobs():
            if j.get("status") == "generating" and j.get("status_url") and j.get("response_url"):
                model = FAL_MODELS.get(str(j.get("model")))
                if model is None:
                    continue
                n += 1
                threading.Thread(
                    target=self._resume_one, args=(j["id"], key, model), name=f"fal-resume-{j['id']}", daemon=True
                ).start()
        return n

    def _resume_one(self, job_id: str, key: str, model: FalModel) -> None:
        try:
            self._poll_and_finish(job_id, key, model)
        except FalError as exc:
            self._update(job_id, status="error", error=str(exc), detail="Lỗi")
        except Exception as exc:  # noqa: BLE001
            self._update(job_id, status="error", error=f"{exc.__class__.__name__}: {exc}", detail="Lỗi")

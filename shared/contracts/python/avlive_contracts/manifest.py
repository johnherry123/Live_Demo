"""Hợp đồng `.avpkg/manifest.json` (SRS v3.0 §6.2) — phía Python.

`AvatarManifest.model_validate_json(...)` thực thi cả ràng buộc cấu trúc (khớp JSON Schema)
lẫn ràng buộc liên trường mà JSON Schema không diễn đạt được:
  * state phải mang tensor đúng với engine được khai báo hỗ trợ;
  * `integrity.files` phải phủ toàn bộ tệp được tham chiếu;
  * cổng FaceMesh (nếu có báo cáo) phải đạt.
"""
from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .enums import AvatarState, EngineType, LoopMode

# Pydantic (Rust regex) không hỗ trợ look-around -> kiểm tra bằng `re` chuẩn; pattern giống hệt JSON Schema.
_REL_PATH = re.compile(r"^(?!/)(?![A-Za-z]:)(?!.*\.\.)[^\\]+$")


def _check_relative_path(v: str) -> str:
    if not _REL_PATH.match(v):
        raise ValueError(f"đường dẫn phải tương đối, không chứa '..' hoặc '\\': {v!r}")
    return v


RelativePath = Annotated[str, AfterValidator(_check_relative_path)]
Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StateClip(_Strict):
    frames_bin: RelativePath
    frame_count: int = Field(ge=50)
    loop_mode: LoopMode
    crossfade_frames: int | None = Field(default=None, ge=0, le=25)
    bboxes_npy: RelativePath
    feather_masks_npy: RelativePath | None = None
    vae_latents: RelativePath | None = None
    motion_npz: RelativePath | None = None

    def referenced_files(self) -> list[str]:
        return [p for p in (self.frames_bin, self.bboxes_npy, self.feather_masks_npy,
                            self.vae_latents, self.motion_npz) if p]


class VoiceProfile(_Strict):
    engine: Literal["vieneu_tts_v3_onnx"]
    reference_wav: str = Field(min_length=1)
    speed_ratio: float = Field(ge=0.8, le=1.3)


class FaceMeshGate(_Strict):
    passed: bool
    frames_checked: int = Field(ge=1)
    frames_rejected: int = Field(ge=0)
    max_abs_yaw_deg: float = Field(ge=0)
    max_abs_pitch_deg: float = Field(ge=0)


class Integrity(_Strict):
    algorithm: Literal["sha256"]
    files: dict[RelativePath, Sha256Hex] = Field(min_length=1)


class States(_Strict):
    IDLE_LISTENING: StateClip
    SPEAKING_NORMAL: StateClip
    POINTING_CTA: StateClip | None = None

    def items(self) -> list[tuple[AvatarState, StateClip]]:
        out = [(AvatarState.IDLE_LISTENING, self.IDLE_LISTENING),
               (AvatarState.SPEAKING_NORMAL, self.SPEAKING_NORMAL)]
        if self.POINTING_CTA is not None:
            out.append((AvatarState.POINTING_CTA, self.POINTING_CTA))
        return out


class AvatarManifest(_Strict):
    manifest_version: Literal["1.0"]
    avatar_id: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{2,63}$")]
    bound_shop_id: Annotated[str, StringConstraints(pattern=r"^shopee_vn_[0-9]+$")]
    face_hash: Sha256Hex
    resolution: tuple[Literal[1080], Literal[1920]]
    fps: Literal[25]
    compositing_mode: Literal["RGBA_ALPHA_LAYER"]
    frame_encoding: Literal["RGBA8_RAW"]
    supported_engines: list[EngineType] = Field(min_length=1)
    states: States
    voice_profile: VoiceProfile
    facemesh_gate: FaceMeshGate | None = None
    matting_model: Literal["birefnet", "matanyone2"] | None = None
    created_at_ms: int | None = Field(default=None, ge=0)
    integrity: Integrity

    @model_validator(mode="after")
    def _cross_field_rules(self) -> "AvatarManifest":
        errors: list[str] = []
        if len(set(self.supported_engines)) != len(self.supported_engines):
            errors.append("supported_engines có phần tử trùng lặp")
        for state, clip in self.states.items():
            if EngineType.MUSETALK_V15_FP16 in self.supported_engines and not clip.vae_latents:
                errors.append(f"states.{state}: thiếu vae_latents (engine musetalk_v15_fp16)")
            if EngineType.DITTO_TRT in self.supported_engines and not clip.motion_npz:
                errors.append(f"states.{state}: thiếu motion_npz (engine ditto_trt)")
            if clip.crossfade_frames is not None and clip.crossfade_frames * 2 >= clip.frame_count:
                errors.append(f"states.{state}: crossfade_frames quá lớn so với frame_count")
        referenced = {f for _, c in self.states.items() for f in c.referenced_files()}
        referenced.add(self.voice_profile.reference_wav)
        missing = sorted(referenced - set(self.integrity.files))
        if missing:
            errors.append("integrity.files thiếu băm cho: " + ", ".join(missing))
        if self.facemesh_gate is not None and not self.facemesh_gate.passed:
            errors.append("facemesh_gate.passed = false: gói không đủ điều kiện phát sóng")
        if errors:
            raise ValueError("; ".join(errors))
        return self

    def clip_for(self, state: AvatarState) -> StateClip:
        """Trả về clip của state; POINTING_CTA vắng mặt -> rơi về SPEAKING_NORMAL."""
        for s, clip in self.states.items():
            if s == state:
                return clip
        return self.states.SPEAKING_NORMAL


__all__ = ["AvatarManifest", "StateClip", "VoiceProfile", "FaceMeshGate", "Integrity", "States"]

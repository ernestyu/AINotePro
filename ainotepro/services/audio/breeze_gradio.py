"""Loopback-only Gradio queued API adapter for local UtterFolio Studio (Breeze TTS)."""
from __future__ import annotations

import time

from ._gradio_transport import (
    BREEZE_CATEGORY_MAP,
    BREEZE_CLASSIFIED_RE,
    MAX_TEXT,
    MAX_VOICES,
    PROBE_SECONDS,
    TOTAL_SECONDS,
    LocalGradioDownloadError as BreezeDownloadError,
    LocalGradioError as BreezeError,
    LocalGradioProbeError as BreezeProbeError,
    LocalGradioQueueError as BreezeQueueError,
    LocalGradioValidationError as BreezeValidationError,
    call_gradio_sse,
    download_mp3,
    fetch_gradio_info,
    get_named_endpoint,
    resolve_file_target,
    resolve_loopback_endpoint,
    validate_breeze_voice_id,
    validate_finite_speed,
    validate_single_line_name,
)

DEFAULT_URL = "http://127.0.0.1:7861"
_SYNTH_PARAMS = ["text", "voice", "speed", "instruction", "seed", "cfg_scale"]
_VOICE_KEYS = {"id", "name", "language", "category", "accent", "gender"}


def _validate_info(info):
    synth = get_named_endpoint(info, ("/synthesize", "synthesize"))
    if not isinstance(synth, dict):
        raise BreezeProbeError("Expected Studio /synthesize endpoint missing")
    params = synth.get("parameters")
    if (
        not isinstance(params, list)
        or len(params) != len(_SYNTH_PARAMS)
        or not all(isinstance(p, dict) for p in params)
        or [p.get("parameter_name") for p in params] != _SYNTH_PARAMS
    ):
        raise BreezeProbeError("Incompatible Studio /synthesize parameters")
    returns = synth.get("returns")
    if not isinstance(returns, list) or len(returns) != 3 or not all(isinstance(r, dict) for r in returns):
        raise BreezeProbeError("Incompatible Studio /synthesize outputs")

    lv = get_named_endpoint(info, ("/list_voices", "list_voices"))
    if not isinstance(lv, dict):
        raise BreezeProbeError("Expected Studio /list_voices endpoint missing")
    lv_params = lv.get("parameters")
    lv_returns = lv.get("returns")
    if not isinstance(lv_params, list) or lv_params != []:
        raise BreezeProbeError("Incompatible Studio /list_voices parameters")
    if not isinstance(lv_returns, list) or len(lv_returns) != 1 or not isinstance(lv_returns[0], dict):
        raise BreezeProbeError("Incompatible Studio /list_voices outputs")
    ret0 = lv_returns[0]
    comp = ret0.get("component")
    if comp is not None and not isinstance(comp, str):
        raise BreezeProbeError("Invalid Studio /list_voices output component")
    comp_norm = comp.strip().lower() if isinstance(comp, str) else ""
    if comp_norm and comp_norm != "json":
        raise BreezeProbeError("Studio /list_voices must return JSON")
    py_info = ret0.get("python_type")
    if py_info is not None and not isinstance(py_info, dict):
        raise BreezeProbeError("Invalid Studio /list_voices output python_type")
    type_info = ret0.get("type")
    if type_info is not None and not isinstance(type_info, dict):
        raise BreezeProbeError("Invalid Studio /list_voices output type")
    py_desc = str((py_info or {}).get("description", "")).lower()
    type_desc = str((type_info or {}).get("description", "")).lower()
    if comp_norm != "json" and "json" not in py_desc and "json" not in type_desc:
        raise BreezeProbeError("Studio /list_voices must return JSON")


def _validate_voice_list_result(result):
    if not isinstance(result, list) or len(result) != 1 or not isinstance(result[0], dict):
        raise BreezeProbeError("Studio /list_voices must return a single JSON object")
    payload = result[0]
    if type(payload.get("schema_version")) is not int or payload["schema_version"] != 1:
        raise BreezeProbeError("Unsupported Studio voice list schema_version")
    raw_voices = payload.get("voices")
    if not isinstance(raw_voices, list):
        raise BreezeProbeError("Studio voice list missing voices array")
    if len(raw_voices) > MAX_VOICES:
        raise BreezeProbeError(f"Studio voice list exceeds maximum of {MAX_VOICES} voices")
    seen_ids = set()
    validated = []
    for entry in raw_voices:
        if not isinstance(entry, dict) or set(entry.keys()) != _VOICE_KEYS:
            raise BreezeProbeError("Invalid Studio voice entry fields")
        vid = entry.get("id")
        native = validate_breeze_voice_id(vid)
        if native is None or vid in seen_ids:
            raise BreezeProbeError("Invalid or duplicate Studio voice ID")
        seen_ids.add(vid)
        name = entry.get("name")
        if not validate_single_line_name(name, allow_empty=False, max_len=120):
            raise BreezeProbeError("Invalid Studio voice display name")
        category = entry.get("category")
        if not isinstance(category, str) or category not in BREEZE_CATEGORY_MAP:
            raise BreezeProbeError("Invalid Studio voice category")
        match = BREEZE_CLASSIFIED_RE.fullmatch(native)
        if category == "registered":
            if match is not None:
                raise BreezeProbeError("Classified Studio voice cannot use category=registered")
            if entry.get("language") is not None or entry.get("accent") is not None or entry.get("gender") is not None:
                raise BreezeProbeError("Unclassified Studio voice metadata must be null")
        else:
            if match is None or match.group(1) != category:
                raise BreezeProbeError("Studio voice ID does not match declared category")
            exp_lang, exp_accent, exp_gender = BREEZE_CATEGORY_MAP[category]
            if (entry.get("language"), entry.get("accent"), entry.get("gender")) != (exp_lang, exp_accent, exp_gender):
                raise BreezeProbeError("Studio voice metadata does not match declared category")
        validated.append({
            "id": vid,
            "name": name.strip(),
            "language": entry["language"],
            "category": category,
            "accent": entry["accent"],
            "gender": entry["gender"],
        })
    return validated


class BreezeGradioProvider:
    def probe(self, config, *, timeout=PROBE_SECONDS):
        deadline = time.monotonic() + float(timeout)
        endpoint = resolve_loopback_endpoint(
            config.get("base_url", DEFAULT_URL), deadline, error_class=BreezeProbeError
        )
        info = fetch_gradio_info(endpoint, deadline)
        _validate_info(info)
        result = call_gradio_sse(
            endpoint, "list_voices", [], deadline,
            error_class=BreezeProbeError, validation_class=BreezeProbeError,
        )
        return _validate_voice_list_result(result)

    def generate(self, text, config, *, timeout=TOTAL_SECONDS):
        text = str(text or "").strip()
        voice = str(config.get("voice", ""))
        speed = config.get("speed", 1.0)
        compact = config.get("compact", False)
        if not isinstance(compact, bool):
            raise BreezeValidationError("Invalid Breeze TTS compact option")
        if not isinstance(speed, (int, float)) or isinstance(speed, bool):
            try:
                if isinstance(speed, str):
                    speed = float(speed)
                else:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise BreezeValidationError("Invalid Breeze TTS speed") from exc
        if not text or len(text) > MAX_TEXT:
            raise BreezeValidationError("Breeze TTS text must contain 1–6000 characters")
        if validate_breeze_voice_id(voice) is None or not validate_finite_speed(speed):
            raise BreezeValidationError("Invalid Breeze TTS voice/speed")
        deadline = time.monotonic() + float(timeout)
        endpoint = resolve_loopback_endpoint(
            config.get("base_url", DEFAULT_URL), deadline, error_class=BreezeValidationError
        )
        # Approved D02: fixed instruction="", seed=42, cfg_scale=1.
        api_name = "synthesize_compact" if compact else "synthesize"
        result = call_gradio_sse(
            endpoint, api_name, [text, voice, float(speed), "", 42, 1], deadline,
            error_class=BreezeQueueError, validation_class=BreezeValidationError,
        )
        return self._read_outputs(endpoint, result, deadline, api_name=api_name)

    @staticmethod
    def _read_outputs(endpoint, result, deadline, *, api_name="synthesize"):
        if not isinstance(result, list) or len(result) != 3:
            raise BreezeValidationError(f"Studio /{api_name} must return three outputs")
        if not isinstance(result[2], str):
            raise BreezeValidationError("Studio status output is not text")
        if not isinstance(result[0], (str, dict)):
            raise BreezeValidationError("Studio primary audio output type is invalid")
        # Approved B02: download and validate ONLY the first Audio output;
        # never parse, request, fallback to, or hash-compare the second Download output.
        first = resolve_file_target(endpoint, result[0], error_class=BreezeValidationError)
        return download_mp3(endpoint, first, deadline)

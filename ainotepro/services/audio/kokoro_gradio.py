"""Loopback-only Gradio queued API adapter for local Kokoro MLX (UtterFolio Lite)."""
from __future__ import annotations

import hashlib
import time

from ._gradio_transport import (
    KOKORO_PREFIX_MAP,
    KOKORO_RE,
    MAX_TEXT,
    MAX_VOICES,
    PROBE_SECONDS,
    TOTAL_SECONDS,
    LocalGradioDownloadError as KokoroDownloadError,
    LocalGradioError as KokoroError,
    LocalGradioProbeError as KokoroProbeError,
    LocalGradioQueueError as KokoroQueueError,
    LocalGradioValidationError as KokoroValidationError,
    call_gradio_sse,
    download_mp3,
    fetch_gradio_info,
    get_named_endpoint,
    request_json,
    resolve_file_target,
    resolve_loopback_endpoint,
    validate_finite_speed,
    validate_mp3,
)

PREFIXES = tuple(f"{p}_" for p in KOKORO_PREFIX_MAP)
DEFAULT_URL = "http://127.0.0.1:7860"


def _endpoint(info):
    ep = get_named_endpoint(info, ("/synthesize", "synthesize"))
    if not isinstance(ep, dict):
        raise KokoroProbeError("Expected Gradio /synthesize endpoint missing")
    params = ep.get("parameters")
    if (
        not isinstance(params, list)
        or len(params) != 3
        or not all(isinstance(p, dict) for p in params)
        or [p.get("parameter_name") for p in params] != ["text", "voice", "speed"]
    ):
        raise KokoroProbeError("Incompatible Gradio /synthesize parameters")
    returns = ep.get("returns")
    if not isinstance(returns, list) or len(returns) != 3 or not all(isinstance(r, dict) for r in returns):
        raise KokoroProbeError("Incompatible Gradio /synthesize outputs")
    return params


def _voice_choices(choices):
    names = []
    if not isinstance(choices, list):
        return names
    for entry in choices:
        # Gradio Dropdown choices may be "id" or [display_label, actual_value].
        value = entry[1] if isinstance(entry, (tuple, list)) and len(entry) == 2 else entry
        if isinstance(value, str) and KOKORO_RE.fullmatch(value):
            names.append(value)
    return names


def _voices_from_config(cfg):
    """F11: resolve only the second input Dropdown of the unique public synthesize dependency."""
    if not isinstance(cfg, dict):
        raise KokoroProbeError("Invalid Gradio /config payload")
    deps = cfg.get("dependencies")
    comps = cfg.get("components")
    if not isinstance(deps, list) or not isinstance(comps, list):
        raise KokoroProbeError("Missing dependencies or components in Gradio /config")
    matching = []
    for dep in deps:
        if not isinstance(dep, dict):
            continue
        api_name = dep.get("api_name")
        if not isinstance(api_name, str) or api_name.lstrip("/") != "synthesize":
            continue
        if dep.get("show_api", True) is False or dep.get("api_visibility", "public") == "private":
            continue
        matching.append(dep)
    if len(matching) != 1:
        raise KokoroProbeError("Ambiguous or missing public synthesize dependency in /config")
    inputs = matching[0].get("inputs")
    if not isinstance(inputs, list) or len(inputs) != 3:
        raise KokoroProbeError("Incompatible synthesize dependency inputs in /config")
    voice_comp_id = inputs[1]
    if isinstance(voice_comp_id, bool) or not isinstance(voice_comp_id, (int, str)):
        raise KokoroProbeError("Invalid voice component ID in /config")
    comp_matches = [c for c in comps if isinstance(c, dict) and c.get("id") == voice_comp_id]
    if len(comp_matches) != 1:
        raise KokoroProbeError("Ambiguous or missing voice component in /config")
    comp = comp_matches[0]
    if str(comp.get("type", "")).lower() != "dropdown":
        raise KokoroProbeError("Synthesize voice input component is not a dropdown")
    props = comp.get("props")
    if not isinstance(props, dict):
        raise KokoroProbeError("Invalid voice component props in /config")
    choices = props.get("choices")
    if not isinstance(choices, list):
        raise KokoroProbeError("Synthesize voice dropdown has no choices in /config")
    if len(choices) > MAX_VOICES:
        raise KokoroProbeError(f"Kokoro voice list exceeds maximum of {MAX_VOICES} voices")
    voices = sorted(set(_voice_choices(choices)))
    if len(voices) > MAX_VOICES:
        raise KokoroProbeError(f"Kokoro voice list exceeds maximum of {MAX_VOICES} voices")
    return voices


def _discover_voices(endpoint, params, deadline):
    voice_param = params[1]
    if not isinstance(voice_param, dict):
        raise KokoroProbeError("Invalid Kokoro voice parameter schema")
    kind = voice_param.get("type")
    if isinstance(kind, dict) and "enum" in kind:
        if not isinstance(kind["enum"], list):
            raise KokoroProbeError("Invalid Kokoro voice enum")
        if len(kind["enum"]) > MAX_VOICES:
            raise KokoroProbeError(f"Kokoro voice list exceeds maximum of {MAX_VOICES} voices")
        voices = sorted(set(_voice_choices(kind["enum"])))
        if not voices:
            raise KokoroProbeError("No valid Kokoro voices in /synthesize enum")
        if len(voices) > MAX_VOICES:
            raise KokoroProbeError(f"Kokoro voice list exceeds maximum of {MAX_VOICES} voices")
        return voices
    component = voice_param.get("component")
    if isinstance(component, dict):
        props = component.get("props")
        if props is not None and not isinstance(props, dict):
            raise KokoroProbeError("Invalid Kokoro voice component props")
        if isinstance(props, dict) and "choices" in props:
            if not isinstance(props["choices"], list):
                raise KokoroProbeError("Invalid Kokoro voice component choices")
            if len(props["choices"]) > MAX_VOICES:
                raise KokoroProbeError(f"Kokoro voice list exceeds maximum of {MAX_VOICES} voices")
            voices = sorted(set(_voice_choices(props["choices"])))
            if not voices:
                raise KokoroProbeError("No valid Kokoro voices in /synthesize component choices")
            if len(voices) > MAX_VOICES:
                raise KokoroProbeError(f"Kokoro voice list exceeds maximum of {MAX_VOICES} voices")
            return voices
    cfg = request_json(
        endpoint, "/config", deadline,
        error_class=KokoroProbeError, validation_class=KokoroProbeError,
    )
    voices = _voices_from_config(cfg)
    if not voices:
        raise KokoroProbeError("No valid Kokoro voices exposed by Gradio")
    return voices


class KokoroGradioProvider:
    def probe(self, config, *, timeout=PROBE_SECONDS):
        deadline = time.monotonic() + float(timeout)
        endpoint = resolve_loopback_endpoint(
            config.get("base_url", DEFAULT_URL), deadline, error_class=KokoroProbeError
        )
        info = fetch_gradio_info(endpoint, deadline)
        params = _endpoint(info)
        return _discover_voices(endpoint, params, deadline)

    def generate(self, text, config, *, timeout=TOTAL_SECONDS):
        text = str(text or "").strip()
        voice = str(config.get("voice", ""))
        speed = config.get("speed", 1.0)
        if not isinstance(speed, (int, float)) or isinstance(speed, bool):
            try:
                if isinstance(speed, str):
                    speed = float(speed)
                else:
                    raise ValueError
            except (TypeError, ValueError) as exc:
                raise KokoroValidationError("Invalid Kokoro speed") from exc
        if not text or len(text) > MAX_TEXT:
            raise KokoroValidationError("Kokoro text must contain 1–6000 characters")
        if not KOKORO_RE.fullmatch(voice) or not validate_finite_speed(speed):
            raise KokoroValidationError("Invalid Kokoro voice/speed")
        deadline = time.monotonic() + float(timeout)
        endpoint = resolve_loopback_endpoint(
            config.get("base_url", DEFAULT_URL), deadline, error_class=KokoroValidationError
        )
        result = call_gradio_sse(
            endpoint, "synthesize", [text, voice, float(speed)], deadline,
            error_class=KokoroQueueError, validation_class=KokoroValidationError,
        )
        return self._read_outputs(endpoint, result, deadline)

    @staticmethod
    def _read_outputs(endpoint, result, deadline):
        if not isinstance(result, list) or len(result) != 3:
            raise KokoroValidationError("Gradio /synthesize must return three outputs")
        if not isinstance(result[2], str):
            raise KokoroValidationError("Gradio status output is not text")
        if not isinstance(result[0], (str, dict)) or not isinstance(result[1], (str, dict)):
            raise KokoroValidationError("Gradio audio/file output types are invalid")
        first = resolve_file_target(endpoint, result[0], error_class=KokoroValidationError)
        second = resolve_file_target(endpoint, result[1], error_class=KokoroValidationError)
        data = download_mp3(endpoint, first, deadline)
        # Preserve Kokoro's dual-output consistency contract under the same total deadline.
        if first != second:
            alternate = download_mp3(endpoint, second, deadline)
            if hashlib.sha256(alternate).digest() != hashlib.sha256(data).digest():
                raise KokoroValidationError("Gradio audio and download outputs differ")
        return data

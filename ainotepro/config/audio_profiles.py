"""Versioned Audio V2 profiles; never merge the profiles mapping with defaults."""
from __future__ import annotations

import copy
import re
import unicodedata
import uuid

from ..services.audio._gradio_transport import (
    BREEZE_CATEGORY_MAP,
    BREEZE_CLASSIFIED_RE,
    BREEZE_LANGUAGE_NAMES,
    KOKORO_LANGUAGE_NAMES,
    KOKORO_RE,
    canonical_loopback_url,
    kokoro_accents_for_language,
    kokoro_locale_for,
    kokoro_metadata_for_voice,
    validate_breeze_voice_id,
    validate_finite_speed,
    validate_single_line_name,
)

DEFAULT_URL = "http://127.0.0.1:7860"
DEFAULT_BREEZE_URL = "http://127.0.0.1:7861"
PROFILE_VERSION = 2
VOICE_SLOTS = 4
ID_RE = re.compile(
    r"^(legacy-edge-default|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$"
)


def profile_name_key(name):
    """Case-insensitive, NFC-normalized key; preserve original display name."""
    text = unicodedata.normalize("NFC", name.strip())
    return unicodedata.normalize("NFC", text.casefold())


def _edge_voice(enabled=False, voice="", gender="Female", speed=0, volume=0, pitch=0, preview_text=""):
    return dict(
        enabled=bool(enabled),
        voice=voice,
        gender=gender,
        speed=int(speed),
        volume=int(volume),
        pitch=int(pitch),
        preview_text=preview_text,
    )


def _kokoro_voice(enabled=False, voice="", accent="American", gender="Female", speed=1.0,
                  preview_text="", locale=None):
    return dict(
        enabled=bool(enabled),
        voice=voice,
        accent=accent,
        locale=locale or ("en-GB" if accent == "British" else "en-US"),
        gender=gender,
        speed=float(speed),
        preview_text=preview_text,
    )


def _breeze_voice(enabled=False, voice="", name="", category="us_female", speed=1.0, preview_text=""):
    """Breeze slot persists only category; Accent and Gender are derived for display."""
    return dict(
        enabled=bool(enabled),
        voice=voice,
        name=name,
        category=category,
        speed=float(speed),
        preview_text=preview_text,
    )


def default_breeze_config():
    return {
        "base_url": DEFAULT_BREEZE_URL,
        "language": "en",
        "compact": True,
        "voices": [
            _breeze_voice(category="us_female"),
            _breeze_voice(category="us_male"),
            _breeze_voice(category="uk_female"),
            _breeze_voice(category="uk_male"),
        ],
    }


def default_profile(name="English", provider="edge_tts"):
    return {
        "schema_version": 2,
        "name": name,
        "provider": provider,
        "source_field": "",
        "destination_field": "",
        "random_strategy": "uniform_per_note",
        "provider_configs": {
            "edge_tts": {
                "language_code": "en",
                "voices": [
                    _edge_voice(False, "en-US-AriaNeural"),
                    *(_edge_voice() for _ in range(VOICE_SLOTS - 1)),
                ],
            },
            "kokoro_gradio": {
                "base_url": DEFAULT_URL,
                "language": "en",
                "compact": True,
                "voices": [
                    _kokoro_voice(False, "af_heart"),
                    _kokoro_voice(False, "bf_emma", "British"),
                    _kokoro_voice(False, "am_michael", gender="Male"),
                    _kokoro_voice(),
                ],
            },
            "breeze_gradio": default_breeze_config(),
        },
    }


def needs_studio_migration(audio):
    """Return True only when an existing disk Audio subtree genuinely lacks breeze_gradio."""
    if not isinstance(audio, dict):
        return False
    if "profiles" not in audio and not audio.get("migration", {}).get("legacy_edge_v1_done"):
        return True
    profiles = audio.get("profiles")
    if not isinstance(profiles, dict):
        return False
    for profile in profiles.values():
        if not isinstance(profile, dict):
            continue
        configs = profile.get("provider_configs")
        if isinstance(configs, dict) and "breeze_gradio" not in configs:
            return True
    return False


def migrate_audio(audio):
    """Pure additive in-memory migration; never repairs malformed existing configs."""
    audio = copy.deepcopy(audio or {})
    if "profiles" in audio or audio.get("migration", {}).get("legacy_edge_v1_done"):
        profiles = audio.get("profiles")
        if isinstance(profiles, dict):
            for profile in profiles.values():
                if not isinstance(profile, dict):
                    continue
                configs = profile.get("provider_configs")
                if not isinstance(configs, dict):
                    continue
                for provider, factory in (("edge_tts", _edge_voice),
                                          ("kokoro_gradio", _kokoro_voice)):
                    config = configs.get(provider)
                    if isinstance(config, dict) and isinstance(config.get("voices"), list):
                        if len(config["voices"]) == VOICE_SLOTS - 1:
                            config["voices"].append(factory())
                if "breeze_gradio" not in configs:
                    configs["breeze_gradio"] = default_breeze_config()
        validate_audio(audio)
        return audio
    legacy = audio.get("edge_tts") or {}
    profile = default_profile("Imported Edge TTS")
    ecfg = profile["provider_configs"]["edge_tts"]
    ecfg["language_code"] = legacy.get("language_code") or "en"
    if isinstance(legacy.get("voices"), list):
        for i, voice in enumerate(legacy["voices"][:VOICE_SLOTS]):
            if isinstance(voice, dict):
                ecfg["voices"][i].update({k: voice[k] for k in ecfg["voices"][i] if k in voice})
    else:
        ecfg["voices"][0].update({k: legacy[k] for k in ("voice", "speed", "volume", "pitch") if k in legacy})
        ecfg["voices"][0]["enabled"] = bool(legacy.get("voice"))
    audio.update(
        schema_version=2,
        profiles={"legacy-edge-default": profile},
        last_profile_id="legacy-edge-default",
        migration={"legacy_edge_v1_done": True},
    )
    validate_audio(audio)
    return audio


def _validate_loopback_url(raw_url, label):
    try:
        canonical_loopback_url(raw_url, error_class=ValueError)
    except ValueError as exc:
        raise ValueError(f"{label} URL must be local loopback HTTP") from exc


def _validate_breeze_config(breeze):
    if not isinstance(breeze, dict):
        raise ValueError("Invalid breeze_gradio configuration")
    _validate_loopback_url(breeze.get("base_url", ""), "Breeze")
    lang = breeze.get("language")
    if lang not in BREEZE_LANGUAGE_NAMES:
        raise ValueError("Invalid Breeze TTS language")
    if "compact" in breeze and type(breeze["compact"]) is not bool:
        raise ValueError("Invalid Breeze TTS compact option")
    voices = breeze.get("voices")
    if not isinstance(voices, list) or len(voices) != VOICE_SLOTS:
        raise ValueError(f"Exactly {VOICE_SLOTS} Voice blocks are required")
    for v in voices:
        if not isinstance(v, dict) or not isinstance(v.get("enabled"), bool):
            raise ValueError("Invalid Breeze Voice block")
        if "accent" in v or "gender" in v:
            raise ValueError("Breeze Voice must not persist duplicate accent/gender fields")
        if not isinstance(v.get("voice"), str):
            raise ValueError("Invalid Breeze Voice ID")
        if "name" not in v or not validate_single_line_name(v.get("name"), allow_empty=True, max_len=120):
            raise ValueError("Invalid Breeze Voice name")
        if not isinstance(v.get("preview_text"), str):
            raise ValueError("Invalid Breeze preview text")
        category = v.get("category")
        if category not in BREEZE_CATEGORY_MAP or BREEZE_CATEGORY_MAP[category][0] != lang:
            raise ValueError("Breeze Voice category/language mismatch")
        if not validate_finite_speed(v.get("speed")):
            raise ValueError("Invalid Breeze TTS speed")
        voice = v["voice"]
        if voice:
            native = validate_breeze_voice_id(voice)
            if native is None:
                raise ValueError("Invalid Breeze Voice ID")
            match = BREEZE_CLASSIFIED_RE.fullmatch(native)
            if category == "registered":
                if match is not None:
                    raise ValueError("Classified Breeze Voice ID cannot use registered category")
            elif match is None or match.group(1) != category:
                raise ValueError("Breeze Voice ID does not match category")
        elif v["enabled"]:
            raise ValueError("Enabled breeze_gradio Voice has no ID")


def validate_audio(audio, *, require_breeze=True, allow_kokoro_multilingual=True):
    """Structural and semantic validation independent of live provider availability."""
    if not isinstance(audio, dict) or audio.get("schema_version") != 2:
        raise ValueError("Unsupported Audio profile schema_version")
    profiles = audio.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("Audio profiles missing or empty")
    if audio.get("last_profile_id") is not None and audio["last_profile_id"] not in profiles:
        raise ValueError("last_profile_id does not reference a profile")
    if audio.get("migration", {}).get("legacy_edge_v1_done") is not True:
        raise ValueError("Audio migration marker missing")
    allowed_providers = ("edge_tts", "kokoro_gradio", "breeze_gradio") if require_breeze else ("edge_tts", "kokoro_gradio")
    required_configs = set(allowed_providers)
    names = set()
    for pid, profile in profiles.items():
        if not ID_RE.fullmatch(pid):
            raise ValueError("Invalid Profile ID")
        if not isinstance(profile, dict) or profile.get("schema_version") != 2:
            raise ValueError("Invalid Profile version")
        name = str(profile.get("name", "")).strip()
        if not name or len(name) > 100 or profile_name_key(name) in names:
            raise ValueError("Invalid or duplicate Profile name")
        names.add(profile_name_key(name))
        if profile.get("provider") not in allowed_providers:
            raise ValueError("Invalid Audio provider")
        if profile.get("random_strategy") != "uniform_per_note":
            raise ValueError("Unsupported random strategy")
        if not isinstance(profile.get("source_field"), str) or not isinstance(profile.get("destination_field"), str):
            raise ValueError("Invalid field name")
        configs = profile.get("provider_configs")
        if not isinstance(configs, dict) or required_configs - set(configs):
            raise ValueError("Missing provider configurations")
        edge, kokoro = configs["edge_tts"], configs["kokoro_gradio"]
        if not isinstance(edge, dict) or not isinstance(edge.get("language_code"), str) or not edge["language_code"]:
            raise ValueError("Invalid Edge language")
        if "compact" in edge:
            raise ValueError("Edge-TTS configuration must not define compact")
        if not isinstance(kokoro, dict):
            raise ValueError("Invalid Kokoro configuration")
        if "compact" in kokoro and type(kokoro["compact"]) is not bool:
            raise ValueError("Invalid Kokoro compact option")
        kokoro_lang = kokoro.get("language")
        if allow_kokoro_multilingual:
            if kokoro_lang not in KOKORO_LANGUAGE_NAMES:
                raise ValueError("Unsupported Kokoro language")
        elif kokoro_lang != "en":
            raise ValueError("Kokoro is English-only in library v1")
        _validate_loopback_url(kokoro.get("base_url", ""), "Kokoro")
        for provider, config in (("edge_tts", edge), ("kokoro_gradio", kokoro)):
            voices = config.get("voices")
            if not isinstance(voices, list) or len(voices) != VOICE_SLOTS:
                raise ValueError(f"Exactly {VOICE_SLOTS} Voice blocks are required")
            for v in voices:
                if not isinstance(v, dict) or not isinstance(v.get("enabled"), bool):
                    raise ValueError("Invalid Voice block")
                if v.get("gender") not in ("Female", "Male") or not isinstance(v.get("voice"), str):
                    raise ValueError("Invalid Voice gender/ID")
                if not isinstance(v.get("preview_text"), str):
                    raise ValueError("Invalid preview text")
                if v["enabled"] and not v["voice"].strip():
                    raise ValueError(f"Enabled {provider} Voice has no ID")
                if provider == "edge_tts":
                    for field in ("speed", "volume"):
                        if type(v.get(field)) is not int or not -50 <= v[field] <= 50:
                            raise ValueError("Invalid Edge slider value")
                    if "pitch" in v and (type(v["pitch"]) is not int or not -50 <= v["pitch"] <= 50):
                        raise ValueError("Invalid Edge slider value")
                else:
                    accent = v.get("accent")
                    if accent not in kokoro_accents_for_language(kokoro_lang):
                        raise ValueError("Invalid Kokoro accent")
                    expected_locale = kokoro_locale_for(kokoro_lang, accent)
                    locale = v.get("locale", expected_locale)
                    if locale != expected_locale:
                        raise ValueError("Kokoro locale/accent mismatch")
                    if not validate_finite_speed(v.get("speed")):
                        raise ValueError("Invalid Kokoro speed")
                    voice = v["voice"]
                    if voice:
                        meta = kokoro_metadata_for_voice(voice)
                        if meta is None:
                            raise ValueError("Invalid Kokoro voice ID")
                        v_lang, v_locale, v_accent, v_gender = meta
                        if (v_lang, v_locale, v_accent, v_gender) != (kokoro_lang, locale, accent, v["gender"]):
                            raise ValueError("Kokoro voice/accent/gender mismatch")
                    elif v["enabled"]:
                        raise ValueError("Enabled Voice has no ID")
        if require_breeze:
            _validate_breeze_config(configs["breeze_gradio"])
    return audio


def new_profile_id():
    return str(uuid.uuid4())

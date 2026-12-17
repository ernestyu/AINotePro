"""Portable AINotePro library (v2 write, v1/v2 read): Text prompts and Audio Profiles only.

The file never contains Text provider configuration, API keys, local Profile
UUIDs, or machine-specific application settings.
"""
from __future__ import annotations

import copy
import json
import re
import uuid

from ..config.audio_profiles import (
    VOICE_SLOTS,
    _edge_voice,
    _kokoro_voice,
    default_breeze_config,
    profile_name_key,
    validate_audio,
)
from ..services.audio._gradio_transport import kokoro_locale_for

FORMAT = "AINotePro.library"
VERSION = 2
SUPPORTED_VERSIONS = (1, 2)
MODES = ("easy", "advanced")
MAX_LIBRARY_BYTES = 900_000
MAX_PROFILES = 500

# Export only whitelisted Audio Profile V2 fields. Unknown nested properties
# (such as future credentials) or duplicate Breeze accent/gender must never
# leak into local JSON or GitHub.
_PROFILE_FIELDS = (
    "schema_version",
    "name",
    "provider",
    "source_field",
    "destination_field",
    "random_strategy",
)
_PROVIDER_FIELDS = {
    "edge_tts": ("language_code",),
    "kokoro_gradio": ("base_url", "language", "compact"),
    "breeze_gradio": ("base_url", "language", "compact"),
}
_VOICE_FIELDS = {
    "edge_tts": ("enabled", "voice", "gender", "speed", "volume", "pitch", "preview_text"),
    "kokoro_gradio": ("enabled", "voice", "accent", "locale", "gender", "speed", "preview_text"),
    "breeze_gradio": ("enabled", "voice", "name", "category", "speed", "preview_text"),
}


def _project(record, keys, label):
    if not isinstance(record, dict):
        raise ValueError(f"Invalid {label} in Audio Profile")
    return {key: copy.deepcopy(record[key]) for key in keys if key in record}


def _mapping(raw, label):
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid {label} prompt mapping")
    names = set()
    for name, value in raw.items():
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 100
            or not isinstance(value, str)
        ):
            raise ValueError(
                f"Invalid {label} prompts: names must be 1–100 characters "
                "and values must be text"
            )
        identity = profile_name_key(name)
        if identity in names:
            raise ValueError(f"Duplicate {label} prompt name (case/NFC equivalent): {name!r}")
        names.add(identity)
    return copy.deepcopy(raw)


def _normalize_voices(provider, voices, *, allow_slot_upgrade=False, kokoro_lang="en"):
    if not isinstance(voices, list):
        raise ValueError(f"Invalid {provider} Voice list")
    normalized = [_project(voice, _VOICE_FIELDS[provider], f"{provider} Voice") for voice in voices]
    if allow_slot_upgrade and len(normalized) == VOICE_SLOTS - 1:
        if provider == "edge_tts":
            normalized.append(_edge_voice())
        elif provider == "kokoro_gradio":
            normalized.append(_kokoro_voice())
    for voice in normalized:
        if provider == "kokoro_gradio":
            if "locale" not in voice:
                expected = kokoro_locale_for(kokoro_lang, voice.get("accent"))
                if expected:
                    voice["locale"] = expected
            if type(voice.get("speed")) is int:
                voice["speed"] = float(voice["speed"])
        elif provider == "breeze_gradio":
            if type(voice.get("speed")) is int:
                voice["speed"] = float(voice["speed"])
    return normalized


def _profiles(raw, *, source_version=VERSION):
    """Parse and validate Audio Profiles for v1 or v2, returning normalized v2 entries."""
    if source_version not in SUPPORTED_VERSIONS:
        raise ValueError("Unsupported AINotePro library format/version")
    if not isinstance(raw, list) or len(raw) > MAX_PROFILES:
        raise ValueError(f"Audio Profiles must be a list of at most {MAX_PROFILES} entries")
    entries = []
    temp_ids = {}
    names = set()
    providers_in_wire = ("edge_tts", "kokoro_gradio") if source_version == 1 else (
        "edge_tts", "kokoro_gradio", "breeze_gradio"
    )
    for profile in raw:
        if not isinstance(profile, dict):
            raise ValueError("Invalid Audio Profile entry")
        if "id" in profile or "profile_id" in profile or "last_profile_id" in profile:
            raise ValueError("Audio Profile IDs must not appear in library exports")
        configs = profile.get("provider_configs")
        if not isinstance(configs, dict):
            raise ValueError("Invalid Audio Profile provider_configs")
        if source_version == 1:
            if profile.get("provider") == "breeze_gradio" or "breeze_gradio" in configs:
                raise ValueError("Library v1 cannot contain Breeze TTS data")
        else:
            breeze_raw = configs.get("breeze_gradio")
            if isinstance(breeze_raw, dict) and isinstance(breeze_raw.get("voices"), list):
                for raw_voice in breeze_raw["voices"]:
                    if isinstance(raw_voice, dict) and ("accent" in raw_voice or "gender" in raw_voice):
                        raise ValueError("Breeze Voice in Library v2 must not define accent/gender")

        saved = _project(profile, _PROFILE_FIELDS, "Profile")
        saved["provider_configs"] = {}
        for provider in providers_in_wire:
            raw_cfg = configs.get(provider)
            config = _project(raw_cfg, _PROVIDER_FIELDS[provider], provider)
            if provider in ("kokoro_gradio", "breeze_gradio") and "compact" not in config:
                config["compact"] = True
            config["voices"] = _normalize_voices(
                provider,
                raw_cfg.get("voices"),
                allow_slot_upgrade=(source_version == 1),
                kokoro_lang=config.get("language", "en"),
            )
            saved["provider_configs"][provider] = config

        name = saved.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Invalid Audio Profile name")
        identity = profile_name_key(name)
        if identity in names:
            raise ValueError("Duplicate Audio Profile name (case/NFC equivalent)")
        names.add(identity)
        entries.append(saved)
        # Ephemeral UUID exists solely inside this validation container (F06).
        temp_ids[str(uuid.uuid4())] = saved

    if temp_ids:
        validate_audio(
            {
                "schema_version": 2,
                "profiles": temp_ids,
                "last_profile_id": None,
                "migration": {"legacy_edge_v1_done": True},
            },
            require_breeze=(source_version == 2),
            allow_kokoro_multilingual=(source_version == 2),
        )

    if source_version == 1:
        for entry in entries:
            entry["provider_configs"]["breeze_gradio"] = default_breeze_config()
        if temp_ids:
            validate_audio(
                {
                    "schema_version": 2,
                    "profiles": temp_ids,
                    "last_profile_id": None,
                    "migration": {"legacy_edge_v1_done": True},
                },
                require_breeze=True,
                allow_kokoro_multilingual=True,
            )

    return sorted(entries, key=lambda profile: (profile_name_key(profile["name"]), profile["name"]))


def make_bundle(easy, advanced, audio_profiles):
    easy = _mapping(easy, "Easy")
    advanced = _mapping(advanced, "Advanced")
    if any(profile_name_key(name) == "default" for name in advanced):
        raise ValueError("Advanced Default is generated dynamically and cannot be saved")
    return {
        "format": FORMAT,
        "version": VERSION,
        "prompts": {"easy": easy, "advanced": advanced},
        "audio_profiles": _profiles(audio_profiles, source_version=VERSION),
    }


def parse_bundle_with_version(raw):
    """Parse a v1 or v2 library into unified v2 representation, returning (bundle, source_version)."""
    if (
        not isinstance(raw, dict)
        or set(raw) != {"format", "version", "prompts", "audio_profiles"}
        or raw.get("format") != FORMAT
        or type(raw.get("version")) is not int
        or raw.get("version") not in SUPPORTED_VERSIONS
    ):
        raise ValueError("Unsupported AINotePro library format/version")
    source_version = raw["version"]
    prompts = raw.get("prompts")
    if not isinstance(prompts, dict) or set(prompts) != set(MODES):
        raise ValueError("Library must contain both Easy and Advanced prompts")
    easy = _mapping(prompts["easy"], "Easy")
    advanced = _mapping(prompts["advanced"], "Advanced")
    if any(profile_name_key(name) == "default" for name in advanced):
        raise ValueError("Advanced Default is generated dynamically and cannot be saved")
    bundle = {
        "format": FORMAT,
        "version": VERSION,
        "prompts": {"easy": easy, "advanced": advanced},
        "audio_profiles": _profiles(raw["audio_profiles"], source_version=source_version),
    }
    return bundle, source_version


def parse_bundle(raw):
    """Parse v1 or v2 library and normalize to the unified Library v2 representation."""
    bundle, _source_version = parse_bundle_with_version(raw)
    return bundle


def serialize_bundle(bundle, max_bytes=None):
    data = json.dumps(
        parse_bundle(bundle), ensure_ascii=False, indent=2, sort_keys=True
    ).encode("utf-8") + b"\n"
    if max_bytes is not None and len(data) > max_bytes:
        raise ValueError("AINotePro library exceeds GitHub's 900 KB safety limit")
    return data


def _base_name(name):
    return re.sub(r" \([1-9][0-9]*\)$", "", name)


def _candidate(base, number):
    suffix = f" ({number})"
    return base[: 100 - len(suffix)] + suffix


def _same_numbered_family(name, base):
    """Recognize numbered siblings including suffixes on 100-char base names."""
    if profile_name_key(name) == profile_name_key(base):
        return True
    match = re.search(r" \(([1-9][0-9]*)\)$", name)
    return bool(
        match
        and profile_name_key(name)
        == profile_name_key(_candidate(base, int(match.group(1))))
    )


def _merge_named(existing, incoming, content_equal, *, protect_default=False):
    """Return a non-destructive, idempotent union of two named collections."""
    result = copy.deepcopy(existing)
    stats = {"added": 0, "renamed": 0, "unchanged": 0}
    for item in incoming:
        proposed = item["name"]
        names = {profile_name_key(entry["name"]): entry for entry in result}
        match = names.get(profile_name_key(proposed))
        if match is not None and content_equal(match, item):
            stats["unchanged"] += 1
            continue
        base = _base_name(proposed)
        if any(
            _same_numbered_family(entry["name"], base) and content_equal(entry, item)
            for entry in result
        ):
            stats["unchanged"] += 1
            continue
        if match is None and (profile_name_key(proposed) != "default" or not protect_default):
            result.append(copy.deepcopy(item))
            stats["added"] += 1
            continue
        number = 1
        while True:
            candidate = _candidate(base, number)
            previous = names.get(profile_name_key(candidate))
            if previous is not None:
                if content_equal(previous, item):
                    stats["unchanged"] += 1
                    break
                number += 1
                continue
            renamed = copy.deepcopy(item)
            renamed["name"] = candidate
            result.append(renamed)
            stats["added"] += 1
            stats["renamed"] += 1
            break
    return result, stats


def merge_mode(existing, incoming, mode, *, protect_default=True):
    current = _mapping(existing, mode)
    additional = _mapping(incoming, mode)
    old = [{"name": name, "content": value} for name, value in current.items()]
    new = [{"name": name, "content": value} for name, value in additional.items()]
    result, stats = _merge_named(
        old,
        new,
        lambda a, b: a["content"] == b["content"],
        protect_default=protect_default and mode == "easy",
    )
    return {item["name"]: item["content"] for item in result}, stats


def _comparable_profile(profile):
    data = {k: copy.deepcopy(v) for k, v in profile.items() if k != "name"}
    breeze = (data.get("provider_configs") or {}).get("breeze_gradio")
    if isinstance(breeze, dict) and isinstance(breeze.get("voices"), list):
        # Optional Breeze display name is only a hint, never profile identity.
        for voice in breeze["voices"]:
            if isinstance(voice, dict):
                voice["name"] = ""
    return data


def _same_profile(a, b):
    return _comparable_profile(a) == _comparable_profile(b)


def merge_audio_profiles(existing, incoming):
    old, new = _profiles(existing), _profiles(incoming)
    merged, stats = _merge_named(old, new, _same_profile)
    return _profiles(merged), stats


def merge_bundles(existing, incoming, *, protect_default=True):
    old, new = parse_bundle(existing), parse_bundle(incoming)
    merged = make_bundle(
        old["prompts"]["easy"], old["prompts"]["advanced"], old["audio_profiles"]
    )
    stats = {}
    for mode in MODES:
        merged["prompts"][mode], stats[mode] = merge_mode(
            merged["prompts"][mode],
            new["prompts"][mode],
            mode,
            protect_default=protect_default,
        )
    merged["audio_profiles"], stats["audio_profiles"] = merge_audio_profiles(
        merged["audio_profiles"], new["audio_profiles"]
    )
    return parse_bundle(merged), stats

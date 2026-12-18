from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import tempfile
import threading
import uuid
from dataclasses import dataclass
import hashlib
import copy
from urllib.parse import urlsplit, urlunsplit, unquote_plus

from .audio_profiles import (
    migrate_audio,
    needs_studio_migration,
    new_profile_id,
    profile_name_key,
    validate_audio,
)
from ..core.prompt_bundle import (
    _base_name,
    _same_numbered_family,
    make_bundle,
    merge_bundles,
    merge_mode,
    parse_bundle,
)
from ..services.github_prompts import validate_settings
from ..provider_presets import PROVIDER_PRESETS, default_provider_config
from ..core.endpoint_urls import (
    CUSTOM_API_FORMATS,
    MAX_CUSTOM_BASE_URL_LEN,
    custom_endpoint_id_from_provider,
    custom_endpoint_provider_key,
    is_custom_endpoint_provider,
    legacy_chat_endpoint,
    normalize_custom_base_url,
    normalize_local_server_address,
    validate_custom_base_url,
)

_CONFIG_LOCK = threading.RLock()
from typing import Any, Dict, Optional

ADDON_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
USER_FILES_DIR = os.path.join(ADDON_ROOT, "user_files")
LEGACY_USER_DATA_DIR = os.path.join(ADDON_ROOT, "user_data")
CONFIG_FILE = os.path.join(USER_FILES_DIR, "user_config.json")
CUSTOM_ENDPOINT_ID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)
MANAGE_CUSTOM_ENDPOINTS_KEY = "__manage_custom_endpoints__"
MAX_CONFIG_BYTES = 2 * 1024 * 1024
MAX_CUSTOM_ENDPOINT_NAME_LEN = 100
MAX_CUSTOM_API_KEY_LEN = 4096
MAX_CUSTOM_MODEL_LEN = 256
_VALID_REASONING_MODES = frozenset({"off", "low", "medium", "high", "default"})


def validate_custom_endpoint_record(
    record: Dict[str, Any], *, normalize_url: bool = True
) -> Dict[str, Any]:
    """Validate and canonicalize one Custom Endpoint configuration record."""
    if not isinstance(record, dict):
        raise ValueError("Custom Endpoint configuration must be an object")
    raw_name = record.get("name")
    if not isinstance(raw_name, str):
        raise ValueError("Endpoint Name is required")
    name = raw_name.strip()
    if (
        not name
        or len(name) > MAX_CUSTOM_ENDPOINT_NAME_LEN
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in name)
    ):
        raise ValueError(
            f"Endpoint Name must be 1-{MAX_CUSTOM_ENDPOINT_NAME_LEN} single-line characters"
        )

    api_format = record.get("api_format")
    if api_format not in CUSTOM_API_FORMATS:
        raise ValueError("API format must be OpenAI-compatible or Anthropic-compatible")

    if normalize_url:
        base_url = normalize_custom_base_url(record.get("base_url"), api_format)
    else:
        scheme, authority, path = validate_custom_base_url(record.get("base_url"))
        base_url = urlunsplit((scheme, authority, path, "", ""))
    if len(base_url) > MAX_CUSTOM_BASE_URL_LEN:
        raise ValueError(f"Base URL must be at most {MAX_CUSTOM_BASE_URL_LEN} characters")

    raw_key = record.get("api_key", "")
    if not isinstance(raw_key, str):
        raise ValueError("API Key must be text")
    api_key = raw_key.strip()
    if (
        len(api_key) > MAX_CUSTOM_API_KEY_LEN
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in api_key)
    ):
        raise ValueError(
            f"API Key must be single-line text of at most {MAX_CUSTOM_API_KEY_LEN} characters"
        )

    raw_model = record.get("model")
    if not isinstance(raw_model, str):
        raise ValueError("Selected Model is required")
    model = raw_model.strip()
    if (
        not model
        or len(model) > MAX_CUSTOM_MODEL_LEN
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in model)
    ):
        raise ValueError(
            f"Selected Model must be 1-{MAX_CUSTOM_MODEL_LEN} single-line characters"
        )

    raw_temp = record.get("temperature", 0.5)
    if type(raw_temp) is bool:
        raise ValueError("Temperature must be a finite number")
    try:
        temperature = float(raw_temp)
    except (TypeError, ValueError) as exc:
        raise ValueError("Temperature must be a finite number") from exc
    if not math.isfinite(temperature):
        raise ValueError("Temperature must be a finite number")
    temperature = max(0.0, min(temperature, 2.0))

    raw_reasoning = record.get("reasoning_by_model", {})
    if raw_reasoning is None:
        raw_reasoning = {}
    if not isinstance(raw_reasoning, dict):
        raise ValueError("reasoning_by_model must be an object")
    reasoning_by_model: Dict[str, str] = {}
    for m_name, mode in raw_reasoning.items():
        if (
            not isinstance(m_name, str)
            or not m_name.strip()
            or len(m_name) > MAX_CUSTOM_MODEL_LEN
            or mode not in _VALID_REASONING_MODES
        ):
            raise ValueError("Invalid reasoning_by_model entry")
        reasoning_by_model[m_name] = mode

    return {
        "name": name,
        "api_format": api_format,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "temperature": temperature,
        "reasoning_by_model": reasoning_by_model,
    }


def _copy_missing_tree(src: str, dst: str) -> None:
    for root, dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        target_root = dst if rel == "." else os.path.join(dst, rel)
        os.makedirs(target_root, exist_ok=True)
        for dirname in dirs:
            os.makedirs(os.path.join(target_root, dirname), exist_ok=True)
        for filename in files:
            src_file = os.path.join(root, filename)
            dst_file = os.path.join(target_root, filename)
            if not os.path.exists(dst_file):
                shutil.copy2(src_file, dst_file)


def migrate_legacy_user_data() -> None:
    """Move pre-release user_data files into Anki's upgrade-safe user_files."""
    os.makedirs(USER_FILES_DIR, exist_ok=True)
    if not os.path.isdir(LEGACY_USER_DATA_DIR):
        return
    try:
        _copy_missing_tree(LEGACY_USER_DATA_DIR, USER_FILES_DIR)
    except Exception as e:
        print(f"[AINotePro] Failed to migrate user_data to user_files: {e}")


def _prune_removed_config_keys(data: Dict[str, Any]) -> bool:
    """Remove pre-1.0 config keys that are no longer public or supported."""
    if not isinstance(data, dict):
        return False
    changed = False
    for key in ("concurrency", "image"):
        if key in data:
            data.pop(key)
            changed = True
    text_cfg = data.get("text")
    if isinstance(text_cfg, dict):
        for key in ("allow_remote_image_urls", "together", "perplexity", "lmstudio",
                    "localai", "custom_providers"):
            if key in text_cfg:
                text_cfg.pop(key)
                changed = True
        for key in PROVIDER_PRESETS:
            stored = text_cfg.get(key)
            if isinstance(stored, dict) and "models_endpoint" in stored:
                stored.pop("models_endpoint")
                changed = True
        provider = str(text_cfg.get("provider", ""))
        if provider in {"together", "perplexity", "lmstudio", "localai"} or provider.startswith("custom:"):
            text_cfg["provider"] = "openai"
            changed = True
    return changed


def _get_default_config() -> Dict[str, Any]:
    """Returns a dictionary with the default configuration."""
    defaults = {
        "text": {
            "provider": "openai",
            "debug_logging": False,
            "prompts": {
                "Default": "Translate the following text to English: {Source Field}",
            },
            "last_used_prompt": "Default",
            "advanced_prompts": {},
            "advanced_last_used_prompt": "Default",
            "field_mode": "easy",
            "advanced_batch_size": 1,
            "schema_models": {},
            "custom_endpoints": {},
        },
        "audio": {
            "provider": "edge_tts",
            "edge_tts": {"voice": "en-US-AriaNeural", "speed": 0, "volume": 0, "pitch": 0},
        },
        "ui": {
            "last_service_tab": "text",
        },
    }
    defaults["text"].update({key: default_provider_config(key) for key in PROVIDER_PRESETS})
    return defaults

def _deep_merge_dicts(source: Dict, destination: Dict) -> Dict:
    """
    Recursively merges source dict into destination dict.
    - If a key exists in both and both values are dicts, it merges them recursively.
    - If a key exists in source but not in destination, it's added to destination.
    - If a key exists in both but values are not both dicts, destination's value is kept.
    """
    for key, value in source.items():
        if isinstance(value, dict) and key in destination and isinstance(destination[key], dict):
            _deep_merge_dicts(value, destination.setdefault(key, {}))
        elif key not in destination:
            destination[key] = value
    return destination

def normalize_prompts(raw, mode):
    if mode not in ("easy", "advanced") or not isinstance(raw, dict):
        raise ValueError("Invalid prompt configuration")
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in raw.items()):
        raise ValueError("Invalid prompt name or content")
    if mode == "advanced" and "Default" in raw:
        raise ValueError("Advanced Default must be virtual")
    return dict(sorted(raw.items()))


def prompt_digest(raw, mode):
    data = normalize_prompts(raw, mode)
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PromptImportResult:
    """Outcome of a narrow Text-only public recipe import."""

    mode: str
    status: str  # "added" | "renamed" | "unchanged"
    final_name: str
    prompts: Dict[str, str]
    changed: bool


class ConfigManager:
    """Single writer for settings; Audio profiles are always replaced, never deep-merged."""

    def __init__(self):
        self.config = self._load_config()
        self._baseline = copy.deepcopy(self.config)

    @staticmethod
    def _atomic_write(data):
        encoded = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        if len(encoded) > MAX_CONFIG_BYTES:
            raise ValueError("AINotePro configuration exceeds 2 MiB safety limit")
        os.makedirs(USER_FILES_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".ainotepro-", suffix=".json", dir=USER_FILES_DIR)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, CONFIG_FILE)
            try:
                dfd = os.open(USER_FILES_DIR, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    @staticmethod
    def _revision():
        if not os.path.exists(CONFIG_FILE):
            return None
        with open(CONFIG_FILE, "rb") as stream:
            return hashlib.sha256(stream.read()).hexdigest()

    @staticmethod
    def _read_raw():
        if not os.path.exists(CONFIG_FILE):
            return None
        with open(CONFIG_FILE, "r", encoding="utf-8") as stream:
            raw = json.load(stream)
        if not isinstance(raw, dict):
            raise ValueError("AINotePro config root must be a JSON object")
        return raw

    @staticmethod
    def _audio_digest(audio):
        """Hash only the Audio domain; Text/UI saves are unrelated changes."""
        return hashlib.sha256(
            json.dumps(audio, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    @staticmethod
    def _read_verified_backup(backup_path: str, allowed_mask: int) -> bytes:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(backup_path, flags)
        except OSError as exc:
            raise RuntimeError(
                "Existing pre-Studio configuration backup is unsafe or unreadable"
            ) from exc
        try:
            try:
                stream = os.fdopen(fd, "rb")
            except OSError:
                os.close(fd)
                raise
            with stream:
                st = os.fstat(stream.fileno())
                if not stat.S_ISREG(st.st_mode):
                    raise RuntimeError(
                        "Pre-Studio configuration backup path is not a regular file"
                    )
                if os.name == "posix":
                    if hasattr(os, "getuid") and st.st_uid != os.getuid():
                        raise RuntimeError(
                            "Existing pre-Studio configuration backup is not owned by the current user"
                        )
                    mode = stat.S_IMODE(st.st_mode)
                    if (mode & ~allowed_mask) != 0 or (mode & 0o400) == 0:
                        raise RuntimeError(
                            "Existing pre-Studio configuration backup permissions are too permissive; "
                            "restrict or resolve it before migrating"
                        )
                return stream.read()
        except RuntimeError:
            raise
        except OSError as exc:
            raise RuntimeError(
                "Existing pre-Studio configuration backup could not be verified"
            ) from exc

    @staticmethod
    def _ensure_studio_backup(original_bytes: bytes) -> None:
        """Write or verify the pre-Studio full-config backup before any upgrade write."""
        backup_path = CONFIG_FILE + ".pre-studio-audio.bak"
        allowed_mask = 0o600
        try:
            orig_mode = stat.S_IMODE(os.stat(CONFIG_FILE).st_mode)
            if orig_mode & 0o400:
                allowed_mask = (orig_mode & 0o600) or 0o400
        except OSError:
            pass
        if os.path.lexists(backup_path):
            existing = ConfigManager._read_verified_backup(backup_path, allowed_mask)
            if existing != original_bytes:
                raise RuntimeError(
                    "Existing pre-Studio configuration backup differs from current configuration; "
                    "keep the existing backup and resolve the conflict before retrying"
                )
            return

        os.makedirs(USER_FILES_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".pre-studio-bak-", suffix=".tmp", dir=USER_FILES_DIR)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(original_bytes)
                stream.flush()
                os.fsync(stream.fileno())
            if os.name == "posix":
                os.chmod(tmp, allowed_mask)
            os.link(tmp, backup_path)
            os.unlink(tmp)
            try:
                dfd = os.open(USER_FILES_DIR, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
            if ConfigManager._read_verified_backup(backup_path, allowed_mask) != original_bytes:
                raise RuntimeError("Pre-Studio configuration backup verification failed")
        except FileExistsError as exc:
            raise RuntimeError(
                "Pre-Studio configuration backup appeared concurrently; resolve before retrying"
            ) from exc
        except RuntimeError:
            raise
        except OSError as exc:
            raise RuntimeError(f"Failed to create pre-Studio configuration backup: {exc}") from exc
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def _load_config(self):
        with _CONFIG_LOCK:
            migrate_legacy_user_data()
            os.makedirs(USER_FILES_DIR, exist_ok=True)
            if not os.path.exists(CONFIG_FILE):
                raw = _get_default_config()
                # prompt_snapshot() needs to distinguish this synthetic
                # baseline from an existing user's authoritative Text config
                # when it imports the legacy prompt.json exactly once.
                raw["text"]["prompt_config_was_created"] = True
                raw["audio"] = migrate_audio(raw["audio"])
                self._atomic_write(raw)
            else:
                with open(CONFIG_FILE, "rb") as stream:
                    original_bytes = stream.read()
                raw = json.loads(original_bytes.decode("utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("AINotePro config root must be a JSON object")
                needs_write = _prune_removed_config_keys(raw)
                # Earlier development versions wrote raw endpoint strings in
                # Schema metadata. Remove that copy and invalidate its proof;
                # provider settings remain untouched and the model can be
                # checked again under the new hashed identity.
                text = raw.get("text", {})
                states = text.get("schema_models", {}) if isinstance(text, dict) else {}
                invalidated = False
                if isinstance(states, dict):
                    for entry in states.values():
                        if not isinstance(entry, dict):
                            continue
                        endpoint = entry.get("endpoint")
                        if isinstance(endpoint, str) and not re.fullmatch(r"[0-9a-f]{64}", endpoint):
                            entry["endpoint"] = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
                            entry["enabled"] = False
                            entry["verified"] = False
                            invalidated = True
                if invalidated:
                    text["schema_generation"] = int(text.get("schema_generation", 0)) + 1
                    needs_write = True
                if isinstance(text, dict):
                    active_provider = text.get("provider")
                    if is_custom_endpoint_provider(active_provider):
                        if self._validated_custom_endpoint_entry(raw, active_provider) is None:
                            text["provider"] = "openai"
                            needs_write = True
                audio = raw.get("audio", {})
                if not isinstance(audio, dict):
                    raise ValueError("Invalid Audio configuration; original file retained")
                audio_before = copy.deepcopy(audio)
                is_legacy_edge = (
                    "profiles" not in audio_before
                    and not audio_before.get("migration", {}).get("legacy_edge_v1_done")
                )
                needs_studio = needs_studio_migration(audio_before)
                upgraded = migrate_audio(audio_before)
                if upgraded != audio_before:
                    raw["audio"] = upgraded
                    needs_write = True
                if needs_write:
                    if is_legacy_edge:
                        backup = CONFIG_FILE + ".pre-audio-v2.bak"
                        if not os.path.exists(backup):
                            shutil.copy2(CONFIG_FILE, backup)
                    if needs_studio:
                        self._ensure_studio_backup(original_bytes)
                    # This is a one-time, targeted cleanup. Keep the in-memory
                    # snapshot identical to the just-written disk snapshot.
                    self._atomic_write(raw)
            merged = _deep_merge_dicts(_get_default_config(), copy.deepcopy(raw))
            merged["audio"] = copy.deepcopy(raw["audio"])
            if isinstance(raw.get("text"), dict) and isinstance(raw["text"].get("custom_endpoints"), dict):
                merged["text"]["custom_endpoints"] = copy.deepcopy(raw["text"]["custom_endpoints"])
            self._raw_config = copy.deepcopy(raw)
            return merged

    def get_all(self):
        return copy.deepcopy(self.config)

    def get_text_setting(self, key, default=None):
        """Read one text setting without deep-copying unrelated config domains."""
        text_cfg = self.config.get("text")
        if not isinstance(text_cfg, dict):
            return default
        value = text_cfg.get(key, default)
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        return copy.deepcopy(value)

    @staticmethod
    def _validated_custom_endpoint_entry(raw, provider_name) -> Optional[Dict[str, Any]]:
        if not is_custom_endpoint_provider(provider_name):
            return None
        eid = custom_endpoint_id_from_provider(provider_name)
        if not eid or not CUSTOM_ENDPOINT_ID_RE.fullmatch(eid):
            return None
        raw_text = raw.get("text") if isinstance(raw, dict) else None
        endpoints = raw_text.get("custom_endpoints") if isinstance(raw_text, dict) else None
        if not isinstance(endpoints, dict):
            return None
        entry = endpoints.get(eid)
        if not isinstance(entry, dict):
            return None
        try:
            return validate_custom_endpoint_record(entry, normalize_url=False)
        except ValueError:
            return None

    @staticmethod
    def _raw_provider_entry(raw, service_type, provider_name):
        raw_service = raw.get(service_type, {})
        if not isinstance(raw_service, dict):
            return None
        if service_type == "text" and is_custom_endpoint_provider(provider_name):
            return ConfigManager._validated_custom_endpoint_entry(raw, provider_name)
        entry = raw_service.get(provider_name)
        return entry if isinstance(entry, dict) else None

    def get_provider_config(self, service_type, provider_name, *, latest=False):
        # An existing provider object is legacy when it has no explicit
        # endpoint.  Do not let the in-memory defaults turn displayed URLs into
        # an accidental migration on the next save.
        if latest:
            with _CONFIG_LOCK:
                raw = self._read_raw()
            if raw is None:
                raise ValueError("Configuration file disappeared")
        else:
            raw = self._raw_config
        if service_type == "text" and is_custom_endpoint_provider(provider_name):
            raw_value = self._raw_provider_entry(raw, service_type, provider_name)
            if not isinstance(raw_value, dict):
                return {}
            result = copy.deepcopy(raw_value)
            result.setdefault("temperature", 0.5)
            if not isinstance(result.get("reasoning_by_model"), dict):
                result["reasoning_by_model"] = {}
            result["provider_key"] = str(provider_name)
            result["endpoint_id"] = custom_endpoint_id_from_provider(provider_name)
            result["is_custom_endpoint"] = True
            result["debug_logging"] = bool(raw.get("text", {}).get("debug_logging", False))
            return result
        raw_service = raw.get(service_type, {})
        raw_value = raw_service.get(provider_name) if isinstance(raw_service, dict) else None
        if isinstance(raw_value, dict):
            defaults = copy.deepcopy(_get_default_config().get(service_type, {}).get(provider_name, {}))
            for endpoint in ("chat_endpoint",):
                if endpoint not in raw_value:
                    defaults.pop(endpoint, None)
            result = _deep_merge_dicts(defaults, copy.deepcopy(raw_value))
        else:
            source = _get_default_config() if latest else self.config
            result = copy.deepcopy(source.get(service_type, {}).get(provider_name, {}))
        if service_type == "text":
            result["provider_key"] = str(provider_name)
            result["debug_logging"] = bool(raw.get("text", {}).get("debug_logging", False))
        return result

    def set_active_provider(self, service_type, provider_name):
        """Persist a selection without rewriting that provider's settings."""
        if provider_name == MANAGE_CUSTOM_ENDPOINTS_KEY:
            raise ValueError("Management entry cannot be selected as an active provider")

        def update(raw):
            if service_type == "text" and is_custom_endpoint_provider(provider_name):
                if self._raw_provider_entry(raw, service_type, provider_name) is None:
                    raise ValueError("Custom endpoint not found or invalid")
            raw.setdefault(service_type, {})["provider"] = provider_name

        self._replace_raw(update)

    def _replace_raw(self, mutator, expected_revision=None, expected_audio_revision=None):
        with _CONFIG_LOCK:
            current = self._read_raw()
            if current is None:
                raise ValueError("Configuration file disappeared")
            if expected_revision is not None and self._revision() != expected_revision:
                raise RuntimeError("Configuration changed in another window; reload before saving")
            if (expected_audio_revision is not None
                    and self._audio_digest(current.get("audio")) != expected_audio_revision):
                raise RuntimeError("Audio Profiles changed in another window; reopen Audio before saving")
            # Reject unmigrated or malformed disk Audio before any normal save mutates disk.
            validate_audio(copy.deepcopy(current.get("audio")))
            updated = copy.deepcopy(current)
            mutator(updated)
            if updated == current:
                # Avoid replacing user_config.json for unchanged UI events.
                self.config = _deep_merge_dicts(_get_default_config(), copy.deepcopy(current))
                self._baseline = copy.deepcopy(self.config)
                self._raw_config = copy.deepcopy(current)
                return self._revision()
            validate_audio(updated.get("audio"))
            self._atomic_write(updated)
            self.config = _deep_merge_dicts(_get_default_config(), copy.deepcopy(updated))
            self.config["audio"] = copy.deepcopy(updated["audio"])
            if isinstance(updated.get("text"), dict) and isinstance(updated["text"].get("custom_endpoints"), dict):
                self.config["text"]["custom_endpoints"] = copy.deepcopy(updated["text"]["custom_endpoints"])
            self._baseline = copy.deepcopy(self.config)
            self._raw_config = copy.deepcopy(updated)
            return self._revision()

    def audio_revision(self):
        # A Text prompt save must not invalidate an open Audio Profile editor.
        with _CONFIG_LOCK:
            current = self._read_raw()
            if current is None:
                raise ValueError("Configuration file disappeared")
            return self._audio_digest(current.get("audio"))

    def get_audio(self):
        return copy.deepcopy(self.config["audio"])

    def get_audio_snapshot(self):
        """Read Audio and its CAS token from one consistent disk snapshot."""
        with _CONFIG_LOCK:
            current = self._read_raw()
            if current is None:
                raise ValueError("Configuration file disappeared")
            audio = copy.deepcopy(current["audio"])
            validate_audio(audio)
            return audio, self._audio_digest(audio)

    def replace_audio(self, audio, expected_revision=None):
        validate_audio(audio)
        # Keep the atomic whole-file write, but compare only the Audio domain.
        # Other windows may save Text/UI settings without conflicting with Audio.
        self._replace_raw(
            lambda raw: raw.__setitem__("audio", copy.deepcopy(audio)),
            expected_audio_revision=expected_revision,
        )
        # This is the digest of exactly the Audio data we committed. A second
        # disk read could observe a newer writer and incorrectly advance CAS.
        return self._audio_digest(audio)

    def set_provider_config(self, service_type, provider_name, provider_cfg):
        if provider_name == MANAGE_CUSTOM_ENDPOINTS_KEY:
            raise ValueError("Management entry cannot be persisted as a provider")
        changed = False
        def update(raw):
            nonlocal changed
            service = raw.setdefault(service_type, {})
            if service_type == "text" and is_custom_endpoint_provider(provider_name):
                eid = custom_endpoint_id_from_provider(provider_name)
                endpoints = service.setdefault("custom_endpoints", {})
                if not isinstance(endpoints, dict) or not eid or not isinstance(endpoints.get(eid), dict):
                    raise ValueError("Custom endpoint not found")
                existing = endpoints[eid]
                previous_identity = self._schema_endpoint_identity(provider_name, existing)
                saved_cfg = copy.deepcopy(provider_cfg)
                for internal_key in ("debug_logging", "models_endpoint", "provider_key",
                                     "endpoint_id", "is_custom_endpoint"):
                    saved_cfg.pop(internal_key, None)
                merged = copy.deepcopy(existing)
                merged.update(saved_cfg)
                validated = validate_custom_endpoint_record(merged, normalize_url=False)
                changed = validated != existing or service.get("provider") != provider_name
                endpoints[eid] = validated
                if previous_identity != self._schema_endpoint_identity(provider_name, validated):
                    service["schema_generation"] = int(service.get("schema_generation", 0)) + 1
                    for value in service.setdefault("schema_models", {}).values():
                        if isinstance(value, dict) and value.get("provider") == provider_name:
                            value["enabled"] = False
                            value["verified"] = False
                service["provider"] = provider_name
                return
            existing = service.setdefault(provider_name, {})
            previous_identity = self._schema_endpoint_identity(provider_name, existing)
            saved_cfg = copy.deepcopy(provider_cfg)
            # debug_logging belongs to Text as a whole, never to one provider.
            saved_cfg.pop("debug_logging", None)
            if service_type == "text":
                # Never let stale callers reintroduce a second service address.
                saved_cfg.pop("models_endpoint", None)
                existing.pop("models_endpoint", None)
            proposed = copy.deepcopy(existing)
            proposed.update(saved_cfg)
            changed = proposed != existing or service.get("provider") != provider_name
            existing.update(saved_cfg)
            if service_type == "text" and previous_identity != self._schema_endpoint_identity(provider_name, existing):
                service["schema_generation"] = int(service.get("schema_generation", 0)) + 1
                # Endpoint saves invalidate every model of this Provider.  The
                # revision survives only as an explicit inactive record.
                for value in service.setdefault("schema_models", {}).values():
                    if isinstance(value, dict) and value.get("provider") == provider_name:
                        value["enabled"] = False
                        value["verified"] = False
            service["provider"] = provider_name
        self._replace_raw(update)
        return changed

    @staticmethod
    def _schema_endpoint_identity(provider_name, cfg):
        cfg = cfg or {}
        if is_custom_endpoint_provider(str(provider_name or "")):
            api_format = str(cfg.get("api_format") or "").strip()
            raw_url = str(cfg.get("base_url") or "").strip()
            try:
                scheme, authority, path = validate_custom_base_url(raw_url)
                canonical = urlunsplit((scheme, authority, path, "", ""))
            except ValueError:
                canonical = raw_url
            return hashlib.sha256(f"{api_format}\0{canonical}".encode("utf-8")).hexdigest()
        # Ollama routes through base_url even if a legacy chat_endpoint is
        # still present in the persisted provider configuration.
        raw = str((cfg.get("base_url") if provider_name == "ollama" else
                   cfg.get("chat_endpoint") or cfg.get("base_url")) or "").strip()
        try:
            if provider_name == "ollama":
                raw = raw.rstrip("/")
                for suffix in ("/api/chat", "/api/tags", "/v1/chat/completions"):
                    if raw.endswith(suffix):
                        raw = raw[:-len(suffix)].rstrip("/")
                        break
            elif provider_name in {"llama_cpp", "vllm"}:
                raw = normalize_local_server_address(raw)
            elif not cfg.get("chat_endpoint"):
                raw = legacy_chat_endpoint(raw)
            parsed = urlsplit(raw)
            # Userinfo is never part of an identity or persisted schema key.
            host = parsed.hostname or ""
            if ":" in host:
                host = "[" + host + "]"
            authority = host + (f":{parsed.port}" if parsed.port else "")
            sensitive = {"key", "api_key", "apikey", "token", "access_token", "authorization", "password", "secret"}
            # Preserve the literal non-credential query: servers may route
            # differently for flags, blank values or encoded delimiters.
            query = "&".join(part for part in parsed.query.split("&")
                             if unquote_plus(part.partition("=")[0]).lower() not in sensitive)
            path = parsed.path.rstrip("/") if provider_name in {"llama_cpp", "vllm"} else parsed.path
            identity = urlunsplit((parsed.scheme.lower(), authority, path, query, ""))
            # Keep routing identity without persisting endpoint or credentials.
            return hashlib.sha256(identity.encode("utf-8")).hexdigest()
        except ValueError:
            return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def schema_model_state(self, provider_name, provider_cfg, model):
        identity = self._schema_endpoint_identity(provider_name, provider_cfg)
        key = hashlib.sha256((str(provider_name) + "\0" + identity + "\0" + str(model)).encode()).hexdigest()
        with _CONFIG_LOCK:
            raw = self._read_raw()
            if raw is None: raise ValueError("Configuration file disappeared")
            text = raw.get("text")
            if not isinstance(text, dict): raise ValueError("Invalid Text configuration")
            states = text.get("schema_models", {})
            if not isinstance(states, dict): raise ValueError("Invalid Schema configuration")
            value = states.get(key, {})
            if not isinstance(value, dict): raise ValueError("Invalid Schema model state")
            if any(name in value and type(value[name]) is not bool for name in ("enabled", "verified")):
                raise ValueError("Invalid Schema model state")
            return dict(value) if value else {"enabled": False, "verified": False}, key

    def set_schema_model_state(self, provider_name, provider_cfg, model, *, enabled, verified):
        identity = self._schema_endpoint_identity(provider_name, provider_cfg)
        key = hashlib.sha256((str(provider_name) + "\0" + identity + "\0" + str(model)).encode()).hexdigest()
        def update(raw):
            text = raw.setdefault("text", {})
            states = text.setdefault("schema_models", {})
            states[key] = {"provider": str(provider_name), "endpoint": identity,
                           "model": str(model), "enabled": bool(enabled), "verified": bool(verified)}
            text["schema_generation"] = int(text.get("schema_generation", 0)) + 1
        self._replace_raw(update)
        return key

    def schema_generation(self):
        with _CONFIG_LOCK:
            raw = self._read_raw()
            if raw is None: raise ValueError("Configuration file disappeared")
            text = raw.get("text")
            if not isinstance(text, dict): raise ValueError("Invalid Text configuration")
            generation = text.get("schema_generation", 0)
            if type(generation) is not int or generation < 0: raise ValueError("Invalid Schema generation")
            return generation

    def confirm_schema_model_state(self, provider_name, provider_cfg, model, expected_identity, expected_generation):
        """Atomically enable only if the tested endpoint is still current."""
        if self._schema_endpoint_identity(provider_name, provider_cfg) != expected_identity:
            raise RuntimeError("Schema capability check is stale")
        def update(raw):
            text = raw.setdefault("text", {})
            if int(text.get("schema_generation", 0)) != expected_generation:
                raise RuntimeError("Schema capability check is stale")
            current = self._raw_provider_entry(raw, "text", provider_name) or {}
            if is_custom_endpoint_provider(provider_name) and not current:
                raise RuntimeError("Schema capability check is stale")
            if self._schema_endpoint_identity(provider_name, current) != expected_identity:
                raise RuntimeError("Schema capability check is stale")
            key = hashlib.sha256((str(provider_name) + "\0" + expected_identity + "\0" + str(model)).encode()).hexdigest()
            text.setdefault("schema_models", {})[key] = {"provider": str(provider_name), "endpoint": expected_identity,
                "model": str(model), "enabled": True, "verified": True}
            text["schema_generation"] = int(text.get("schema_generation", 0)) + 1
        self._replace_raw(update)

    @staticmethod
    def read_debug_logging() -> bool:
        try:
            with _CONFIG_LOCK:
                raw = ConfigManager._read_raw()
                if not isinstance(raw, dict) or not isinstance(raw.get("text", {}), dict):
                    raise ValueError("Invalid debug configuration")
                value = raw.get("text", {}).get("debug_logging", False)
                if type(value) is not bool:
                    raise ValueError("Invalid debug configuration")
                return value
        except Exception:
            try: print("[AINotePro] Debug configuration read failed; detailed logging is disabled.")
            except Exception: pass
            return False

    def set_debug_logging(self, enabled: bool) -> None:
        self._replace_raw(lambda raw: raw.setdefault("text", {}).__setitem__("debug_logging", bool(enabled)))

    def restore_provider_defaults(self, provider_name: str) -> None:
        """Restore only one built-in Text provider, keeping its API key."""
        if provider_name not in PROVIDER_PRESETS:
            raise ValueError("Unknown Text provider")

        def update(raw):
            text = raw.setdefault("text", {})
            current = text.setdefault(provider_name, {})
            previous_identity = self._schema_endpoint_identity(provider_name, current)
            api_key = current.get("api_key", "")
            defaults = default_provider_config(provider_name)
            if PROVIDER_PRESETS[provider_name][1] == "cloud":
                current.update(defaults)
            elif provider_name in {"llama_cpp", "vllm"}:
                # Keep the server chosen by the user; the request adapter derives
                # both /v1 routes from it.
                current["model"] = defaults["model"]
                current["temperature"] = defaults["temperature"]
            else:  # Ollama
                current["model"] = defaults["model"]
                current["temperature"] = defaults["temperature"]
            current["api_key"] = api_key
            if previous_identity != self._schema_endpoint_identity(provider_name, current):
                text["schema_generation"] = int(text.get("schema_generation", 0)) + 1
                for value in text.setdefault("schema_models", {}).values():
                    if isinstance(value, dict) and value.get("provider") == provider_name:
                        value["enabled"] = False
                        value["verified"] = False
            current.pop("reasoning_by_model", None)
            text["provider"] = provider_name

        self._replace_raw(update)

    def list_custom_endpoints(self, *, latest: bool = False) -> Dict[str, Dict[str, Any]]:
        """Return saved Custom Endpoints keyed by stable UUIDv4 ID."""
        if latest:
            with _CONFIG_LOCK:
                raw = self._read_raw()
            if raw is None:
                raise ValueError("Configuration file disappeared")
        else:
            raw = self._raw_config
        text = raw.get("text", {}) if isinstance(raw, dict) else {}
        endpoints = text.get("custom_endpoints", {}) if isinstance(text, dict) else {}
        if not isinstance(endpoints, dict):
            return {}
        return {
            str(eid): copy.deepcopy(entry)
            for eid, entry in endpoints.items()
            if isinstance(eid, str) and isinstance(entry, dict)
        }

    def get_custom_endpoint(self, endpoint_id: str, *, latest: bool = False) -> Optional[Dict[str, Any]]:
        """Return one saved Custom Endpoint by ID, or None if missing."""
        if not isinstance(endpoint_id, str) or not endpoint_id:
            return None
        return self.list_custom_endpoints(latest=latest).get(endpoint_id)

    def save_custom_endpoint(
        self,
        endpoint_data: Dict[str, Any],
        *,
        endpoint_id: Optional[str] = None,
        normalize_url: bool = True,
    ) -> tuple[str, Dict[str, Any]]:
        """Create or update a Custom Endpoint, enforcing NFC/case name uniqueness."""
        if endpoint_id is not None and (
            not isinstance(endpoint_id, str) or not CUSTOM_ENDPOINT_ID_RE.fullmatch(endpoint_id)
        ):
            raise ValueError("Invalid Custom Endpoint ID")
        target_id = endpoint_id or str(uuid.uuid4())
        saved_record: Dict[str, Any] = {}

        def update(raw):
            nonlocal saved_record
            text = raw.setdefault("text", {})
            endpoints = text.setdefault("custom_endpoints", {})
            if not isinstance(endpoints, dict):
                raise ValueError("Invalid Custom Endpoints configuration")
            if endpoint_id is not None:
                if endpoint_id not in endpoints or not isinstance(endpoints[endpoint_id], dict):
                    raise ValueError("Custom Endpoint no longer exists")
                existing = endpoints[endpoint_id]
            else:
                existing = {}

            candidate = copy.deepcopy(endpoint_data) if isinstance(endpoint_data, dict) else {}
            if existing:
                candidate.setdefault("temperature", existing.get("temperature", 0.5))
                if "reasoning_by_model" not in candidate:
                    candidate["reasoning_by_model"] = copy.deepcopy(
                        existing.get("reasoning_by_model", {})
                    )
            clean = validate_custom_endpoint_record(candidate, normalize_url=normalize_url)
            target_name_key = profile_name_key(clean["name"])
            for other_id, other_entry in endpoints.items():
                if other_id == target_id or not isinstance(other_entry, dict):
                    continue
                other_name = other_entry.get("name", "")
                if isinstance(other_name, str) and profile_name_key(other_name) == target_name_key:
                    raise ValueError("A Custom Endpoint with this name already exists")

            provider_key = custom_endpoint_provider_key(target_id)
            if existing:
                prev_identity = self._schema_endpoint_identity(provider_key, existing)
                new_identity = self._schema_endpoint_identity(provider_key, clean)
                if prev_identity != new_identity:
                    text["schema_generation"] = int(text.get("schema_generation", 0)) + 1
                    for value in text.setdefault("schema_models", {}).values():
                        if isinstance(value, dict) and value.get("provider") == provider_key:
                            value["enabled"] = False
                            value["verified"] = False

            endpoints[target_id] = copy.deepcopy(clean)
            saved_record = copy.deepcopy(clean)

        self._replace_raw(update)
        return target_id, saved_record

    def delete_custom_endpoint(self, endpoint_id: str) -> bool:
        """Delete one Custom Endpoint; reset active provider to openai if needed."""
        if not isinstance(endpoint_id, str) or not CUSTOM_ENDPOINT_ID_RE.fullmatch(endpoint_id):
            raise ValueError("Invalid Custom Endpoint ID")
        fell_back = False

        def update(raw):
            nonlocal fell_back
            text = raw.setdefault("text", {})
            endpoints = text.get("custom_endpoints")
            if not isinstance(endpoints, dict) or endpoint_id not in endpoints:
                raise ValueError("Custom Endpoint no longer exists")
            endpoints.pop(endpoint_id)
            provider_key = custom_endpoint_provider_key(endpoint_id)
            for value in text.setdefault("schema_models", {}).values():
                if isinstance(value, dict) and value.get("provider") == provider_key:
                    value["enabled"] = False
                    value["verified"] = False
            text["schema_generation"] = int(text.get("schema_generation", 0)) + 1
            if text.get("provider") == provider_key:
                text["provider"] = "openai"
                fell_back = True

        self._replace_raw(update)
        return fell_back

    def prompt_snapshot(self, mode):
        """Migrate the legacy mirror once, then return the authoritative mapping and CAS token."""
        key = {"easy": "prompts", "advanced": "advanced_prompts"}.get(mode)
        if key is None:
            raise ValueError("Invalid prompt mode")
        with _CONFIG_LOCK:
            raw = self._read_raw()
            if raw is None:
                raise ValueError("Configuration file disappeared")
            text = raw.setdefault("text", {})
            if not isinstance(text, dict):
                raise ValueError("Invalid Text configuration")
            changed = False
            if not text.get("prompt_migration_done", False):
                mirror = os.path.join(USER_FILES_DIR, "gen_text", "prompt.json")
                legacy = {}
                if os.path.exists(mirror):
                    with open(mirror, encoding="utf-8") as stream:
                        legacy = json.load(stream)
                    normalize_prompts(legacy, "easy")
                existing = normalize_prompts(text.get("prompts", {}), "easy")
                if text.pop("prompt_config_was_created", False):
                    # No user config existed when this file was created; the
                    # old mirror is the only historical prompt authority.
                    merged = existing
                    merged.update(legacy)
                else:
                    # An existing config wins name-by-name over its mirror.
                    merged = legacy
                    merged.update(existing)
                text["prompts"] = merged
                text["prompt_migration_done"] = True
                changed = True
            for name in ("prompts", "advanced_prompts"):
                if name not in text:
                    text[name] = {}
                    changed = True
            data = normalize_prompts(text[key], mode)
            if changed:
                self._atomic_write(raw)
            return copy.deepcopy(data), prompt_digest(data, mode)

    def replace_prompts(self, mode, prompts, expected_digest):
        key = {"easy": "prompts", "advanced": "advanced_prompts"}.get(mode)
        if key is None:
            raise ValueError("Invalid prompt mode")
        proposed = normalize_prompts(prompts, mode)
        def update(raw):
            text = raw.get("text")
            if not isinstance(text, dict) or key not in text or not text.get("prompt_migration_done"):
                raise ValueError("Prompt migration required")
            if prompt_digest(text[key], mode) != expected_digest:
                raise RuntimeError("Prompts changed in another window; reload before saving")
            text[key] = copy.deepcopy(proposed)
        self._replace_raw(update)
        return prompt_digest(proposed, mode)

    def library_snapshot(self):
        """Read both Prompt modes and saved Audio Profiles from one locked store."""
        with _CONFIG_LOCK:
            pre = self._read_raw()
            if pre is None:
                raise ValueError("Configuration file disappeared")
            validate_audio(copy.deepcopy(pre.get("audio")))
            self.prompt_snapshot("easy")
            self.prompt_snapshot("advanced")
            raw = self._read_raw()
            audio = raw["audio"]
            validate_audio(audio)
            text = raw["text"]
            return make_bundle(
                text["prompts"], text["advanced_prompts"],
                list(audio["profiles"].values()),
            )

    def merge_library(self, incoming):
        """Validate all domains, then commit all changes in one atomic JSON write.

        Existing local Audio Profile IDs and the selected last_profile_id remain
        stable. Imported profiles receive new UUIDs only if they are new entries.
        """
        incoming = parse_bundle(incoming)
        with _CONFIG_LOCK:
            pre = self._read_raw()
            if pre is None:
                raise ValueError("Configuration file disappeared")
            validate_audio(copy.deepcopy(pre.get("audio")))
            self.prompt_snapshot("easy")
            self.prompt_snapshot("advanced")
            raw = self._read_raw()
            audio = raw["audio"]
            validate_audio(audio)
            original = make_bundle(
                raw["text"]["prompts"], raw["text"]["advanced_prompts"],
                list(audio["profiles"].values()),
            )
            merged, stats = merge_bundles(original, incoming)
            if merged != original:
                updated_audio = copy.deepcopy(audio)
                known = {
                    profile_name_key(profile["name"])
                    for profile in updated_audio["profiles"].values()
                }
                for profile in merged["audio_profiles"]:
                    identity = profile_name_key(profile["name"])
                    if identity not in known:
                        updated_audio["profiles"][new_profile_id()] = copy.deepcopy(profile)
                        known.add(identity)
                validate_audio(updated_audio)

                def update(current):
                    current["text"]["prompts"] = copy.deepcopy(merged["prompts"]["easy"])
                    current["text"]["advanced_prompts"] = copy.deepcopy(merged["prompts"]["advanced"])
                    current["audio"] = copy.deepcopy(updated_audio)

                # _replace_raw writes the full config by os.replace and validates
                # Audio before disk mutation. There is no prompt-only commit path.
                self._replace_raw(update)
            return merged, stats

    def replace_library_snapshot(self, incoming):
        """Validate all domains, then atomically replace local Library with the snapshot."""
        snapshot = parse_bundle(incoming)
        easy = normalize_prompts(snapshot["prompts"]["easy"], "easy")
        advanced = normalize_prompts(snapshot["prompts"]["advanced"], "advanced")
        if not snapshot["audio_profiles"]:
            raise ValueError("AINotePro library snapshot must contain at least one Audio Profile")
        new_profiles = {
            new_profile_id(): copy.deepcopy(profile)
            for profile in snapshot["audio_profiles"]
        }
        updated_audio = {
            "schema_version": 2,
            "profiles": new_profiles,
            "last_profile_id": next(iter(new_profiles)),
            "migration": {"legacy_edge_v1_done": True},
        }
        validate_audio(updated_audio)

        with _CONFIG_LOCK:
            pre = self._read_raw()
            if pre is None:
                raise ValueError("Configuration file disappeared")
            validate_audio(copy.deepcopy(pre.get("audio")))
            self.prompt_snapshot("easy")
            self.prompt_snapshot("advanced")

            def update(current):
                text = current.setdefault("text", {})
                text["prompts"] = copy.deepcopy(easy)
                text["advanced_prompts"] = copy.deepcopy(advanced)
                current["audio"] = copy.deepcopy(updated_audio)

            self._replace_raw(update)
        return snapshot

    def add_public_recipe_prompt(
        self, mode: str, suggested_name: str, content: str
    ) -> PromptImportResult:
        """Atomically import one public recipe prompt into Easy or Advanced Text prompts.

        Reuses existing prompt validation and ``merge_mode()`` collision rules
        without creating a Library bundle or touching providers, API keys,
        Audio Profiles, UI settings, or GitHub sync settings.
        """
        if mode not in ("easy", "advanced"):
            raise ValueError("Public recipe import supports only 'easy' or 'advanced' modes")
        if (
            not isinstance(suggested_name, str)
            or not suggested_name.strip()
            or len(suggested_name) > 100
        ):
            raise ValueError("Prompt name must contain 1 to 100 non-whitespace characters")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Prompt content must be non-empty text")
        if mode == "advanced" and profile_name_key(suggested_name) == "default":
            raise ValueError("Advanced Default is generated dynamically and cannot be imported")

        key_name = "prompts" if mode == "easy" else "advanced_prompts"
        with _CONFIG_LOCK:
            current, _digest = self.prompt_snapshot(mode)
            merged, stats = merge_mode(
                current, {suggested_name: content}, mode, protect_default=True
            )
            merged = normalize_prompts(merged, mode)
            if stats["added"] == 0:
                proposed_key = profile_name_key(suggested_name)
                base = _base_name(suggested_name)
                matched_name = next(
                    (
                        name
                        for name, value in current.items()
                        if profile_name_key(name) == proposed_key and value == content
                    ),
                    None,
                )
                if matched_name is None:
                    matched_name = next(
                        (
                            name
                            for name, value in current.items()
                            if _same_numbered_family(name, base) and value == content
                        ),
                        suggested_name,
                    )
                return PromptImportResult(
                    mode=mode,
                    status="unchanged",
                    final_name=matched_name,
                    prompts=copy.deepcopy(current),
                    changed=False,
                )

            added_names = sorted(set(merged.keys()) - set(current.keys()))
            if len(added_names) != 1:
                raise RuntimeError("Unexpected prompt merge result")
            final_name = added_names[0]
            status = "renamed" if stats["renamed"] else "added"

            def update(raw):
                text = raw.setdefault("text", {})
                if not isinstance(text, dict) or not text.get("prompt_migration_done"):
                    raise ValueError("Prompt migration required")
                text[key_name] = copy.deepcopy(merged)

            self._replace_raw(update)
            return PromptImportResult(
                mode=mode,
                status=status,
                final_name=final_name,
                prompts=copy.deepcopy(merged),
                changed=True,
            )

    def github_prompt_settings(self):
        """Read non-secret GitHub settings. Tokens are deliberately never stored."""
        with _CONFIG_LOCK:
            raw = self._read_raw()
            saved = raw.get("text", {}).get("github_prompt_sync", {})
            if not isinstance(saved, dict):
                saved = {}
            return {"repository": str(saved.get("repository", "")),
                    "branch": str(saved.get("branch", "main")),
                    "path": str(saved.get("path", "ainotepro-library.json"))}

    def set_github_prompt_settings(self, settings):
        saved = validate_settings(settings)
        self._replace_raw(
            lambda raw: raw.setdefault("text", {}).__setitem__(
                "github_prompt_sync", dict(saved)
            )
        )

    def restore_github_prompt_settings(self, previous):
        """Compensate a partially committed GitHub settings change.

        An empty repository represents the original absence of a GitHub sync
        configuration; do not persist an invalid placeholder record.
        """
        if not isinstance(previous, dict):
            raise ValueError("Invalid previous GitHub settings")
        if previous.get("repository"):
            return self.set_github_prompt_settings(previous)

        def update(raw):
            text = raw.get("text", {})
            if isinstance(text, dict):
                text.pop("github_prompt_sync", None)

        return self._replace_raw(update)

    def update_text_fields(self, fields):
        """Write non-Prompt Text UI state without weakening Prompt CAS.

        Prompt mappings are authoritative CAS domains and may only be changed
        through ``replace_prompts()``.  Keeping them out of this convenience
        method prevents last-used/mode saves from accidentally becoming a
        whole-mapping overwrite path.
        """
        allowed = {"last_used_prompt", "advanced_last_used_prompt", "field_mode", "advanced_batch_size"}
        if not isinstance(fields, dict) or set(fields) - allowed:
            raise ValueError("Unsupported Text field update")
        if "advanced_batch_size" in fields:
            size = fields["advanced_batch_size"]
            if type(size) is not int or not 1 <= size <= 99:
                raise ValueError("Advanced Batch Size must be an integer from 1 to 99")
        def update(raw):
            text = raw.setdefault("text", {})
            for key, value in fields.items():
                text[key] = copy.deepcopy(value)
        self._replace_raw(update)

    def save_all(self, data):
        """Legacy API: apply changed leaf values only, never a stale whole Text snapshot.

        Compare against this manager's last-read baseline. If a different window
        changed the same leaf, refuse the conflicting update instead of losing it.
        Audio remains exclusively owned by replace_audio().
        """
        if not isinstance(data, dict):
            raise ValueError("Expected configuration mapping")
        proposed = copy.deepcopy(data)
        _prune_removed_config_keys(proposed)
        baseline = copy.deepcopy(self._baseline)
        missing = object()
        changes = []

        def collect(old, new, path=()):
            for key, value in new.items():
                if not path and key == "audio":
                    continue
                previous = old.get(key, missing) if isinstance(old, dict) else missing
                if isinstance(value, dict) and isinstance(previous, dict):
                    collect(previous, value, path + (key,))
                elif previous is missing or previous != value:
                    changes.append((path + (key,), copy.deepcopy(value),
                                    copy.deepcopy(previous) if previous is not missing else missing))

        collect(baseline, proposed)
        if any(path[:2] == ("text", "prompts") or
               path[:2] == ("text", "advanced_prompts") for path, _value, _old in changes):
            raise ValueError("Prompt mappings must be changed with replace_prompts()")
        if not changes:
            return

        def update(raw):
            current_with_defaults = _deep_merge_dicts(_get_default_config(), copy.deepcopy(raw))
            for path, value, old_value in changes:
                old_parent = current_with_defaults
                for key in path[:-1]:
                    old_parent = old_parent.get(key, {}) if isinstance(old_parent, dict) else {}
                now = old_parent.get(path[-1], missing) if isinstance(old_parent, dict) else missing
                if now != old_value and now != value:
                    raise RuntimeError("Concurrent settings change: " + ".".join(path))
                parent = raw
                for key in path[:-1]:
                    parent = parent.setdefault(key, {})
                    if not isinstance(parent, dict):
                        raise ValueError("Invalid configuration structure")
                parent[path[-1]] = value
        self._replace_raw(update)

    def _save_config(self):
        self.save_all(self.config)

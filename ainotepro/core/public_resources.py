"""Pure public resource catalogue contract, validation, and prompt extraction.

Mirrors the fixed public contract ``ernestyu/ainotepro-recipes@dbaa469bacff0eee88e8c2c2ac40320a0f5bb5ac``
without importing Qt, HTTP clients, Anki, or configuration writers.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from typing import Any, Optional, Tuple, Union
from urllib.parse import urlsplit

CATALOG_FORMAT = "AINotePro.resources"
CATALOG_SCHEMA_VERSION = 1
CACHE_FORMAT = 1

MAX_CATALOG_BYTES = 1_048_576  # 1 MiB
MAX_RESOURCES = 250
MAX_FIELDS = 20
MAX_PREVIEWS = 2
MAX_RELATED_RECIPES = 20

MAX_PROMPT_BYTES = 524_288
MAX_PREVIEW_BYTES = 2_097_152
MAX_PACKAGE_BYTES = 536_870_912  # 512 MiB

CATEGORIES: Tuple[str, ...] = (
    "language-learning",
    "secondary-school",
    "university-courses",
)
CATEGORY_RANK = {category: idx for idx, category in enumerate(CATEGORIES)}
CATEGORY_LABELS = {
    "en": {
        "language-learning": "Language Learning",
        "secondary-school": "Secondary School",
        "university-courses": "University Courses",
    },
    "zh": {
        "language-learning": "语言学习",
        "secondary-school": "中学课程",
        "university-courses": "大学课程",
    },
}

LOCALES: Tuple[str, ...] = ("en", "zh")
RECIPE_MODES: Tuple[str, ...] = ("easy", "advanced", "audio", "mixed")
IMPORTABLE_RECIPE_MODES: Tuple[str, ...] = ("easy", "advanced")
PREVIEW_SLOTS: Tuple[str, ...] = ("front", "back")
PREVIEW_MIMES: Tuple[str, ...] = ("image/png", "image/jpeg", "image/webp")
MIN_SUPPORTED_ANKI_VERSION = "23.10"

ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
COMMIT_SHA_RE = re.compile(r"^[a-f0-9]{40}$")
REPO_PATH_RE = re.compile(
    r"^(?!/)(?!.*//)(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*\\)[A-Za-z0-9][A-Za-z0-9._/-]{0,255}$"
)
MIN_ANKI_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+(?:\.[0-9]+)?$")
USE_CASE_URL_RE = re.compile(
    r"^https://ainotepro\.org/[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]{0,2000}$"
)

_ROOT_KEYS = frozenset({"format", "schema_version", "resources"})
_FIELD_REQUIRED_KEYS = frozenset({"name"})
_FIELD_ALLOWED_KEYS = frozenset({"name", "en", "zh"})
_PROMPT_ASSET_KEYS = frozenset({"path", "bytes", "sha256"})
_PACKAGE_ASSET_KEYS = frozenset({"path", "bytes", "sha256"})
_PREVIEW_KEYS = frozenset({"slot", "path", "bytes", "sha256", "mime"})
_RECIPE_LOCALE_KEYS = frozenset({"title", "summary", "prompt"})
_RECIPE_KEYS = frozenset(
    {
        "id",
        "kind",
        "status",
        "category",
        "order",
        "mode",
        "inputs",
        "outputs",
        "en",
        "zh",
    }
)
_DECK_LOCALE_KEYS = frozenset({"title", "summary", "description"})
_DECK_REQUIRED_KEYS = frozenset(
    {
        "id",
        "kind",
        "status",
        "category",
        "order",
        "min_anki_version",
        "en",
        "zh",
        "package",
        "previews",
        "related_recipe_ids",
    }
)
_DECK_ALLOWED_KEYS = _DECK_REQUIRED_KEYS | frozenset(
    {"use_case_url", "note_count", "card_count"}
)
_CACHE_KEYS = frozenset({"cache_format", "source_commit", "refreshed_at", "catalog"})


class PublicResourceError(ValueError):
    """Base error for invalid public resource data or assets."""


class CatalogValidationError(PublicResourceError):
    """Raised when root resources.json or cache record violates the fixed contract."""


class AssetValidationError(PublicResourceError):
    """Raised when an asset path, byte size, or SHA-256 fails verification."""


class PromptValidationError(AssetValidationError):
    """Raised when a recipe prompt fails UTF-8 or single-fence validation."""


@dataclass(frozen=True)
class AssetSpec:
    path: str
    bytes: int
    sha256: str


@dataclass(frozen=True)
class PreviewSpec:
    slot: str
    path: str
    bytes: int
    sha256: str
    mime: str


@dataclass(frozen=True)
class FieldSpec:
    name: str
    en: Optional[str] = None
    zh: Optional[str] = None

    def label_for(self, locale: str) -> str:
        localized = self.zh if locale == "zh" else self.en
        if localized:
            return f"{self.name} ({localized})"
        return self.name


@dataclass(frozen=True)
class RecipeLocale:
    title: str
    summary: str
    prompt: AssetSpec


@dataclass(frozen=True)
class DeckLocale:
    title: str
    summary: str
    description: str


@dataclass(frozen=True)
class RecipeEntry:
    id: str
    kind: str
    status: str
    category: str
    order: int
    mode: str
    inputs: Tuple[FieldSpec, ...]
    outputs: Tuple[FieldSpec, ...]
    en: RecipeLocale
    zh: RecipeLocale

    def locale_data(self, locale: str) -> RecipeLocale:
        if locale == "zh":
            return self.zh
        if locale == "en":
            return self.en
        raise ValueError(f"Unsupported locale: {locale!r}")


@dataclass(frozen=True)
class DemoDeckEntry:
    id: str
    kind: str
    status: str
    category: str
    order: int
    min_anki_version: str
    en: DeckLocale
    zh: DeckLocale
    package: AssetSpec
    previews: Tuple[PreviewSpec, ...]
    related_recipe_ids: Tuple[str, ...]
    use_case_url: Optional[str] = None
    note_count: Optional[int] = None
    card_count: Optional[int] = None

    def locale_data(self, locale: str) -> DeckLocale:
        if locale == "zh":
            return self.zh
        if locale == "en":
            return self.en
        raise ValueError(f"Unsupported locale: {locale!r}")


ResourceEntry = Union[RecipeEntry, DemoDeckEntry]


@dataclass(frozen=True)
class ResourceCatalog:
    format: str
    schema_version: int
    resources: Tuple[ResourceEntry, ...]


@dataclass(frozen=True)
class CatalogSnapshot:
    cache_format: int
    source_commit: str
    refreshed_at: str
    catalog: ResourceCatalog
    raw_catalog: dict


def _reject_json_constant(constant: str) -> Any:
    raise CatalogValidationError(f"Invalid JSON numeric constant: {constant}")


def _require_strict_int(
    value: Any, label: str, *, minimum: Optional[int] = None, maximum: Optional[int] = None
) -> int:
    if type(value) is not int:
        raise CatalogValidationError(f"{label} must be an integer")
    if minimum is not None and value < minimum:
        raise CatalogValidationError(f"{label} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise CatalogValidationError(f"{label} must be <= {maximum}")
    return value


def _require_exact_keys(
    obj: Any,
    label: str,
    required: frozenset[str],
    allowed: Optional[frozenset[str]] = None,
) -> dict:
    if not isinstance(obj, dict):
        raise CatalogValidationError(f"{label} must be a JSON object")
    keys = set(obj.keys())
    allowed_keys = allowed if allowed is not None else required
    missing = required - keys
    if missing:
        raise CatalogValidationError(f"{label} missing required fields: {sorted(missing)}")
    extra = keys - allowed_keys
    if extra:
        raise CatalogValidationError(f"{label} contains unknown fields: {sorted(extra)}")
    return obj


def validate_commit_sha(commit_sha: Any, label: str = "source_commit") -> str:
    if not isinstance(commit_sha, str) or not COMMIT_SHA_RE.fullmatch(commit_sha):
        raise CatalogValidationError(f"{label} must be a 40-character lowercase hex SHA")
    return commit_sha


def validate_id(value: Any, label: str = "id") -> str:
    if not isinstance(value, str) or not (1 <= len(value) <= 80) or not ID_RE.fullmatch(value):
        raise CatalogValidationError(f"{label} must be a lowercase kebab-case identifier (1-80 chars)")
    return value


def validate_sha256(value: Any, label: str = "sha256") -> str:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise AssetValidationError(f"{label} must be a 64-character lowercase hex digest")
    return value


def validate_repo_path(
    value: Any, label: str = "path", *, required_prefix: Optional[str] = None
) -> str:
    if not isinstance(value, str) or not REPO_PATH_RE.fullmatch(value) or value.endswith("/"):
        raise AssetValidationError(f"{label} must be a normalized repository-relative POSIX path")
    if "://" in value or value.startswith("."):
        raise AssetValidationError(f"{label} is not a safe repository-relative path")
    segments = value.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        raise AssetValidationError(f"{label} contains invalid path segments")
    if required_prefix and not value.startswith(required_prefix):
        raise AssetValidationError(f"{label} must start with {required_prefix!r}")
    return value


def validate_display_text(
    value: Any, label: str, *, max_length: int, allow_multiline: bool = False
) -> str:
    if not isinstance(value, str):
        raise CatalogValidationError(f"{label} must be a string")
    if not (1 <= len(value) <= max_length):
        raise CatalogValidationError(f"{label} length must be 1..{max_length} characters")
    if value != value.strip() or not any(not ch.isspace() for ch in value):
        raise CatalogValidationError(f"{label} must not be blank or have leading/trailing whitespace")
    allowed_ctrl = ("\n", "\t") if allow_multiline else ()
    for ch in value:
        code = ord(ch)
        if (code < 32 or code == 127) and ch not in allowed_ctrl:
            raise CatalogValidationError(f"{label} contains unsupported control characters")
    return value


def validate_use_case_url(value: Any, label: str = "use_case_url") -> str:
    if not isinstance(value, str) or len(value) > 2048 or not USE_CASE_URL_RE.fullmatch(value):
        raise CatalogValidationError(f"{label} must be a valid https://ainotepro.org/ URL")
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "ainotepro.org"
        or parsed.username is not None
        or parsed.password is not None
        or parsed.port is not None
    ):
        raise CatalogValidationError(f"{label} must use the exact https://ainotepro.org/ origin")
    return value


def validate_utc_rfc3339(value: Any, label: str = "refreshed_at") -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise CatalogValidationError(f"{label} must be a UTC RFC 3339 timestamp")
    if not (value.endswith("Z") or value.endswith("+00:00")):
        raise CatalogValidationError(f"{label} must be in UTC")
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise CatalogValidationError(f"{label} is not a valid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(None):
        raise CatalogValidationError(f"{label} must be UTC")
    return value


def _parse_asset(
    raw: Any, label: str, *, required_prefix: str, max_bytes: int
) -> AssetSpec:
    obj = _require_exact_keys(raw, label, _PROMPT_ASSET_KEYS)
    path = validate_repo_path(obj["path"], f"{label}.path", required_prefix=required_prefix)
    size = _require_strict_int(obj["bytes"], f"{label}.bytes", minimum=1, maximum=max_bytes)
    sha = validate_sha256(obj["sha256"], f"{label}.sha256")
    return AssetSpec(path=path, bytes=size, sha256=sha)


def _parse_preview(raw: Any, label: str) -> PreviewSpec:
    obj = _require_exact_keys(raw, label, _PREVIEW_KEYS)
    slot = obj["slot"]
    if slot not in PREVIEW_SLOTS:
        raise CatalogValidationError(f"{label}.slot must be 'front' or 'back'")
    path = validate_repo_path(obj["path"], f"{label}.path", required_prefix="decks/")
    size = _require_strict_int(obj["bytes"], f"{label}.bytes", minimum=1, maximum=MAX_PREVIEW_BYTES)
    sha = validate_sha256(obj["sha256"], f"{label}.sha256")
    mime = obj["mime"]
    if mime not in PREVIEW_MIMES:
        raise CatalogValidationError(f"{label}.mime is unsupported")
    return PreviewSpec(slot=slot, path=path, bytes=size, sha256=sha, mime=mime)


def _parse_field(raw: Any, label: str) -> FieldSpec:
    obj = _require_exact_keys(raw, label, _FIELD_REQUIRED_KEYS, _FIELD_ALLOWED_KEYS)
    name = validate_display_text(obj["name"], f"{label}.name", max_length=100, allow_multiline=False)
    en = (
        validate_display_text(obj["en"], f"{label}.en", max_length=300, allow_multiline=True)
        if "en" in obj
        else None
    )
    zh = (
        validate_display_text(obj["zh"], f"{label}.zh", max_length=300, allow_multiline=True)
        if "zh" in obj
        else None
    )
    return FieldSpec(name=name, en=en, zh=zh)


def _parse_field_list(raw: Any, label: str) -> Tuple[FieldSpec, ...]:
    if not isinstance(raw, list) or len(raw) > MAX_FIELDS:
        raise CatalogValidationError(f"{label} must be a list of at most {MAX_FIELDS} fields")
    return tuple(_parse_field(item, f"{label}[{idx}]") for idx, item in enumerate(raw))


def _parse_recipe_locale(raw: Any, label: str) -> RecipeLocale:
    obj = _require_exact_keys(raw, label, _RECIPE_LOCALE_KEYS)
    title = validate_display_text(obj["title"], f"{label}.title", max_length=160, allow_multiline=False)
    summary = validate_display_text(obj["summary"], f"{label}.summary", max_length=500, allow_multiline=True)
    prompt = _parse_asset(
        obj["prompt"], f"{label}.prompt", required_prefix="recipes/", max_bytes=MAX_PROMPT_BYTES
    )
    return RecipeLocale(title=title, summary=summary, prompt=prompt)


def _parse_deck_locale(raw: Any, label: str) -> DeckLocale:
    obj = _require_exact_keys(raw, label, _DECK_LOCALE_KEYS)
    title = validate_display_text(obj["title"], f"{label}.title", max_length=160, allow_multiline=False)
    summary = validate_display_text(obj["summary"], f"{label}.summary", max_length=500, allow_multiline=True)
    description = validate_display_text(
        obj["description"], f"{label}.description", max_length=4000, allow_multiline=True
    )
    return DeckLocale(title=title, summary=summary, description=description)


def _parse_recipe(raw: dict, label: str) -> RecipeEntry:
    obj = _require_exact_keys(raw, label, _RECIPE_KEYS)
    entry_id = validate_id(obj["id"], f"{label}.id")
    if obj["kind"] != "recipe":
        raise CatalogValidationError(f"{label}.kind must be 'recipe'")
    if obj["status"] != "published":
        raise CatalogValidationError(f"{label}.status must be 'published'")
    category = obj["category"]
    if category not in CATEGORY_RANK:
        raise CatalogValidationError(f"{label}.category is unsupported: {category!r}")
    order = _require_strict_int(obj["order"], f"{label}.order", minimum=0, maximum=1_000_000)
    mode = obj["mode"]
    if mode not in RECIPE_MODES:
        raise CatalogValidationError(f"{label}.mode is unsupported: {mode!r}")
    inputs = _parse_field_list(obj["inputs"], f"{label}.inputs")
    outputs = _parse_field_list(obj["outputs"], f"{label}.outputs")
    en = _parse_recipe_locale(obj["en"], f"{label}.en")
    zh = _parse_recipe_locale(obj["zh"], f"{label}.zh")
    return RecipeEntry(
        id=entry_id,
        kind="recipe",
        status="published",
        category=category,
        order=order,
        mode=mode,
        inputs=inputs,
        outputs=outputs,
        en=en,
        zh=zh,
    )


def _parse_demo_deck(raw: dict, label: str) -> DemoDeckEntry:
    obj = _require_exact_keys(raw, label, _DECK_REQUIRED_KEYS, _DECK_ALLOWED_KEYS)
    entry_id = validate_id(obj["id"], f"{label}.id")
    if obj["kind"] != "demo-deck":
        raise CatalogValidationError(f"{label}.kind must be 'demo-deck'")
    if obj["status"] != "published":
        raise CatalogValidationError(f"{label}.status must be 'published'")
    category = obj["category"]
    if category not in CATEGORY_RANK:
        raise CatalogValidationError(f"{label}.category is unsupported: {category!r}")
    order = _require_strict_int(obj["order"], f"{label}.order", minimum=0, maximum=1_000_000)
    min_anki = obj["min_anki_version"]
    if (
        not isinstance(min_anki, str)
        or len(min_anki) > 32
        or not MIN_ANKI_VERSION_RE.fullmatch(min_anki)
    ):
        raise CatalogValidationError(f"{label}.min_anki_version is invalid")
    en = _parse_deck_locale(obj["en"], f"{label}.en")
    zh = _parse_deck_locale(obj["zh"], f"{label}.zh")
    package = _parse_asset(
        obj["package"], f"{label}.package", required_prefix="decks/", max_bytes=MAX_PACKAGE_BYTES
    )

    raw_previews = obj["previews"]
    if not isinstance(raw_previews, list) or len(raw_previews) > MAX_PREVIEWS:
        raise CatalogValidationError(f"{label}.previews must be a list of at most {MAX_PREVIEWS} items")
    previews = tuple(_parse_preview(item, f"{label}.previews[{idx}]") for idx, item in enumerate(raw_previews))
    seen_slots = set()
    for preview in previews:
        if preview.slot in seen_slots:
            raise CatalogValidationError(f"{label}.previews contains duplicate slot {preview.slot!r}")
        seen_slots.add(preview.slot)

    raw_related = obj["related_recipe_ids"]
    if not isinstance(raw_related, list) or len(raw_related) > MAX_RELATED_RECIPES:
        raise CatalogValidationError(
            f"{label}.related_recipe_ids must be a list of at most {MAX_RELATED_RECIPES} items"
        )
    related_ids = []
    seen_related = set()
    for idx, rel_id in enumerate(raw_related):
        valid_rel = validate_id(rel_id, f"{label}.related_recipe_ids[{idx}]")
        if valid_rel in seen_related:
            raise CatalogValidationError(f"{label}.related_recipe_ids contains duplicate ID {valid_rel!r}")
        seen_related.add(valid_rel)
        related_ids.append(valid_rel)

    use_case_url = (
        validate_use_case_url(obj["use_case_url"], f"{label}.use_case_url")
        if "use_case_url" in obj
        else None
    )
    note_count = (
        _require_strict_int(obj["note_count"], f"{label}.note_count", minimum=0, maximum=10_000_000)
        if "note_count" in obj
        else None
    )
    card_count = (
        _require_strict_int(obj["card_count"], f"{label}.card_count", minimum=0, maximum=10_000_000)
        if "card_count" in obj
        else None
    )

    return DemoDeckEntry(
        id=entry_id,
        kind="demo-deck",
        status="published",
        category=category,
        order=order,
        min_anki_version=min_anki,
        en=en,
        zh=zh,
        package=package,
        previews=previews,
        related_recipe_ids=tuple(related_ids),
        use_case_url=use_case_url,
        note_count=note_count,
        card_count=card_count,
    )


def resource_sort_key(entry: ResourceEntry) -> Tuple[int, int, str]:
    """Canonical v1 catalogue sort key: category order, numeric order, ASCII id."""
    return (CATEGORY_RANK[entry.category], entry.order, entry.id)


def sort_resources(entries: Tuple[ResourceEntry, ...] | list[ResourceEntry]) -> Tuple[ResourceEntry, ...]:
    return tuple(sorted(entries, key=resource_sort_key))


def parse_catalog(raw: Any) -> ResourceCatalog:
    """Validate a decoded resources.json object strictly against the v1 contract."""
    obj = _require_exact_keys(raw, "catalog", _ROOT_KEYS)
    if obj["format"] != CATALOG_FORMAT:
        raise CatalogValidationError(f"Unsupported catalogue format: {obj['format']!r}")
    schema_version = _require_strict_int(obj["schema_version"], "catalog.schema_version")
    if schema_version != CATALOG_SCHEMA_VERSION:
        raise CatalogValidationError(f"Unsupported catalogue schema_version: {schema_version!r}")
    raw_resources = obj["resources"]
    if not isinstance(raw_resources, list) or len(raw_resources) > MAX_RESOURCES:
        raise CatalogValidationError(
            f"catalog.resources must be an array of at most {MAX_RESOURCES} entries"
        )

    entries: list[ResourceEntry] = []
    seen_ids: set[str] = set()
    recipe_ids: set[str] = set()

    for idx, item in enumerate(raw_resources):
        label = f"catalog.resources[{idx}]"
        if not isinstance(item, dict):
            raise CatalogValidationError(f"{label} must be a JSON object")
        kind = item.get("kind")
        if kind == "recipe":
            entry: ResourceEntry = _parse_recipe(item, label)
            recipe_ids.add(entry.id)
        elif kind == "demo-deck":
            entry = _parse_demo_deck(item, label)
        else:
            raise CatalogValidationError(f"{label}.kind is unsupported: {kind!r}")
        if entry.id in seen_ids:
            raise CatalogValidationError(f"Duplicate resource id across catalogue: {entry.id!r}")
        seen_ids.add(entry.id)
        entries.append(entry)

    for entry in entries:
        if isinstance(entry, DemoDeckEntry):
            for rel_id in entry.related_recipe_ids:
                if rel_id not in recipe_ids:
                    raise CatalogValidationError(
                        f"Demo deck {entry.id!r} references unknown or non-recipe id {rel_id!r}"
                    )

    return ResourceCatalog(
        format=CATALOG_FORMAT,
        schema_version=CATALOG_SCHEMA_VERSION,
        resources=sort_resources(entries),
    )


def parse_catalog_bytes(raw_bytes: bytes) -> Tuple[ResourceCatalog, dict]:
    """Decode and validate raw UTF-8 JSON bytes for root resources.json."""
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise CatalogValidationError("Catalogue payload must be bytes")
    if len(raw_bytes) > MAX_CATALOG_BYTES:
        raise CatalogValidationError(f"Catalogue exceeds {MAX_CATALOG_BYTES} byte limit")
    try:
        text = bytes(raw_bytes).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CatalogValidationError("Catalogue is not valid UTF-8") from exc
    try:
        raw_obj = json.loads(text, parse_constant=_reject_json_constant)
    except CatalogValidationError:
        raise
    except (ValueError, RecursionError) as exc:
        raise CatalogValidationError("Catalogue is not valid JSON") from exc
    catalog = parse_catalog(raw_obj)
    return catalog, copy.deepcopy(raw_obj)


def filter_resources(
    catalog: ResourceCatalog,
    *,
    kind: Optional[str] = None,
    category: Optional[str] = None,
) -> Tuple[ResourceEntry, ...]:
    """Filter catalogue entries while preserving exact canonical sort order."""
    if kind is not None and kind not in ("recipe", "demo-deck"):
        raise ValueError(f"Unsupported kind filter: {kind!r}")
    if category is not None and category not in CATEGORY_RANK:
        raise ValueError(f"Unsupported category filter: {category!r}")
    return tuple(
        entry
        for entry in catalog.resources
        if (kind is None or entry.kind == kind)
        and (category is None or entry.category == category)
    )


def verify_bytes_integrity(
    data: bytes,
    *,
    expected_bytes: int,
    expected_sha256: str,
    max_bytes: int,
    label: str = "asset",
) -> None:
    """Verify exact byte length, ceiling, and lower-case SHA-256 hex digest."""
    if len(data) > max_bytes:
        raise AssetValidationError(f"{label} exceeds maximum allowed size of {max_bytes} bytes")
    if len(data) != expected_bytes:
        raise AssetValidationError(
            f"{label} byte size mismatch (expected {expected_bytes}, got {len(data)})"
        )
    actual_sha = hashlib.sha256(data).hexdigest()
    if actual_sha != expected_sha256:
        raise AssetValidationError(f"{label} SHA-256 digest mismatch")


def extract_fenced_prompt(raw_bytes: bytes, *, asset: AssetSpec) -> str:
    """Verify prompt integrity, decode UTF-8, and extract the single nonempty fenced block."""
    verify_bytes_integrity(
        raw_bytes,
        expected_bytes=asset.bytes,
        expected_sha256=asset.sha256,
        max_bytes=MAX_PROMPT_BYTES,
        label="Recipe prompt",
    )
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PromptValidationError("Recipe prompt is not valid UTF-8") from exc
    normalized = text.replace("\r\n", "\n")
    if "\r" in normalized:
        raise PromptValidationError("Recipe prompt contains invalid carriage returns")
    if normalized.endswith("\n"):
        normalized = normalized[:-1]
    lines = normalized.split("\n")
    if len(lines) < 3 or lines[0] != "```" or lines[-1] != "```":
        raise PromptValidationError(
            "Recipe prompt must consist solely of one fenced block delimited by ``` lines"
        )
    inner_lines = lines[1:-1]
    if any(line == "```" for line in inner_lines):
        raise PromptValidationError("Recipe prompt must contain only a single fenced block")
    inner = "\n".join(inner_lines)
    if not inner.strip():
        raise PromptValidationError("Recipe prompt fenced block must not be empty")
    return inner


def parse_cache_record(raw_bytes: bytes) -> CatalogSnapshot:
    """Parse and validate a versioned local catalog-v1.json cache file."""
    if not isinstance(raw_bytes, (bytes, bytearray)):
        raise CatalogValidationError("Cache record must be bytes")
    if len(raw_bytes) > MAX_CATALOG_BYTES:
        raise CatalogValidationError(f"Cache file exceeds {MAX_CATALOG_BYTES} byte limit")
    try:
        text = bytes(raw_bytes).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CatalogValidationError("Cache file is not valid UTF-8") from exc
    try:
        obj = json.loads(text, parse_constant=_reject_json_constant)
    except CatalogValidationError:
        raise
    except (ValueError, RecursionError) as exc:
        raise CatalogValidationError("Cache file is not valid JSON") from exc

    record = _require_exact_keys(obj, "cache", _CACHE_KEYS)
    cache_format = _require_strict_int(record["cache_format"], "cache.cache_format")
    if cache_format != CACHE_FORMAT:
        raise CatalogValidationError(f"Unsupported cache_format: {cache_format!r}")
    source_commit = validate_commit_sha(record["source_commit"], "cache.source_commit")
    refreshed_at = validate_utc_rfc3339(record["refreshed_at"], "cache.refreshed_at")
    catalog = parse_catalog(record["catalog"])
    return CatalogSnapshot(
        cache_format=CACHE_FORMAT,
        source_commit=source_commit,
        refreshed_at=refreshed_at,
        catalog=catalog,
        raw_catalog=copy.deepcopy(record["catalog"]),
    )


def serialize_cache_record(snapshot: CatalogSnapshot) -> bytes:
    """Validate and serialize a CatalogSnapshot under the 1 MiB cache limit."""
    if snapshot.cache_format != CACHE_FORMAT:
        raise CatalogValidationError(f"Unsupported cache_format: {snapshot.cache_format!r}")
    commit_sha = validate_commit_sha(snapshot.source_commit, "snapshot.source_commit")
    refreshed_at = validate_utc_rfc3339(snapshot.refreshed_at, "snapshot.refreshed_at")
    parse_catalog(snapshot.raw_catalog)
    payload = {
        "cache_format": CACHE_FORMAT,
        "source_commit": commit_sha,
        "refreshed_at": refreshed_at,
        "catalog": snapshot.raw_catalog,
    }
    encoded = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        + b"\n"
    )
    if len(encoded) > MAX_CATALOG_BYTES:
        raise CatalogValidationError(
            f"Encoded cache record exceeds {MAX_CATALOG_BYTES} byte limit"
        )
    return encoded


def parse_anki_version(version: Any) -> Optional[Tuple[int, int, int]]:
    """Parse an Anki version string (e.g. '23.10', '24.06.3', '25.02rc1') into (major, minor, patch)."""
    if not isinstance(version, str):
        return None
    match = re.match(r"^\s*([0-9]+)\.([0-9]+)(?:\.([0-9]+))?", version)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3) or 0))


def is_anki_version_supported(
    current_version: Any, min_required: str = MIN_SUPPORTED_ANKI_VERSION
) -> bool:
    """Return True iff current_version meets both 23.10+ and the entry's min_anki_version."""
    current_tuple = parse_anki_version(current_version)
    floor_tuple = parse_anki_version(MIN_SUPPORTED_ANKI_VERSION)
    entry_tuple = parse_anki_version(min_required)
    if current_tuple is None or floor_tuple is None or entry_tuple is None:
        return False
    required_tuple = max(floor_tuple, entry_tuple)
    return current_tuple >= required_tuple


def format_byte_size(num_bytes: int) -> str:
    """Format an exact byte count alongside a concise human-readable unit."""
    if num_bytes < 1024:
        return f"{num_bytes:,} bytes"
    units = ("KB", "MB", "GB")
    value = float(num_bytes)
    unit = "B"
    for candidate in units:
        value /= 1024.0
        unit = candidate
        if value < 1024.0:
            break
    return f"{value:.1f} {unit} ({num_bytes:,} bytes)"

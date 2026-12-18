"""Tests for the fixed public resources contract, sorting, fences, and versions (R01, R09)."""
from __future__ import annotations

import copy
import hashlib
import json
import unittest

from ainotepro.core.public_resources import (
    AssetSpec,
    AssetValidationError,
    CACHE_FORMAT,
    CATALOG_FORMAT,
    CATALOG_SCHEMA_VERSION,
    CatalogSnapshot,
    CatalogValidationError,
    MAX_CATALOG_BYTES,
    MAX_PACKAGE_BYTES,
    MAX_PREVIEW_BYTES,
    MAX_PROMPT_BYTES,
    PromptValidationError,
    extract_fenced_prompt,
    filter_resources,
    format_byte_size,
    is_anki_version_supported,
    parse_anki_version,
    parse_cache_record,
    parse_catalog,
    parse_catalog_bytes,
    serialize_cache_record,
    validate_use_case_url,
)

SHA_A = "a" * 64
SHA_B = "b" * 64
COMMIT_A = "0123456789abcdef0123456789abcdef01234567"


def _recipe(
    entry_id="vocab-helper",
    *,
    category="language-learning",
    order=10,
    mode="easy",
):
    return {
        "id": entry_id,
        "kind": "recipe",
        "status": "published",
        "category": category,
        "order": order,
        "mode": mode,
        "inputs": [{"name": "Text", "en": "Source text", "zh": "原文"}],
        "outputs": [{"name": "Output"}],
        "en": {
            "title": f"Title {entry_id}",
            "summary": "English summary",
            "prompt": {
                "path": f"recipes/{category}/{entry_id}/en.md",
                "bytes": 120,
                "sha256": SHA_A,
            },
        },
        "zh": {
            "title": f"标题 {entry_id}",
            "summary": "中文摘要",
            "prompt": {
                "path": f"recipes/{category}/{entry_id}/zh.md",
                "bytes": 120,
                "sha256": SHA_B,
            },
        },
    }


def _deck(
    entry_id="active-english",
    *,
    category="language-learning",
    order=20,
    related=("vocab-helper",),
):
    return {
        "id": entry_id,
        "kind": "demo-deck",
        "status": "published",
        "category": category,
        "order": order,
        "min_anki_version": "23.10",
        "en": {
            "title": "Active English",
            "summary": "Demo deck summary",
            "description": "Line 1\nLine 2",
        },
        "zh": {
            "title": "主动英语",
            "summary": "示例牌组摘要",
            "description": "第一行\n第二行",
        },
        "package": {
            "path": f"decks/{category}/{entry_id}/deck.apkg",
            "bytes": 4096,
            "sha256": SHA_A,
        },
        "previews": [
            {
                "slot": "front",
                "path": f"decks/{category}/{entry_id}/front.webp",
                "bytes": 1024,
                "sha256": SHA_B,
                "mime": "image/webp",
            }
        ],
        "related_recipe_ids": list(related),
        "use_case_url": "https://ainotepro.org/cases/active-english",
        "note_count": 20,
        "card_count": 40,
    }


def _catalog(*entries):
    return {
        "format": CATALOG_FORMAT,
        "schema_version": CATALOG_SCHEMA_VERSION,
        "resources": list(entries),
    }


class PublicResourceContractTests(unittest.TestCase):
    def test_valid_catalog_with_all_modes_and_deck_parses_cleanly(self):
        raw = _catalog(
            _recipe("r-easy", mode="easy", order=1),
            _recipe("r-adv", mode="advanced", order=2),
            _recipe("r-audio", mode="audio", order=3),
            _recipe("r-mixed", mode="mixed", order=4),
            _deck("active-english", order=5, related=("r-easy", "r-adv")),
        )
        raw_bytes = json.dumps(raw).encode("utf-8")
        catalog, decoded = parse_catalog_bytes(raw_bytes)
        self.assertEqual(decoded, raw)
        self.assertEqual(len(catalog.resources), 5)

    def test_root_rejects_wrong_format_schema_extra_fields_and_oversize(self):
        for bad in (
            [],
            {"format": "other", "schema_version": 1, "resources": []},
            {"format": CATALOG_FORMAT, "schema_version": 2, "resources": []},
            {"format": CATALOG_FORMAT, "schema_version": True, "resources": []},
            {"format": CATALOG_FORMAT, "schema_version": 1},
            {"format": CATALOG_FORMAT, "schema_version": 1, "resources": [], "catalog_version": 1},
            {"format": CATALOG_FORMAT, "schema_version": 1, "resources": [], "extra": 1},
        ):
            with self.subTest(bad=bad), self.assertRaises(CatalogValidationError):
                parse_catalog(bad)

        too_many = _catalog(*[_recipe(f"r-{i}", order=i) for i in range(251)])
        with self.assertRaises(CatalogValidationError):
            parse_catalog(too_many)

        with self.assertRaises(CatalogValidationError):
            parse_catalog_bytes(b" " * (MAX_CATALOG_BYTES + 1))

        with self.assertRaises(CatalogValidationError):
            parse_catalog_bytes(b"\xff\xfe")

        with self.assertRaises(CatalogValidationError):
            parse_catalog_bytes(
                b'{"format":"AINotePro.resources","schema_version":1,"resources":NaN}'
            )

    def test_duplicate_ids_and_invalid_entry_fields_are_rejected(self):
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(_recipe("dup-id"), _deck("dup-id", related=())))

        for bad_id in ("", "Upper", "has_underscore", "-lead", "trail-", "a" * 81):
            with self.subTest(bad_id=bad_id), self.assertRaises(CatalogValidationError):
                parse_catalog(_catalog(_recipe(bad_id)))

        bad_kind = _recipe("r1")
        bad_kind["kind"] = "workflow"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(bad_kind))

        bad_status = _recipe("r1")
        bad_status["status"] = "draft"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(bad_status))

        bad_mode = _recipe("r1")
        bad_mode["mode"] = "custom"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(bad_mode))

        bad_cat = _recipe("r1")
        bad_cat["category"] = "hobbies"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(bad_cat))

        bad_order_bool = _recipe("r1")
        bad_order_bool["order"] = True
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(bad_order_bool))

        extra_entry_field = _recipe("r1")
        extra_entry_field["download_url"] = "https://evil.example/x"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(extra_entry_field))

    def test_bilingual_text_limits_whitespace_and_control_chars(self):
        missing_zh = _recipe("r1")
        del missing_zh["zh"]
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(missing_zh))

        for bad_title in ("", "   ", " leading", "trailing ", "a\nb", "a\x00b", "x" * 161):
            entry = _recipe("r1")
            entry["en"]["title"] = bad_title
            with self.subTest(bad_title=bad_title), self.assertRaises(CatalogValidationError):
                parse_catalog(_catalog(entry))

        bad_summary = _recipe("r1")
        bad_summary["zh"]["summary"] = "x" * 501
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(bad_summary))

        bad_ctrl_summary = _recipe("r1")
        bad_ctrl_summary["en"]["summary"] = "abc\x07def"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(bad_ctrl_summary))

        extra_locale_field = _recipe("r1")
        extra_locale_field["en"]["extra"] = "no"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(extra_locale_field))

    def test_paths_sizes_digests_previews_and_related_ids_strictly_validated(self):
        bad_paths = (
            "/recipes/a/b/en.md",
            "recipes//a/en.md",
            "recipes/../secret",
            "recipes/./en.md",
            "recipes\\a\\en.md",
            "https://example.com/recipes/en.md",
            "decks/a/en.md",  # wrong prefix for prompt
            "recipes/a/",
        )
        for bad_path in bad_paths:
            entry = _recipe("r1")
            entry["en"]["prompt"]["path"] = bad_path
            with self.subTest(bad_path=bad_path), self.assertRaises(AssetValidationError):
                parse_catalog(_catalog(entry))

        for bad_bytes in (0, -1, True, MAX_PROMPT_BYTES + 1):
            entry = _recipe("r1")
            entry["en"]["prompt"]["bytes"] = bad_bytes
            with self.subTest(bad_bytes=bad_bytes), self.assertRaises(CatalogValidationError):
                parse_catalog(_catalog(entry))

        for bad_sha in ("A" * 64, "a" * 63, "g" * 64):
            entry = _recipe("r1")
            entry["en"]["prompt"]["sha256"] = bad_sha
            with self.subTest(bad_sha=bad_sha), self.assertRaises(AssetValidationError):
                parse_catalog(_catalog(entry))

        # Deck package limits & path prefix
        deck_bad_prefix = _deck("d1", related=())
        deck_bad_prefix["package"]["path"] = "recipes/d1/deck.apkg"
        with self.assertRaises(AssetValidationError):
            parse_catalog(_catalog(deck_bad_prefix))

        deck_too_big = _deck("d1", related=())
        deck_too_big["package"]["bytes"] = MAX_PACKAGE_BYTES + 1
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(deck_too_big))

        # Preview limits, duplicate slot, mime
        deck_dup_slot = _deck("d1", related=())
        deck_dup_slot["previews"].append(copy.deepcopy(deck_dup_slot["previews"][0]))
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(deck_dup_slot))

        deck_bad_mime = _deck("d1", related=())
        deck_bad_mime["previews"][0]["mime"] = "image/svg+xml"
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(deck_bad_mime))

        deck_big_preview = _deck("d1", related=())
        deck_big_preview["previews"][0]["bytes"] = MAX_PREVIEW_BYTES + 1
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(deck_big_preview))

        # Unresolved related recipe ID & pointing at another deck
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(_deck("d1", related=("missing-recipe",))))
        with self.assertRaises(CatalogValidationError):
            parse_catalog(_catalog(_deck("d1", related=()), _deck("d2", related=("d1",))))

    def test_use_case_url_validation(self):
        self.assertEqual(
            validate_use_case_url("https://ainotepro.org/guide?a=1#top"),
            "https://ainotepro.org/guide?a=1#top",
        )
        for bad_url in (
            "http://ainotepro.org/guide",
            "https://evil.org/guide",
            "https://ainotepro.org.evil.org/guide",
            "https://user@ainotepro.org/guide",
            "https://ainotepro.org:8443/guide",
            "https://ainotepro.org/" + ("a" * 2040),
        ):
            deck = _deck("d1", related=())
            deck["use_case_url"] = bad_url
            with self.subTest(bad_url=bad_url), self.assertRaises(CatalogValidationError):
                parse_catalog(_catalog(deck))

    def test_canonical_sorting_and_filter_preservation(self):
        raw = _catalog(
            _recipe("z-uni", category="university-courses", order=1),
            _recipe("b-lang", category="language-learning", order=10),
            _recipe("a-lang", category="language-learning", order=10),
            _recipe("m-sec", category="secondary-school", order=5),
            _recipe("c-lang", category="language-learning", order=2),
        )
        catalog = parse_catalog(raw)
        self.assertEqual(
            [e.id for e in catalog.resources],
            ["c-lang", "a-lang", "b-lang", "m-sec", "z-uni"],
        )
        lang_only = filter_resources(
            catalog, kind="recipe", category="language-learning"
        )
        self.assertEqual([e.id for e in lang_only], ["c-lang", "a-lang", "b-lang"])

    def test_prompt_fence_rule_strict(self):
        def check(raw_bytes: bytes) -> str:
            asset = AssetSpec(
                path="recipes/language-learning/r1/en.md",
                bytes=len(raw_bytes),
                sha256=hashlib.sha256(raw_bytes).hexdigest(),
            )
            return extract_fenced_prompt(raw_bytes, asset=asset)

        self.assertEqual(check(b"```\nHello {Text}\nLine 2\n```\n"), "Hello {Text}\nLine 2")
        self.assertEqual(check(b"```\r\nHello\r\n```"), "Hello")

        for bad in (
            b"```markdown\nHello\n```\n",
            b"Intro\n```\nHello\n```\n",
            b"```\nHello\n```\nOutro\n",
            b"```\nHello\n```\n\n",
            b"\n```\nHello\n```\n",
            b"```\n   \n\t\n```\n",
            b"```\n```\n",
            b"```\nOne\n```\n```\nTwo\n```\n",
            b"```\nInner\n```\nMore\n```\n",
            b"```\nUnclosed\n",
            b"```\nBad\rCR\n```\n",
            b"```\n\xff\xfe\n```\n",
        ):
            with self.subTest(bad=bad), self.assertRaises(PromptValidationError):
                check(bad)

        valid_bytes = b"```\nHello\n```\n"
        with self.assertRaises(AssetValidationError):
            extract_fenced_prompt(
                valid_bytes,
                asset=AssetSpec(
                    path="recipes/language-learning/r1/en.md",
                    bytes=len(valid_bytes) + 1,
                    sha256=hashlib.sha256(valid_bytes).hexdigest(),
                ),
            )
        with self.assertRaises(AssetValidationError):
            extract_fenced_prompt(
                valid_bytes,
                asset=AssetSpec(
                    path="recipes/language-learning/r1/en.md",
                    bytes=len(valid_bytes),
                    sha256="0" * 64,
                ),
            )

    def test_cache_record_roundtrip_and_rejection(self):
        raw_cat = _catalog(_recipe("r1"))
        catalog = parse_catalog(raw_cat)
        snapshot = CatalogSnapshot(
            cache_format=CACHE_FORMAT,
            source_commit=COMMIT_A,
            refreshed_at="2026-12-18T09:00:00Z",
            catalog=catalog,
            raw_catalog=raw_cat,
        )
        encoded = serialize_cache_record(snapshot)
        parsed = parse_cache_record(encoded)
        self.assertEqual(parsed.source_commit, COMMIT_A)
        self.assertEqual(parsed.catalog.resources[0].id, "r1")

        # Reject invalid wrapper variants
        for mutator in (
            lambda d: d.update({"cache_format": 2}),
            lambda d: d.update({"extra": True}),
            lambda d: d.update({"source_commit": "main"}),
            lambda d: d.update({"refreshed_at": "2026-12-18T09:00:00+02:00"}),
        ):
            obj = json.loads(encoded.decode("utf-8"))
            mutator(obj)
            with self.assertRaises(CatalogValidationError):
                parse_cache_record(json.dumps(obj).encode("utf-8"))

    def test_anki_version_parsing_and_support_and_byte_formatting(self):
        self.assertEqual(parse_anki_version("23.10"), (23, 10, 0))
        self.assertEqual(parse_anki_version("24.06.3"), (24, 6, 3))
        self.assertEqual(parse_anki_version("25.02rc1"), (25, 2, 0))
        self.assertIsNone(parse_anki_version("unknown"))

        self.assertFalse(is_anki_version_supported("23.09", "23.10"))
        self.assertFalse(is_anki_version_supported("2.1.66", "23.10"))
        self.assertTrue(is_anki_version_supported("23.10", "23.10"))
        self.assertTrue(is_anki_version_supported("24.11", "23.10"))
        self.assertFalse(is_anki_version_supported("24.06", "24.11"))
        self.assertFalse(is_anki_version_supported("20.0", "20.0"))  # floor is 23.10
        self.assertTrue(is_anki_version_supported("23.10", "20.0"))
        self.assertIn("40,042,972 bytes", format_byte_size(40_042_972))


if __name__ == "__main__":
    unittest.main()

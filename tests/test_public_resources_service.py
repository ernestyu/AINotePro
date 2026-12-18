"""Tests for fixed-origin transport, local cache, and streaming validation (R02, R03, R05, R07)."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler

from ainotepro.core.public_resources import (
    AssetValidationError,
    CATALOG_FORMAT,
    CATALOG_SCHEMA_VERSION,
    CatalogValidationError,
    MAX_CATALOG_BYTES,
    MAX_PACKAGE_BYTES,
    PromptValidationError,
)
from ainotepro.services import public_resources as svc
from ainotepro.services.public_resources import (
    COMMIT_RESOLVE_URL,
    PublicResourceCancelledError,
    PublicResourceError,
    PublicResourceRedirectError,
    PublicResourceService,
    PublicResourceTimeoutError,
    PublicResourceTransportError,
    build_default_opener,
)

COMMIT_1 = "1111111111111111111111111111111111111111"
COMMIT_2 = "2222222222222222222222222222222222222222"


class FakeHTTPResponse:
    def __init__(
        self,
        body: bytes,
        *,
        status: int = 200,
        url: str,
        chunk_hook=None,
    ):
        self._stream = io.BytesIO(body)
        self.status = status
        self._url = url
        self._chunk_hook = chunk_hook
        self.closed = False

    def getcode(self):
        return self.status

    def geturl(self):
        return self._url

    def read(self, n=-1):
        if self._chunk_hook is not None:
            self._chunk_hook()
        return self._stream.read(n)

    def close(self):
        self.closed = True


class FakeOpener:
    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append(
            {
                "url": req.full_url,
                "method": req.get_method(),
                "headers": dict(req.header_items()),
                "timeout": timeout,
            }
        )
        return self.handler(req, timeout)


def _sample_assets():
    prompt_en = b"```\nTranslate {Text}\n```\n"
    prompt_zh = b"```\n\xe7\xbf\xbb\xe8\xaf\x91 {Text}\n```\n"
    preview_bytes = b"\x89PNG\r\n\x1a\npreview"
    package_bytes = b"PK\x03\x04synthetic-apkg-payload"
    raw_catalog = {
        "format": CATALOG_FORMAT,
        "schema_version": CATALOG_SCHEMA_VERSION,
        "resources": [
            {
                "id": "vocab-helper",
                "kind": "recipe",
                "status": "published",
                "category": "language-learning",
                "order": 1,
                "mode": "easy",
                "inputs": [{"name": "Text"}],
                "outputs": [{"name": "Out"}],
                "en": {
                    "title": "Vocab Helper",
                    "summary": "Explain vocabulary",
                    "prompt": {
                        "path": "recipes/language-learning/vocab-helper/en.md",
                        "bytes": len(prompt_en),
                        "sha256": hashlib.sha256(prompt_en).hexdigest(),
                    },
                },
                "zh": {
                    "title": "词汇助手",
                    "summary": "解释词汇",
                    "prompt": {
                        "path": "recipes/language-learning/vocab-helper/zh.md",
                        "bytes": len(prompt_zh),
                        "sha256": hashlib.sha256(prompt_zh).hexdigest(),
                    },
                },
            },
            {
                "id": "active-english",
                "kind": "demo-deck",
                "status": "published",
                "category": "language-learning",
                "order": 2,
                "min_anki_version": "23.10",
                "en": {
                    "title": "Active English",
                    "summary": "Demo deck",
                    "description": "Includes example cards.",
                },
                "zh": {
                    "title": "主动英语",
                    "summary": "示例牌组",
                    "description": "包含示例卡片。",
                },
                "package": {
                    "path": "decks/language-learning/active-english/deck.apkg",
                    "bytes": len(package_bytes),
                    "sha256": hashlib.sha256(package_bytes).hexdigest(),
                },
                "previews": [
                    {
                        "slot": "front",
                        "path": "decks/language-learning/active-english/front.png",
                        "bytes": len(preview_bytes),
                        "sha256": hashlib.sha256(preview_bytes).hexdigest(),
                        "mime": "image/png",
                    }
                ],
                "related_recipe_ids": ["vocab-helper"],
                "use_case_url": "https://ainotepro.org/cases/active-english",
            },
        ],
    }
    return {
        "prompt_en": prompt_en,
        "prompt_zh": prompt_zh,
        "preview": preview_bytes,
        "package": package_bytes,
        "catalog_dict": raw_catalog,
        "catalog_bytes": json.dumps(raw_catalog).encode("utf-8"),
    }


class PublicResourceServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.user_files = os.path.join(self.temp.name, "user_files")
        os.makedirs(self.user_files, exist_ok=True)
        self.assets = _sample_assets()

    def _route_handler(self, commit_sha=COMMIT_1):
        base = f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{commit_sha}/"
        routes = {
            COMMIT_RESOLVE_URL: json.dumps({"sha": commit_sha}).encode("utf-8"),
            base + "resources.json": self.assets["catalog_bytes"],
            base + "recipes/language-learning/vocab-helper/en.md": self.assets["prompt_en"],
            base + "recipes/language-learning/vocab-helper/zh.md": self.assets["prompt_zh"],
            base + "decks/language-learning/active-english/front.png": self.assets["preview"],
            base + "decks/language-learning/active-english/deck.apkg": self.assets["package"],
        }

        def handler(req, _timeout):
            body = routes.get(req.full_url)
            if body is None:
                raise AssertionError(f"Unexpected URL requested: {req.full_url}")
            return FakeHTTPResponse(body, url=req.full_url)

        return handler

    def test_default_opener_keeps_proxy_handler_and_refuses_redirects(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:8888"}):
            opener = build_default_opener()
        self.assertTrue(any(isinstance(h, ProxyHandler) for h in opener.handlers))
        redirect_handler = next(
            h for h in opener.handlers if isinstance(h, svc._StrictNoRedirectHandler)
        )
        with self.assertRaises(PublicResourceRedirectError):
            redirect_handler.redirect_request(
                None, None, 302, "Found", {}, "https://evil.example/"
            )

    def test_refresh_and_all_asset_fetches_pin_commit_and_omit_private_credentials(self):
        opener = FakeOpener(self._route_handler(COMMIT_1))
        service = PublicResourceService(user_files_dir=self.user_files, opener=opener)

        snapshot = service.refresh_catalog()
        self.assertEqual(snapshot.source_commit, COMMIT_1)
        self.assertEqual(
            [r["url"] for r in opener.requests],
            [
                COMMIT_RESOLVE_URL,
                f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{COMMIT_1}/resources.json",
            ],
        )

        recipe, deck = snapshot.catalog.resources
        prompt_text = service.fetch_prompt(snapshot.source_commit, recipe, "en")
        self.assertEqual(prompt_text, "Translate {Text}")
        preview_bytes = service.fetch_preview(snapshot.source_commit, deck.previews[0])
        self.assertEqual(preview_bytes, self.assets["preview"])
        pkg_path = service.download_package(
            snapshot.source_commit, deck, temp_dir=self.temp.name
        )
        try:
            with open(pkg_path, "rb") as stream:
                self.assertEqual(stream.read(), self.assets["package"])
        finally:
            svc.safe_unlink(pkg_path)

        self.assertEqual(
            [r["url"] for r in opener.requests[2:]],
            [
                f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{COMMIT_1}/recipes/language-learning/vocab-helper/en.md",
                f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{COMMIT_1}/decks/language-learning/active-english/front.png",
                f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{COMMIT_1}/decks/language-learning/active-english/deck.apkg",
            ],
        )
        for req in opener.requests:
            lower_headers = {k.lower(): v for k, v in req["headers"].items()}
            self.assertNotIn("authorization", lower_headers)

    def test_all_four_request_types_reject_redirects_host_changes_and_bad_commits(self):
        base = f"https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/{COMMIT_1}/"
        snapshot = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(self._route_handler(COMMIT_1))
        ).refresh_catalog()
        recipe, deck = snapshot.catalog.resources

        for kind in ("catalog", "prompt", "preview", "package"):
            # Case 1: 302 HTTPError
            def redirect_http(_req, _t):
                raise HTTPError(_req.full_url, 302, "Found", {"Location": "https://evil.test/"}, None)

            s_redirect = PublicResourceService(
                user_files_dir=self.user_files, opener=FakeOpener(redirect_http)
            )
            with self.subTest(case="302", kind=kind), self.assertRaises(PublicResourceRedirectError):
                if kind == "catalog":
                    s_redirect.fetch_catalog_at_commit(COMMIT_1)
                elif kind == "prompt":
                    s_redirect.fetch_prompt(COMMIT_1, recipe, "en")
                elif kind == "preview":
                    s_redirect.fetch_preview(COMMIT_1, deck.previews[0])
                else:
                    s_redirect.download_package(COMMIT_1, deck, temp_dir=self.temp.name)

            # Case 2: host/URL mismatch in response.geturl()
            def host_changed(req, _t):
                return FakeHTTPResponse(b"ok", url="https://mirror.evil.test/file")

            s_host = PublicResourceService(
                user_files_dir=self.user_files, opener=FakeOpener(host_changed)
            )
            with self.subTest(case="host_change", kind=kind), self.assertRaises(PublicResourceRedirectError):
                if kind == "catalog":
                    s_host.fetch_catalog_at_commit(COMMIT_1)
                elif kind == "prompt":
                    s_host.fetch_prompt(COMMIT_1, recipe, "en")
                elif kind == "preview":
                    s_host.fetch_preview(COMMIT_1, deck.previews[0])
                else:
                    s_host.download_package(COMMIT_1, deck, temp_dir=self.temp.name)

        # Missing or branch-named commit SHA rejected
        s_ok = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(self._route_handler(COMMIT_1))
        )
        for bad_sha in ("", "main", "HEAD", "z" * 40):
            with self.assertRaises(CatalogValidationError):
                s_ok.fetch_catalog_at_commit(bad_sha)
            with self.assertRaises(CatalogValidationError):
                s_ok.fetch_prompt(bad_sha, recipe, "en")

        # Commit API returning invalid SHA rejected
        def bad_commit_api(req, _t):
            return FakeHTTPResponse(b'{"sha": "main"}', url=req.full_url)

        s_bad_commit = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(bad_commit_api)
        )
        with self.assertRaises(CatalogValidationError):
            s_bad_commit.refresh_catalog()

    def test_cache_persistence_offline_reload_and_protection_of_private_files(self):
        private_cfg = os.path.join(self.user_files, "user_config.json")
        with open(private_cfg, "w", encoding="utf-8") as stream:
            stream.write('{"private": true}\n')

        service = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(self._route_handler(COMMIT_1))
        )
        self.assertIsNone(service.load_cached_snapshot())
        service.refresh_catalog()
        self.assertTrue(os.path.isfile(service.cache_path))

        # Fresh instance with failing network must load cache without network
        def offline_fail(req, _t):
            raise AssertionError(f"Network must not be called on cache load: {req.full_url}")

        fresh = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(offline_fail)
        )
        loaded = fresh.load_cached_snapshot()
        self.assertIsNotNone(loaded)
        self.assertEqual(loaded.source_commit, COMMIT_1)
        self.assertEqual(len(loaded.catalog.resources), 2)

        # Failed refresh (schema mismatch / HTTP error) preserves valid old cache
        def bad_schema_handler(req, _t):
            if req.full_url == COMMIT_RESOLVE_URL:
                return FakeHTTPResponse(json.dumps({"sha": COMMIT_2}).encode(), url=req.full_url)
            bad = json.dumps({"format": CATALOG_FORMAT, "schema_version": 99, "resources": []}).encode()
            return FakeHTTPResponse(bad, url=req.full_url)

        failing_refresh = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(bad_schema_handler)
        )
        with self.assertRaises(CatalogValidationError):
            failing_refresh.refresh_catalog()
        retained = fresh.load_cached_snapshot()
        self.assertIsNotNone(retained)
        self.assertEqual(retained.source_commit, COMMIT_1)

        # Corrupted or oversized cache is deleted without touching private user_config.json
        with open(service.cache_path, "wb") as stream:
            stream.write(b"{corrupt json")
        self.assertIsNone(fresh.load_cached_snapshot())
        self.assertFalse(os.path.exists(service.cache_path))

        with open(service.cache_path, "wb") as stream:
            stream.write(b"x" * (MAX_CATALOG_BYTES + 10))
        self.assertIsNone(fresh.load_cached_snapshot())
        self.assertFalse(os.path.exists(service.cache_path))

        with open(private_cfg, "r", encoding="utf-8") as stream:
            self.assertEqual(stream.read(), '{"private": true}\n')

    def test_package_streaming_cleanup_on_mismatch_ceiling_timeout_and_cancel(self):
        snapshot = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(self._route_handler(COMMIT_1))
        ).refresh_catalog()
        _recipe, deck = snapshot.catalog.resources
        pkg_dir = os.path.join(self.temp.name, "pkg_tmp")
        os.makedirs(pkg_dir, exist_ok=True)

        # 1. SHA-256 mismatch (same length, wrong bytes)
        wrong_bytes = b"X" * len(self.assets["package"])
        s_sha = PublicResourceService(
            user_files_dir=self.user_files,
            opener=FakeOpener(lambda req, _t: FakeHTTPResponse(wrong_bytes, url=req.full_url)),
        )
        with self.assertRaises(PublicResourceError):
            s_sha.download_package(COMMIT_1, deck, temp_dir=pkg_dir)
        self.assertEqual(os.listdir(pkg_dir), [])

        # 2. Declared size overflow
        bigger_bytes = self.assets["package"] + b"extra"
        s_big = PublicResourceService(
            user_files_dir=self.user_files,
            opener=FakeOpener(lambda req, _t: FakeHTTPResponse(bigger_bytes, url=req.full_url)),
        )
        with self.assertRaises(PublicResourceError):
            s_big.download_package(COMMIT_1, deck, temp_dir=pkg_dir)
        self.assertEqual(os.listdir(pkg_dir), [])

        # 3. Cancel mid-stream
        cancel = threading.Event()
        def cancel_after_first_read():
            cancel.set()

        s_cancel = PublicResourceService(
            user_files_dir=self.user_files,
            opener=FakeOpener(
                lambda req, _t: FakeHTTPResponse(
                    self.assets["package"], url=req.full_url, chunk_hook=cancel_after_first_read
                )
            ),
        )
        with self.assertRaises(PublicResourceCancelledError):
            s_cancel.download_package(COMMIT_1, deck, cancel_event=cancel, temp_dir=pkg_dir)
        self.assertEqual(os.listdir(pkg_dir), [])

        # 4. Socket timeout
        def timeout_open(_req, _t):
            raise TimeoutError("timed out")

        s_timeout = PublicResourceService(
            user_files_dir=self.user_files, opener=FakeOpener(timeout_open)
        )
        with self.assertRaises(PublicResourceTimeoutError):
            s_timeout.download_package(COMMIT_1, deck, temp_dir=pkg_dir)
        self.assertEqual(os.listdir(pkg_dir), [])

        # 5. Bad prompt fence rejected without writing anything
        s_bad_fence = PublicResourceService(
            user_files_dir=self.user_files,
            opener=FakeOpener(
                lambda req, _t: FakeHTTPResponse(b"no fence here\n", url=req.full_url)
            ),
        )
        with self.assertRaises(AssetValidationError):
            s_bad_fence.fetch_prompt(COMMIT_1, snapshot.catalog.resources[0], "en")


if __name__ == "__main__":
    unittest.main()

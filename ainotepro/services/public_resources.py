"""Dedicated fixed-origin HTTP transport and local cache for public resources.

Uses standard library urllib with default system proxy support while refusing
all redirects and never reading private GitHub credentials, private Library
settings, or Anki collection state.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
import socket
import stat
import tempfile
import threading
import time
from typing import Callable, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..config import manager as config_manager
from ..core.public_resources import (
    CACHE_FORMAT,
    CatalogSnapshot,
    DemoDeckEntry,
    LOCALES,
    MAX_CATALOG_BYTES,
    MAX_PACKAGE_BYTES,
    MAX_PREVIEW_BYTES,
    MAX_PROMPT_BYTES,
    PreviewSpec,
    PublicResourceError,
    RecipeEntry,
    ResourceCatalog,
    extract_fenced_prompt,
    parse_cache_record,
    parse_catalog_bytes,
    serialize_cache_record,
    validate_commit_sha,
    validate_repo_path,
    verify_bytes_integrity,
)

COMMIT_RESOLVE_URL = "https://api.github.com/repos/ernestyu/ainotepro-recipes/commits/main"
RAW_BASE_PREFIX = "https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/"
CATALOG_PATH = "resources.json"

CACHE_SUBDIR = "public_resources"
CACHE_FILENAME = "catalog-v1.json"

DEFAULT_CONNECT_READ_TIMEOUT = 20.0
CATALOG_OVERALL_TIMEOUT = 30.0
PROMPT_OVERALL_TIMEOUT = 30.0
PREVIEW_OVERALL_TIMEOUT = 30.0
PACKAGE_OVERALL_TIMEOUT = 600.0
COMMIT_RESPONSE_MAX_BYTES = 262_144
ASSET_CHUNK_SIZE = 32_768
PACKAGE_CHUNK_SIZE = 65_536

USER_AGENT = "AINotePro-PublicResources/1"


class PublicResourceServiceError(RuntimeError):
    """Base error for public resource transport or cache failures."""


class PublicResourceTransportError(PublicResourceServiceError):
    """Raised when a fixed-origin HTTP request fails."""


class PublicResourceRedirectError(PublicResourceTransportError):
    """Raised when any 3xx redirect or host/URL change is encountered."""


class PublicResourceTimeoutError(PublicResourceTransportError):
    """Raised when a public resource request exceeds its timeout budget."""


class PublicResourceCancelledError(PublicResourceServiceError):
    """Raised when an operation is cancelled via cancel_event."""


class _StrictNoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise PublicResourceRedirectError(
            f"Redirects are disabled for public resource requests (HTTP {code})"
        )

    http_error_301 = redirect_request
    http_error_302 = redirect_request
    http_error_303 = redirect_request
    http_error_307 = redirect_request
    http_error_308 = redirect_request


def build_default_opener():
    """Build an opener that honors normal system proxies and refuses all redirects."""
    return build_opener(_StrictNoRedirectHandler())


def _validate_fixed_https_url(url: str, *, expected_host: str, expected_prefix: str) -> None:
    if not isinstance(url, str) or not url.startswith(expected_prefix):
        raise PublicResourceRedirectError("Request URL does not match the fixed public origin")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != expected_host
        or parsed.port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query != ""
        or parsed.fragment != ""
    ):
        raise PublicResourceRedirectError("Request URL failed fixed-origin verification")


def build_raw_asset_url(commit_sha: str, rel_path: str) -> str:
    """Construct the exact commit-pinned raw.githubusercontent.com HTTPS URL."""
    sha = validate_commit_sha(commit_sha, "commit_sha")
    if rel_path == CATALOG_PATH:
        validated_path = CATALOG_PATH
    else:
        validated_path = validate_repo_path(rel_path, "path")
    quoted_segments = "/".join(quote(seg, safe="") for seg in validated_path.split("/"))
    url = f"{RAW_BASE_PREFIX}{sha}/{quoted_segments}"
    _validate_fixed_https_url(
        url, expected_host="raw.githubusercontent.com", expected_prefix=RAW_BASE_PREFIX
    )
    return url


def safe_unlink(path: Optional[str]) -> None:
    """Best-effort delete of a temporary file without raising."""
    if not path:
        return
    try:
        os.unlink(path)
    except OSError:
        pass


def _check_cancelled(cancel_event: Optional[threading.Event]) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise PublicResourceCancelledError("Public resource request was cancelled")


def _remaining_timeout(deadline: float, read_timeout: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise PublicResourceTimeoutError("Public resource request timed out")
    return min(read_timeout, remaining)


def _is_timeout_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, (TimeoutError, socket.timeout))


class PublicResourceService:
    """Fixed-source, cache-first client for public AINotePro recipes and demo decks."""

    def __init__(
        self,
        *,
        user_files_dir: Optional[str] = None,
        opener=None,
        read_timeout: float = DEFAULT_CONNECT_READ_TIMEOUT,
    ) -> None:
        self._user_files_dir = user_files_dir
        self._opener = opener
        self._read_timeout = float(read_timeout)

    @property
    def user_files_dir(self) -> str:
        return self._user_files_dir if self._user_files_dir is not None else config_manager.USER_FILES_DIR

    @property
    def cache_dir(self) -> str:
        return os.path.join(self.user_files_dir, CACHE_SUBDIR)

    @property
    def cache_path(self) -> str:
        return os.path.join(self.cache_dir, CACHE_FILENAME)

    def _get_opener(self):
        return self._opener if self._opener is not None else build_default_opener()

    def load_cached_snapshot(self) -> Optional[CatalogSnapshot]:
        """Load and validate the local catalog-v1.json cache without network access.

        Malformed, oversized, unsupported, or symlinked cache files are ignored
        and deleted; unrelated files in user_files are never touched.
        """
        path = self.cache_path
        if not os.path.lexists(path):
            return None
        try:
            lstat = os.lstat(path)
            if not stat.S_ISREG(lstat.st_mode):
                safe_unlink(path)
                return None
            if lstat.st_size > MAX_CATALOG_BYTES:
                safe_unlink(path)
                return None
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            fd = os.open(path, flags)
            try:
                with os.fdopen(fd, "rb") as stream:
                    st = os.fstat(stream.fileno())
                    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_CATALOG_BYTES:
                        raise PublicResourceError("Invalid cache file state")
                    raw_bytes = stream.read(MAX_CATALOG_BYTES + 1)
            except Exception:
                safe_unlink(path)
                return None
            return parse_cache_record(raw_bytes)
        except (OSError, PublicResourceError, ValueError):
            safe_unlink(path)
            return None

    def save_cached_snapshot(self, snapshot: CatalogSnapshot) -> None:
        """Atomically persist a validated CatalogSnapshot under the 1 MiB limit."""
        encoded = serialize_cache_record(snapshot)
        cache_dir = self.cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(
            prefix=".catalog-v1-", suffix=".tmp", dir=cache_dir
        )
        try:
            if os.name == "posix":
                os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_path, self.cache_path)
            try:
                dfd = os.open(cache_dir, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
        finally:
            if os.path.exists(tmp_path):
                safe_unlink(tmp_path)

    def _open_verified(
        self,
        url: str,
        *,
        expected_host: str,
        expected_prefix: str,
        accept: str,
        deadline: float,
        cancel_event: Optional[threading.Event] = None,
    ):
        _check_cancelled(cancel_event)
        _validate_fixed_https_url(
            url, expected_host=expected_host, expected_prefix=expected_prefix
        )
        timeout = _remaining_timeout(deadline, self._read_timeout)
        req = Request(
            url,
            headers={"Accept": accept, "User-Agent": USER_AGENT},
            method="GET",
        )
        try:
            response = self._get_opener().open(req, timeout=timeout)
        except PublicResourceServiceError:
            raise
        except HTTPError as exc:
            try:
                code = exc.code
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            if 300 <= code < 400:
                raise PublicResourceRedirectError(
                    f"Redirects are disabled for public resource requests (HTTP {code})"
                ) from None
            raise PublicResourceTransportError(
                f"Public resource request failed with HTTP {code}"
            ) from None
        except URLError as exc:
            if _is_timeout_error(exc):
                raise PublicResourceTimeoutError("Public resource request timed out") from None
            raise PublicResourceTransportError(
                f"Network failure while contacting {expected_host}: {exc.reason}"
            ) from None
        except (TimeoutError, socket.timeout):
            raise PublicResourceTimeoutError("Public resource request timed out") from None
        except ValueError as exc:
            raise PublicResourceRedirectError(str(exc)) from None

        try:
            status = getattr(response, "status", None)
            if status is None and callable(getattr(response, "getcode", None)):
                status = response.getcode()
            if status is not None:
                if 300 <= status < 400:
                    raise PublicResourceRedirectError(
                        f"Redirects are disabled for public resource requests (HTTP {status})"
                    )
                if status != 200:
                    raise PublicResourceTransportError(
                        f"Public resource request returned unexpected HTTP {status}"
                    )
            geturl = getattr(response, "geturl", None)
            if callable(geturl):
                actual_url = geturl()
                if actual_url is not None and actual_url != url:
                    raise PublicResourceRedirectError(
                        "Public resource response URL did not match requested fixed URL"
                    )
        except Exception:
            try:
                response.close()
            except Exception:
                pass
            raise
        return response

    def _read_bounded_bytes(
        self,
        url: str,
        *,
        expected_host: str,
        expected_prefix: str,
        accept: str,
        max_bytes: int,
        deadline: float,
        cancel_event: Optional[threading.Event] = None,
    ) -> bytes:
        response = self._open_verified(
            url,
            expected_host=expected_host,
            expected_prefix=expected_prefix,
            accept=accept,
            deadline=deadline,
            cancel_event=cancel_event,
        )
        chunks: list[bytes] = []
        total = 0
        try:
            while True:
                _check_cancelled(cancel_event)
                if time.monotonic() > deadline:
                    raise PublicResourceTimeoutError("Public resource request timed out")
                chunk = response.read(min(ASSET_CHUNK_SIZE, max_bytes - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise PublicResourceTransportError(
                        f"Response exceeded maximum allowed size of {max_bytes} bytes"
                    )
                chunks.append(chunk)
        except PublicResourceServiceError:
            raise
        except (TimeoutError, socket.timeout):
            raise PublicResourceTimeoutError("Public resource read timed out") from None
        except OSError as exc:
            raise PublicResourceTransportError(f"Failed while reading response: {exc}") from None
        finally:
            try:
                response.close()
            except Exception:
                pass
        return b"".join(chunks)

    def resolve_commit(
        self,
        *,
        cancel_event: Optional[threading.Event] = None,
        deadline: Optional[float] = None,
    ) -> str:
        """Resolve ernestyu/ainotepro-recipes main HEAD commit SHA via fixed GitHub API."""
        effective_deadline = (
            deadline if deadline is not None else time.monotonic() + CATALOG_OVERALL_TIMEOUT
        )
        raw = self._read_bounded_bytes(
            COMMIT_RESOLVE_URL,
            expected_host="api.github.com",
            expected_prefix="https://api.github.com/repos/ernestyu/ainotepro-recipes/",
            accept="application/vnd.github+json",
            max_bytes=COMMIT_RESPONSE_MAX_BYTES,
            deadline=effective_deadline,
            cancel_event=cancel_event,
        )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise PublicResourceTransportError(
                "GitHub commit response is not valid UTF-8 JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise PublicResourceTransportError("GitHub commit response must be a JSON object")
        return validate_commit_sha(payload.get("sha"), "resolved commit sha")

    def fetch_catalog_at_commit(
        self,
        commit_sha: str,
        *,
        cancel_event: Optional[threading.Event] = None,
        deadline: Optional[float] = None,
    ) -> tuple[ResourceCatalog, dict]:
        """Fetch and strictly validate root resources.json at an immutable commit SHA."""
        effective_deadline = (
            deadline if deadline is not None else time.monotonic() + CATALOG_OVERALL_TIMEOUT
        )
        url = build_raw_asset_url(commit_sha, CATALOG_PATH)
        raw_bytes = self._read_bounded_bytes(
            url,
            expected_host="raw.githubusercontent.com",
            expected_prefix=RAW_BASE_PREFIX,
            accept="application/json",
            max_bytes=MAX_CATALOG_BYTES,
            deadline=effective_deadline,
            cancel_event=cancel_event,
        )
        return parse_catalog_bytes(raw_bytes)

    def refresh_catalog(
        self, *, cancel_event: Optional[threading.Event] = None
    ) -> CatalogSnapshot:
        """Resolve main commit, fetch & validate resources.json, and atomically update cache."""
        deadline = time.monotonic() + CATALOG_OVERALL_TIMEOUT
        commit_sha = self.resolve_commit(cancel_event=cancel_event, deadline=deadline)
        catalog, raw_catalog = self.fetch_catalog_at_commit(
            commit_sha, cancel_event=cancel_event, deadline=deadline
        )
        _check_cancelled(cancel_event)
        refreshed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        snapshot = CatalogSnapshot(
            cache_format=CACHE_FORMAT,
            source_commit=commit_sha,
            refreshed_at=refreshed_at,
            catalog=catalog,
            raw_catalog=raw_catalog,
        )
        self.save_cached_snapshot(snapshot)
        return snapshot

    def fetch_prompt(
        self,
        commit_sha: str,
        entry: RecipeEntry,
        locale: str,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> str:
        """Fetch and validate a single selected recipe prompt for the requested locale."""
        if locale not in LOCALES:
            raise ValueError(f"Unsupported locale: {locale!r}")
        asset = entry.locale_data(locale).prompt
        validate_repo_path(asset.path, "prompt.path", required_prefix="recipes/")
        if not (1 <= asset.bytes <= MAX_PROMPT_BYTES):
            raise PublicResourceError("Prompt declared byte size is out of bounds")
        url = build_raw_asset_url(commit_sha, asset.path)
        deadline = time.monotonic() + PROMPT_OVERALL_TIMEOUT
        raw_bytes = self._read_bounded_bytes(
            url,
            expected_host="raw.githubusercontent.com",
            expected_prefix=RAW_BASE_PREFIX,
            accept="text/markdown, text/plain;q=0.9",
            max_bytes=min(asset.bytes, MAX_PROMPT_BYTES),
            deadline=deadline,
            cancel_event=cancel_event,
        )
        return extract_fenced_prompt(raw_bytes, asset=asset)

    def fetch_preview(
        self,
        commit_sha: str,
        preview: PreviewSpec,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> bytes:
        """Fetch and verify a declared preview image for a selected demo deck."""
        validate_repo_path(preview.path, "preview.path", required_prefix="decks/")
        if not (1 <= preview.bytes <= MAX_PREVIEW_BYTES):
            raise PublicResourceError("Preview image declared byte size is out of bounds")
        url = build_raw_asset_url(commit_sha, preview.path)
        deadline = time.monotonic() + PREVIEW_OVERALL_TIMEOUT
        raw_bytes = self._read_bounded_bytes(
            url,
            expected_host="raw.githubusercontent.com",
            expected_prefix=RAW_BASE_PREFIX,
            accept=preview.mime,
            max_bytes=min(preview.bytes, MAX_PREVIEW_BYTES),
            deadline=deadline,
            cancel_event=cancel_event,
        )
        verify_bytes_integrity(
            raw_bytes,
            expected_bytes=preview.bytes,
            expected_sha256=preview.sha256,
            max_bytes=MAX_PREVIEW_BYTES,
            label=f"Preview ({preview.slot})",
        )
        return raw_bytes

    def download_package(
        self,
        commit_sha: str,
        entry: DemoDeckEntry,
        *,
        cancel_event: Optional[threading.Event] = None,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        temp_dir: Optional[str] = None,
    ) -> str:
        """Stream a declared .apkg to a private temporary file with strict size/SHA checks.

        Deletes the temporary file on any cancellation, timeout, redirect, host
        change, size mismatch, or digest mismatch.
        """
        asset = entry.package
        validate_repo_path(asset.path, "package.path", required_prefix="decks/")
        if not (1 <= asset.bytes <= MAX_PACKAGE_BYTES):
            raise PublicResourceError("Package declared byte size is out of bounds")

        url = build_raw_asset_url(commit_sha, asset.path)
        deadline = time.monotonic() + PACKAGE_OVERALL_TIMEOUT
        response = self._open_verified(
            url,
            expected_host="raw.githubusercontent.com",
            expected_prefix=RAW_BASE_PREFIX,
            accept="application/octet-stream",
            deadline=deadline,
            cancel_event=cancel_event,
        )

        fd, tmp_path = tempfile.mkstemp(
            prefix="ainotepro-deck-", suffix=".apkg", dir=temp_dir
        )
        completed = False
        total = 0
        digest = hashlib.sha256()
        try:
            if os.name == "posix":
                os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "wb") as stream:
                while True:
                    _check_cancelled(cancel_event)
                    if time.monotonic() > deadline:
                        raise PublicResourceTimeoutError("Demo deck download timed out")
                    chunk = response.read(PACKAGE_CHUNK_SIZE)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_PACKAGE_BYTES:
                        raise PublicResourceError(
                            f"Demo deck download exceeded {MAX_PACKAGE_BYTES} byte hard ceiling"
                        )
                    if total > asset.bytes:
                        raise PublicResourceError(
                            f"Demo deck download exceeded declared size ({asset.bytes} bytes)"
                        )
                    digest.update(chunk)
                    stream.write(chunk)
                    if progress_callback is not None:
                        progress_callback(total, asset.bytes)
                stream.flush()

            _check_cancelled(cancel_event)
            if total != asset.bytes:
                raise PublicResourceError(
                    f"Demo deck byte size mismatch (expected {asset.bytes}, got {total})"
                )
            if digest.hexdigest() != asset.sha256:
                raise PublicResourceError("Demo deck SHA-256 digest mismatch")
            completed = True
            return tmp_path
        except PublicResourceServiceError:
            raise
        except PublicResourceError:
            raise
        except (TimeoutError, socket.timeout):
            raise PublicResourceTimeoutError("Demo deck download timed out") from None
        except OSError as exc:
            raise PublicResourceTransportError(
                f"Failed while writing temporary demo deck package: {exc}"
            ) from None
        finally:
            try:
                response.close()
            except Exception:
                pass
            if not completed:
                safe_unlink(tmp_path)

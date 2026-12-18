"""Shared local loopback Gradio transport and Audio V2/Studio catalog metadata."""
from __future__ import annotations

import http.client
import json
import math
import re
import socket
import threading
import time
import unicodedata
import urllib.parse

MAX_JSON = 2 * 1024 * 1024
MAX_SSE_LINE = 2 * 1024 * 1024
MAX_SSE_EVENT = 2 * 1024 * 1024
MAX_SSE_STREAM = 8 * 1024 * 1024
MAX_MP3 = 20 * 1024 * 1024
MAX_VOICES = 1000
MAX_TEXT = 6000
PROBE_SECONDS = 10.0
TOTAL_SECONDS = 420.0
_READ_CHUNK = 16 * 1024
CONNECTION_FAILURE_MARKER = "Local Gradio service unreachable"
_CONNECTION_ERRORS = (
    ConnectionRefusedError,
    ConnectionResetError,
    ConnectionAbortedError,
    BrokenPipeError,
    http.client.RemoteDisconnected,
)


def is_local_connection_error_message(message) -> bool:
    return isinstance(message, str) and CONNECTION_FAILURE_MARKER in message

# Canonical Kokoro 18-prefix metadata shared across probe, config, and Qt UI.
KOKORO_PREFIX_ROWS = (
    ("en", "en-US", "American", "Female", "af"),
    ("en", "en-US", "American", "Male", "am"),
    ("en", "en-GB", "British", "Female", "bf"),
    ("en", "en-GB", "British", "Male", "bm"),
    ("zh", "zh-CN", "Mandarin", "Female", "zf"),
    ("zh", "zh-CN", "Mandarin", "Male", "zm"),
    ("ja", "ja-JP", "Japanese", "Female", "jf"),
    ("ja", "ja-JP", "Japanese", "Male", "jm"),
    ("es", "es", "Spanish", "Female", "ef"),
    ("es", "es", "Spanish", "Male", "em"),
    ("fr", "fr", "French", "Female", "ff"),
    ("fr", "fr", "French", "Male", "fm"),
    ("hi", "hi", "Hindi", "Female", "hf"),
    ("hi", "hi", "Hindi", "Male", "hm"),
    ("it", "it", "Italian", "Female", "if"),
    ("it", "it", "Italian", "Male", "im"),
    ("pt", "pt-BR", "Brazilian", "Female", "pf"),
    ("pt", "pt-BR", "Brazilian", "Male", "pm"),
)
KOKORO_PREFIX_MAP = {
    prefix: (lang, locale, accent, gender)
    for lang, locale, accent, gender, prefix in KOKORO_PREFIX_ROWS
}
KOKORO_LANGUAGE_NAMES = {
    "en": "English",
    "zh": "Chinese",
    "ja": "Japanese",
    "es": "Spanish",
    "fr": "French",
    "hi": "Hindi",
    "it": "Italian",
    "pt": "Portuguese",
}
KOKORO_RE = re.compile(
    r"^(af|am|bf|bm|zf|zm|jf|jm|ef|em|ff|fm|hf|hm|if|im|pf|pm)_[a-z0-9_]+$"
)

# Canonical Breeze category metadata; Accent/Gender are derived from category only.
BREEZE_CATEGORY_MAP = {
    "us_female": ("en", "American", "Female"),
    "us_male": ("en", "American", "Male"),
    "uk_female": ("en", "British", "Female"),
    "uk_male": ("en", "British", "Male"),
    "zh_female": ("zh", "Mandarin", "Female"),
    "zh_male": ("zh", "Mandarin", "Male"),
    "registered": ("registered", None, None),
}
BREEZE_LANGUAGE_NAMES = {
    "en": "English",
    "zh": "Chinese",
    "registered": "Reference voices",
}
BREEZE_NATIVE_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
BREEZE_CLASSIFIED_RE = re.compile(
    r"^(us_female|us_male|uk_female|uk_male|zh_female|zh_male)__([A-Za-z0-9_-]+)\Z"
)


class LocalGradioError(RuntimeError):
    code = "failed_synthesis"

    def __str__(self):
        return f"{self.code}: {super().__str__()}"


class LocalGradioProbeError(LocalGradioError):
    code = "failed_probe"


class LocalGradioDownloadError(LocalGradioError):
    code = "failed_download"


class LocalGradioValidationError(LocalGradioError):
    code = "failed_validation"


class LocalGradioQueueError(LocalGradioError):
    code = "failed_synthesis"


def kokoro_metadata_for_voice(voice_id):
    if not isinstance(voice_id, str) or not KOKORO_RE.fullmatch(voice_id):
        return None
    return KOKORO_PREFIX_MAP.get(voice_id[:2])


def kokoro_accents_for_language(language):
    accents = []
    for lang, _locale, accent, _gender, _prefix in KOKORO_PREFIX_ROWS:
        if lang == language and accent not in accents:
            accents.append(accent)
    return accents


def kokoro_prefix_for(language, accent, gender):
    for lang, _locale, acc, gen, prefix in KOKORO_PREFIX_ROWS:
        if lang == language and acc == accent and gen == gender:
            return prefix
    return None


def kokoro_locale_for(language, accent):
    for lang, locale, acc, _gen, _prefix in KOKORO_PREFIX_ROWS:
        if lang == language and acc == accent:
            return locale
    return None


def breeze_accent_gender(category):
    meta = BREEZE_CATEGORY_MAP.get(category)
    if meta is None:
        return None, None
    return meta[1], meta[2]


def breeze_accents_for_language(language):
    accents = []
    for _cat, (lang, accent, _gender) in BREEZE_CATEGORY_MAP.items():
        if lang == language and accent and accent not in accents:
            accents.append(accent)
    return accents


def breeze_category_for(language, accent, gender):
    if language == "registered":
        return "registered"
    for cat, (lang, acc, gen) in BREEZE_CATEGORY_MAP.items():
        if lang == language and acc == accent and gen == gender:
            return cat
    return None


def validate_breeze_voice_id(voice_id):
    if not isinstance(voice_id, str) or not voice_id.startswith("registered:"):
        return None
    native = voice_id.partition(":")[2]
    if not BREEZE_NATIVE_RE.fullmatch(native) or native.lower().startswith("v_"):
        return None
    return native


def validate_single_line_name(name, *, allow_empty=False, max_len=120):
    if not isinstance(name, str):
        return False
    if any(unicodedata.category(c) in {"Cc", "Cs"} for c in name):
        return False
    stripped = name.strip()
    if not stripped:
        return allow_empty
    return len(stripped) <= max_len


def validate_finite_speed(speed):
    return (
        type(speed) in (int, float)
        and math.isfinite(speed)
        and 0.7 <= float(speed) <= 1.3
    )


def remaining_deadline(deadline, error_class=LocalGradioError):
    left = deadline - time.monotonic()
    if left <= 0:
        raise error_class("Deadline exceeded")
    return left


def canonical_loopback_url(url, *, error_class=LocalGradioValidationError):
    if not isinstance(url, str):
        raise error_class("Only local loopback HTTP Gradio endpoints are permitted")
    try:
        parts = urllib.parse.urlsplit(url.strip())
        scheme = parts.scheme
        hostname = parts.hostname
        port = parts.port
        username = parts.username
        password = parts.password
        path = parts.path
        query = parts.query
        fragment = parts.fragment
        netloc = parts.netloc
    except ValueError as exc:
        raise error_class("Only local loopback HTTP Gradio endpoints are permitted") from exc
    if (
        scheme != "http"
        or hostname not in ("127.0.0.1", "::1", "localhost")
        or username
        or password
        or path not in ("", "/")
        or query
        or fragment
        or (not port and netloc.endswith(":"))
    ):
        raise error_class("Only local loopback HTTP Gradio endpoints are permitted")
    host = f"[{hostname}]" if ":" in hostname else hostname
    return f"http://{host}:{port or 80}"


class LoopbackEndpoint:
    """Loopback target with static numeric candidates pinned on first connect."""

    def __init__(self, canonical_url, hostname, port, candidates):
        self.canonical_url = canonical_url
        self.hostname = hostname
        self.port = port
        self.candidates = tuple(candidates)
        self.pinned = None

    @property
    def host_header(self):
        host = f"[{self.hostname}]" if ":" in self.hostname else self.hostname
        return f"{host}:{self.port}"


def resolve_loopback_endpoint(url, deadline, *, error_class=LocalGradioValidationError):
    canonical = canonical_loopback_url(url, error_class=error_class)
    remaining_deadline(deadline, error_class)
    parts = urllib.parse.urlsplit(canonical)
    hostname = parts.hostname
    port = parts.port or 80
    if hostname == "127.0.0.1":
        candidates = ((socket.AF_INET, "127.0.0.1"),)
    elif hostname == "::1":
        candidates = ((socket.AF_INET6, "::1"),)
    else:
        # Static loopback candidates eliminate blocking OS getaddrinfo() calls
        # and ensure localhost never leaves loopback or bypasses the deadline.
        candidates = ((socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1"))
    return LoopbackEndpoint(canonical, hostname, port, candidates)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Direct socket connection to verified numeric loopback IPs (no proxy, no DNS)."""

    def __init__(self, endpoint: LoopbackEndpoint, deadline: float, timeout_error):
        super().__init__(endpoint.hostname, endpoint.port, timeout=max(0.001, deadline - time.monotonic()))
        self._endpoint = endpoint
        self._deadline = deadline
        self._timeout_error = timeout_error
        self._lock = threading.Lock()
        self._timer = None
        self._active_sock = None
        self.expired = False

    def _force_abort(self):
        with self._lock:
            self.expired = True
            sock = self._active_sock or self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def abort_transport(self):
        """Force-close the underlying socket after response handling finishes or fails."""
        self._cancel_timer()
        with self._lock:
            sock = self._active_sock or self.sock
            self._active_sock = None
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

    def _arm_timer(self):
        left = remaining_deadline(self._deadline, self._timeout_error)
        timer = threading.Timer(left, self._force_abort)
        timer.daemon = True
        with self._lock:
            self._timer = timer
        timer.start()
        return left

    def _cancel_timer(self):
        with self._lock:
            timer = self._timer
            self._timer = None
        if timer is not None:
            timer.cancel()

    def connect(self):
        targets = (self._endpoint.pinned,) if self._endpoint.pinned else self._endpoint.candidates
        last_exc = None
        for family, ip in targets:
            left = remaining_deadline(self._deadline, self._timeout_error)
            sock = socket.socket(family, socket.SOCK_STREAM)
            try:
                with self._lock:
                    if self.expired:
                        raise self._timeout_error("Deadline exceeded")
                    self._active_sock = sock
                sock.settimeout(left)
                sock.connect((ip, self._endpoint.port))
                with self._lock:
                    if self.expired:
                        raise self._timeout_error("Deadline exceeded")
                    self.sock = sock
                    self._active_sock = sock
                self._endpoint.pinned = (family, ip)
                return
            except LocalGradioError:
                try:
                    sock.close()
                except OSError:
                    pass
                raise
            except (OSError, TimeoutError) as exc:
                last_exc = exc
                with self._lock:
                    if self._active_sock is sock:
                        self._active_sock = None
                try:
                    sock.close()
                except OSError:
                    pass
                if self.expired or time.monotonic() >= self._deadline:
                    raise self._timeout_error("Deadline exceeded") from exc
        if last_exc is not None:
            raise last_exc
        raise self._timeout_error("Local Gradio host unreachable")

    def refresh_socket_timeout(self):
        left = remaining_deadline(self._deadline, self._timeout_error)
        with self._lock:
            if self.expired:
                raise self._timeout_error("Deadline exceeded")
            sock = self._active_sock or self.sock
        if sock is not None:
            try:
                sock.settimeout(left)
            except OSError:
                pass
        return left

    def close(self):
        # Do NOT shutdown self._active_sock here: HTTPConnection.getresponse()
        # calls close() on Connection: close while HTTPResponse.fp still reads.
        super().close()


def _classify_transport_exception(exc, expired, deadline, error_class, *, mid_transfer=False):
    if expired or time.monotonic() >= deadline:
        return error_class("Deadline exceeded")
    if isinstance(exc, http.client.IncompleteRead):
        return error_class("Incomplete HTTP response")
    if isinstance(exc, _CONNECTION_ERRORS):
        return error_class(f"{CONNECTION_FAILURE_MARKER} ({type(exc).__name__})")
    if isinstance(exc, TimeoutError):
        return error_class("Deadline exceeded" if mid_transfer else f"{CONNECTION_FAILURE_MARKER} (TimeoutError)")
    if isinstance(exc, OSError) and not mid_transfer:
        return error_class(f"{CONNECTION_FAILURE_MARKER} ({type(exc).__name__})")
    return error_class(f"Local Gradio transport error ({type(exc).__name__})")


def _open_direct(endpoint: LoopbackEndpoint, path: str, deadline: float, *,
                 method: str = "GET", data=None,
                 error_class=LocalGradioError,
                 redirect_class=LocalGradioValidationError):
    conn = _PinnedHTTPConnection(endpoint, deadline, error_class)
    body = None if data is None else json.dumps(data).encode("utf-8")
    headers = {"Host": endpoint.host_header, "Connection": "close"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    conn._arm_timer()
    try:
        conn.request(method, path, body=body, headers=headers)
        conn.refresh_socket_timeout()
        resp = conn.getresponse()
        if 300 <= resp.status < 400:
            resp.close()
            conn.abort_transport()
            raise redirect_class("Gradio redirect rejected")
        if resp.status == 429:
            resp.close()
            conn.abort_transport()
            raise LocalGradioQueueError("Gradio queue rejected request (HTTP 429)") if error_class is not LocalGradioProbeError else LocalGradioProbeError("Gradio queue rejected request (HTTP 429)")
        if resp.status >= 400:
            code = resp.status
            resp.close()
            conn.abort_transport()
            raise error_class(f"Gradio HTTP {code}")
        return conn, resp
    except LocalGradioError:
        conn.abort_transport()
        raise
    except (OSError, TimeoutError, http.client.HTTPException) as exc:
        expired = conn.expired
        conn.abort_transport()
        raise _classify_transport_exception(exc, expired, deadline, error_class, mid_transfer=False) from exc
    except Exception:
        conn.abort_transport()
        raise


def _parse_declared_content_length(resp: http.client.HTTPResponse, max_bytes: int, *,
                                   size_error_class=LocalGradioValidationError,
                                   size_message="Gradio response exceeds size limit"):
    if getattr(resp, "chunked", False):
        return None
    headers = getattr(resp, "headers", None)
    cl_values = (
        headers.get_all("Content-Length")
        if headers is not None and hasattr(headers, "get_all")
        else ([resp.getheader("Content-Length")] if resp.getheader("Content-Length") is not None else [])
    )
    if not cl_values:
        return None
    if len(cl_values) > 1 or not isinstance(cl_values[0], str) or not re.fullmatch(r"\s*[0-9]+\s*", cl_values[0]):
        raise size_error_class("Invalid Content-Length header")
    declared_length = int(cl_values[0].strip())
    if declared_length > max_bytes:
        raise size_error_class(size_message)
    return declared_length


def _read_bounded(conn: _PinnedHTTPConnection, resp: http.client.HTTPResponse,
                  max_bytes: int, deadline: float, *,
                  error_class=LocalGradioError,
                  size_error_class=LocalGradioValidationError,
                  size_message="Gradio response exceeds size limit"):
    declared_length = _parse_declared_content_length(
        resp, max_bytes,
        size_error_class=size_error_class,
        size_message=size_message,
    )

    chunks = []
    total = 0
    while True:
        conn.refresh_socket_timeout()
        try:
            chunk = resp.read1(_READ_CHUNK) if hasattr(resp, "read1") else resp.read(_READ_CHUNK)
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            raise _classify_transport_exception(exc, conn.expired, deadline, error_class, mid_transfer=True) from exc
        if conn.expired or time.monotonic() >= deadline:
            raise error_class("Deadline exceeded")
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise size_error_class(size_message)
        chunks.append(chunk)
    if declared_length is not None and total != declared_length:
        raise error_class("Incomplete HTTP response")
    if not getattr(resp, "chunked", False) and declared_length is not None and getattr(resp, "length", 0) not in (None, 0):
        raise error_class("Incomplete HTTP response")
    return b"".join(chunks)


def request_json(endpoint: LoopbackEndpoint, path: str, deadline: float, *,
                 method: str = "GET", data=None,
                 error_class=LocalGradioError,
                 validation_class=LocalGradioValidationError):
    conn, resp = _open_direct(
        endpoint, path, deadline, method=method, data=data,
        error_class=error_class, redirect_class=validation_class,
    )
    try:
        raw = _read_bounded(
            conn, resp, MAX_JSON, deadline,
            error_class=error_class,
            size_error_class=validation_class,
            size_message="Gradio JSON response exceeds size limit",
        )
    finally:
        try:
            resp.close()
        except OSError:
            pass
        conn.abort_transport()
    try:
        return json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise validation_class("Invalid Gradio JSON") from exc


def call_gradio_sse(endpoint: LoopbackEndpoint, endpoint_name: str, data, deadline: float, *,
                    error_class=LocalGradioQueueError,
                    validation_class=LocalGradioValidationError):
    event = request_json(
        endpoint, f"/gradio_api/call/{endpoint_name}", deadline,
        method="POST", data={"data": data},
        error_class=error_class, validation_class=validation_class,
    )
    event_id = event.get("event_id") if isinstance(event, dict) else None
    if not isinstance(event_id, str) or not re.fullmatch(r"[\w-]{1,128}", event_id):
        raise error_class("Gradio queue returned no valid event_id")
    sse_path = f"/gradio_api/call/{endpoint_name}/" + urllib.parse.quote(event_id, safe="")
    conn, resp = _open_direct(
        endpoint, sse_path, deadline, method="GET",
        error_class=error_class, redirect_class=validation_class,
    )
    try:
        return _consume_sse_response(
            conn, resp, deadline,
            error_class=error_class, validation_class=validation_class,
        )
    finally:
        try:
            resp.close()
        except OSError:
            pass
        conn.abort_transport()


_NO_EVENT = object()


def _consume_sse_response(conn: _PinnedHTTPConnection, resp: http.client.HTTPResponse,
                          deadline: float, *, error_class=LocalGradioQueueError,
                          validation_class=LocalGradioValidationError):
    """Incrementally parse SSE under strict line, event, stream, and wall-clock bounds."""
    declared_length = _parse_declared_content_length(
        resp, MAX_SSE_STREAM,
        size_error_class=validation_class,
        size_message="Gradio SSE stream exceeds size limit",
    )
    stream_bytes = 0
    line_buf = bytearray()
    event_name = ""
    data_lines = []
    event_data_bytes = 0

    def verify_fixed_length_completion():
        nonlocal stream_bytes
        if declared_length is None:
            return
        while not (stream_bytes == declared_length and getattr(resp, "length", 0) in (None, 0)):
            conn.refresh_socket_timeout()
            try:
                tail = resp.read1(_READ_CHUNK) if hasattr(resp, "read1") else resp.read(_READ_CHUNK)
            except (OSError, TimeoutError, http.client.HTTPException) as exc:
                raise _classify_transport_exception(exc, conn.expired, deadline, error_class, mid_transfer=True) from exc
            if conn.expired or time.monotonic() >= deadline:
                raise error_class("Deadline exceeded")
            if not tail:
                break
            stream_bytes += len(tail)
            if stream_bytes > MAX_SSE_STREAM:
                raise validation_class("Gradio SSE stream exceeds size limit")
        if stream_bytes != declared_length or getattr(resp, "length", 0) not in (None, 0):
            raise error_class("Incomplete HTTP response")

    def dispatch_event():
        nonlocal event_name, data_lines, event_data_bytes
        if not data_lines and not event_name:
            return _NO_EVENT
        name = event_name
        payload = "\n".join(data_lines)
        event_name = ""
        data_lines = []
        event_data_bytes = 0
        if name == "complete":
            try:
                return json.loads(payload)
            except (UnicodeError, ValueError) as exc:
                raise validation_class("Invalid Gradio completion JSON") from exc
        if name == "error":
            raise error_class("Gradio server reported an error")
        if name == "failed":
            raise error_class("Gradio job failed")
        # "heartbeat", "queued", "generating", "processing", "started", and unknown
        # events never reset or extend the single wall-clock deadline.
        return _NO_EVENT

    def handle_line(raw_line: bytes):
        nonlocal event_name, event_data_bytes
        try:
            text = raw_line.rstrip(b"\r\n").decode("utf-8", "strict")
        except UnicodeDecodeError as exc:
            raise validation_class("Invalid UTF-8 in Gradio SSE stream") from exc
        if text == "":
            return dispatch_event()
        if text.startswith(":"):
            return _NO_EVENT
        if text.startswith("event:"):
            event_name = text[6:].strip()
        elif text.startswith("data:"):
            part = text[5:].strip()
            added = len(part.encode("utf-8")) + (1 if data_lines else 0)
            if event_data_bytes + added > MAX_SSE_EVENT:
                raise validation_class("Gradio SSE event exceeds size limit")
            event_data_bytes += added
            data_lines.append(part)
        return _NO_EVENT

    while True:
        conn.refresh_socket_timeout()
        try:
            chunk = resp.read1(_READ_CHUNK) if hasattr(resp, "read1") else resp.read(_READ_CHUNK)
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            raise _classify_transport_exception(exc, conn.expired, deadline, error_class, mid_transfer=True) from exc
        if conn.expired or time.monotonic() >= deadline:
            raise error_class("Deadline exceeded")
        if not chunk:
            break
        stream_bytes += len(chunk)
        if stream_bytes > MAX_SSE_STREAM:
            raise validation_class("Gradio SSE stream exceeds size limit")
        start = 0
        while start < len(chunk):
            nl = chunk.find(b"\n", start)
            if nl == -1:
                tail = chunk[start:]
                if len(line_buf) + len(tail) > MAX_SSE_LINE:
                    raise validation_class("Gradio SSE line exceeds size limit")
                line_buf.extend(tail)
                break
            segment = chunk[start : nl + 1]
            if len(line_buf) + len(segment) > MAX_SSE_LINE:
                raise validation_class("Gradio SSE line exceeds size limit")
            if line_buf:
                line_buf.extend(segment)
                raw_line = bytes(line_buf)
                line_buf.clear()
            else:
                raw_line = segment
            completed = handle_line(raw_line)
            if completed is not _NO_EVENT:
                verify_fixed_length_completion()
                return completed
            start = nl + 1

    if line_buf:
        if len(line_buf) > MAX_SSE_LINE:
            raise validation_class("Gradio SSE line exceeds size limit")
        # Validate encoding of partial trailing bytes; never treat an unterminated
        # event at EOF as a complete SSE message.
        handle_line(bytes(line_buf))
    if declared_length is not None and (stream_bytes != declared_length or getattr(resp, "length", 0) not in (None, 0)):
        raise error_class("Incomplete HTTP response")
    raise error_class("Gradio queue ended: stream closed before completion")


def resolve_file_target(endpoint: LoopbackEndpoint, value, *,
                        error_class=LocalGradioValidationError):
    if isinstance(value, dict):
        url = value.get("url")
        path = value.get("path")
    else:
        url, path = None, value
    if not url and isinstance(path, str):
        url = "/gradio_api/file=" + urllib.parse.quote(path, safe="/")
    if not isinstance(url, str):
        raise error_class("Gradio file result has no URL/path")
    if url.startswith("/"):
        url = endpoint.canonical_url + url
    try:
        parsed = urllib.parse.urlsplit(url)
        scheme = parsed.scheme
        hostname = parsed.hostname
        parsed_port = parsed.port or (80 if scheme == "http" else None)
        username = parsed.username
        password = parsed.password
        parsed_path = parsed.path
        parsed_query = parsed.query
    except ValueError as exc:
        raise error_class("Unexpected or nonlocal Gradio download URL") from exc
    if (
        scheme != "http"
        or hostname != endpoint.hostname
        or parsed_port != endpoint.port
        or username
        or password
        or not parsed_path.startswith(("/gradio_api/file=", "/file="))
    ):
        raise error_class("Unexpected or nonlocal Gradio download URL")
    return parsed_path + (f"?{parsed_query}" if parsed_query else "")


def download_mp3(endpoint: LoopbackEndpoint, request_target: str, deadline: float):
    conn, resp = _open_direct(
        endpoint, request_target, deadline, method="GET",
        error_class=LocalGradioDownloadError,
        redirect_class=LocalGradioValidationError,
    )
    try:
        data = _read_bounded(
            conn, resp, MAX_MP3, deadline,
            error_class=LocalGradioDownloadError,
            size_error_class=LocalGradioValidationError,
            size_message="MP3 exceeds size limit",
        )
    finally:
        try:
            resp.close()
        except OSError:
            pass
        conn.abort_transport()
    validate_mp3(data)
    return data


def get_named_endpoint(info, names):
    named = info.get("named_endpoints", {}) if isinstance(info, dict) else {}
    if not isinstance(named, dict):
        return None
    for name in names:
        ep = named.get(name)
        if isinstance(ep, dict):
            return ep
    return None


def fetch_gradio_info(endpoint: LoopbackEndpoint, deadline: float):
    try:
        return request_json(
            endpoint, "/gradio_api/info", deadline,
            error_class=LocalGradioProbeError,
            validation_class=LocalGradioProbeError,
        )
    except LocalGradioProbeError:
        remaining_deadline(deadline, LocalGradioProbeError)
        return request_json(
            endpoint, "/info", deadline,
            error_class=LocalGradioProbeError,
            validation_class=LocalGradioProbeError,
        )


def validate_mp3(data):
    """Reject empty/truncated/non-MP3 output using MPEG frame structure."""
    if not isinstance(data, bytes) or not 128 <= len(data) <= MAX_MP3:
        raise LocalGradioValidationError("Empty or oversized MP3")
    offset = 0
    if data.startswith(b"ID3") and len(data) >= 10:
        offset = (
            10
            + ((data[6] & 127) << 21)
            + ((data[7] & 127) << 14)
            + ((data[8] & 127) << 7)
            + (data[9] & 127)
        )
    for pos in range(offset, min(offset + 4096, len(data) - 4)):
        header = int.from_bytes(data[pos : pos + 4], "big")
        if header >> 21 != 0x7FF:
            continue
        version = (header >> 19) & 3
        layer = (header >> 17) & 3
        bitrate_index = (header >> 12) & 15
        sample_index = (header >> 10) & 3
        if version == 1 or layer != 1 or bitrate_index in (0, 15) or sample_index == 3:
            continue
        rates = (44100, 48000, 32000)
        sample = rates[sample_index] // (1 if version == 3 else 2 if version == 2 else 4)
        bitrates = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
        bitrate = (
            bitrates[bitrate_index] * 1000
            if version == 3
            else (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)[bitrate_index] * 1000
        )
        frame_len = (144 if version == 3 else 72) * bitrate // sample + ((header >> 9) & 1)
        next_pos = pos + frame_len
        if frame_len > 4 and next_pos + 2 <= len(data) and data[next_pos] == 0xFF and data[next_pos + 1] & 0xE0 == 0xE0:
            return
    raise LocalGradioValidationError("MP3 frame structure validation failed")

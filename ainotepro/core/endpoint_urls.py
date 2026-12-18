"""Single-service URL routing for Text providers.

Models discovery is derived from the chat route; a query or fragment makes
that derivation ambiguous and must not be copied into a different API request.
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit, urlunsplit


def normalize_local_server_address(value: str) -> str:
    """Accept a local server root, /v1 root, or a known complete API route."""
    raw = (value or "").strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw
    path = parts.path.rstrip("/")
    for suffix in ("/v1/chat/completions", "/chat/completions",
                   "/v1/models", "/models", "/api/chat", "/api/tags"):
        if path.endswith(suffix):
            path = path[:-len(suffix)].rstrip("/")
            break
    if path.endswith("/v1"):
        path = path[:-len("/v1")]
    return urlunsplit((parts.scheme, parts.netloc, path.rstrip("/"),
                       parts.query, parts.fragment))


def local_chat_endpoint(value: str) -> str:
    """Build one /v1/chat/completions suffix before any query or fragment."""
    server = normalize_local_server_address(value)
    parts = urlsplit(server)
    path = parts.path.rstrip("/") + "/v1/chat/completions"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def legacy_chat_endpoint(base_url: str) -> str:
    """Preserve the old base_url route rule, including any path prefix."""
    base = (base_url or "").strip()
    if not base:
        return ""
    parts = urlsplit(base)
    path = parts.path.rstrip("/")
    suffix = ("/chat/completions" if path.endswith(("/v1", "/v1beta/openai"))
              else "/v1/chat/completions")
    return urlunsplit((parts.scheme, parts.netloc, path + suffix,
                       parts.query, parts.fragment))


def models_endpoint_from_chat(chat_url: str) -> str:
    """Derive Models only when the Chat URL has no ambiguous query/fragment."""
    try:
        parts = urlsplit((chat_url or "").strip())
        path = parts.path.rstrip("/")
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.query or parts.fragment
                or not path.endswith("/chat/completions")):
            return ""
        # Invalid authority syntax, including malformed ports, fails closed.
        _ = parts.port
        new_path = path[:-len("/chat/completions")] + "/models"
        return urlunsplit((parts.scheme, parts.netloc, new_path, "", ""))
    except ValueError:
        return ""


CUSTOM_ENDPOINT_PREFIX = "custom_endpoint:"
OPENAI_COMPATIBLE_FORMAT = "openai_compatible"
ANTHROPIC_COMPATIBLE_FORMAT = "anthropic_compatible"
CUSTOM_API_FORMATS = (OPENAI_COMPATIBLE_FORMAT, ANTHROPIC_COMPATIBLE_FORMAT)
MAX_CUSTOM_BASE_URL_LEN = 2048


def is_custom_endpoint_provider(provider_key: object) -> bool:
    """Return True if *provider_key* identifies a saved Custom Endpoint."""
    return isinstance(provider_key, str) and provider_key.startswith(CUSTOM_ENDPOINT_PREFIX)


def custom_endpoint_id_from_provider(provider_key: object) -> str | None:
    """Extract the Custom Endpoint ID from a provider key, or None."""
    if not is_custom_endpoint_provider(provider_key):
        return None
    endpoint_id = str(provider_key)[len(CUSTOM_ENDPOINT_PREFIX):]
    return endpoint_id or None


def custom_endpoint_provider_key(endpoint_id: str) -> str:
    """Build the provider key for a Custom Endpoint ID."""
    return f"{CUSTOM_ENDPOINT_PREFIX}{endpoint_id}"


def _is_allowed_http_host(host: str) -> bool:
    """Allow plain HTTP only for localhost and loopback/private/link-local IPs."""
    if host.lower() == "localhost":
        return True
    if "%" in host:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return (
        not addr.is_unspecified
        and not addr.is_multicast
        and (addr.is_loopback or addr.is_private or addr.is_link_local)
    )


def validate_custom_base_url(value: object) -> tuple[str, str, str]:
    """Validate a Custom Endpoint URL and return (scheme, authority, path)."""
    if not isinstance(value, str):
        raise ValueError("Base URL must be a string")
    raw = value.strip()
    if not raw:
        raise ValueError("Base URL is required")
    if len(raw) > MAX_CUSTOM_BASE_URL_LEN:
        raise ValueError(f"Base URL must be at most {MAX_CUSTOM_BASE_URL_LEN} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 or ch.isspace() for ch in raw):
        raise ValueError("Base URL must not contain whitespace or control characters")
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("Base URL must use http:// or https://")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("Base URL must not include userinfo")
    if parts.query or parts.fragment or "?" in raw or "#" in raw:
        raise ValueError("Base URL must not include query parameters or fragments")
    host = parts.hostname
    if not host:
        raise ValueError("Base URL must include a valid host")
    port = parts.port
    if port is not None and not (1 <= port <= 65535):
        raise ValueError("Base URL port is out of range")
    if scheme == "http" and not _is_allowed_http_host(host):
        raise ValueError(
            "HTTP Base URLs are only allowed for localhost or loopback/private/link-local IP addresses; "
            "use HTTPS for remote or named hosts"
        )
    authority_host = f"[{host}]" if ":" in host else host
    authority = f"{authority_host}:{port}" if port is not None else authority_host
    return scheme, authority, parts.path.rstrip("/")


def normalize_custom_base_url(value: object, api_format: str) -> str:
    """Normalize a user-entered Custom Endpoint Base URL according to api_format."""
    if api_format not in CUSTOM_API_FORMATS:
        raise ValueError("Unsupported Custom Endpoint API format")
    scheme, authority, path = validate_custom_base_url(value)
    if api_format == OPENAI_COMPATIBLE_FORMAT:
        if path.endswith("/chat/completions"):
            normalized_path = path[:-len("/chat/completions")].rstrip("/")
        elif path.endswith("/models"):
            normalized_path = path[:-len("/models")].rstrip("/")
        elif path == "":
            normalized_path = "/v1"
        else:
            normalized_path = path
    else:
        normalized_path = path
        for suffix in ("/v1/messages", "/v1/models", "/messages", "/models", "/v1"):
            if normalized_path.endswith(suffix):
                normalized_path = normalized_path[:-len(suffix)].rstrip("/")
                break
    return urlunsplit((scheme, authority, normalized_path, "", ""))


def _validated_saved_custom_base(saved_base_url: object) -> str:
    scheme, authority, path = validate_custom_base_url(saved_base_url)
    return urlunsplit((scheme, authority, path, "", ""))


def custom_openai_chat_endpoint(saved_base_url: object) -> str:
    """Derive the OpenAI-compatible chat route directly from a saved Base URL."""
    return f"{_validated_saved_custom_base(saved_base_url)}/chat/completions"


def custom_openai_models_endpoint(saved_base_url: object) -> str:
    """Derive the OpenAI-compatible models route directly from a saved Base URL."""
    return f"{_validated_saved_custom_base(saved_base_url)}/models"


def custom_anthropic_messages_endpoint(saved_base_url: object) -> str:
    """Derive the Anthropic-compatible messages route directly from a saved Base URL."""
    return f"{_validated_saved_custom_base(saved_base_url)}/v1/messages"


def custom_anthropic_models_endpoint(saved_base_url: object) -> str:
    """Derive the Anthropic-compatible models route directly from a saved Base URL."""
    return f"{_validated_saved_custom_base(saved_base_url)}/v1/models"

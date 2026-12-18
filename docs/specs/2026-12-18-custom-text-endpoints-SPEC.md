# AINotePro Custom Text Endpoints — Candidate SPEC

**Status:** ACCEPTED — implementation merged in `ed2b93c`; release record: [`2026-12-18-v1.5.0-implementation-record.md`](../reports/2026-12-18-v1.5.0-implementation-record.md)  
**Date:** 2026-12-18  
**Source investigation baseline:** `ab9977804ab292583a289bf1f044cc8b07c6e060`  
**Branch:** `spec/custom-text-endpoints`

This document defines the candidate design contract only. It does **not** authorize feature implementation, test modifications, PR creation, merging to `main`, tagging, release, GitHub Actions usage, or testing against a real user Anki profile.

---

## 1. Product Goal and Confirmed Decisions

AINotePro’s Text tab gains a **Custom Endpoint…** capability so users can save, edit, delete, and select multiple user-configured Text model endpoints while reusing AINotePro’s existing transport, diagnostics, async worker, cancellation, and batch generation infrastructure.

All product decisions (including D01–D05) are fixed for this candidate SPEC:

1. The Text Provider selector (`service_combo`) includes a `Custom Endpoint…` management entry.
2. Selecting `Custom Endpoint…` opens an independent modal management window rather than expanding configuration fields directly inside the main Text tab.
3. Users may save multiple Custom Endpoints with no artificial count cap (no 3- or 5-endpoint limit).
4. Each Custom Endpoint stores at least: `Name`, `API format`, `Base URL`, `API Key`, and `Selected Model` (plus standard per-provider Text preferences `temperature` and `reasoning_by_model`).
5. `API format` allows only two values:
   - `OpenAI-compatible` (`openai_compatible`)
   - `Anthropic-compatible` (`anthropic_compatible`)
6. Arbitrary HTTP request builders, custom headers, custom URL paths, custom JSON body templates, custom SSE parsers, or a third protocol format are prohibited.
7. Available models are populated exclusively via explicit **Refresh Models**; arbitrary manual model name typing is disabled in normal usage. Saved models remain visible and immediately usable across Anki restarts and re-selections without requiring a startup network refresh.
8. Each saved Custom Endpoint appears as a selectable item in the main Text Provider selector formatted as `Custom · <Endpoint Name>`.
9. `Custom Endpoint…` is strictly a management trigger, never a runnable or persisted Text Provider.
10. Deleting a Custom Endpoint removes only that endpoint’s configuration and Schema state. It never deletes Text Prompts, Audio Profiles, private Library data, GitHub Settings, GitHub credentials, or generated note content.
11. Deleting the currently active Custom Endpoint safely falls back to the built-in default Text Provider (`"openai"` / `OpenAI`).
12. Custom Endpoint API Keys continue to be stored in `user_files/user_config.json` (matching existing Text Providers), never in `github_credentials.py` or a new OS keychain mechanism. Empty API Keys are permitted for local unauthenticated servers.
13. Custom Endpoints never enter private GitHub Library snapshots, Prompt/Audio Profile import/export, Public Resource import, GitHub Settings, or GitHub Credentials.
14. No new third-party dependencies, external servers, background daemons, or GitHub Actions workflows may be added.

---

## 2. Source-Code Baseline and Protocol Reuse Contract

### 2.1 Verified Baseline Facts (`ab9977804ab292583a289bf1f044cc8b07c6e060`)

Direct inspection of the fixed baseline established the following facts:

- `ainotepro/services/text/` contains only `openai_text.py`, `ollama_text.py`, `_protocol.py`, and `_diagnostics.py`. **`anthropic_text.py` does not exist** at this baseline.
- `ainotepro/services/provider_factory.py` routes all 12 providers in `OPENAI_COMPATIBLE_TEXT_PROVIDERS`—including built-in `"anthropic"`—to `OpenAITextProvider`, and `"ollama"` to `OllamaTextProvider`.
- `ainotepro/provider_presets.py` maps built-in `"anthropic"` to `https://api.anthropic.com/v1/chat/completions` and places `"anthropic"` in `NO_MODELS_ENDPOINT_PROVIDERS = frozenset({"anthropic", "zhipu"})`.
- Built-in `"openai"` is the canonical default and fallback Text Provider in both `ainotepro/config/manager.py` (`_get_default_config()` and `_prune_removed_config_keys()`) and `ainotepro/ui/text_tab.py` (`_build_ui()`).
- `ainotepro/config/manager.py::_prune_removed_config_keys()` deletes legacy `text.custom_providers` and resets any `text.provider` starting with `"custom:"` to `"openai"` on load and `save_all()`.

### 2.2 Protocol Reuse Matrix (D01, D05)

Built-in `"anthropic"` in `PROVIDER_PRESETS` and `OPENAI_COMPATIBLE_TEXT_PROVIDERS` **must remain untouched**. Custom Endpoints route by `api_format` through `create_provider("text", provider_key, config)` without disguising Anthropic-compatible endpoints as OpenAI-compatible and without duplicating Provider frameworks, diagnostics, async workers, or batch coordinators:

| API format | Provider Implementation | Model List Method | Text / Vision Generation Methods | Streaming Response Handling |
|---|---|---|---|---|
| `OpenAI-compatible` (`openai_compatible`) | Reuse existing `OpenAITextProvider` (`ainotepro/services/text/openai_text.py`) | `OpenAITextProvider.list_models(config)` (`GET <base>/models`) | `generate`, `generate_response`, `generate_image_response`, `generate_with_image` (`POST <base>/chat/completions`) | Existing `parse_sse()` in `_protocol.py` (`iter_content(chunk_size=1)`) + existing `stream-unsupported` non-stream fallback |
| `Anthropic-compatible` (`anthropic_compatible`) | New minimal `AnthropicTextProvider` (`ainotepro/services/text/anthropic_text.py`) implementing `TextProvider` | `AnthropicTextProvider.list_models(config)` (`GET <base>/v1/models`) | `generate`, `generate_response`, `generate_image_response`, `generate_with_image` (`POST <base>/v1/messages`) | New minimal `parse_anthropic_sse()` in `_protocol.py` reusing `_iter_lines`, `_finish`, `StreamServiceError`, `TextResponse` + `stream-unsupported` fallback |

### 2.3 Wire Protocol Differences and Anthropic Adapter Contract

`OpenAI-compatible` and `Anthropic-compatible` differ beyond Base URL suffixes:

- **Request Paths**: OpenAI-compatible uses `<saved_base>/chat/completions` and `<saved_base>/models` (normalized from user input per Section 6.1); Anthropic-compatible uses `<saved_base>/v1/messages` and `<saved_base>/v1/models`.
- **Auth & Version Headers**:
  - OpenAI-compatible: `Authorization: Bearer <api_key>` (omitted when empty) and `Content-Type: application/json`.
  - Anthropic-compatible: `x-api-key: <api_key>` (omitted when empty), `anthropic-version: 2023-06-01`, and `Content-Type: application/json`.
- **Request Body**:
  - OpenAI-compatible: `model`, `temperature`, `messages`, `stream`, optional `reasoning_effort` (mapped from `reasoning_by_model`), optional `response_format` (`json_schema`).
  - Anthropic-compatible: `model`, `max_tokens` (required integer; fixed safe default `4096`), `temperature`, `messages`, `stream`. Must **not** send any undefined `thinking`, `beta`, `reasoning`, or `reasoning_effort` override parameters. For OCR (`generate_image_response`), `data:<media_type>;base64,<b64>` images map to Anthropic content blocks (`{"type": "image", "source": {"type": "base64", "media_type": ..., "data": ...}}`).
- **Model List Response**:
  - Both formats parse `{"data": [{"id": "<model_id>", ...}, ...]}` sorted ascending; empty or malformed responses raise explicit errors without corrupting saved state.
- **SSE Events, Completion, & Finish Mapping**:
  - `parse_anthropic_sse()` handles `message_start`, `content_block_start`, `content_block_delta` (`delta.type == "text_delta"` -> `content`; `delta.type == "thinking_delta"` -> `reasoning`), `message_delta` (`delta.stop_reason`, `usage`), `message_stop`, `ping`, and `error` (`StreamServiceError`).
  - **Protocol completion marker**: Streaming success for `Anthropic-compatible` **must** require the native `message_stop` event (`protocol_complete=True`). Connection close/EOF, `ping`, `message_delta`, or receiving text blocks alone must leave `protocol_complete=False` and fail as an incomplete protocol error.
  - `_finish()` maps Anthropic `stop_reason` `"end_turn"` / `"stop_sequence"` -> `"normal"`, `"max_tokens"` -> `"output_limit"`, `"refusal"` -> `"other"`, and unknown values -> `"unknown"`.
- **Non-Streaming Fallback (`Anthropic-compatible`)**:
  - When streaming fails with `category == "stream-unsupported"`, the fallback request **must** send `"stream": false` (and remember the compatibility key in memory for the current batch only, matching `OpenAITextProvider`).
  - Non-streaming responses **must** be parsed from native Anthropic Messages JSON (never OpenAI `choices[0].message`):
    1. Verify top-level JSON is a valid message `dict` (`type == "message"`, not `type == "error"`, and no non-null `"error"`).
    2. Verify `content` is a `list` of block `dict`s; concatenate every `type == "text"` block’s string `"text"` field in order (and optionally collect `type == "thinking"` string `"thinking"` fields for diagnostic reasoning); reject missing, non-list, or malformed `content`, or missing/non-string block text, and fail if no valid text block is present (unless `finish == "other"`).
    3. Verify `stop_reason` is a present non-empty `str` and map it via `_finish(stop_reason)`.
    4. Read `usage` when present as a `dict` (`input_tokens`, `output_tokens`).
    5. Construct `TextResponse(..., protocol_complete=True, ...)`.
    6. Missing or malformed `content`, missing or invalid `stop_reason`, or error response objects must fail and never report success.
- **JSON Schema on Anthropic-compatible**:
  - Anthropic `/v1/messages` does not accept OpenAI `response_format: {"type": "json_schema", ...}`. When `config.get("json_schema")` is present on `AnthropicTextProvider`, it fails closed by raising `ProviderRequestError("schema-unsupported", None, "schema_unsupported", "Anthropic-compatible endpoints do not support OpenAI JSON Schema output.")` before dispatch, keeping the live Schema probe Off safely while Easy/OCR/Advanced Schema-Off/JSONL continue working normally.
- **Shared Cross-Cutting Infrastructure**:
  - Both implementations use `start_gate`, `diagnostic_call`, `SafeStreamLog`, `request_started`, `request_http_returned`, `request_finished`, `request_failed`, `ProviderRequestError`, `(15, 300 if stream else 900)` timeouts, `TextResponse`, `AsyncTask`, and `BatchRequestGate`.

---

## 3. Data Model, Persistence, Deletion, and Fallback

### 3.1 Storage Namespace and Legacy Non-Collision

Custom Endpoints are stored inside `user_files/user_config.json` via `ConfigManager` atomic writes (`_replace_raw()` / `_atomic_write()`):

- **Namespace**: `text.custom_endpoints` (a JSON object mapping `<id>` -> endpoint record).
- **Active provider key**: `text.provider = "custom_endpoint:<id>"` when a Custom Endpoint is active.
- **Legacy safety**: `_prune_removed_config_keys()` continues pruning pre-1.0 `text.custom_providers` and `custom:*` provider keys without touching `text.custom_endpoints` or `custom_endpoint:*`.

### 3.2 Endpoint Record Schema and Validation

Each entry under `text.custom_endpoints[<uuid4>]` has:

| Field | Type & Rule |
|---|---|
| Key (`<id>`) | Lowercase UUIDv4 string (`uuid.uuid4()`); generated once on Add and preserved across edits and renames. |
| `name` | Trimmed non-empty string, `1..100` chars, single-line (no `\r`, `\n`, or ASCII control chars). Uniqueness enforced case-insensitively and NFC-normalized using `profile_name_key()` across all saved Custom Endpoints. |
| `api_format` | Strictly `"openai_compatible"` or `"anthropic_compatible"`. |
| `base_url` | Canonical normalized HTTP/HTTPS base URL (Section 6.1), max `2048` chars. |
| `api_key` | String (`""` allowed for unauthenticated local services), max `4096` chars; stored in `user_files/user_config.json` (D02). |
| `model` | Non-empty string selected from Refresh Models output, max `256` chars. |
| `temperature` | Finite float clamped to `[0.0, 2.0]`, default `0.5`. |
| `reasoning_by_model` | Dict `{model_id: mode}` (`off` / `low` / `medium` / `high` / `default`), default `{}`. Retained in the Endpoint record for uniform config structure; mapped to `reasoning_effort` for `openai_compatible` and unused/never sent for `anthropic_compatible`. |

There is **no** count cap on `text.custom_endpoints`. To prevent malformed or corrupted writes without capping endpoint count, `ConfigManager` enforces the per-field bounds above and refuses writes whose serialized `user_config.json` exceeds a defensive 2 MiB integrity ceiling.

### 3.3 Deletion and Default Fallback

- Deleting an endpoint removes only `text.custom_endpoints[id]` and invalidates any `text.schema_models` records whose `provider == f"custom_endpoint:{id}"` (plus increments `text.schema_generation`).
- If `text.provider == f"custom_endpoint:{id}"`, the same atomic `_replace_raw()` transaction resets `text.provider = "openai"`.
- On startup, config load, or provider lookup, if `text.provider` references a missing, malformed, or deleted `custom_endpoint:<id>`, `ConfigManager` / `TextTab` safely falls back to `"openai"` (`OpenAI`) without throwing or mutating other settings.
- `ConfigManager.restore_provider_defaults()` only accepts built-in `PROVIDER_PRESETS`; calling it for a Custom Endpoint is a no-op / disabled in UI.

---

## 4. JSON Schema Identity and Invalidation

`ConfigManager` resolves `"custom_endpoint:<id>"` cleanly across `get_provider_config()`, `set_provider_config()`, `schema_model_state()`, `set_schema_model_state()`, and `confirm_schema_model_state()`:

- `_schema_endpoint_identity("custom_endpoint:<id>", cfg)` computes a SHA-256 hex digest over:
  ```text
  <api_format> + "\0" + <canonical_normalized_base_url>
  ```
  Raw URLs and credentials are never persisted in `text.schema_models`.
- Changing `base_url` or `api_format` in `CustomEndpointsDialog`, or deleting the endpoint, marks all `text.schema_models` entries for `provider == f"custom_endpoint:{id}"` as `enabled=False, verified=False` and increments `text.schema_generation`.
- Editing only `name`, `api_key`, `temperature`, or `reasoning_by_model` keeps `base_url` and `api_format` unchanged, preserving the Schema identity hash.
- Any in-flight JSON Schema live probe validates `(expected_identity, expected_generation)` via `confirm_schema_model_state()` before enabling; stale probes fail to commit and cannot corrupt state.

---

## 5. Main UI and Independent Management Window Contract

### 5.1 Main `TextTab` Responsibilities

- **Provider Dropdown (`service_combo`)**:
  - Retains `Cloud` and `Local` groups unchanged, followed by a `Custom` separator + non-selectable `Custom` section header.
  - Lists saved endpoints sorted case-insensitively by display name as `Custom · <Endpoint Name>` with item data `"custom_endpoint:<id>"`.
  - Ends with the action entry `Custom Endpoint…` with sentinel item data `"__manage_custom_endpoints__"`.
  - Selecting `Custom Endpoint…` immediately opens `CustomEndpointsDialog` and restores the previous valid selection if the manager closes without activating/creating an endpoint (or falls back to `OpenAI` if the previous active endpoint was deleted). `"__manage_custom_endpoints__"` is never saved to `text.provider`, and `Refresh`, `Check`, `JSON Schema`, and `Generate` refuse execution if no runnable provider is active.
- **Main Form Display for Active Custom Endpoint**:
  - Immediately displays saved `Base URL` (read-only), masked `API Key` (read-only with existing `🔒` reveal toggle), `Model` (non-editable `model_combo.setEditable(False)` showing the saved `model` immediately without startup Refresh), `Temperature`, `Reasoning`, and `JSON Schema`.
  - **Reasoning control (`reasoning_combo`) by `api_format`**:
    - `OpenAI-compatible`: remains enabled and continues using the existing `reasoning_by_model` -> `reasoning_effort` mapping.
    - `Anthropic-compatible`: `reasoning_combo` **must** be disabled, display `Model Default`, and show a tooltip explicitly explaining that `Anthropic-compatible` endpoints do not provide an AINotePro Reasoning override in this release.
  - `Restore Default LLM Parameters` (`restore_llm_button`) is disabled when a Custom Endpoint is selected.
  - Clicking main `Refresh` runs `list_models` asynchronously for the active Custom Endpoint’s `api_format`; on success it populates `model_combo` and keeps/selects a valid model; on failure it shows a safe warning and keeps the saved model intact.
  - `Check` and `Generate` (Easy, OCR, Advanced, Batch) route through `create_provider("text", "custom_endpoint:<id>", cfg)` using the saved endpoint’s `api_format`, `base_url`, `api_key`, and `model`.

### 5.2 Independent Management Window (`CustomEndpointsDialog`, D04)

Opened modally from `Custom Endpoint…`, `CustomEndpointsDialog` contains **only** the following controls:

- Saved **Endpoint list** (showing each saved endpoint’s name + protocol summary).
- Action buttons: **Add**, **Edit**, **Delete**, **Save**, **Cancel**.
- Editor fields: **Name**, **API format** (`OpenAI-compatible` / `Anthropic-compatible`), **Base URL**, **API Key** (masked `Password` mode by default with reveal toggle), **Selected Model** (non-editable `QComboBox`), and **Refresh Models**.

No groups, tags, manual sort-order editor, import/export, GitHub sync, endpoint history, automatic connection test, automatic health check, automatic failover, or sharing marketplace controls may be added.

#### Behavioral Rules

1. **Add Flow**: Starts with empty `Name`, default `API format` (`OpenAI-compatible`), empty `Base URL`, empty `API Key`, empty non-editable `Selected Model` list, and **Save** disabled until `Refresh Models` yields ≥ 1 model and a valid model is selected.
2. **Edit Flow & Model Retention (D03)**:
   | Modified Fields | Saved Model Behavior |
   |---|---|
   | Only `Name` | Kept; Save allowed without Refresh |
   | Only `API Key` | Kept; Save allowed without Refresh |
   | Only `Temperature` or `Reasoning` (in main `TextTab`; `Reasoning` applies to `OpenAI-compatible` only) | Kept |
   | `Base URL` changed (even if reverted text differs after normalization) | Model list & selection cleared; Save blocked until `Refresh Models` succeeds |
   | `API format` changed | Model list & selection cleared; Save blocked until `Refresh Models` succeeds |
3. **Empty Model List**: Saving is blocked whenever the model list is empty or no model is selected.
4. **Refresh Models Failure**: Displays a non-credential-leaking warning and **leaves any previously saved Endpoint configuration on disk completely untouched**.
5. **Delete Flow**: Prompts for confirmation. When deleting the currently active endpoint, the confirmation explicitly warns that the active Text Provider will fall back to `OpenAI` and that Prompts, Audio Profiles, Library, GitHub settings, and notes are unaffected. After confirmation, `ConfigManager` deletes atomically and the dialog/main `TextTab` updates immediately.
6. **Busy / Disabled State**: While reading config, running `Refresh Models`, or saving, the Endpoint list, Add/Edit/Delete/Save/Refresh buttons, and editor fields are disabled (Cancel/Close remains responsive to cancel/close safely).
7. **Stale Callback & Lifecycle Safety**:
   - `Refresh Models` runs in `AsyncTask` (retained in a worker set until `finished`) with a monotonic request serial and closing flag.
   - Closing `CustomEndpointsDialog`, clicking Cancel, switching selected endpoint, or changing `API format` / `Base URL` increments the serial so any late `finished_ok` / `failed` signal cannot mutate the editor, model dropdown, or saved config.
   - In `TextTab`, switching providers, opening `CustomEndpointsDialog`, or closing the main dialog invalidates in-flight `Refresh` / `Check` / `Schema` probes via `_invalidate_provider_action()` / `_stop_schema_probe()` / `_abandon_advanced_task()`.

---

## 6. Base URL Normalization, Model Refresh, and Security Boundaries

### 6.1 Base URL Validation and Normalization

- **Allowed Schemes & Hosts**:
  - `http://` is permitted for loopback (`127.0.0.1`, `localhost`, `[::1]`), LAN, and self-hosted local servers.
  - `https://` is permitted for remote, proxy, and self-hosted HTTPS services.
- **Rejected Inputs**:
  - Missing/unsupported scheme (anything other than `http` or `https`), missing hostname, invalid port syntax, whitespace/control characters, embedded userinfo (`user:pass@host`), query strings (`?...`), and fragments (`#...`). Rejecting query/fragment/userinfo eliminates credential-in-URL risks and guarantees unambiguous derivation of both models and generation URLs.
- **Deterministic Normalization by `api_format`**:
  - **`openai_compatible`**: Normalize user input cleanly by input form when accepting/saving `base_url`:

    | User Input Form | Saved Normalized `base_url` | Derived Routes |
    |---|---|---|
    | Root URL (empty path after stripping trailing `/`, e.g. `http://127.0.0.1:8080`) | Append `/v1` (`http://127.0.0.1:8080/v1`) | `<base>/chat/completions` & `<base>/models` |
    | Existing `/v1` or valid non-empty prefix (e.g. `http://127.0.0.1:8080/v1`, `https://proxy.example/v1beta/openai`) | Keep as-is (strip trailing `/` only) | `<base>/chat/completions` & `<base>/models` |
    | Full `/chat/completions` URL (e.g. `https://api.deepseek.com/chat/completions`, `https://proxy.example/custom/v1/chat/completions`) | Strip **only** terminal `/chat/completions`, preserve remaining path, do **not** append `/v1` (`https://api.deepseek.com`, `https://proxy.example/custom/v1`) | `<base>/chat/completions` & `<base>/models` |
    | Full `/models` URL (e.g. `https://api.deepseek.com/models`, `https://proxy.example/custom/v1/models`) | Strip **only** terminal `/models`, preserve remaining path, do **not** append `/v1` (`https://api.deepseek.com`, `https://proxy.example/custom/v1`) | `<base>/chat/completions` & `<base>/models` |

    Once normalized and saved, route derivation **always** appends `/chat/completions` and `/models` directly to the saved `base_url` without re-applying the root-URL `/v1` rule (so `https://api.deepseek.com/chat/completions` saves as `https://api.deepseek.com` and derives `https://api.deepseek.com/chat/completions` and `https://api.deepseek.com/models`).
  - **`anthropic_compatible`**: Strip trailing `/`; strip terminal `/v1/messages`, `/v1/models`, `/messages`, `/models`, or `/v1`. Derived URLs: `<base>/v1/messages` and `<base>/v1/models`.
    - `https://api.anthropic.com` -> `https://api.anthropic.com`
    - `https://proxy.example/anthropic/v1` -> `https://proxy.example/anthropic`
    - `http://127.0.0.1:4000/v1/messages` -> `http://127.0.0.1:4000`
- **Single Identity Guarantee**: Both `Refresh Models` and text/vision generation derive their request URLs from the exact same saved normalized `base_url` and `api_format` of that endpoint record.

### 6.2 Transport, Redirect, and Diagnostic Security (D05)

- **No Automatic 3xx Redirects**: Every HTTP call issued for a Custom Endpoint (`list_models`, `generate_response`, `generate_image_response`, both `openai_compatible` and `anthropic_compatible`) MUST pass `allow_redirects=False` to `requests.get` / `requests.post` and fail closed on any 3xx response (`ProviderRequestError` / safe refresh error). This prevents `requests` from forwarding `x-api-key` (which `requests` does not strip on cross-host redirects) or `Authorization` to an unexpected host.
- **System Proxy & TLS**: Continue using standard `requests` system proxy behavior and TLS certificate verification (`verify=True`).
- **Diagnostic Redaction**: Continue routing all logs and failures through `_diagnostics.py` (`safe_url` logs scheme/host/port only; `known_credentials`, `SafeStreamLog`, `redacted_body`, `_safe_metadata` redact `api_key`; `safe_failure` and `ProviderRequestError` never expose raw response bodies or auth headers).
- **Why Custom Headers / Paths / Templates Are Prohibited**: Arbitrary headers could overwrite or exfiltrate `Authorization` / `x-api-key` or bypass protocol invariants; arbitrary paths break single-service identity binding (`Refresh Models` vs generation vs Schema hash); arbitrary JSON/SSE templates prevent bounded parsing and credential-safe diagnostics.

---

## 7. Isolation Boundaries

| Subsystem | Required Invariant |
|---|---|
| 13 Built-in Text Providers | Unchanged presets, endpoints, `NO_MODELS_ENDPOINT_PROVIDERS`, and `OpenAITextProvider` / `OllamaTextProvider` routing (including built-in `"anthropic"`). |
| Easy / OCR / Advanced / JSON Schema / Batch | Unchanged workflow, prompts, snapshots, `BatchRequestGate`, `AdvancedCommitCoordinator`, and Undo behavior. |
| Text Prompts & Audio Profiles | Never read, modified, or deleted by Custom Endpoint add/edit/delete operations. |
| Private GitHub Library Save / Load & Local JSON Export/Import | `core/prompt_bundle.py` and `ConfigManager.library_snapshot()` / `merge_library()` / `replace_library_snapshot()` strictly exclude `text.custom_endpoints`, `text.provider`, API keys, and Schema state. |
| Public Resource Browser & Recipe Import | Completely isolated; never touches `text.custom_endpoints` or Custom Endpoint credentials. |
| GitHub Settings & Credentials | `github_prompt_sync` and `services/github_credentials.py` remain untouched and scoped solely to GitHub Library sync. |
| Audio Providers | `edge_tts`, `kokoro_gradio`, `breeze_gradio` remain unaffected. |

---

## 8. Minimal Code Ownership (For Future Authorized Implementation)

| File | Responsibility |
|---|---|
| `ainotepro/core/endpoint_urls.py` | Pure URL validation & normalization helpers for `openai_compatible` and `anthropic_compatible` Custom Endpoints (no Qt/HTTP/config writes). |
| `ainotepro/config/manager.py` | `text.custom_endpoints` CRUD, validation, active fallback to `"openai"`, and `custom_endpoint:<id>` Schema identity & invalidation. |
| `ainotepro/services/text/_protocol.py` | Add minimal `parse_anthropic_sse()` and Anthropic stop-reason mappings alongside `parse_sse()` / `_finish()`. |
| `ainotepro/services/text/anthropic_text.py` *(new)* | Minimal `AnthropicTextProvider` (`list_models`, `generate_response`, `generate_image_response`, `generate`, `generate_with_image`) with `allow_redirects=False`, reusing `_diagnostics.py` and `_protocol.py`. |
| `ainotepro/services/text/openai_text.py` | Honor `allow_redirects=False` and normalized base URL routing when invoked for a Custom Endpoint (`custom_endpoint:<id>`). |
| `ainotepro/services/provider_factory.py` | Route `custom_endpoint:<id>` by `api_format` (`openai_compatible` -> `OpenAITextProvider`, `anthropic_compatible` -> `AnthropicTextProvider`). |
| `ainotepro/ui/custom_endpoints_dialog.py` *(new)* | Modal management dialog (`Add`/`Edit`/`Delete`/`Save`/`Cancel`, `Name`, `API format`, `Base URL`, masked `API Key`, non-editable `Model`, async `Refresh Models`). |
| `ainotepro/ui/text_tab.py` | `Custom · <Name>` & `Custom Endpoint…` combo entries, read-only URL/masked key display, non-editable model combo for Custom Endpoints, disabling `reasoning_combo` (`Model Default` + tooltip) for `anthropic_compatible`, fallback handling, and disabled `Restore Default LLM Parameters`. |
| `tests/test_custom_text_endpoints_*.py` *(new)* | Offline unit, fake-HTTP, config, isolation, and isolated-Qt tests matching Section 9. |

---

## 9. Layered Acceptance and Test Matrix

Real local services, real remote services, and real Anki desktop runs are **not** prerequisites for SPEC authoring or local unit/mock/fake-HTTP tests.

### Layer 1 — Static, Unit, Fake-HTTP, and Isolated-Qt Tests (Local Dev Requirement)

| ID | Verification Scope |
|---|---|
| `C01` | Config CRUD & no artificial count limit: create, rename (stable UUIDv4 preserved), edit, and delete >5 `openai_compatible` and `anthropic_compatible` endpoints in isolated `user_config.json`; enforce case/NFC name uniqueness, defensive field/size bounds, and non-collision with legacy `custom_providers` / `custom:*` pruning. |
| `C02` | Active deletion & dangling fallback: deleting active `custom_endpoint:<id>` atomically resets `text.provider` to `"openai"` and invalidates only that endpoint’s `schema_models`; loading a config pointing to a missing ID safely falls back to `"openai"`; Prompts, Audio Profiles, and GitHub settings remain intact. |
| `C03` | URL normalization & security boundaries: verify HTTP/HTTPS handling, rejection of non-HTTP(S)/userinfo/query/fragment/invalid ports; verify all four `openai_compatible` input forms (root URL appends `/v1`, existing `/v1` or valid prefix preserved, full `/chat/completions` strips only that suffix without appending `/v1`, full `/models` strips only that suffix without appending `/v1`) and direct route derivation from saved `base_url` without re-appending `/v1`; verify `anthropic_compatible` normalization, single URL identity between Refresh and Generate, and rejection of 3xx redirects (`allow_redirects=False`) for both protocols. |
| `C04` | Protocol routing & wire conformance (Fake HTTP): `OpenAI-compatible` routes to `OpenAITextProvider` (`/models`, `/chat/completions`, `Bearer`, OpenAI SSE, `reasoning_effort` mapping); `Anthropic-compatible` routes to `AnthropicTextProvider` (`/v1/models`, `/v1/messages`, `x-api-key`, `anthropic-version`, `max_tokens`, no `thinking`/`beta`/`reasoning`/`reasoning_effort` override fields, Anthropic SSE `text_delta`/`thinking_delta`/`message_delta`/`message_stop`/`error`, streaming EOF without `message_stop` failing as incomplete protocol error, `stream-unsupported` fallback sending `stream: false` and succeeding on valid native Anthropic message JSON, malformed non-streaming JSON failing on missing/invalid `content`/`stop_reason` or error response, fail-closed JSON Schema probe); built-in `"anthropic"` stays unchanged. |
| `C05` | Edit model-retention, Reasoning control & Refresh protection (Qt/UI): changing only `Name`, `API Key`, `Temperature`, or `Reasoning` retains saved model; changing `Base URL` or `API format` clears model list and blocks Save until `Refresh Models` succeeds; empty model list blocks Save; Refresh failure leaves prior saved config intact; saved model displays and works on reopen without startup Refresh; main `TextTab` disables `reasoning_combo` with `Model Default` and explanatory tooltip when `anthropic_compatible` is active (re-enabling for `openai_compatible` and built-in providers). |
| `C06` | Async lifecycle & stale callback protection: closing `CustomEndpointsDialog`, clicking Cancel, switching endpoints, or switching `API format`/`Base URL` while `Refresh Models` is in flight prevents stale `AsyncTask` callbacks from mutating UI or disk config; controls stay disabled while busy; `Custom Endpoint…` never persists or generates. |
| `C07` | Credential & log redaction: `api_key` never appears in stdout debug logs, `safe_url`, `ProviderRequestError` summaries, UI warnings, Private Library exports, or Public Resource paths; empty `api_key` works without emitting auth headers; `github_credentials.py` is untouched. |
| `C08` | Library & Public Resource isolation: `library_snapshot()`, `merge_library()`, `replace_library_snapshot()`, local JSON export/import, and `add_public_recipe_prompt()` neither export nor overwrite `text.custom_endpoints` or `text.provider`. |
| `C09` | Regression suite: existing built-in Text Provider, Easy, OCR, Advanced, JSON Schema, Batch, Audio, and GitHub Library tests pass unchanged. |

### Layer 2 — Real Local Service Tests *(Optional / `NOT_VERIFIED` unless explicitly executed)*

- Validate against a local OpenAI-compatible server (e.g., llama.cpp / vLLM) and/or a local Anthropic-compatible proxy using `http://127.0.0.1:<port>`: `Refresh Models`, non-stream/SSE generation, cancellation, and empty API key.

### Layer 3 — Real Remote Service Tests *(Optional / `NOT_VERIFIED` unless user supplies approved test endpoint)*

- Validate HTTPS `Refresh Models`, streaming generation, and error diagnostics against a user-approved remote OpenAI-compatible and/or Anthropic-compatible endpoint. Never a local dev gate.

### Layer 4 — Real Anki Desktop Integration Tests *(Optional / `NOT_VERIFIED` unless explicitly executed)*

- Using an isolated test Profile and synthetic notes only: open `AiNoteProConfigDialog`, manage endpoints via `Custom Endpoint…`, generate in Easy and Advanced modes, verify single-note/batch Undo and dialog close persistence.

---

## 10. Explicit Non-Goals

The following are explicitly out of scope for this feature:

- Arbitrary HTTP client / request builder
- Custom HTTP headers
- Custom request JSON body templates
- Custom SSE / response parser rules
- A third API protocol format
- Manual model name entry in normal usage
- Endpoint history or version management
- Endpoint import / export
- Endpoint GitHub synchronization
- Endpoint sharing marketplace
- Endpoint groups, tags, or drag/manual sort-order editor
- Automatic connection test, startup Refresh, automatic health check, or automatic failover
- New external Python dependencies, local servers, background daemons, or GitHub Actions workflows

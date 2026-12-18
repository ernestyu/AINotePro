# AINotePro Resource Browser and Import — Development SPEC

**Status:** DRAFT / NOT AUTHORIZED FOR IMPLEMENTATION  
**Date:** 2026-12-18  
**AINotePro documentation baseline:** `6d42a6670aa1fce7e4ab9a37a579c22770d9536c`  
**AINotePro implementation baseline:** `af0c62bb12d6072922e97116f3eff220e759d4d2`  
**Public repository content baseline:** `ernestyu/ainotepro-recipes@38a14c3eebdc3ae01a6986231b5dcefb95ebbe8e`  
**Fixed public catalogue contract:** `ernestyu/ainotepro-recipes@0bbfc08d11d3db64a5253aea6d22bb93fc2790d7`:
[`docs/resources-catalogue-contract-v1.md`](https://github.com/ernestyu/ainotepro-recipes/blob/0bbfc08d11d3db64a5253aea6d22bb93fc2790d7/docs/resources-catalogue-contract-v1.md) and
[`schemas/resources.schema.v1.json`](https://github.com/ernestyu/ainotepro-recipes/blob/0bbfc08d11d3db64a5253aea6d22bb93fc2790d7/schemas/resources.schema.v1.json).

This replaces the earlier draft at this path. It records the approved design direction only. It does not authorize plugin implementation, public-repository restructuring, website deployment, release, GitHub Actions changes, or testing in a real user profile.

## 1. Product goal

AINotePro gains one top-level tab named **Resource**, beside **Text** and **Audio**. It is a small, read-only browser for official public recipes and demo decks.

Users can browse a cached public catalogue, explicitly refresh it, load one recipe prompt when selected, add a compatible recipe to their local Text prompt collection, inspect a demo deck, and explicitly download and import one selected deck. It is not named “Library”: Library remains the user’s private portable Text/Audio data and its separate local/GitHub load/save functions.

Resource must never block opening the dialog, modify private GitHub settings, or make Text or Audio unavailable.

## 2. Fixed interface and user actions

The top-level tab order is **Text**, **Audio**, **Resource**. Resource uses the agreed layout: header **Explore public learning resources**, the official-site link treatment, internal **Recipes** / **Demo Decks** choices, language and category selectors, list/detail panes, resource count, and a bottom-right **Refresh** button. There is no search field in v1.

First opening Resource makes no network request. With no valid cache, the list says “Click Refresh to load public resources.” With a valid cache, it renders the cache immediately with its last-refresh time and a non-blocking statement that Refresh checks for newer public content.

| Explicit user action | Allowed network/data action |
|---|---|
| Click **Refresh** | Resolve the current public commit and fetch only root `resources.json`. |
| Click a recipe | Fetch only that entry’s selected-language prompt asset. |
| Click **Import Demo Deck**, then confirm | Stream only that entry’s declared package, validate it, then invoke Anki native import. |

Opening Resource, refreshing, selecting a deck, or loading one prompt must not download other prompts, previews, or packages. A preview is fetched only when a selected deck declares it and the UI needs to display it.

Recipe details show localized title, category, mode, summary, declared input/output fields, and Prompt Preview. Import Recipe stays disabled until the selected prompt passes validation. Demo deck details show localized title, category, **Demo Deck**, description, optional previews, package summary, related-resource navigation, an official use-case link when declared, and **Import Demo Deck**. The confirmation states the exact package size, that it adds content to the current Anki collection, and that scheduling and deck configurations are not imported. It must not promise undo, rollback, or automatic-update safety.

## 3. Public catalogue is the sole wire interface

The plugin knows one repository-relative catalogue path:

```text
resources.json
```

It must not scan `recipes/` or `decks/`, list GitHub directories, read Markdown indexes or source metadata, infer an ID/category from a path, or accept a repository URL from the user. It reads only a validated root `resources.json` at a resolved immutable commit.

The complete v1 wire contract is fixed by the public contract commit cited above. Its JSON Schema is normative for object fields, types, requiredness, allowed values, text/array limits, paths, byte limits, asset declarations, preview declarations, and catalogue size. Its accompanying contract is normative for source derivation, source relationships, normalization, ordering, prompt fences, and `catalog_version`.

There is no “illustrative schema” left for implementation to fill in. Plugin validation must mirror that fixed contract without accepting extra fields. A generated catalogue has exactly these root fields:

```json
{
  "format": "AINotePro.resources",
  "schema_version": 1,
  "catalog_version": 1,
  "resources": []
}
```

`resources.json` is intentionally stable without a filename suffix. `schema_version` identifies the wire format. An unsupported schema rejects the new snapshot and preserves the last valid cache. An incompatible future schema requires a separately approved migration; it must not silently add `resources-v2.json`.

### 3.1 Identity and layout decoupling

For a recipe, the public generator derives `id` and `category` only from:

```text
recipes/<category>/<stable-id>/
```

Recipe `meta.json` must not duplicate either field. The generator emits exactly one entry per published recipe directory and validates that its emitted identity equals this directory-derived identity.

For a demo deck, stable `id` and `category` come from published deck metadata. A category directory for decks is only a maintainer layout; moving a deck file or its sidecar does not alter its catalogue identity. The generator checks that every deck entry’s `id` equals its metadata `id`.

This derivation is confined to the public repository generator. The plugin consumes entry fields from `resources.json` only and has no directory-layout dependency.

### 3.2 Language, ordering, fences, and versions

Both `en` and `zh` are mandatory and complete for every entry. Empty, whitespace-only, incomplete, or over-limit localized data invalidates the entire candidate catalogue. There is no per-field display fallback in v1.

Entries are sorted exactly by category order `language-learning`, `secondary-school`, `university-courses`; then ascending numeric `order`; then ascending ASCII stable `id`. The plugin preserves this order after filtering.

The prompt rule means **one nonempty fenced block**, not “one fence”: after UTF-8 decoding and CRLF-to-LF normalization, the first line and last line are each exactly three backticks, no other such line exists, no language tag or outside text exists, and the inner content contains non-whitespace text.

The public generator owns positive integer `catalog_version`. It increments it by exactly one when its canonical payload excluding that field changes, retains it for an identical payload, and starts at 1. The generator validates this against the immediately preceding committed catalogue. The plugin records the received value for diagnostics and cache display; it does not derive trust from a version alone.

## 4. Fixed transport and snapshot protocol

All public requests use a dedicated service with no user-configurable host, no GitHub credential, no private-Library configuration, and no arbitrary URL request.

1. Commit resolution may request only the fixed HTTPS GitHub API endpoint for `ernestyu/ainotepro-recipes` main.
2. Catalogue, prompt, preview, and package requests may request only the fixed HTTPS raw origin `https://raw.githubusercontent.com/ernestyu/ainotepro-recipes/<resolved-40-lowercase-sha>/<declared-path>`.
3. Every request disables redirect following. A 3xx response is a failure, including catalogue and previews.
4. The dedicated client disables system proxy discovery and does not accept a proxy-supplied replacement URL. It constructs every request from the fixed origins, resolved SHA, and already validated relative path.
5. The catalogue cannot declare a download URL. The only non-raw URL is `use_case_url`, which is opened by the system browser only after validating the fixed `https://ainotepro.org/` origin; it is never fetched as resource data.

Refresh is user initiated and single-flight:

1. resolve the current main commit SHA;
2. fetch root `resources.json` at that exact SHA;
3. enforce the 1 MiB size limit and validate the fixed contract;
4. retain the SHA and validated catalogue as one snapshot;
5. atomically replace the local cache; and
6. update UI on the Qt main thread.

All later prompt, preview, and package requests from the snapshot use that same SHA. No repository update can mix a new catalogue with an older asset. Refresh has finite connect, read, and overall time limits, no automatic retry loop, and never runs on the Qt UI thread.

## 5. Persistent cache

The cache is exactly one versioned file:

```text
<AINotePro user_files>/public_resources/catalog-v1.json
```

It is independent of `user_config.json`, private Library files, GitHub credentials, prompt collections, and Audio Profile data. It stores only a defined snapshot record:

```json
{
  "cache_format": 1,
  "source_commit": "<40 lowercase hex SHA>",
  "catalog_version": 1,
  "refreshed_at": "<UTC RFC 3339 timestamp>",
  "catalog": { "...": "validated resources.json object" }
}
```

The encoded cache file, including the record wrapper, is at most 1 MiB. It is written to a sibling temporary file and atomically replaced only after full catalogue validation. On read, an oversized, malformed, unsupported, inconsistent, or contract-invalid record is deleted or ignored; Resource continues with its ordinary empty state. The feature must not migrate, scan, delete, or clean any private Library or configuration file.

A rebuilt plugin instance using an isolated `user_files` directory must read and render a valid cache without network access. If Refresh fails, the old valid cache remains visible and usable; without a cache, the user sees a retryable empty state.

## 6. On-demand validation and import

Only catalogue-declared relative assets may be requested. Before use, a prompt, preview, or package must have safe normalized path, exact declared byte count, and matching SHA-256. A prompt is additionally UTF-8 and fence validated before its inner contents are shown. Only `easy` and `advanced` recipes may enable Import Recipe; `audio` and `mixed` may appear but show why import is unavailable.

Public recipe import is a narrow Text-only ConfigManager operation. It must reuse existing name/content validation and collision rules; atomically modify only the applicable Text prompt mapping; preserve all provider/API settings, Audio Profiles, UI settings, private Library data, and existing selections; and return added, renamed, or unchanged. It must not create a synthetic Library bundle or invoke existing full-Library merge/import flows. Dirty Text editor save/discard/cancel behaviour remains authoritative; Cancel makes no change.

Deck package download starts only after confirmation. It streams into a private temporary file, enforces declared exact bytes, a 512 MiB hard ceiling, and SHA-256 during streaming, and deletes the temporary file on pre-CollectionOp cancellation, timeout, redirect, size/hash mismatch, or close-before-queue. A deck is imported only after complete validation.

AINotePro requires Anki 23.10+ and calls the official native package import API through a retained `CollectionOp` coordinator with exactly:

```python
ImportAnkiPackageOptions(
    merge_notetypes=True,
    with_scheduling=False,
    with_deck_configs=False,
)
```

The HTTP worker never accesses `mw.col`. Once the CollectionOp begins, it is not cancelled and its result must not claim rollback or no collection changes after an import error. The coordinator owns the temporary package until settled, then cleans it up. If this API or the declared Anki version is unavailable, only deck import is disabled.

## 7. Close lifecycle

`ResourceTab` provides a narrow, idempotent `prepare_close()` method. It does not show a new confirmation and does not block the close path.

The existing `AiNoteProConfigDialog._prepare_dialog_close()` is the required call chain. Only after the existing Text and Audio close confirmations and Text settings save have all succeeded, and before Qt destruction is allowed, it calls `ResourceTab.prepare_close()`. A failed Text/Audio guard must leave Resource untouched.

`prepare_close()` must:

- invalidate UI callbacks for unfinished Refresh, prompt load, preview load, and package download;
- cancel a package download that has not entered CollectionOp and delete its temporary file;
- detach widget callbacks from a retained import coordinator that has already entered CollectionOp; and
- avoid any access to a destroyed widget.

It must not cancel, fabricate rollback for, or misrepresent an already-started native import. It must not add a global scheduler, global lock, or persistent task state machine.

## 8. Code ownership

| Path | Responsibility |
|---|---|
| `ainotepro/core/public_resources.py` | Fixed-contract validation, safe paths, digests, sorting/filtering, prompt extraction. No Qt, HTTP, Anki, or config writes. |
| `ainotepro/services/public_resources.py` | Fixed-origin no-redirect transport, resolved snapshot, cache record, bounded asset reads, streaming package and temporary-file cleanup. |
| `ainotepro/config/manager.py` | Narrow atomic one-public-prompt merge. |
| `ainotepro/ui/resource_tab.py` | Layout, cache-first state, explicit actions, selection generation checks, confirmation, and `prepare_close()`. |
| `ainotepro/ui/public_deck_import.py` | Retained CollectionOp coordinator, widget-callback detachment, and settled cleanup. |
| `ainotepro/ui/text_tab.py` | Existing dirty-editor guard and post-import selector refresh bridge only. |
| `ainotepro/ainotepro_gui.py` | Add Resource after Audio, Resource tab switching behaviour, and call `ResourceTab.prepare_close()` from the existing close gate. |
| `tests/test_public_resources_*.py` | Contract, transport, cache, UI, prompt-import, close lifecycle, and deck-import coordinator tests. |

No provider implementation, private credential helper, private Library wire format, Audio Profile import/export, or generation code may be used as public Resource transport.

## 9. Failure contract

| Event | Required result |
|---|---|
| First open without cache | no network; instructional empty state |
| Valid cache | immediate display; no automatic refresh |
| Invalid/unknown new catalogue | reject it and retain old valid cache |
| Refresh failure | keep cache or retryable empty state; Text/Audio unaffected |
| Selected asset fails path/size/digest/fence checks | precise source-content error; no local write/import |
| 3xx, host mismatch, proxy-derived URL | reject request; no fallback URL |
| Selection/language changes or Resource closes | stale callback cannot mutate UI |
| Close before CollectionOp | cancel download and clean temporary package |
| Close after CollectionOp starts | coordinator settles without widget access; no rollback claim |
| Native import error | report error without claiming zero collection writes |

## 10. Required tests

Tests use fake HTTP, isolated temporary `user_files` directories, fake CollectionOps, and synthetic small packages only. They require no live GitHub, real TTS service, real user collection, GitHub Actions change, or real package import.

| ID | Coverage |
|---|---|
| R01 | Fixed public contract: root/entry extra fields, duplicate IDs, kinds/status/modes/categories, required bilingual blocks, field/preview/asset limits, safe paths, byte/digest forms, related IDs, exact sorting, and the one-nonempty-fenced-block rule. |
| R02 | Commit resolution uses only fixed API HTTPS; catalogue, prompt, preview, and package use only fixed commit-pinned raw HTTPS. Verify all four reject redirects, host changes, system-proxy alternative URLs, arbitrary entry URLs, and wrong/missing commit SHA. |
| R03 | Cache is versioned under isolated `user_files/public_resources/`, at most 1 MiB, atomic only after validation, survives a refresh failure, deletes/ignores corruption without touching private data, and remains displayable after a fresh plugin-instance reconstruction with no network. |
| R04 | First-open/cache/empty/refreshing/failure states; explicit single-flight Refresh; late Refresh, prompt, preview, and download callbacks after newer work or close cannot mutate UI; main close gate calls Resource only after Text/Audio guards pass. |
| R05 | Recipe click loads only selected language prompt; size/SHA/fence validation; selection and locale races; no eager prompt download. |
| R06 | Prompt merge: add, exact idempotence, rename collision, Easy Default protection, Advanced Default rejection, dirty save/discard/cancel, and no provider/Audio/private-Library changes. |
| R07 | Deck selection downloads no package; confirmation gates download; preview and package requests meet R02 transport rules; streaming ceiling/exact count/SHA/cancellation/cleanup; no CollectionOp before validation; close-before-queue cleanup. |
| R08 | Native coordinator uses exactly the three specified options; retains temp data until settled; Resource close detaches widget callbacks; it neither cancels nor claims rollback for started import. |
| R09 | Anki capability/version gating disables only demo-deck import. |
| R10 | Existing Text/Audio/private Library tests remain intact, including compact Audio Profile handling and existing GitHub Library Load/Save. |

## 11. Public repository prerequisite and implementation order

Before plugin code begins, the public repository must implement and validate its committed v1 contract: generated root `resources.json`, generator/validator, final file bytes and digests, and compatible human documentation. The plugin has no compatibility mode for temporary layouts or hand-maintained catalogue data.

After architecture approval and explicit user implementation authorization:

1. implement and validate the public generator and generated catalogue;
2. implement pure plugin contract/path/digest/cache logic and tests;
3. implement explicit Refresh and cache-first UI;
4. implement on-demand recipe loading and narrow Text import;
5. implement on-demand package download and native import coordinator;
6. submit the implementation commit for independent audit.

## 12. Explicit exclusions

This release excludes automatic refresh on opening Resource, bulk downloading, persistent prompt/preview/package caching, custom mirrors or third-party proxies, user-configurable repositories, deck updates or deletion propagation, marketplace features, automatic field mapping/workflow execution, public Audio Profile import, direct package/template modification outside Anki native import, website publication, and external CDN deployment.

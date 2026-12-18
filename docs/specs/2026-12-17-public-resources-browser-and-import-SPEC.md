# AINotePro Resource Browser and Import — Development SPEC

**Status:** DRAFT / NOT AUTHORIZED FOR IMPLEMENTATION  
**Date:** 2026-12-18  
**AINotePro implementation baseline:** `af0c62bb12d6072922e97116f3eff220e759d4d2`  
**Prior documentation baseline replaced:** `7a49659acfa723da738d23f529d8a7818fcd5f0a`  
**Public-resource source baseline examined:** `ernestyu/ainotepro-recipes@38a14c3eebdc3ae01a6986231b5dcefb95ebbe8e`

This replaces the previous DRAFT at this path. It records the approved product direction only. It does not authorize plugin implementation, public-repository restructuring, website deployment, release, or testing in a real user profile.

## 1. Goal

AINotePro gains one top-level tab named **Resource**, beside the existing **Text** and **Audio** tabs.

It is a thin, read-only browser for the official public resource catalogue. Users can:

- browse public recipes and demo decks;
- load one selected recipe’s complete prompt only when they choose it;
- add a compatible recipe to their local Text prompt collection;
- inspect a demo deck; and
- explicitly download and import one selected deck.

The tab is not named “Library”. “Library” already means the user’s private portable Text/Audio Library and its separate local/GitHub Load and Save functions.

The Resource feature must remain usable when GitHub is slow or unavailable: it must never block opening AINotePro, change private GitHub settings, or make Text/Audio unavailable.

## 2. Fixed user experience

The visible layout follows the agreed mock-ups.

### 2.1 Top-level and initial state

- The main dialog has three tabs in this order: **Text**, **Audio**, **Resource**.
- Resource has the header **Explore public learning resources** and the existing official-site link treatment.
- It has two internal choices: **Recipes** and **Demo Decks**.
- It has a language selector, category selector, two-pane list/detail layout, resource count, and a bottom-right **Refresh** button.
- It has no search field in this first release; category and language are enough for the current small catalogue.
- First open of Resource makes **no network request**.
- If there is no validated local catalogue cache, the list pane shows an empty instructional state: “Click Refresh to load public resources.”
- If a valid local catalogue cache exists, it is shown immediately with “Last refreshed” time and a non-blocking notice that Refresh checks for newer public content.

### 2.2 Explicit loading actions

The feature uses three distinct user actions:

| User action | Network/data action |
|---|---|
| Click **Refresh** | Fetch only the small root catalogue `resources.json`; validate it and replace the local catalogue cache if valid. |
| Click a recipe in the list | Fetch only the selected language prompt file declared by that catalogue entry; show it in Prompt Preview when valid. |
| Click **Import Demo Deck** and confirm | Download only that selected `.apkg`, validate its declared size and SHA-256, then pass it to Anki’s native import API. |

Selecting a demo deck does not download its package. Loading one recipe does not preload any other recipe. The plugin never downloads all recipes, all previews, or all decks merely because Resource was opened or refreshed.

### 2.3 Recipe screen

The Recipes view matches the first mock-up:

- left pane: localized recipe title and category;
- right pane: localized title, category, mode, localized summary, declared source/destination fields, and Prompt Preview;
- Prompt Preview starts as “Select a recipe to load its prompt.”;
- clicking a recipe is the explicit prompt-load action;
- **Import Recipe** is disabled until the selected prompt has loaded and passed validation;
- after import, the selected recipe stays visible and the user receives a precise result: added, renamed because of a collision, or already present.

Recipe import does not automatically switch to Text, change the selected Text prompt, map fields, alter provider/model/API settings, or start generation.

### 2.4 Demo Deck screen

The Demo Decks view matches the second mock-up:

- localized title, category, **Demo Deck** type, and localized description;
- preview images if they are declared in the catalogue;
- a concise declaration of what the package includes;
- related recipes as clickable Resource navigation links;
- **View Use Case**, enabled only if the catalogue declares an approved official URL;
- **Import Demo Deck**, which opens a confirmation before any package request.

The confirmation states the deck name, exact package size, that it will be added to the current Anki collection, and that scheduling information and deck configurations will not be imported. It must not claim undo, rollback, or automatic update safety.

## 3. Public-resource contract: root resources.json

The plugin must not scan `recipes/`, `decks/`, GitHub directory listings, filenames, Markdown indexes, or arbitrary repository paths. It knows exactly one public catalogue path at repository root:

```text
resources.json
```

The filename deliberately has no version suffix. Its stable identity is `resources.json`; compatibility is declared inside the document:

```json
{
  "format": "AINotePro.resources",
  "schema_version": 1,
  "catalog_version": 1,
  "resources": []
}
```

- `schema_version` describes the wire contract understood by the plugin.
- `catalog_version` is a publisher-controlled monotonically increasing content revision for diagnostics and cache display.
- Additive compatible fields retain `schema_version: 1`.
- A future incompatible schema needs an explicit product decision and supported migration path. This release does not pre-create `resources-v2.json`.
- An unsupported schema is rejected as a new catalogue. The plugin keeps the last valid local catalogue, if any, and shows a clear refresh error.

### 3.1 Catalogue is the only plugin-facing interface

Each resource entry contains all lightweight data needed for list and detail display, plus declared content paths and integrity data. The plugin uses stable `id`, `kind`, `category`, localized fields, and explicit asset declarations. It does not infer them from a directory name.

A representative recipe entry:

```json
{
  "id": "english-speaking-scenario",
  "kind": "recipe",
  "status": "published",
  "category": "language-learning",
  "order": 10,
  "mode": "advanced",
  "zh": {
    "title": "英语口语情境生成",
    "summary": "……",
    "inputs": ["Text", "Translation"],
    "outputs": ["Scenario"],
    "prompt": {
      "path": "recipes/language-learning/english-speaking-scenario/zh.md",
      "bytes": 2856,
      "sha256": "..."
    }
  },
  "en": {
    "title": "English Speaking Scenario Generation",
    "summary": "…",
    "inputs": ["Text", "Translation"],
    "outputs": ["Scenario"],
    "prompt": {
      "path": "recipes/language-learning/english-speaking-scenario/en.md",
      "bytes": 2652,
      "sha256": "..."
    }
  }
}
```

A representative demo-deck entry:

```json
{
  "id": "active-english",
  "kind": "demo-deck",
  "status": "published",
  "category": "language-learning",
  "order": 10,
  "min_anki_version": "23.10",
  "zh": {
    "title": "……",
    "summary": "……",
    "description": "……"
  },
  "en": {
    "title": "…",
    "summary": "…",
    "description": "…"
  },
  "package": {
    "path": "decks/language-learning/active-english/active-english.apkg",
    "bytes": 40042972,
    "sha256": "..."
  },
  "previews": [],
  "related_recipe_ids": [
    "english-speaking-scenario",
    "english-speaking-takeaway"
  ],
  "use_case_url": "https://ainotepro.org/..."
}
```

The exact schema shall be defined as typed Python validation structures and documented in the public repository before implementation. The examples above show required direction, not a license to add unrelated fields.

### 3.2 Repository layout may evolve without plugin changes

The public repository should organize recipes and decks by the same first-level educational categories, for example:

```text
recipes/
  language-learning/
  secondary-school/
  university-courses/

decks/
  language-learning/
    active-english/
      meta.json
      active-english.apkg
      preview-front.webp
      preview-back.webp
```

That layout is for maintainers and people. It is not the plugin protocol.

A resource may later move to a different category or directory without any plugin-code change. The publisher updates its stable `id` entry and paths in `resources.json` in the same commit. The plugin refreshes the new catalogue and follows the declared paths. Stable resource IDs must not be reused for a materially different resource.

Per-resource `meta.json` remains useful as authoring and website source material. `resources.json` is generated from the published per-resource metadata and actual files; it is not hand-maintained as a second independent truth. A repository validation/generation tool must check that:

1. every published resource appears exactly once in `resources.json`;
2. every entry’s IDs, category, localized display fields, mode, and declared links agree with source metadata;
3. every declared path is relative, inside the repository, and exists;
4. all declared byte sizes and SHA-256 values match final files;
5. every related-recipe ID resolves to a published recipe;
6. no unlisted published resource or stale catalogue entry remains.

The generator and validation workflow are changes to the public resource repository, not to the plugin’s private Library system.

## 4. Refresh, snapshot consistency, and local cache

### 4.1 Refresh protocol

Refresh is user initiated. It starts one background task:

1. Resolve the public repository’s current `main` commit SHA using the fixed GitHub API endpoint.
2. Fetch `resources.json` by that immutable commit SHA, not by moving `main`.
3. Parse, size-limit, and validate the catalogue schema.
4. Keep the resolved commit SHA with the accepted catalogue snapshot.
5. Atomically write only this validated small catalogue snapshot to the local cache.
6. Update Resource UI on the main thread.

All subsequent prompt, preview, and package requests from that Resource snapshot use paths at the same resolved commit SHA. A repository update cannot produce a new catalogue combined with an old prompt or package.

Refresh is disabled while its own task is running. It has no automatic retry loop. Clicking Refresh again after a failure creates a new task.

### 4.2 What is cached

Persistent cache contains only:

- the validated `resources.json` bytes;
- its resolved source commit SHA;
- accepted `catalog_version`;
- successful refresh time; and
- a schema/cache format marker.

It does **not** persist recipe prompt bodies, preview images, downloaded deck packages, GitHub credentials, user prompts, provider settings, or private Library data.

A prompt may remain in the active Resource widget’s memory until the dialog closes. A downloaded deck exists only in a private temporary file until native import settles, then is deleted.

The cache is limited to 1 MiB, uses atomic replacement, and is ignored/deleted if malformed, unsupported, oversized, or inconsistent with its validation record.

### 4.3 Slow or unavailable GitHub

Resource opening never waits for the network. Refresh runs outside the Qt UI thread with finite connect/read/overall time limits and cancellable generation tokens.

On Refresh failure:

- a valid cached catalogue remains visible and usable for browsing;
- the UI states that refresh failed and shows the last successful refresh time;
- no partially parsed catalogue replaces the cache;
- Text and Audio remain unaffected;
- a first-time user with no cache sees a retryable empty state.

This handles intermittent GitHub access without hiding failures or downloading unwanted data. It cannot make a permanently unreachable GitHub host reachable. Any future official mirror or website-hosted catalogue/asset endpoint is a separate product decision and must have the same immutable-snapshot and integrity rules. Third-party proxy services are out of scope.

## 5. Resource loading, validation, and trust boundaries

### 5.1 Fixed source and permitted paths

The source repository is fixed to `ernestyu/ainotepro-recipes`. The plugin has no editable repository URL, no GitHub token, no account login, and no access to the user’s private GitHub Library configuration.

Only paths declared by a validated catalogue may be requested. They must:

- be normalized relative POSIX paths;
- contain no empty segment, `.`, `..`, absolute prefix, URL scheme, or backslash;
- remain below fixed per-type size limits;
- be fetched at the catalogue snapshot commit; and
- be checked against the declared byte size and SHA-256 before use.

The plugin accepts no arbitrary download URL from an entry. `use_case_url` is opened in the system browser only after validation against the fixed official `https://ainotepro.org/` origin.

### 5.2 Recipe prompt loading

Only `published` recipes with `mode: easy` or `mode: advanced` can enable Import Recipe.

When a user clicks a recipe:

1. the widget fetches only the selected localized prompt path;
2. it verifies exact size and SHA-256 before decoding UTF-8;
3. it normalizes CRLF to LF and requires exactly one nonempty three-backtick fence, with no language tag or outside text;
4. it displays only the inner prompt content in Prompt Preview.

An `audio` or `mixed` resource may be listed when present in the catalogue, but Import Recipe stays disabled with a precise explanation. This release does not import Audio Profiles or multi-step workflows.

A stale completion from an earlier selected recipe/language or closed Resource tab must be discarded without changing the current detail panel.

### 5.3 Demo deck loading

Selecting a demo deck uses only catalogue data and optional declared preview images. It does not fetch the `.apkg`.

After confirmation, the downloader streams only the declared package to a private temporary file. It enforces the declared exact byte count, a 512 MiB hard ceiling, and SHA-256 while streaming. A redirect to another host, cancellation, timeout, size/hash mismatch, or close-before-queue deletes the temp file and queues no collection operation.

## 6. Local recipe import boundary

Public recipe import is a narrow Text-only operation. It must not create a synthetic `AINotePro.library` bundle or call the existing full-Library merge/import flows.

Add a narrow `ConfigManager` operation, conceptually:

```python
add_public_recipe_prompt(mode, suggested_name, content) -> PromptImportResult
```

It:

1. accepts only `easy` or `advanced`;
2. reuses existing prompt-name/content validation and `merge_mode()` collision rules;
3. atomically changes only the applicable Text prompt mapping through the existing configuration write path;
4. preserves all provider settings, API keys, Audio Profiles including compact-audio settings, UI settings, and private Library state; and
5. returns added, renamed, or unchanged.

Existing merge outcomes remain fixed:

| Local state | Result |
|---|---|
| no same normalized name | add under localized catalogue title |
| same normalized name and same content | unchanged; do not duplicate |
| same normalized name and different content | retain local prompt and add the public prompt with the normal numbered suffix |
| Easy Default collision | preserve local Default; never overwrite it |
| Advanced virtual Default | never create or import it |

Before the write, Resource must use a narrow TextTab bridge to check for a dirty prompt editor. Existing save/discard/cancel behaviour applies. Cancel means zero configuration change.

After durable main configuration success, refresh the Text prompt selector without changing the active Text tab, selected prompt, provider, field mapping, or editor text. The legacy Easy `prompt.json` mirror remains a follow-up compatibility write; failure to update it or refresh a widget reports a warning after successful main commit and never reverses that commit.

## 7. Native demo-deck import

AINotePro does not unzip, inspect, alter, or directly write an Anki package. It requires Anki 23.10+ and, after complete package validation, calls the official collection API from a retained `CollectionOp`-based coordinator:

```python
from anki.collection import ImportAnkiPackageOptions, ImportAnkiPackageRequest

col.import_anki_package(
    ImportAnkiPackageRequest(
        package_path=temp_path,
        options=ImportAnkiPackageOptions(
            merge_notetypes=True,
            with_scheduling=False,
            with_deck_configs=False,
        ),
    )
)
```

The HTTP worker never touches `mw.col`. The CollectionOp coordinator owns the temporary package until completion, refreshes Anki’s visible collection state only after confirmed success, and removes the temporary file after it settles.

Import cannot be cancelled once its CollectionOp begins. Closing Resource detaches its widget callbacks but does not make an unsafe claim that an already-started native import was cancelled or rolled back. An import failure message must not claim that no collection changes occurred.

If the runtime package-import API is unavailable or the deck requires a newer Anki version, only Import Demo Deck is disabled; catalogue refresh and recipe import remain available.

## 8. Code ownership

| Path | Responsibility |
|---|---|
| `ainotepro/core/public_resources.py` | Pure schema models, `resources.json` validation, fixed path rules, digest checks, category/filter logic, prompt-fence extraction, version comparison. No Qt, HTTP, Anki, or configuration writes. |
| `ainotepro/services/public_resources.py` | Fixed GitHub snapshot resolution, bounded catalogue/prompt/preview reads, local catalogue cache, on-demand package streaming, temporary-file cleanup. No widgets or collection calls. |
| `ainotepro/config/manager.py` | Narrow atomic one-public-prompt merge. |
| `ainotepro/ui/resource_tab.py` | Resource tab layout, first-open/cache state, explicit Refresh, list/detail state, selection-generation checks, confirmation, and bridge calls. |
| `ainotepro/ui/public_deck_import.py` | Retained native package import coordinator and CollectionOp lifecycle. |
| `ainotepro/ui/text_tab.py` | Narrow dirty-editor and post-import selector-refresh bridge; existing private Library handling remains unchanged. |
| `ainotepro/ainotepro_gui.py` | Add Resource after Audio and hide/disable Generate and Restore Default LLM Parameters while Resource is active. |
| `tests/test_public_resources_*.py` | Pure contract, cache, transport, UI, prompt-import, and deck-import coordinator tests. |

No provider implementation, private GitHub credential helper, private Library wire format, Audio Profile import/export, or generation code may be repurposed as the public Resource transport.

## 9. Failure and lifecycle contract

| Event | Required result |
|---|---|
| First Resource open, no cache | no network; instructional empty state |
| Resource open, valid cache | show cached entries immediately; no automatic refresh |
| Refresh valid | atomically replace cache and show new snapshot |
| Refresh fails with cache | retain cache; show failure and last refresh time |
| Refresh fails without cache | retryable empty state; no crash |
| Catalogue unknown schema/invalid path/digest | reject entire new catalogue; retain last valid cache |
| One selected prompt fails size/hash/fence validation | show source-content error; no local write |
| User changes selection during prompt load | discard stale response |
| Dirty Text editor is cancelled | no prompt import |
| Imported prompt already exists | report unchanged; no duplicate |
| Same prompt name, different content | add numbered sibling; do not overwrite |
| Package download fails/cancels | delete temp package; no CollectionOp |
| Resource closes during fetch | discard late UI result; retain only already valid catalogue cache |
| Resource closes after CollectionOp starts | no destroyed-widget access; operation settles safely |
| Native import errors | do not promise rollback or zero writes |

## 10. Required tests

Tests use fake HTTP, temporary directories, fake collection operations, and synthetic small packages only. They do not require live GitHub, a real TTS service, a real user collection, GitHub Actions, or a real `.apkg` import. A later disposable-profile check remains user acceptance, not a development test requirement.

| ID | Coverage |
|---|---|
| R01 | `resources.json` schema: format/schema rejection, duplicate IDs, unsupported kind/status/mode, missing localized fields, invalid category, unsafe paths, invalid sizes/digests, unresolved related IDs, stable sorting. |
| R02 | Refresh resolves one commit then fetches only `resources.json` at that commit; all later asset requests use that same commit. No tree scan, directory listing, token, private GitHub configuration, or arbitrary URL request. |
| R03 | Cache is at most 1 MiB, atomically replaced only after full validation, survives refresh failure, is ignored when corrupted, and Resource opening issues no network request. |
| R04 | First-open/cache/empty/refreshing/failure UI states; Refresh is explicit and single-flight; late callbacks after close or a newer refresh do not mutate UI. |
| R05 | Recipe click loads only the selected prompt; SHA-256/size/fence rules; locale switch and selection race handling; no eager prompt download. |
| R06 | Public prompt merge: add, exact idempotence, rename collision, Easy Default protection, Advanced Default rejection, dirty-editor save/discard/cancel, and no provider/Audio/private-Library changes. |
| R07 | Demo selection does not download package; confirmation gates download; stream size ceiling/exact count/SHA-256/cancellation/cleanup; no CollectionOp before full validation. |
| R08 | Native import coordinator uses exactly `merge_notetypes=True`, `with_scheduling=False`, and `with_deck_configs=False`; retains temp data until settled; does not touch closed widgets or claim rollback. |
| R09 | Anki capability/version gating disables only demo-deck import. |
| R10 | Existing Text/Audio/private Library tests remain intact; no regressions to compact Audio Profile handling or existing GitHub Library Load/Save. |

## 11. Public repository prerequisites

Before plugin implementation, the public repository must gain:

1. root `resources.json` with schema version 1;
2. generator/validator that derives it from published recipe/deck metadata and files;
3. category-organized deck directories, beginning with Active English;
4. exact prompt and package bytes/SHA-256 in the generated catalogue;
5. updated human README/index documents that explain the catalogue’s generated role.

These source changes must be committed and validated first. The plugin must not add compatibility branches for today’s temporary flat deck layout or manually maintained sidecar metadata.

## 12. Explicit exclusions

This release excludes:

- automatic network refresh on opening Resource;
- bulk resource download;
- persistent prompt, preview, or deck-package caching;
- custom mirrors, third-party GitHub proxies, or user-configurable repositories;
- automatic deck updates, deletion propagation, subscriptions, ratings, accounts, comments, favourites, or marketplace behaviour;
- automatic field mapping, note-type creation, or workflow execution;
- public Audio Profile import;
- parsing or modifying deck templates outside Anki’s native import;
- website publication and external CDN deployment.

## 13. Implementation order

After design/architecture review and explicit user implementation authorization:

1. Implement and validate the public repository’s generated `resources.json` contract and category-organized resources.
2. Implement pure plugin schema/path/digest/cache logic and tests.
3. Implement explicit Refresh and cache-first Resource UI states.
4. Implement on-demand recipe prompt loading and narrow Text prompt import.
5. Implement on-demand validated package download and native Anki import coordinator.
6. Run focused local tests and submit the fixed implementation commit for independent audit.
7. After audit and user approval, perform any user-directed disposable-profile acceptance check.

No code implementation begins from this document alone.

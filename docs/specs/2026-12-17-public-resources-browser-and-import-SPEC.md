# AINotePro Public Resources Browser and Import — SPEC

**Status:** DRAFT / NOT AUTHORIZED FOR IMPLEMENTATION  
**Date:** 2026-12-17  
**AINotePro fixed baseline:** `af0c62bb12d6072922e97116f3eff220e759d4d2`  
**Public source fixed baseline examined:** `ernestyu/ainotepro-recipes@38a14c3eebdc3ae01a6986231b5dcefb95ebbe8e`

This document records the agreed product design. It authorizes neither code changes, public-repository restructuring, release, nor installation into a real Anki profile. Implementation needs a later user authorization after design and architecture review.

## 1. Goal and user-visible result

AINotePro shall add a third top-level tab named **Resources**, beside the existing **Text** and **Audio** tabs. It gives users a small, browsable view of the fixed public repository [`ernestyu/ainotepro-recipes`](https://github.com/ernestyu/ainotepro-recipes), with two resource kinds:

- **Recipes**: inspect a public recipe in Chinese or English and add a compatible prompt to the local Text prompt collection.
- **Demo Decks**: inspect a representative deck, then explicitly download and import its `.apkg` package into the current Anki collection.

The feature makes the public recipes and demo decks discoverable where they are used. It does not turn AINotePro into a marketplace, a user account system, or a second synchronisation system.

The top-level tab is deliberately named **Resources**, not “Demo” or “Library”:

- Recipes are not demos.
- “Library” already means the user’s portable private Text/Audio Library, including its own local and GitHub Load/Save paths.
- A resource may be a recipe or a demo deck, and the public source remains clearly distinct from private user data.

## 2. Product decisions fixed by this SPEC

| Topic | Decision |
|---|---|
| Public source | One fixed, read-only public repository: `ernestyu/ainotepro-recipes` on `main`. No user-entered repository URL, token, or GitHub account is used. |
| Entry point | One new **Resources** tab. There are no duplicate import controls in the Text or Audio tabs. |
| Internal navigation | A compact `Recipes` / `Demo Decks` selector, search field, local category filter, language selector, Refresh button, resource list, and detail panel. |
| Recipe import | Only a `published` recipe with `mode: easy` or `mode: advanced` can be added. It is merged only into the corresponding local Text prompt store. |
| Audio | This release does not import Audio Profiles, TTS settings, API keys, endpoints, or models. The public recipe repository is not a portable private Library. |
| Deck import | The user must select one deck, see its size and compatibility information, confirm, then explicitly choose **Download & Import**. There is no automatic deck download or import. |
| Deck templates | A demo deck’s note types, card templates, cards, media, and fields are carried by the Anki package itself. The plugin does not separately parse or write templates. |
| Public browsing | Opening Resources fetches the public catalogue once for that AINotePro dialog. Search/filtering afterwards is local. Refresh is user initiated. Nothing is fetched during add-on start-up. |
| Source consistency | A catalogue refresh resolves one public Git commit first. All metadata, recipe prompt files, previews, and package downloads in that view use paths pinned to that commit, never a mixture of moving `main` files. |
| Private data boundary | Public resource browsing never reads, uploads, changes, or synchronises the user’s configured private GitHub Library. Existing **Save to GitHub**, **Load from GitHub**, and **Settings** keep their present meaning. |
| Non-goals | No ratings, accounts, favourites, comments, auto-update of imported decks, background polling, automatic chain execution, direct Collection/database writes, or custom deck/package parser. |

## 3. Current facts and why a source contract is required

At the fixed AINotePro baseline, the main dialog has only `Text` and `Audio` tabs in `ainotepro/ainotepro_gui.py`. Text prompt Library import/export is implemented in `ainotepro/ui/text_tab.py`, `ainotepro/core/prompt_bundle.py`, and `ainotepro/config/manager.py`. That Library is a portable private bundle containing both Text prompts and Audio Profiles. It is the wrong wire format and ownership boundary for public individual recipes.

The current code baseline includes `6aca101da5d7934ebeb76e2045271ae4640afa4a`, merged by `af0c62b`, which adds the optional `compact` Audio Profile setting and compact local TTS transport paths. Its only overlap with this feature is `core/prompt_bundle.py`’s Audio-profile whitelist. It does not change Text prompt merge semantics. This SPEC therefore keeps the public recipe path as a narrow Text-only merge and explicitly forbids constructing or merging a full private Library bundle.

At the fixed public-source baseline:

- Recipes already have stable directories at `recipes/<category>/<id>/`, each with `meta.json`, `en.md`, and `zh.md`.
- The repository rules explicitly distinguish this public source from private plugin Libraries and forbid automatic private Library synchronisation.
- Recipe Markdown already has a strict, useful contract: one nonempty three-backtick fence and no text outside it.
- `decks/Active-English.apkg` is described by `decks/active-english.meta.json`, which fixes its title, localized description, 40,042,972-byte size, SHA-256, compatibility, and one-note/one-card demonstration scope.
- `DECKS.md` and `DECKS.zh.md` are the human-readable deck indexes; the README files and maintenance rules define the sidecar contract.

The plugin must use the sidecar metadata, not infer user-facing deck data or safety facts from a filename. A future bare `.apkg` without a matching valid sidecar remains unlisted.

## 4. Public repository contract

The public repository remains the only distribution repository; no new repository is created. It keeps its present recipe layout and gains an explicit layout for published demo decks.

### 4.1 Recipes

Existing recipe directories remain authoritative:

```text
recipes/<category>/<stable-id>/
  meta.json
  en.md
  zh.md
```

The plugin obtains catalogue information directly from the repository tree and recipe `meta.json` files. It does **not** add a duplicate global `catalog.json` or private-Library JSON export. This respects the current repository rule that the website can read recipe directories directly.

For this release the following recipe eligibility rule is added at the plugin boundary:

| `meta.json.mode` | Resource view | Add to My Prompts |
|---|---|---|
| `easy` | shown | enabled; adds to local Easy prompts |
| `advanced` | shown | enabled; adds to local Advanced prompts |
| `audio` | shown | disabled, with “This release has no public Audio Profile import.” |
| `mixed` | shown | disabled, with “This recipe needs more than one workflow and cannot be imported as one Text prompt.” |
| absent or unknown | skipped as invalid | not applicable |

This does not alter the public recipe metadata schema. A future product decision may define how a mixed or audio recipe is represented in the plugin; it is out of scope here.

### 4.2 Demo deck layout

Every published demo deck consists of its Anki package and a sidecar metadata file:

```text
decks/<package-filename>.apkg
decks/<stable-id>.meta.json
```

The stable metadata ID is the plugin-facing identity and may differ from the package filename. This preserves the existing public package at `decks/Active-English.apkg` while its published sidecar lives at `decks/active-english.meta.json`. The deck package stays in the same public repository and is downloaded directly from GitHub. It is not copied to the website.

`meta.json` must be UTF-8 JSON and contain only public descriptive information. Required fields are:

```json
{
  "id": "active-english",
  "kind": "demo-deck",
  "status": "published",
  "order": 10,
  "min_anki_version": "23.10",
  "package": {
    "path": "decks/Active-English.apkg",
    "bytes": 40042972,
    "sha256": "a51f19968d7469842ad10338fb62c0f3b38cad66d2bac9bd2c283654b1872c13"
  },
  "en": {
    "title": "…",
    "summary": "…",
    "description": "…"
  },
  "zh": {
    "title": "…",
    "summary": "…",
    "description": "…"
  }
}
```

Optional fields are:

- `preview.front` and `preview.back`: relative paths beneath `decks/`.
- `note_count`, `card_count`, `updated`: informative display values, not values the plugin trusts for safety.
- `recipes`: stable recipe IDs that the deck uses or demonstrates.
- `min_addon_version`: a display-only lower bound when a deck needs a particular AINotePro feature.

Validation rules:

1. `id` is global, lowercase, and uses the same hyphenated stable-ID rule as recipes.
2. `kind` is exactly `demo-deck`; `status` is exactly `published`.
3. `package.path` is a relative POSIX path inside `decks/`, ends in `.apkg`, and identifies a blob in the same pinned tree.
4. `package.bytes` is a positive integer not greater than the add-on’s fixed 512 MiB package limit. `package.sha256` is lowercase hexadecimal SHA-256.
5. All required localized strings are nonempty; a missing requested language falls back to the other complete language only for display.
6. Preview paths, if present, are relative paths inside `decks/` and are images below 2 MiB each.
7. Every linked recipe ID must resolve to a published recipe in the same tree. A missing linked recipe makes that deck invalid.
8. Invalid records are omitted from the list and reported only in a compact source-error detail. They do not prevent valid resources from loading.
9. A bare `.apkg` with no valid matching sidecar metadata is not discovered by a filename scan.

The public repository’s `README`, `README.zh.md`, `AGENTS.md`, `DECKS.md`, and `DECKS.zh.md` define the demo-deck publication contract. The source baseline above includes the initial Active English metadata and documentation. Future public deck changes must update these documents and their indexes in the same source-repository change.
## 5. Resources tab layout and interactions

The Resources tab uses conventional Qt widgets, matching the present desktop dialog.

- Header row: a segmented `Recipes` / `Demo Decks` selector; a search box; a category filter; a `中文` / `English` content selector; and `Refresh`.
- Left pane: a single-column resource list. Each row shows the localized title, category, and a small mode/type label.
- Right pane: the selected resource’s details, with title, summary, inputs/outputs or deck information, source link, and one clear primary action.
- Footer: `Source: ernestyu/ainotepro-recipes`, the pinned short commit, and an `Open repository` link.

The empty state says what kind of content is absent or why the public source could not be reached. It never suggests that the user must configure GitHub.

### 5.1 Recipes detail panel

The detail panel shows:

- localized title, summary, category, mode, domains/tags when present;
- declared inputs and outputs;
- the chosen complete prompt in a selectable read-only text widget;
- a link to the same recipe on GitHub and, where available, the public website;
- `Add to My Prompts` for compatible modes, or the precise disabled explanation from §4.1.

The prompt is fetched lazily only after the user selects that recipe and language. Selecting a different entry before completion invalidates the pending request; late results must not overwrite the current selection.

### 5.2 Demo deck detail panel

The detail panel shows:

- localized title, summary, and description;
- declared note/card counts, update information, compatibility, and linked recipes when present;
- front/back preview images when supplied;
- exact download size;
- a source link; and
- `Download & Import`.

The confirmation dialog immediately before download identifies the deck and size, explains that it will add or update notes in the current Anki collection, and states that the plugin will import with scheduling information and deck configurations disabled. Confirming is the only action that starts the download.

The UI must not claim a deck will be a “safe update” or that an import can be rolled back. Anki determines duplicate/merge behaviour from the package and the current collection.

## 6. Public fetch and parsing design

### 6.1 Fixed endpoints and snapshot

A new service owns the only network access for this feature. It uses HTTPS and these fixed public endpoints only:

1. `GET https://api.github.com/repos/ernestyu/ainotepro-recipes/commits/main`
2. `GET https://api.github.com/repos/ernestyu/ainotepro-recipes/git/trees/<resolved-tree-sha>?recursive=1`
3. raw file URLs for paths that passed catalogue validation, each pinned to the resolved commit SHA.

No wildcard host, arbitrary URL from metadata, redirect to a different host, GitHub token, credential store, user configuration, or private repository access is permitted.

The refresh worker first resolves the commit/tree. It retains the resolved commit SHA in its immutable catalogue snapshot. Every later raw URL must contain that SHA. Refresh creates a new snapshot only after complete parsing succeeds; on a failed refresh, the already displayed in-memory snapshot stays visible.

### 6.2 Limits, worker lifecycle, and errors

- All HTTP and file parsing runs outside the Qt UI thread in one bounded worker at a time.
- A new refresh cancels/supersedes an older refresh by generation token. Closing Resources invalidates all pending UI callbacks.
- No automatic retry loop exists. The user may click Refresh.
- The initial catalogue tree response is limited to 2 MiB. Individual `meta.json` files are limited to 64 KiB. Recipe Markdown is limited to 512 KiB. Preview files are limited to 2 MiB. The fixed deck package ceiling is 512 MiB.
- Request timeouts are finite and shared through a small helper. Error strings shown to users identify the resource and operation but do not expose raw response bodies, local paths, credentials, or private configuration.
- The catalogue exists only in memory for one open AINotePro dialog. This release writes no remote catalogue cache to the user’s configuration.
- Search and filtering use the validated in-memory records only. They do not issue extra requests.

### 6.3 Recipe prompt validation

For a selected eligible recipe, normalize CRLF to LF and require exactly:

```text
```
<nonempty prompt content>
```
```

There must be no language label on the opening fence, no second fence, and no text before or after the fence. The stored prompt is the inner content only; the fence markers are never saved to user configuration.

The localized recipe title is the suggested local prompt name. It must satisfy the current prompt-name limits. A source item with an invalid or too-long localized title cannot be imported until the public metadata is corrected.

## 7. Recipe import and local configuration boundary

### 7.1 Required narrow configuration operation

Add a narrow `ConfigManager` operation for one public prompt, conceptually:

```python
add_public_recipe_prompt(mode, suggested_name, content) -> PromptImportResult
```

It must:

1. accept only `easy` or `advanced`, and validate the one name/content mapping through the existing prompt validators;
2. merge using the existing `prompt_bundle.merge_mode()` naming and content rules;
3. preserve every unrelated Text setting, all provider settings, all API credentials, all Audio data, and UI settings;
4. atomically write through the existing `ConfigManager._replace_raw()` path;
5. return whether the prompt was added, renamed because of a same-name/different-content collision, or already present unchanged.

Consequences are fixed:

| Existing local state | Result |
|---|---|
| no same normalized name | add the public prompt under its localized title |
| same normalized name and same content | no duplicate; report already present |
| same normalized name and different content | retain the local prompt and add the public prompt using the existing numbered suffix rule, such as `Title (1)` |
| Easy `Default` conflict | preserve the protected local Default; never overwrite it |
| Advanced virtual Default | never create or import it |

This operation must not construct a synthetic full `AINotePro.library` bundle, call `merge_library()`, update Audio Profiles, invoke GitHub Load/Save, or alter a remote repository.

### 7.2 Text-tab coordination

TextTab may have an unsaved edit open while Resources is visible. Before the public import writes configuration, Resources calls a narrow TextTab coordination method:

- If TextTab is clean, proceed.
- If it is dirty, use the existing save/discard/cancel decision path.
- Cancel leaves both the public resource and user configuration unchanged.
- After a successful configuration commit, refresh the Text prompt selector from the same updated `ConfigManager` instance without changing the user’s active tab, selected prompt, provider, field mapping, or current editor text.

The legacy Easy `prompt.json` mirror remains a follow-up compatibility write, consistent with current Text Library import. If the atomic main configuration commit succeeds but that mirror or the open-widget refresh fails, report success plus a warning; never claim the import failed and never roll back the successful configuration commit.

## 8. Demo deck download and native Anki import

### 8.1 Download

After user confirmation, a worker downloads only the already validated `package.path` at the pinned source commit.

The worker streams bytes to a private temporary `.apkg` file instead of loading the package into memory. It:

1. rejects redirect or final URL outside the fixed allowed GitHub raw host;
2. stops if received bytes exceed declared `package.bytes` or the 512 MiB hard ceiling;
3. requires exact final byte count;
4. computes SHA-256 during streaming and requires exact equality with `package.sha256`;
5. deletes the temporary file on cancellation, HTTP failure, size/hash mismatch, close-before-queue, or any validation failure.

A failed, superseded, or cancelled download must enqueue no collection operation and must make no collection change.

### 8.2 Native import

AINotePro must not unzip, inspect, modify, or write an Anki package itself. The implementation requires Anki 23.10+ and uses the official collection API:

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

The call runs in a retained `CollectionOp`-based coordinator, never in the HTTP worker and never through a direct `mw.col` write on the Qt UI thread. The coordinator owns the temporary package until Anki reports completion or failure. Its success callback refreshes Anki’s visible collection state; its failure callback reports that Anki import failed without asserting whether Anki made no changes.

Import is not cancelable once the CollectionOp has begun. Closing the Resources tab hides/detaches its UI callbacks but does not make claims about cancelling a started native import. The temporary package is removed after the operation settles. The plugin does not add a custom rollback or Undo promise around Anki package import.

The button is disabled with a clear explanation if the runtime does not provide the Anki 23.10 package-import API or the current version is below the deck’s declared `min_anki_version`. Recipe browsing and recipe import remain available on older supported Anki versions.

## 9. Proposed code ownership

| Path | Responsibility |
|---|---|
| `ainotepro/core/public_resources.py` | Pure resource records, public metadata validation, fixed-path checks, prompt-fence extraction, local filtering/sorting, semantic version comparison. No Qt, HTTP, Anki, configuration, or file writes. |
| `ainotepro/services/public_resources.py` | Fixed GitHub endpoint access, commit-pinned raw reads, bounded decoding, cancellable streaming package download, SHA-256/size verification, temporary-file cleanup. No Qt widgets or Anki collection calls. |
| `ainotepro/config/manager.py` | Narrow atomic one-prompt merge operation described in §7.1. |
| `ainotepro/ui/resources_tab.py` | Resources widgets, in-memory catalogue snapshot, worker-generation checks, filtering, detail rendering, confirmation dialogue, and signals/callbacks to TextTab and the deck-import coordinator. |
| `ainotepro/ui/public_deck_import.py` | Retained native Anki package-import coordinator and its CollectionOp lifecycle. |
| `ainotepro/ui/text_tab.py` | Narrow public-prompt coordination hook: dirty-editor gate, atomic local import through its current config instance, legacy mirror follow-up, and safe selector refresh. Existing private Library methods remain intact. |
| `ainotepro/ainotepro_gui.py` | Construct the Resources tab, connect the narrow TextTab bridge, add it after Audio, and ensure bottom Generate/Restore controls are hidden or disabled when Resources is selected. |
| `tests/test_public_resources_*.py` | Pure catalogue, transport/download, prompt merge, Resources UI contract, and deck-import coordinator tests. |

No existing provider, GitHub credential, private Library wire format, audio profile, or generation code should be reused as a public-resource transport.

## 10. States and failure boundaries

| Event | Required result |
|---|---|
| First Resources open, source available | show a validated snapshot and its short commit |
| First Resources open, source unavailable | show a retryable source error; no private-GitHub settings prompt |
| Refresh fails while a snapshot is shown | retain the old snapshot and show that refresh failed |
| One recipe/deck has invalid metadata | omit that record; continue showing other valid records |
| Selected recipe prompt fails fence/size validation | show a source-content error; do not write local configuration |
| Text prompt editor is dirty and user cancels its decision | no public prompt import and no configuration change |
| Recipe prompt already exists exactly | no duplicate; report unchanged |
| Local prompt has same name but different content | retain both by existing suffix rule |
| Download is cancelled or checksum/size fails | delete temporary file; no Anki import is queued |
| Anki is too old | deck button disabled; browsing/recipe import still work |
| Current collection changes before native operation begins | coordinator rejects submission safely and reports no successful import |
| Native import raises or callback fails | do not claim zero collection changes; delete temporary package after settlement |
| Resources closes during fetch/download | invalidate late UI callbacks and delete unqueued temporary data |
| Resources closes after CollectionOp starts | do not touch destroyed widgets; allow coordinator to settle and clean up |

## 11. Test requirements

Implementation must add focused local tests. They use fake HTTP, fake files, fake collection operations, and a temporary configuration directory; they must not use a real user profile, a real GitHub token, the production public package, or GitHub Actions.

| ID | Required coverage |
|---|---|
| R01 | Parse a pinned tree containing valid recipes and decks; reject traversal, absolute paths, unsupported kind/status/mode, missing blobs, duplicate IDs, oversize metadata, malformed localized fields, invalid package size/hash, and invalid linked recipe references while retaining unrelated valid records. |
| R02 | Confirm only fixed GitHub API/raw origins and a resolved commit SHA are used; no token/config/credential path is read; a failed refresh preserves the previous snapshot. |
| R03 | Strict recipe fence parsing: correct extraction, CRLF normalization, empty content, language-tag fence, extra fences, and prefix/suffix text rejection. |
| R04 | Local filtering/search/sort changes no network state; selecting an item and switching language invalidates stale detail callbacks. |
| R05 | Public Easy/Advanced import uses existing merge semantics: add, exact idempotence, same-name suffix, protected Easy Default, rejected Advanced Default, and no change to provider/Audio/private-Library fields. |
| R06 | Dirty Text prompt gate: save/discard/cancel behaviour; successful public import refreshes the prompt selector without changing active provider or unsaved editor content unexpectedly; legacy mirror failure reports warning after durable main configuration success. |
| R07 | Download streams rather than buffers a package; exact byte and SHA-256 validation; ceiling enforcement; cancellation/error cleanup; no CollectionOp before full validation; stale generation cannot enqueue an import. |
| R08 | Native import coordinator passes exactly `merge_notetypes=True`, `with_scheduling=False`, and `with_deck_configs=False`; retains the temp file until settle; refreshes only after success; does not touch closed Resources widgets; error text does not promise rollback or zero writes. |
| R09 | Runtime capability/version gating disables only deck import. Recipe browsing and Text prompt import remain available without the package import API. |
| R10 | Existing private Library local import, GitHub Load/Save, Text generation, Audio, and existing prompt-bundle merge tests remain unchanged except where a narrowly necessary test import is added. |

A later user-run real-Anki acceptance check may use a disposable profile and a demo package to confirm download, native import, resulting note types/templates/media, and import-result behaviour. It is not a substitute for R01–R10 and is not authorized or required during the code-development phase of this SPEC.

## 12. Explicit exclusions and future decisions

This SPEC intentionally excludes:

- auto-importing recipes into a selected note type or auto-mapping fields;
- interpreting a deck’s note templates or prompt content;
- import/export of Audio Profiles from public recipes;
- publishing, downloading, or updating decks through the AINotePro website;
- automatic deck updates, delete propagation, or source subscription;
- a new global catalogue manifest;
- support for source repositories other than `ernestyu/ainotepro-recipes`;
- use of GitHub Releases or a CDN for this first implementation;
- an Anki package fallback for versions earlier than 23.10.

A later change may reconsider package hosting if public GitHub bandwidth, package size, or GitHub repository cloning becomes a practical problem. It must not be silently added as an implementation detail of this feature.

## 13. Implementation order

After explicit implementation authorization:

1. Add or update the public-source package sidecar metadata and demo-deck documentation in the recipe repository; obtain its fixed commit.
2. Implement and unit-test pure catalogue/parser and prompt-fence logic.
3. Implement bounded fixed-source fetch and one-prompt configuration merge, with tests.
4. Implement Resources UI and TextTab dirty-state bridge.
5. Implement verified package download and native import coordinator behind runtime capability gating.
6. Run the targeted local tests, then submit the fixed implementation commit for independent implementation audit.
7. Only after the requested reviews and user approval, perform any disposable-profile real-Anki acceptance check.

No code path may expose a demo package that lacks valid sidecar metadata before step 1 is complete.

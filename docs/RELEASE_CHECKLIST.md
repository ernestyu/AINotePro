# AINotePro Release Checklist

[English](RELEASE_CHECKLIST.md) | [简体中文](RELEASE_CHECKLIST.zh-CN.md)

Use this checklist for v1.5.0 and subsequent releases. The v1.4.0 GitHub distribution was published on 2026-12-10; AnkiWeb upload and functional acceptance are separate. Check the [Studio integration SPEC](specs/2026-12-08-utterfolio-studio-audio-integration-SPEC.md) and [Issue #7 implementation record](reports/2026-12-09-issue-7-implementation-record.md) for existing evidence and NOT_VERIFIED items. This checklist is not a declaration that all checks passed.

## 1. Pre-release checks

- Start Anki with the add-on enabled and confirm no startup traceback appears.
- Open the Browse window and confirm the `AINotePro` menu appears.
- Open the dialog from the Browse menu with one selected note.
- Open the dialog from the editor toolbar button.
- Generate text into a destination field for one note.
- Generate text into destination fields for two or more selected notes.
- Test Advanced source/destination declarations and strict JSON output, including more than 100 selected valid notes without an arbitrary batch-size rejection. Confirm invalid notes still reject the entire batch before requests.
- **Prior v1.2.1 regression coverage:** Verify Advanced checkable multi-field selection, accurate selected-field summaries, source/destination conflicts, and the popup staying anchored to its selector; confirm GitHub **Settings** is a standard text button. Confirm Easy Image Recognition is selectable regardless of Provider preset, and explicit image-unsupported API errors display a warning and stop remaining OCR requests. Check the current dialog title reads `AINotePro — v1.5.0`.
- **v1.2.0 (historical acceptance coverage; JSONL applies to Schema Off, cancellation/limits follow Issue #4):** Test editable Batch Size (dropdown 1–10, default 1, manual range 1–99, two digits), persistence and removed Resolve button with invalid fields still removable, Easy OCR visibility, B=1 original JSON, B=10 JSONL 10→2→next 10, duplicate/unknown IDs, truncated or malformed lines, three zero-progress stops, explicit context-limit popup, and non-cancel partial commit.
- Verify Advanced grouped Undo and snapshot-conflict skips; generation Cancel retains validated results before and during commit, while collection/lifecycle safety stops prevent unsafe writes. Close TextTab during queued/active commit and check the coordinator settles. Verify Easy/OCR and Remove use native per-note Undo without obsolete checkpoint warnings; Audio grouping remains unchanged. Real UI/Undo checks remain user acceptance.
- Record any existing `.github/workflows/advanced-batch-tests.yml` results for the exact release commit; do not trigger CI without separate authorization. Four-platform headless tests do not count as real Anki acceptance.
- Save, load, delete, import, and export a prompt.
- Confirm the obsolete `Online` prompt button is absent, and New/Save/Save As/Delete plus Import/Export remain functional.
- Use `Check` for at least one remote provider.
- Confirm Reasoning is selectable for all 13 provider presets; Model Default omits reasoning control fields. For a custom OpenAI-compatible NInfer endpoint, verify Off sends `reasoning_effort: "none"` and check its actual server behavior. Unsupported official endpoints must not be reported as proven to honor a strength setting.
- Verify fresh defaults: Temperature 0.5, Reasoning Model Default, JSON Schema Off, Advanced Batch Size 1; saved preferences survive upgrades. Restore Default LLM Parameters resets temperature to 0.5 within its existing scope.
- Verify Streaming (SSE/NDJSON), timeouts and supported compatibility fallback. Cancel during Easy/OCR request 8 of 20: keep its valid result, do not send request 9. Verify Advanced Schema Off and On, partial results and retry boundaries; enable Schema while Debug is On, test failed probes, and check endpoint/model state persistence.
- Verify Debug Off produces summaries only; Debug On shows actual body, Prompt, reasoning, answer, error and available timing/usage with request ID, basic complete-credential replacement and image omission. Verify normal text survives JSON escaping and no diagnostic failure affects request or write behavior.
- Verify the footer's left group (GitHub link → Restore Default LLM Parameters → Help) and right group (Close → Generate). Confirm Restore affects only the selected provider, preserves its API key and local server address, and is hidden on Audio.
- Confirm the last successful model is still selected after closing and reopening the dialog.
- On macOS, visually confirm that each Audio Speed/Volume slider has a visible Qt-drawn left/right arrow button; check both directions adjust 1% and disabled states remain correct.
- Generate audio and confirm `[sound:...]` is appended to the configured field. Verify Edge/Lite/Studio selection and Audio Profile switching without unrequested saves. Edge voice labels show region codes before names (for example, `US-AriaNeural` and `GB-SoniaNeural`); voice IDs and filtering remain unchanged.
- **Library regression:** Verify the v1.4.0 v2 export contains Easy/Advanced prompts and all three Audio Provider configurations, excludes credentials and local Profile IDs, imports v1/v2, preserves existing data and handles conflicts/idempotency. Old single-prompt JSON and v2 on old clients must be rejected.
- **v1.1.1 GitHub:** Use a disposable repository and least-privilege fine-grained token. Verify Save/Load with nested JSON path, public/private access behavior, repository-switch token status, Replace/Remove confirmations, and non-destructive merges. Confirm a public repository exposes library contents; never test with real private prompts.
- **v1.1.1 Audio and batch preflight:** Verify four Voice blocks, migration of saved three-slot Profiles, and Edge/Kokoro generation. Mixed Note Types must be rejected before Text Easy or Audio requests and note writes, while multiple card templates of one Note Type remain supported.
- Verify the V1.1.1 GitHub-synchronization acceptance items in `docs/testing/library-github-sync-v1-acceptance.md` on each supported OS. GitHub Actions tests mock native credentials and do not replace real Keychain/Credential Manager/Secret Service testing.
- Record any existing four-platform results from `.github/workflows/library-sync-tests.yml` for the release commit; do not trigger CI without separate authorization or report missing/failed runs as passed.
- **Current source version is v1.5.0:** `manifest.json` is authoritative; `ainotepro/version.py` reads it for the window title, while `__init__.py` does not duplicate it. Verify the packaged manifest, back up `user_files`, and keep publication separate from AnkiWeb upload.
- Test image OCR with a known vision-capable endpoint if advertising image-source support in the release notes.
- Confirm `user_files/user_config.json` and prompt files survive an add-on upgrade.
- Confirm failed text generation does not write `[Error]` into destination fields.
- Confirm image OCR refuses `file://` paths outside Anki's media folder.
- Confirm image OCR refuses remote `http://` and `https://` image URLs.

### v1.4.0 regression coverage

- Start Lite (7860) and Studio (7861) separately. Verify local loopback discovery, multilingual Lite catalog, Studio saved voices, preview, offline/Retry, reopening after voice changes and one MP3 download. Verify actual available languages; do not infer G2P availability from a catalog.
- Verify migration preserves existing Profiles and produces the private pre-Studio backup only when needed. Test a failed migration without losing the original, v1/v2 import, v2 export and GitHub Save, and old-client rejection of v2. Upgrade all sharing devices before writing v2.
- Verify Skip and confirmed Replace (including one note and human recordings), preservation of other text/HTML/whitespace, no deletion of old media, collection-safe writes and Undo. Verify Edge skips and final cleanup have no fixed wait, actual requests retain ≥500 ms cooldown, and cancellation during cooldown settles safely.
- Verify batch-scoped Debug Logging and non-streaming fallback, on-demand OCR (missing/invalid paths fail safely), SSE/NDJSON partial handling, Advanced prompt reuse, and asynchronous Refresh Models/Check including failure and cancellation/close. Use the existing SPEC and implementation record for scope and evidence.
- Record real Anki/service and platform test outcomes separately. Do not equate packaging, historical test results or user-directed GitHub publication with independent desktop acceptance.

### v1.5.0 release coverage

- In an isolated Profile, open **Resource** before and after a valid cache exists; verify first open makes no request, Refresh is user-triggered, a Recipe adds only one compatible local prompt, and a confirmed Demo Deck import uses Anki's native importer. Use public test content, not a personal collection.
- For Custom Endpoints, create one OpenAI-compatible and one Anthropic-compatible test endpoint; Refresh Models, generate text, verify Anthropic Reasoning is disabled and JSON Schema fails closed, reject a 3xx response and remote HTTP, then delete the active endpoint and confirm only Text Provider falls back to OpenAI.
- With a disposable GitHub repository, verify Save → local delete → Save → Load. Load must explain replacement, default to Cancel, and after confirmation replace only Easy prompts, Advanced prompts and Audio Profiles. Verify local JSON Import and Resource Recipe Import retain their merge/add semantics.
- With Lite and Studio, verify Compact defaults on, uses `synthesize_compact`, produces a playable compact MP3, and can be disabled for standard output. Verify older Audio Profiles without the field retain Compact enabled.
- Record real Anki and service outcomes separately from offline tests. Do not state unrun platform/service checks as passed.

## 2. Documentation checks

- Update `README.md` and `README.zh-CN.md` together.
- Update `docs/ANKIWEB_DESCRIPTION.md` and `docs/ANKIWEB_DESCRIPTION.zh-CN.md` together.
- Update `changelog.md` and `changelog.zh-CN.md` together. Both files should have the intended version heading before running the release script.
- Update both language versions of this checklist and the privacy policy when behaviors change.
- Confirm the support URL works.
- Confirm privacy wording still matches the actual network behavior.
- Confirm `LICENSE` and `THIRD_PARTY_NOTICES.md` are still accurate.
- Confirm every vendored dependency in `libs/` includes its license text or distribution metadata.

## 3. Clean files before packaging

Remove generated and local-only files from the package:

- `__pycache__/`
- `*.pyc`
- `*.pyo`
- `user_data/`
- `user_files/user_config.json`
- `user_files/gen_text/`
- `ainotepro/logs/`
- `.git/`
- `.DS_Store`
- `meta.json`
- `*.bak`

`meta.json` is generated by Anki for installed add-ons and should not be treated as the source of release metadata.

## Automated release (current routine)

After completing and accepting development on a clean, full local main clone, install GitHub CLI and sign in with repository write access. From the repository root:

~~~bash
git switch main
git pull --ff-only origin main
./scripts/release.sh v1.5.0 --dry-run
./scripts/release.sh v1.5.0
~~~

Replace the version with the intended stable version. Python 3.9+ (standard library only), Git and gh are required. The dry run is a read-only preflight; fetch branches and tags first if the local clone lacks the objects needed for verification.

The release command updates the authoritative manifest version, commits it on main, creates an annotated source tag and builds an independent addon/vX.Y.Z branch from the committed runtime allowlist using a temporary Git index. It leaves the main worktree checked out. The package and SHA256SUMS.txt are written to the repository root and ignored by Git. It checks archive integrity and version, pushes the source/tag/distribution branch, creates a draft GitHub Release, uploads and verifies both assets, then publishes it. Release notes use the matching English changelog section if present, otherwise the source commit subjects since the previous release; maintain the bilingual changelog separately when needed.

Only after successful publication does the script remove obsolete local and origin branches, preserving main and the current addon branch. It refuses to delete unmerged unique work or branches checked out in another worktree. A historical orphan add-on branch is eligible only when its files exactly match the runtime snapshot of its existing source tag. Historical tags and releases remain untouched.

If interrupted, inspect the reported error and rerun the same version while main still identifies the same source commit; do not force-update a tag or overwrite a mismatched release asset. Existing verified assets are reused. The script does not perform functional Anki tests or upload to AnkiWeb. Complete the manual acceptance checks before invoking the publishing command.

## 4. Historical reference: v1.3.0 manual distribution

The commands below are historical only. For current releases use the automated routine above.

Keep the complete authoritative source, documentation, tests, agent rules and existing workflows on **main**. After merging the accepted development branch, tag the source commit `v1.3.0` without rewriting historical tags or releases. As explicitly authorized for this release, delete old development/design/distribution branches locally and remotely, then create the independent orphan branch **addon/v1.3.0** from the tagged main snapshot. Only main and addon/v1.3.0 remain. Deleting obsolete branches does not delete historical tags or release assets.

Use the same runtime allowlist as addon/v1.2.1: root `__init__.py`, `manifest.json`, `ainotepro/`, `libs/`, `user_files/README.txt`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `PRIVACY.md` and `PRIVACY.zh-CN.md`. Preserve vendored licenses and metadata. Explicitly exclude the tracked `ainotepro/logs/` and `ainotepro/ainotepro_gui.py.bak`, as well as generated caches, user configurations, credentials, notes/media, and backups. Never stage untracked local files. Verify the allowlist before pushing. No AGENTS.md, agents/, README, changelog, docs/, tests/, scripts/, .github/ or .gitignore belongs in the distribution snapshot.

Package the committed distribution branch (not main):

~~~bash
git fetch origin --prune --tags
git archive --format=zip --output=AINotePro-v1.3.0.ankiaddon origin/addon/v1.3.0
unzip -t AINotePro-v1.3.0.ankiaddon
unzip -p AINotePro-v1.3.0.ankiaddon manifest.json
shasum -a 256 AINotePro-v1.3.0.ankiaddon
~~~

The archive must have the add-on entrypoint and manifest directly at its root. Verify the version is 1.3.0 and inspect archive entries before uploading. The GitHub source tag points to main; the .ankiaddon release asset comes from addon/v1.3.0. Preserve prior source tags and published release assets. Source integration and package preparation do not themselves publish to AnkiWeb.

## 5. Upload to AnkiWeb

1. Go to `https://ankiweb.net/shared/addons/`.
2. Use the upload flow for add-ons.
3. Upload the `.ankiaddon` file.
4. Use the title `AINotePro - AI-powered note enhancement for Anki`.
5. Use the GitHub issues page as the support URL.
6. Paste the text from `docs/ANKIWEB_DESCRIPTION.md`.
7. Set the tested Anki version information according to the upload form.

## 6. After upload

- Install the add-on from AnkiWeb in a clean Anki profile.
- Confirm startup, Browse menu, editor toolbar button, text generation, prompt save/delete, and audio generation.
- Add the AnkiWeb code to `README.md`.
- Confirm the current source tag and published assets match the approved snapshots; do not rewrite historical tags.

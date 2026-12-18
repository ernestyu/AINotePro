# Changelog

[English](changelog.md) | [简体中文](changelog.zh-CN.md)

## v1.5.0 — Resources, Custom Endpoints and Compact Audio (2026-12-18)

### Public Resource browser

- Added the top-level **Resource** tab for the official public catalogue of Recipes and Demo Decks. It is cache-first: opening it does not request the network, and Refresh is explicit.
- A refresh resolves the official repository commit first; the catalogue and every selected prompt, preview or package remain bound to that commit. Paths, byte sizes and SHA-256 values are verified before use.
- Recipe import adds one compatible Easy or Advanced prompt without replacing the local prompt collection. Demo Deck download is explicitly confirmed and then handed to Anki's native package importer.

### Custom Text Endpoints

- Added a separate **Custom Endpoint…** manager for any number of saved endpoints. Each has a name, API format, Base URL, optional API key, selected model, Temperature and, where supported, Reasoning preference.
- Added two fixed protocols only: OpenAI-compatible Chat Completions and native Anthropic-compatible Messages. Anthropic-compatible endpoints use x-api-key and anthropic-version, disable Reasoning override, and fail closed for OpenAI JSON Schema output.
- Models must be selected from an explicit Refresh Models result. Custom requests reject redirects; plain HTTP is limited to localhost, loopback, private and link-local IP addresses, while remote and named hosts require HTTPS.
- Custom Endpoint configuration and credentials remain local. They are excluded from Library files, GitHub synchronization, public Resources and Audio Profiles. Deleting or detecting a malformed active endpoint falls back only to built-in OpenAI.

### Library and Audio

- GitHub Library **Save** now writes the current complete local snapshot to the configured remote file. **Load** defaults to Cancel and, after confirmation, atomically replaces the local Library domains. GitHub commit history is the recovery mechanism for earlier snapshots. Local JSON Import and public Recipe Import keep their non-destructive merge/add behavior.
- Added a **Compact** switch for UtterFolio Lite and Studio Audio Profiles. It is enabled by default and requests the local service's 48 kbps compact MP3 endpoint; uncheck it for the standard endpoint.

### Upgrade notes

- Back up `user_files` before upgrading. The Library wire format remains v2, but GitHub Save/Load semantics changed as described above. Existing configurations without the Compact field retain Compact enabled.
- Real Anki, remote service and profile outcomes are recorded separately from offline tests; GitHub publication and AnkiWeb upload remain separate actions.

# Changelog

[English](changelog.md) | [简体中文](changelog.zh-CN.md)

## v1.4.0 — Local TTS and batch performance (2026-12-10)

### Audio
- Added Breeze TTS via [UtterFolio Studio](https://github.com/ernestyu/utterfolio-studio): discover saved voices, select and preview them, and generate audio using named Audio Profiles. The engine and voice management remain in Studio.
- Extended [UtterFolio Lite](https://github.com/ernestyu/utterfolio-lite) (Kokoro MLX) from English to eight language categories: English, Chinese, Japanese, Spanish, French, Hindi, Italian and Portuguese. Actual voices and G2P availability depend on the local server.
- Both local adapters share loopback-only HTTP transport and download/validate only the first MP3 output. No automatic provider fallback or parallel synthesis.
- Simplified Replace existing audio: confirm replacement of all old sound references, including human recordings; preserve other text/HTML/whitespace and leave old media files untouched. Retired the audio provenance index.
- Upgraded bundled edge-tts from 7.3.1 to 7.4.2; retain at least 500 ms between actual Edge requests, without adding that delay for skipped notes or final cleanup.

### Text
- Reduced repeated configuration reads, Advanced prompt compilation and SSE/NDJSON parsing work. Remember a successful non-streaming compatibility fallback only within the current batch and request shape.
- Refresh Models and Check run in background workers; Debug Logging is read once per batch/operation. OCR reads and encodes the current image on demand rather than loading all images in advance.
- Preserve existing Schema validation, cancellation, collection safety and Undo behavior. No fixed performance improvement is claimed across different models or platforms.

### Upgrade and Library compatibility
- Back up `user_files` before installing. Existing Audio Profiles are retained; configuration migration creates `user_config.json.pre-studio-audio.bak` when needed. Keep this backup private because it may contain credentials.
- Library import reads v1 and v2; new exports and GitHub Save always write v2. Older clients cannot read v2. Upgrade all devices sharing a library before saving with v1.4.0.
- Install the [v1.4.0 package](https://github.com/ernestyu/AINotePro/releases/tag/v1.4.0), restart Anki and run the [release checks](docs/RELEASE_CHECKLIST.md). Local engines must run separately.

GitHub distribution was published on 2026-12-10. See the [Studio integration record](docs/specs/2026-12-08-utterfolio-studio-audio-integration-SPEC.md) and [Issue #7 implementation record](docs/reports/2026-12-09-issue-7-implementation-record.md) for recorded tests and remaining verification limits. Publication does not establish independent full-platform or desktop acceptance. AnkiWeb upload is a separate step.

## v1.3.0 — Text Streaming, structured output and safer cancellation (2026-12-03)

- Stream Text responses with SSE or native Ollama NDJSON; use 15-second connect and 300-second idle read timeouts (900 seconds for the one permitted non-streaming compatibility retry).
- Cancel stops future requests and retains valid in-flight results. Easy/OCR perform background generation and main-thread per-note writes; Advanced keeps validated results and grouped Undo, subject to collection safety checks.
- Optional per-provider/endpoint/model JSON Schema with a live capability probe, strict record validation and retries of missing Advanced records; explicit output-limit truncation can recover fully validated records.
- Optional local Debug Logging in Anki Add-ons Config, with actual request body, reasoning, answer, errors, request IDs, timing and available usage; default Off. Basic per-fragment credential redaction and image payload omission replace complex buffering.
- Remove deprecated Anki checkpoint calls from Text and Remove; retain native per-note Undo and existing Advanced/Audio grouping.
- Conservative defaults: Temperature 0.5, Reasoning Model Default, JSON Schema Off, Advanced Batch Size 1. Saved preferences are not reset on upgrade.
- Final architecture review and user acceptance are complete as reported by the user. See the [Issue #4 implementation record](docs/reports/2026-12-03-issue-4-implementation-record.md) for evidence and verification limits. Version and distribution preparation are authorized; AnkiWeb upload has not yet been performed.

## v1.2.1 — Advanced field selection and Easy OCR fixes (historical source release)

- Fixed **Advanced** source/destination multi-field selection: checkboxes, multiple selections, and selected-field summaries now stay consistent.
- Replaced the GitHub settings gear with a standard **Settings** text button.
- **Easy OCR:** Image Recognition can be enabled regardless of the selected Provider preset.
- **Easy OCR:** When a model or endpoint explicitly rejects image input, show a warning and stop the remaining OCR requests.

## v1.2.0 — Advanced multi-note generation (source version 1.2.0; AnkiWeb release pending)

- Advanced-only editable **Batch Size** selector (1–99, default 1; dropdown choices 1–10); Easy generation and image OCR remain unchanged.
- Removed the unused gray Resolve button; unavailable fields remain removable inside the source/destination dropdowns.
- Batch Size 1 keeps the existing single JSON output protocol. Larger batches use per-note JSONL, strict Note ID/field validation, partial acceptance, and retry of missing records only. Three consecutive attempts with zero new valid records stop the job; confirmed context-limit rejection stops immediately.
- One final Anki CollectionOp retains snapshot checks, multi-field write atomicity per note and Undo. Cancellation before commit discards uncommitted results. Background commit completion is tracked independently of the TextTab window.
- Added safe structured Provider failure codes, bounded JSONL parsing, targeted tests and four-platform GitHub Actions checks.
- The application title now reads the version directly from `manifest.json`, avoiding the old hard-coded `v1.0.0` title. The Model field selects the LLM; Mode selects Easy or Advanced. **Real Anki/Qt and Undo acceptance remains a separate manual release gate; merging source code does not mean AnkiWeb publication.**

## v1.1.1 — Library synchronization and Audio updates (2026-11-05)

### Text Library

- **Full-library Import/Export:** Text Import and Export now operate on one `AINotePro.library` version 1 JSON file containing saved Easy prompts, Advanced prompts, and Audio Profiles, including all four Edge/Kokoro Voice slots. Existing local saved prompts and profiles remain in `user_files` during an add-on upgrade. The new Import accepts the unified library format, not old prompt-only export JSON.
- **Manual GitHub synchronization:** Added Save to GitHub, Load from GitHub, and repository/branch/JSON-path settings, including repository subdirectories. Uses the HTTPS Contents API; no local git, gh or SSH configuration is required. Remote and local imports are non-destructive; conflicting names gain numbered suffixes and repeated imports avoid duplicate numbered entries.
- **Secure GitHub credentials:** Fine-grained tokens are stored per repository in macOS Keychain, Windows Credential Manager, or Linux Secret Service. The UI displays saved state without revealing the token, requires confirmation to save/replace/remove it, and checks for partial changes when settings persistence fails. Tokens do not enter exported JSON or normal settings files.
- **Reliability and diagnostics:** Added credential/branch/repository preflight, conflict-aware GitHub writes, async network calls, bounded diagnostic logs, full-library validation, atomic local config updates, Audio export field allowlisting, and Unicode-safe prompt/profile name checks.

### Audio and note safety

- **Fourth Voice slot:** Increased the number of independent Voice blocks from three to four for Edge TTS and Kokoro, including migration of saved three-slot profiles.
- **Note Type preflight:** Text Easy and Audio check that all selected notes share one Note Type and that source/destination fields exist before generating or writing. Mixed Note Types reject the batch; different card templates within one Note Type are still supported.

### Compatibility and upgrades

- The GitHub sync format is `AINotePro.library` version 1; sync is manual, not automatic. Different names with identical content are retained as separate aliases; conflicting names can map differently on different devices while saved content is preserved.
- Keep the add-on's `user_files` directory during upgrades. Restart Anki after installing the new `.ankiaddon`.
- The bundled libraries and the 13 Text providers are unchanged from v1.1.0 in this release.
- **Before upgrading:** Back up `user_files`. The new Import accepts unified Library JSON, not previously exported single-prompt JSON files. Export a fresh library from v1.1.1 when moving saved prompts and Audio Profiles between computers.
- **GitHub visibility:** Save to GitHub uploads prompt text and Audio Profile settings to the repository and path you select. Do not use a public repository for private prompt content. Provider API keys and GitHub tokens are excluded.

## v1.1.0 — Text and Audio upgrades (2026-11-03)

### Text

- **Updated LLM providers:** Refreshed the built-in provider presets and endpoint configuration, with 13 supported providers covering hosted and local models.
- **Reasoning controls:** Added per-model reasoning settings (Off, Low, Medium, High, and Model Default). Model Default leaves reasoning behavior to the selected model service.
- **Multiple inputs and outputs:** Added Advanced text generation with multiple source and destination fields, explicit output declarations, and validated JSON results.

### Audio

- **Updated Edge TTS:** Upgraded the bundled `edge-tts` library from **7.0.0 to 7.3.1**. Edge voice names now show region codes (for example, `US-AriaNeural` and `GB-SoniaNeural`) to help identify accents, without changing voice selection or saved settings.
- **Improved speed and volume controls:** Removed the Pitch slider from the Audio interface and improved Speed and Volume adjustments with sliders and step buttons.
- **Local Kokoro TTS:** Added support for a separately deployed **Kokoro TTS** service, including a Kokoro MLX server running on **Mac mini M4**. AINotePro connects to the service; it does not install or run the TTS model itself.

## v1.0.0 — Initial release

- Added text generation for selected Anki notes.
- Added OpenAI-compatible provider presets for OpenAI, DeepSeek, OpenRouter, DashScope/Qwen, Moonshot/Kimi, Zhipu GLM, SiliconFlow, Groq, Together, Perplexity, Gemini-compatible endpoint, LM Studio, LocalAI, and Ollama.
- Added prompt template save, automatic load on selection, delete, import, and export.
- Added last successful model persistence.
- Added optional image-source mode for vision-capable models.
- Added audio generation with Edge TTS and Anki `[sound:...]` field insertion.
- Moved local settings and prompt templates to Anki's upgrade-safe `user_files` folder.
- Disabled prompt/response body logging by default for release privacy.
- Prevented failed text generations from writing `[Error]` text into note fields.
- Restricted image OCR file reads to Anki's media folder by default.
- Added write confirmations and undo checkpoints for multi-note or same-field generation.
- Fixed editor toolbar launch behavior.
- Fixed single-note field update behavior by applying generated results on Anki's main thread.
- Fixed audio field insertion when opened from the editor toolbar.

# AINotePro

[English](README.md) | [简体中文](README.zh-CN.md)

AINotePro is an Anki add-on for adding AI-generated text and audio to note fields. It can be opened from the Browse window menu or from the editor toolbar button above a note.

**Current version: 1.5.0.** [Download from GitHub Releases](https://github.com/ernestyu/AINotePro/releases/tag/v1.5.0) · [What's new](changelog.md#v150--resources-custom-endpoints-and-compact-audio-2026-12-18). The window title reads `AINotePro — v1.5.0` from `manifest.json`. GitHub publication and AnkiWeb upload are separate; see the release checklist for verification scope.

## Features

- Generate text in **Easy** mode (single source/destination) or **Advanced** mode (multiple source/destination fields with checkable multi-select lists, batch size 1–99, and independently validated JSONL or Schema-constrained JSON records for multiple notes).
- Use saved prompt templates with `{Source Field}` or `{Source}` placeholders.
- Save, load, and delete prompt templates; import/export a complete library containing both Text prompt modes and saved Audio Profiles in one JSON file.
- Manually save a complete Library snapshot to GitHub, or load a remote snapshot after a default-Cancel overwrite confirmation. GitHub tokens are kept in the operating system credential store; sync is not automatic.
- Use the 13 built-in chat providers: OpenAI, Anthropic, DeepSeek, OpenRouter, DashScope/Qwen, Moonshot/Kimi, Zhipu GLM, SiliconFlow, Groq, Gemini, llama.cpp, vLLM, and Ollama; add any number of saved Custom Endpoints using either OpenAI-compatible or native Anthropic-compatible Messages APIs.
- Refresh available models when the provider exposes a models endpoint. Chat Endpoint remains editable; model discovery uses its own built-in endpoint or the local server address.
- Remember settings and model selections for each provider, including per-model Reasoning preferences. All 13 providers expose the Reasoning selector; **Model Default** sends no reasoning override.
- Optionally send images from a source field as Base64 image data to a vision-capable OpenAI-compatible model. In Easy mode, **Image Recognition** is user-selectable for any Text provider preset, including custom endpoints; if the model/API explicitly rejects images, the add-on shows an error dialog and stops the remaining OCR batch. Advanced mode does not support image input.
- Audio: Edge TTS, [UtterFolio Lite (Kokoro MLX)](https://github.com/ernestyu/utterfolio-lite) and [UtterFolio Studio (Breeze TTS)](https://github.com/ernestyu/utterfolio-studio). Multilingual local voice selection, saved Studio voices, four independent Voice blocks, per-note random selection, named Audio Profiles, preview, background synthesis and controlled media writes. Lite and Studio Profiles use Compact 48 kbps MP3 output by default; uncheck Compact to request standard output.
- Process one selected note or multiple selected notes from the Browser; Advanced has no arbitrary 100-note batch cap (preflight validation still applies).
- v1.4.0 reduces repeated work in Audio and Text batches: local TTS downloads one MP3, Edge waits only between actual requests, model refresh/check run in the background, and OCR reads images on demand.
- Resource is a cache-first browser for official public Recipes and Demo Decks. It never fetches on first open; Refresh is explicit. Recipe import adds one compatible prompt, while Demo Deck import is separately confirmed and delegated to Anki's native package importer.

## Requirements

- Anki 26.05 or newer is the tested target for the current release.
- Internet access is required for remote AI providers and Edge TTS.
- A compatible API key is required for paid or hosted LLM providers.
- Ollama, llama.cpp, and vLLM require a local server to be running before generation.
- Image OCR requires a vision-capable model and an endpoint that accepts OpenAI-style `image_url` message parts. Some servers expose the same model name in a text-only endpoint; in that case OCR will fail even if another UI can use a vision variant.
- Image OCR reads the current local image file from Anki's media folder on demand in the background worker (supporting Anki media references and inline `data:image/...;base64,...` images). Remote image URLs are not fetched or forwarded for privacy and security; download remote images into Anki media first. For same-user concurrent processes modifying paths on disk, standard library path validation is used rather than OS-native atomic directory locking.

## Installation

### From AnkiWeb

1. Open Anki.
2. Go to `Tools > Add-ons > Get Add-ons`.
3. Paste the AnkiWeb code for AINotePro.
4. Restart Anki.

For v1.5.0, use the [GitHub release package](https://github.com/ernestyu/AINotePro/releases/tag/v1.5.0) if the version on AnkiWeb is older or unavailable.

### From a local `.ankiaddon` file

1. Back up `user_files` before upgrading, then download `AINotePro-v1.5.0.ankiaddon` from [GitHub Releases](https://github.com/ernestyu/AINotePro/releases/tag/v1.4.0). See [Upgrade notes](#upgrading-to-v150).
2. Double-click it, or use `Tools > Add-ons > Install from file`.
3. Restart Anki.

## Basic Usage

1. Open the Browse window and select one or more notes.
2. Open `AINotePro > Add Context to selected Field...`, or click the AINotePro editor toolbar button.
3. Choose the `Text` tab.
4. Select a provider, edit **Chat Endpoint** (cloud) or **Server Address** (local) as needed, enter an API key if required, and choose or type a model name.
5. Write a prompt. Use `{Source Field}` where the selected source field content should be inserted.
6. Choose the source and destination fields.
7. Click `Generate`.

### Text Advanced mode

Text also provides an **Advanced** mode for one or more existing source fields
and one or more existing destination fields on notes of the same Note Type.
Select the fields at the bottom of the Text page and use each source as
`{Field Name}`. Declare each requested result once with `{OUT:Field Name}`.
For example, `{Text}\n{OUT:Translation}\nTranslate naturally.` Advanced checks
that the selected and declared source/destination sets match before it sends a
request. **Batch Size** is a compact editable selector with dropdown choices 1–10, default 1, and manual entry of 1–99 (two digits maximum). At size 1,
Advanced uses the original single-note JSON object protocol. At sizes 2–99,
Advanced sends several notes per model request and accepts independently
validated records identified by Note ID: JSONL with JSON Schema Off, or a single
JSON object containing a records array with JSON Schema On. If 10 notes yield 8 valid
records, only the other 2 are retried; the following fresh batch again uses
the selected size. Three consecutive requests with no new valid record stop
the entire task. A confirmed context/output limit error stops immediately
and suggests lowering Batch Size. There is no automatic context detection.

Advanced never runs Image Recognition or OCR. It converts existing readable
field HTML to text, rejects empty or media-only sources for the whole batch,
and asks before replacing non-empty targets. There is no fixed 100-note limit;
all selected notes still undergo the same batch-wide preflight before requests.
Valid model outputs are held until one final Anki CollectionOp checks note
snapshots and writes fields under the existing grouped Undo protocol. Cancel
stops new HTTP attempts, waits for the current attempt, and retains validated
results, including the current response. A collection/lifecycle safety stop can
prevent further writes. Easy/OCR generate in the background and apply valid
results one note at a time on the main thread, with native per-note Undo.
Easy and Advanced prompts remain separate. Literal prompt braces
must be escaped as `{{` and `}}`.

Before Text Easy or Audio generation, all selected notes are checked for a single **Note Type** and valid Source/Destination fields. A mixed selection is rejected before any model or TTS request or note write. Different card templates of the same Note Type are allowed; Text Advanced already performs its own full-batch validation.

### Audio

Choose **Generate using**:

| Provider | Setup and voices |
| --- | --- |
| Edge-TTS | Internet access; language, gender, voice, Speed and Volume. Region codes such as `US-AriaNeural` identify accents. |
| Kokoro MLX (UtterFolio Lite) | Start [UtterFolio Lite](https://github.com/ernestyu/utterfolio-lite) separately; default `http://127.0.0.1:7860`. Select language, accent, gender and voice. |
| Breeze TTS (UtterFolio Studio) | Start [UtterFolio Studio](https://github.com/ernestyu/utterfolio-studio) separately; default `http://127.0.0.1:7861`. Create/save voices in Studio, then select an available registered voice in AINotePro. |

Lite recognizes English (American/British), Chinese (Mandarin), Japanese, Spanish, French, Hindi, Italian and Brazilian Portuguese voice categories. Actual choices depend on the server catalog; synthesis may require additional language/G2P dependencies on the server. Studio exposes its saved English, Chinese and Reference voices; voice design, import, deletion and engine settings remain in Studio. AINotePro does not install or start either engine. Local services must use loopback HTTP; remote LAN addresses, redirects and proxy routing are not supported for these two adapters.

1. Choose the provider and language; configure up to four enabled Voice blocks. Select an available voice for every enabled block. Local services support speed 0.70–1.30×, not Volume; Edge supports Speed and Volume. Arrow buttons adjust supported sliders by 1%. A complete enabled block is chosen uniformly for each note.
2. Use **Retry** if a local service is unavailable. Studio discovers saved voices when activated and retains a successful list for the current dialog/address. Close and reopen AINotePro after adding voices in Studio. No automatic voice substitution is performed when a saved ID is unavailable.
3. Enter preview text and click **Preview** on the desired Voice block. Playback uses Qt Multimedia and a temporary MP3, not an Anki media entry.
4. Choose Source/Destination fields. By default, notes with an existing sound tag are skipped. **Replace existing audio** removes all matching old sound references, including human recordings, and appends one new reference while retaining other text, HTML and whitespace. Confirm before generation even for one note; old media files are not proactively deleted. The historical `audio_provenance_v1.json` is no longer read, migrated or removed.
5. Select an Audio Profile to load its settings. Unsaved changes prompt Save (the previous Profile), Discard or Cancel. Save creates or updates the named Profile; Delete removes the Profile, not media. Generate does not save draft edits.
6. Click **Generate**. Synthesis is sequential and runs in the background; media registration and note writes use the Anki UI thread with collection-lifecycle checks. Cancel stops further work; previously completed writes are retained.

Both local adapters use shared standard-library HTTP transport, a 420-second overall deadline for synthesis/download, a 10-second discovery deadline, a 6000-character text limit and a 20 MiB MP3 limit. The plugin downloads and validates the first MP3 output only. Studio uses the saved voice with fixed instruction/seed/CFG defaults. Edge retains at least 500 ms between actual requests; skipped notes and final cleanup do not add that delay. Once Anki media sync completes, playback does not need the original TTS service.

### Upgrading to v1.5.0

Back up `user_files` before installing. Existing Audio Profiles are retained; when an existing on-disk configuration requires Studio migration, the original configuration is backed up as `user_files/user_config.json.pre-studio-audio.bak` before migration. This backup may contain API keys: keep it private and do not upload it. An incompatible or failed migration should be resolved without overwriting the original configuration.

**Library compatibility and changed GitHub behavior:** v1.5.0 still reads Library v1 and v2 and writes v2; older clients cannot read v2. Local Import remains a non-destructive merge. GitHub **Save** now replaces the configured remote file with the current local Library snapshot, and GitHub **Load** replaces local Easy prompts, Advanced prompts and Audio Profiles only after an explicit default-Cancel confirmation. Use Git history to recover an earlier remote snapshot. Custom Endpoints, API keys, GitHub credentials, current provider settings and the public Resource cache are never included. Back up `user_files` and upgrade all devices that share the Library before using Save or Load. See the [v1.5.0 changelog](changelog.md).

## Public Resources

Choose the **Resource** tab to browse the official public catalogue. Opening the tab uses a valid local cache when one exists and does not contact the network. Click **Refresh** when you want to check the official repository for newer public content; each refresh binds the catalogue and its selected files to one resolved public commit.

A **Recipe** is previewed before its single Easy or Advanced prompt is added to the matching local prompt list. Existing prompts are not replaced. A **Demo Deck** is only downloaded after you confirm; AINotePro verifies its declared path, byte size and SHA-256, then asks Anki's native package importer to perform the import. Resource is public content, not your private Library.

## Custom Text Endpoints

In **Text → Provider**, choose **Custom Endpoint…** to open the separate manager. Add a name, select **OpenAI-compatible** or **Anthropic-compatible**, enter a Base URL and optional API key, then click **Refresh Models** and select a returned model before saving. Custom model names cannot be typed manually.

For safety, plain HTTP is allowed only for localhost, loopback, private or link-local IP addresses. Remote and named hosts require HTTPS. Custom requests do not follow redirects. Anthropic-compatible endpoints use the native Messages API, disable the AINotePro Reasoning override, and do not support OpenAI JSON Schema output. Custom Endpoints are local-only: they are excluded from Library files, GitHub sync, public Resources and Audio settings.

## Prompt Templates

Prompt templates are stored in the add-on's `user_files` folder. Anki preserves this folder during add-on upgrades, so prompts and local settings are not erased when the add-on is updated.

Select a saved prompt from **Prompt Name** to load it immediately. **New** asks for a name and starts a blank, unsaved prompt; **Save** creates that new prompt or updates the selected saved prompt. **Save As** copies the current editor text to a different, new name. **Delete** removes the selected saved prompt. New, Save, Save As and Delete remain on the right.

**Import** and **Export** operate on one complete **AINotePro library** JSON (`format: AINotePro.library`, `version: 2`), containing saved Easy prompts, Advanced prompts, and all Audio Profiles with their Edge/Kokoro/Breeze Voice configurations, source and destination fields. Import reads unified Library v1 and v2; export and GitHub Save write v2 only. Upgrade all sharing clients before writing v2; older clients cannot read it. Export never includes unsaved drafts, Text Provider settings, API keys, or the machine's selected Audio Profile ID. Export to an existing filename creates a `(1)`, `(2)` copy. Import does not overwrite existing entries: the same name and contents are skipped, while name conflicts with different contents create `Name (1)`, `Name (2)` copies. New Audio Profiles receive new internal UUIDs; existing Profile IDs and the active selection are unchanged. Easy's protected Default is never overwritten, and Advanced's dynamic Default is excluded. All three domains are validated before one atomic local configuration write.

### GitHub library sync: complete setup guide (private repository recommended)

This feature stores your **saved** Easy/Advanced prompts and Audio Profiles in **one JSON file** in your GitHub repository. It does **not** upload Anki decks, notes, generated audio files, LLM settings, or API keys. Synchronization is **manual**, not automatic. You do not need to install Git, GitHub CLI, configure SSH, or use a terminal.

**Step 1 — Create a repository for your personal library.**

1. Sign in to [GitHub](https://github.com), click **+ → New repository**, or open [github.com/new](https://github.com/new).
2. Choose your account under **Owner**. For **Repository name**, you can use `anki-personal-library`. Select **Private** (recommended), since prompts or Audio Profiles may contain personal information. This must be **your own data repository**, not the `ernestyu/AINotePro` add-on source repository.
3. Select **Add a README file** to initialize the repository, then click **Create repository**. Check the actual default branch shown on GitHub (usually `main`). Existing repositories are also supported, but the selected branch must already exist.
4. For a repository URL such as `https://github.com/yourname/anki-personal-library`, AINotePro needs **only** `yourname/anki-personal-library`. Do **not** manually create `ainotepro-library.json` on GitHub; the first successful Save creates it.

**Step 2 — Create a fine-grained Personal Access Token with limited permissions.**

1. On GitHub, select your avatar → **Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**, or go directly to [Create a fine-grained token](https://github.com/settings/personal-access-tokens/new).
2. Enter a **Token name**, such as `AINotePro Library Sync`, and choose an **Expiration**. Once expired, you will need to generate and save a replacement token.
3. Set **Resource owner** to the account or organization that owns the repository created in Step 1. Under **Repository access**, choose **Only select repositories**, then select **only** `anki-personal-library`. Do not grant access to all repositories.
4. Under **Repository permissions**, locate **Contents** and choose **Read and write**. GitHub may add **Metadata: Read-only** automatically; this is expected. No Administration, Actions, Issues, or other write permissions are needed. To Save/Load from a private repository, use this token. Anonymous Load may work for a public repository.
5. Click **Generate token** and copy it immediately (fine-grained tokens typically start with `github_pat_`). GitHub does not display the complete token again. Do not put it into a repository, issue, screenshot, or chat. If lost, generate a replacement. An organization may require administrator approval of the token.

**Step 3 — Enter the exact settings in AINotePro.**

1. In Anki, open AINotePro → **Text**. Click **Settings** next to **Save to GitHub** and **Load from GitHub**, opening **GitHub AINotePro Library Settings**.
2. Fill out the form (replace `yourname` with your GitHub login):

   | Field | Example | What it means |
   |---|---|---|
   | **Repository** | `yourname/anki-personal-library` | Enter `owner/repo`, **not** the full URL or a `.git` suffix |
   | **Branch** | `main` | Must be an **existing** branch; use the actual name shown on GitHub (sometimes `master`) |
   | **JSON path** | `ainotepro-library.json` | Relative path **inside the repository**, not a local file path; for example `anki/ainotepro-library.json` also works |
   | **Access token** | Paste the new `github_pat_…` token | Only required when no token is saved for this repository or when replacing it |

3. After entering Repository, allow the status to update to **Token status: Not saved for this repository**. Paste the token into **Access token**, click **OK**, then choose **Yes** in **Confirm GitHub Token Storage**. The add-on writes the token to the OS credential store and reads it back to verify. The resulting success message confirms **local token storage only**; it is **not** proof of remote GitHub access or successful upload.
4. On later visits, **Token status: Saved in system credential store** and a disabled token input are **normal**. Do not paste the token again. To rotate an expired token, click **Replace Token**, enter the new value, and confirm **OK → Yes**. To remove the saved token from this computer, check **Remove saved token for this repository** and confirm. Tokens are stored separately for each repository.
5. Secure storage uses **macOS Keychain**, **Windows Credential Manager**, or **Linux Secret Service** (with a working `secret-tool`). Tokens are not written to `user_config.json` or exported libraries. If the OS credential store is unavailable, AINotePro reports an error rather than saving plaintext.

**Step 4 — Upload the first library (Save to GitHub).**

1. First **Save** any Text prompts and Audio Profiles you intend to keep. **Unsaved drafts are not transferred**; save or discard outstanding prompt edits before syncing.
2. Click **Save to GitHub**. A successful first Save creates the JSON file at the selected Branch/JSON path. Later saves write the current complete local Library snapshot to the same remote path, using the remote file SHA for conflict protection and retrying a concurrent update up to three times. GitHub commit history retains older snapshots. You do not need to edit the JSON manually.
3. Wait for **AINotePro library saved to GitHub** or **GitHub AINotePro library is already up to date**. Open the repository on GitHub, select the configured branch, and verify that the file exists at the expected path. **This is the upload verification**, not the earlier token-storage message.

**Step 5 — Restore the library on another computer (Load from GitHub).**

1. Install AINotePro in Anki on the second computer. Open the same **Settings** window and enter the **same Repository, Branch, and JSON path**.
2. For a private repository, you must **save a token on this computer as well** (the same still-valid repository-scoped token is acceptable). Tokens are **not** synchronized through the library. A public repository may allow Load without a token.
3. Click **Load from GitHub**. AINotePro first explains that Load will replace the local Library and defaults to **Cancel**. After confirmation it atomically replaces Easy prompts, Advanced prompts and Audio Profiles; remote items absent from the snapshot are removed locally. It does not change Provider settings, API keys, GitHub settings, the Resource cache or Custom Endpoints.
4. Later, after changing something on computer A, use **Save to GitHub** on A and **Load from GitHub** on B. Save the intended complete state before loading it elsewhere. This is **not real-time two-way automatic sync**, conflict merge or version browser; use GitHub commit history to recover an older remote snapshot.

**Troubleshooting by error stage.**

| Error / symptom | What to check |
|---|---|
| `check_repository` / HTTP 404 | Repository must be `owner/repo` rather than a URL. Confirm it exists, the token's **Resource owner** is correct, **Only select repositories** includes it, and any organization token approval is complete |
| `check_branch` / HTTP 404 | The selected branch does not exist or cannot be accessed; verify `main` versus `master` on GitHub |
| HTTP 401 / 403 | Token expired, was revoked, or lacks permissions; verify **Contents: Read and write**; use **Replace Token** if needed |
| `read_file` / HTTP 404 | After repository and branch checks pass, a missing JSON file is **normal for the first Save**; Load requires an earlier successful Save and the same JSON path |
| `create_or_update_file` / HTTP 409 / 422 | Check concurrent edits, branch protection, write access, and target file/path conflicts, then retry |
| Credential store unavailable | Check macOS Keychain, Windows Credential Manager, or the Linux Secret Service session and `secret-tool`. Do not copy the token into plaintext configuration |
| Prompt names get `(1)`, `(2)` | Same name, different content existed on different devices; numbered copies are intentional non-overwriting merge behavior |

**Snapshot contract:** GitHub Save is a complete replacement of the configured remote Library file, guarded by its current SHA. GitHub Load is a confirmed complete replacement of the local Library domains. Local JSON Import and public Recipe Import keep their separate non-destructive merge/add semantics. Existing Text provider settings, API keys, Custom Endpoints and GitHub credentials are never synchronized.

**GitHub synchronization diagnostics and security:** GitHub requests check repository and branch visibility before treating a 404 on the library file as a first-time upload. The error dialog reports the failing stage (check_repository, check_branch, read_file, create_or_update_file), HTTP status, and GitHub Request ID. A bounded rotating log is stored under `user_files/logs/github_sync.log`, **and every request result is also printed in the Anki launch terminal**. Both include stage, status, GitHub Request ID, repository/branch/path and whether a token was supplied, but never the token, Authorization headers or library contents. If the log file cannot be written, the error dialog reports the logging failure instead of claiming the file was saved. For a private repository, a saved Keychain token alone does not prove that GitHub granted access: verify the fine-grained token's resource owner, selected repository, Contents permissions, and expiry. For support, share the error stage and a redacted diagnostic log, not your token.


The built-in **Default** is protected from Save, Delete and Import overwrites. You can edit it temporarily and use Save As to keep a copy. Existing customized Default text is retained; this update does not reset it. When switching away from unsaved changes, the editor offers Save / Discard / Cancel (or Discard / Cancel for Default). The Prompt Name selector is read-only; naming is handled by New and Save As.

## Provider Notes

AINotePro uses OpenAI-compatible HTTP requests for most text providers. A provider entry is a convenience preset for **Chat Endpoint**, model discovery and default model; it does not guarantee that every account, region or server exposes the same model list. In Text, the **Temperature** field is next to API Key, and the footer places the GitHub link, **Restore Default LLM Parameters**, and Help on the left; Close and Generate remain on the right. Restore affects only the selected Text provider and preserves its API key (and the current local server address).

**Defaults:** Temperature 0.5, Reasoning Model Default, JSON Schema Off, and Advanced Batch Size 1. Existing saved preferences are preserved during upgrades. Restore Default LLM Parameters resets the current provider's temperature to 0.5 and reasoning preferences within its existing scope.

**Reasoning:** Off, Low, Medium, High, and Model Default are selectable for every built-in provider, with preferences saved per model. **Model Default** sends no reasoning control field and uses the server default. Explicit selections send `reasoning_effort` on OpenAI-compatible Chat endpoints (Off = `none`, Low/Medium/High = `low`/`medium`/`high`); whether the backend honors it depends on its API and model. For native Ollama, Off sends `think: false` and Low/Medium/High send `think: true` without a guaranteed strength difference. Unsupported values can fail on some services; use Model Default when you do not need a manual override. A custom OpenAI-compatible NInfer server can be used through an editable Chat Endpoint even when a cloud preset is selected.

**JSON Schema:** Optional, off by default. Enable it next to Reasoning; the plugin performs a live structured-output capability check for the current provider, endpoint and model. A failed check leaves it Off. Changing the endpoint invalidates prior verification. Easy/OCR request a content object; Advanced uses the declared fields or a records array. Schema constrains output structure, not factual or semantic quality.

**Streaming and Cancel:** Text requests normally use SSE (OpenAI-compatible) or NDJSON (native Ollama). Connection timeout is 15 seconds and streaming read timeout is 300 seconds of inactivity, not a total generation limit. Only an explicit unsupported-stream response permits one non-streaming retry (900-second read timeout). After a successful compatibility retry, the same request shape within the current batch can use non-streaming directly; this is not stored across batches. Advanced reuses the compiled prompt within a batch. Cancel stops new requests and retains valid in-flight results; it does not abort HTTP already in progress.

**Diagnostics:** Enable Debug Logging in Anki's Add-ons → AINotePro → Config. It is off by default and is frozen at the start of each generation batch or manual Check/Schema check (changes take effect from the next batch or operation; direct API calls read the latest saved setting). When enabled, terminal diagnostics can include the actual prompt, serialized request body and model output; complete known API keys in each log fragment and image payloads are redacted in the log copy; credentials split across fragments or encoded differently may appear. Protect terminal output before sharing it.

Provider URL examples (the UI edits **Chat Endpoint**, not these base URLs, for cloud providers):

| Provider | Default Base URL | Default Model |
| --- | --- | --- |
| OpenAI | `https://api.openai.com` | `gpt-4o-mini` |
| Anthropic (Claude) | `https://api.anthropic.com` | `claude-sonnet-4-5` |
| DeepSeek | `https://api.deepseek.com` | `deepseek-chat` |
| OpenRouter | `https://openrouter.ai/api` | `openai/gpt-4o-mini` |
| DashScope/Qwen | `https://dashscope.aliyuncs.com/compatible-mode` | `qwen-plus` |
| Moonshot/Kimi | `https://api.moonshot.cn` | `moonshot-v1-8k` |
| Zhipu GLM | `https://open.bigmodel.cn/api/paas` | `glm-4-flash` |
| SiliconFlow | `https://api.siliconflow.cn` | `Qwen/Qwen2.5-7B-Instruct` |
| Groq | `https://api.groq.com/openai` | `llama-3.1-8b-instant` |
| Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.0-flash` |
| llama.cpp | `http://127.0.0.1:8080` | user-defined |
| vLLM | `http://127.0.0.1:8000` | user-defined |
| Ollama | `http://localhost:11434` | `llama3` |

Refresh Models and Check run in background workers; the relevant controls remain busy until the operation completes. If `Refresh` returns no models, type the model name manually. The Models Endpoint field is not user-editable in this UI; model refresh uses the provider's saved/built-in Models Endpoint, while llama.cpp and vLLM derive it from the current Server Address. Many OpenAI-compatible servers do not provide a complete `/models` response.

## Privacy

AINotePro sends selected note field content to the provider you configure. If image source mode is enabled, images in the source field may be read from your Anki media folder, encoded as Base64 data, and sent to the configured model endpoint. Audio generation sends selected text to the chosen Edge TTS service or to the configured local loopback UtterFolio Lite or Studio Gradio service.

Do not use the add-on with private, medical, legal, or confidential notes unless you understand and accept the privacy policy of the selected provider.

API keys and provider settings are stored locally in the add-on's `user_files/user_config.json`.

When **Debug Logging** is explicitly enabled through Anki's Add-ons → AINotePro → Config, the launch terminal can contain complete prompts, request bodies and model replies. Treat terminal output as sensitive and clear or protect it before sharing.

## Troubleshooting

- If no text appears in the destination field, confirm that the source field is not empty, the prompt contains `{Source Field}` or `{Source}`, and the provider returns non-empty content.
- If image OCR fails with a server error, confirm that the exact endpoint accepts image inputs, not only text chat completions.
- If image OCR reports a remote image URL, download the image and add it to Anki media first.
- If model refresh fails, type the model name manually and use `Check`.
- If audio is not appended, confirm that a voice is enabled and the destination field exists on the selected note type.
- For local providers, confirm that the local server is running and reachable from Anki.
- If Reasoning Off/Low/Medium/High fails or seems ineffective, check whether the exact server/model supports the transmitted control field, or select Model Default to omit the override. For a local NInfer OpenAI-compatible endpoint, Off sends `reasoning_effort: "none"`.
- If Audio speed/volume buttons show blank glyphs in an older version, update the add-on to the revision with Qt-drawn left/right arrows and restart Anki.

## Support

Please report bugs and feature requests on GitHub:

https://github.com/ernestyu/AINotePro/issues

When reporting a bug, include:

- Anki version and operating system.
- Provider name, Base URL, and model name. Do not include API keys.
- Whether the issue happens from the Browse menu, editor toolbar button, or both.
- The exact error message from Anki, if any.

## License

AINotePro is released under the MIT License. Vendored third-party dependencies keep their own licenses; see `THIRD_PARTY_NOTICES.md` and the metadata files in `libs/`.

## Development

The add-on entry point is `__init__.py`. The current user-facing dialog lives in `ainotepro/ainotepro_gui.py`, with tab implementations in `ainotepro/ui/text_tab.py` and `ainotepro/ui/tts_tab.py`.

Run a syntax check before packaging:

```bash
python3 -m compileall __init__.py ainotepro
```

Build a package from the add-on root:

```bash
find . -name "__pycache__" -type d -prune -exec rm -rf {} +
rm -f ../AINotePro.ankiaddon
zip -r ../AINotePro.ankiaddon * \
  -x "user_data/*" "user_files/*" "ainotepro/logs/*" "*.pyc" "*.pyo" ".git/*" "*.DS_Store" "*.bak" "meta.json"
zip -ur ../AINotePro.ankiaddon user_files/README.txt
```

The generated zip must contain `__init__.py` at the top level. Do not include the parent `AINotePro/` folder inside the archive.

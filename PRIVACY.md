# Privacy Policy

[English](PRIVACY.md) | [简体中文](PRIVACY.zh-CN.md)

AINotePro does not run its own cloud service. It sends data only to the provider endpoints you configure or to the audio generation service used by the add-on.

## Data sent for text generation

When you generate text, AINotePro sends the selected source field content and prompt text to the selected LLM provider.

## Data sent for image OCR

When image source mode is enabled, AINotePro may read an image referenced in the selected source field from Anki's media folder, encode it as Base64, and send it to the selected vision-capable LLM endpoint. It also accepts existing `data:image/...;base64,...` image data. The release build refuses to read `file://` images outside Anki's media folder, and remote image URLs are not fetched or forwarded.

## Data sent for audio generation

When you generate speech, AINotePro sends the selected source field text to **Edge TTS, UtterFolio Lite (Kokoro MLX), or UtterFolio Studio (Breeze TTS)**, depending on the selected Audio provider, and stores the resulting MP3 in your Anki media collection. Local audio engines run separately and are not installed or started by the add-on. Their adapters connect only to loopback HTTP without proxies or redirects. Voice discovery retrieves saved voice metadata from the local service; preview sends the preview text and selected voice settings and plays a temporary MP3 rather than adding media to the collection. The local engine may retain generated files according to its own configuration.

## Public Resource catalogue

When you click **Refresh** in Resource, AINotePro contacts the official public GitHub repository to resolve its current commit and download the public catalogue and selected public files. It stores a validated catalogue cache locally. Opening Resource without Refresh does not make a network request. Recipe text and confirmed Demo Deck packages are public content; importing a Deck is performed by Anki's native importer.

## Local storage

Provider settings (including Temperature and per-model Reasoning preferences), API keys, model names, Audio Profiles, and prompt templates are stored locally in the add-on's `user_files` folder, which Anki preserves during add-on upgrades. When an existing configuration needs Studio migration, the original configuration is backed up as `user_config.json.pre-studio-audio.bak` in that directory. The backup may contain API keys; it is not exported or synchronized and should be kept private.

## Custom Text Endpoints

A Custom Endpoint sends the same selected note text, prompt, model name and applicable request settings as other Text providers to the Base URL you choose. Its API key is stored only in local `user_files/user_config.json`; it is not included in Library files, public Resource data or GitHub credentials. Plain HTTP is accepted only for localhost, loopback, private and link-local IP addresses; remote and named hosts must use HTTPS. Requests do not follow redirects.

## Optional manual GitHub library synchronization

When you explicitly choose **Save to GitHub**, AINotePro writes one complete Library v2 snapshot to the repository, branch and path you configure using GitHub's HTTPS Contents API. The file contains saved Easy and Advanced prompt text and Audio Profile settings (including Voice, provider, source/destination field names, and the configured local Lite/Studio addresses and saved preview text). **Anyone with read access to that repository can read these contents**; public repositories are publicly readable. **Load from GitHub** first shows a default-Cancel warning and, after confirmation, replaces local Easy prompts, Advanced prompts and Audio Profiles with the remote snapshot. Remote items absent from the snapshot are removed locally. GitHub commit history, not the Library file, holds older snapshots. Sync is manual, not automatic.

The library excludes Text provider API keys and configuration, Custom Endpoints and their API keys, GitHub credentials, unsaved drafts, local Audio Profile UUIDs, current Audio Profile selection, live voice-discovery snapshots, reference audio/codes, generated media and the public Resource cache. A GitHub fine-grained token, if used, is stored per repository in the operating system's credential store (macOS Keychain, Windows Credential Manager, or Linux Secret Service), not in the library or `user_config.json`. GitHub receives the token as an HTTPS authorization credential when authenticated requests are made.

GitHub sync logs at `user_files/logs/github_sync.log` and the Anki launch terminal record the operation stage, HTTP status, GitHub Request ID, repository/branch/path, and whether a token was present; they do not intentionally record token values, Authorization headers, or library contents. Repository and path names may still reveal information, so review or redact them before sharing logs.

## Diagnostic logging

When Debug Logging is explicitly enabled through Anki's Add-ons → AINotePro → Config, AINotePro writes diagnostic output to Anki's launch terminal, including complete prompts, serialized request bodies and model responses. It replaces complete known API keys within each log fragment and hides image Base64 payloads in this log copy; credentials split across fragments or encoded differently may remain visible, and note text may contain sensitive information. Debug Logging is off by default and changes take effect at the next batch or operation; protect or clear terminal output before sharing it. The remote provider still receives the selected note data needed for processing.

## Sensitive data

Do not use AINotePro with sensitive notes unless you trust the configured provider and understand that provider's privacy policy and data retention practices.

# AINotePro — AnkiWeb Description Draft

[English](ANKIWEB_DESCRIPTION.md) | [简体中文](ANKIWEB_DESCRIPTION.zh-CN.md)

AINotePro adds AI-assisted text and audio generation to Anki's Browse window and editor.

## Features

- **Text Easy:** Generate text from one source field into one destination field, with reusable prompts and optional Image Recognition regardless of Provider preset. If the model or endpoint explicitly rejects image input, a warning is shown and remaining OCR requests stop.
- **Text Advanced:** Select multiple source and destination fields using checkboxes and explicit `{OUT:Field Name}` declarations. A compact editable Batch Size selector (dropdown 1–10, default 1; manual entry up to 99) combines multiple notes per model request with independently validated JSONL responses (Schema Off) or structured JSON records (Schema On). Partial valid results are retained; only missing notes are retried. Batch Size 1 uses the original single-note JSON protocol. All selected notes undergo batch-wide preflight; there is no arbitrary 100-note limit.
- Save, reuse, import and export prompt templates. The built-in Default prompt is protected.
- **Unified Library Import/Export:** Read Library v1/v2; export and GitHub Save write v2, including Edge/Lite/Studio Audio Profiles. Existing entries are preserved. Upgrade all devices sharing a library before writing v2; older add-ons cannot read it.
- **Manual GitHub Library snapshots:** Open **Settings** next to Save/Load. Save writes the current complete Library snapshot through the GitHub Contents API; Load defaults to Cancel and replaces only Library domains after confirmation. Tokens remain in the operating system credential store; synchronization is never automatic.
- **Public Resources:** A cache-first Resource tab browses official public Recipes and Demo Decks. Opening it makes no network request; Refresh is explicit. Compatible Recipes are added to local prompts, while confirmed Demo Deck imports use Anki's native package importer after path, size and SHA-256 verification.
- **Custom Text Endpoints:** Manage any number of local OpenAI-compatible or native Anthropic-compatible endpoints in a separate window. Refresh Models supplies selectable models; Custom requests reject redirects, remote/named hosts require HTTPS, and endpoint credentials never enter Library files or public Resources.
- Use 13 built-in text providers: OpenAI, Anthropic, DeepSeek, OpenRouter, DashScope/Qwen, Moonshot/Kimi, Zhipu GLM, SiliconFlow, Groq, Gemini, llama.cpp, vLLM and Ollama. Cloud Chat Endpoints and local Server Addresses remain editable.
- Set **Temperature** and per-model **Reasoning** (Off / Low / Medium / High / Model Default) for all 13 presets. Model Default sends no reasoning override; explicit choices depend on the model server's API support. Native Ollama has a Think on/off control without guaranteed intensity levels.
- **Defaults and structured output:** Temperature 0.5, Reasoning Model Default, JSON Schema Off, Advanced Batch Size 1. Optional JSON Schema requires a live capability check for the selected provider/endpoint/model. Saved settings are preserved on upgrade.
- **Text Streaming and Cancel:** SSE or native Ollama NDJSON; Cancel stops new requests and retains valid results from the current request. Easy/OCR write per note with native Undo; Advanced retains grouped Undo. Optional local Debug Logging is available in Add-ons → AINotePro → Config (off by default).
- Refresh available models where supported, or enter a model manually. The Models Endpoint remains an internal setting; the UI does not expose a separate endpoint editor.
- **Audio:** Edge TTS, [UtterFolio Lite (Kokoro MLX)](https://github.com/ernestyu/utterfolio-lite) and [UtterFolio Studio (Breeze TTS)](https://github.com/ernestyu/utterfolio-studio). Lite supports eight language categories; Studio discovers saved English, Chinese and reference voices. Up to four Voice blocks, preview, named Profiles, background synthesis and controlled audio replacement. Local voice availability depends on the separately running service.
- **Compact local audio:** Lite and Studio Profiles default to Compact 48 kbps MP3 output and can be switched back to standard output.
- **v1.4.0 batch improvements:** Single MP3 download for local TTS, Edge cooldown only between actual requests, on-demand OCR image reads, reduced Text parsing and prompt work, asynchronous Refresh Models and Check.
- **Batch safety:** Text Easy and Audio verify that selected notes use one Note Type and contain the chosen source/destination fields before generation.
- Generate for one or multiple selected notes; apply conservative note/media write rules.

## Requirements

- Anki 26.05 or newer is the target version; available TTS voices depend on the selected service.
- Hosted providers require network access and, where applicable, your own API key.
- Local text servers and UtterFolio Lite/Studio run separately; the local audio adapters require loopback HTTP (default ports 7860/7861).
- OCR requires an endpoint that actually supports image input. For privacy, supported sources are Anki media images and `data:image/...;base64,...`; remote image URLs are not fetched.

## Upgrade notes

Back up user_files before installing. If required, configuration migration creates a private pre-Studio backup. Older clients cannot read the new Library v2 export. See https://github.com/ernestyu/AINotePro/releases/tag/v1.4.0 .

## Privacy

AINotePro sends the selected source text and prompts to the chosen LLM service. If image input is enabled, eligible Anki media images may be encoded as Base64 and sent to that endpoint. Audio text is sent to Edge TTS or your configured local UtterFolio Lite or Studio service. Provider settings and API keys are stored locally. Review the applicable provider policy before processing sensitive notes.

If you use GitHub Sync, the complete library JSON (prompts and Audio Profile settings) is stored in your selected GitHub repository. Check whether that repository is public or private and who can access it. Tokens remain in the OS credential store and are not uploaded.

Optional Debug Logging can print complete prompts, request bodies and model responses in Anki's launch terminal. Complete known credentials within a fragment and image payloads are hidden, but split or differently encoded credentials and private note content may remain. Protect terminal output before sharing.

## Support

Report issues at https://github.com/ernestyu/AINotePro/issues . Include your Anki version, operating system, provider, Chat Endpoint/Server Address, model and error message. **Do not include API keys or private note contents.**

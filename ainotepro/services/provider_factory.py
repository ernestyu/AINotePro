from __future__ import annotations

from typing import Any, Dict

from ..core.endpoint_urls import (
    ANTHROPIC_COMPATIBLE_FORMAT,
    OPENAI_COMPATIBLE_FORMAT,
    is_custom_endpoint_provider,
)


OPENAI_COMPATIBLE_TEXT_PROVIDERS = {
    "openai",
    "deepseek",
    "openrouter",
    "dashscope",
    "moonshot",
    "zhipu",
    "siliconflow",
    "groq",
    "gemini",
    "anthropic",
    "llama_cpp",
    "vllm",
}


def create_provider(service_type: str, provider_name: str, config: Dict[str, Any]):
    service_type = service_type.lower()
    raw_name = str(provider_name or "")
    provider_name = raw_name.lower()

    if service_type == "text":
        if is_custom_endpoint_provider(raw_name):
            api_format = (config or {}).get("api_format")
            if not api_format:
                from ..config.manager import ConfigManager
                api_format = ConfigManager().get_provider_config("text", raw_name).get("api_format")
            if api_format == OPENAI_COMPATIBLE_FORMAT:
                from .text.openai_text import OpenAITextProvider
                return OpenAITextProvider(raw_name)
            if api_format == ANTHROPIC_COMPATIBLE_FORMAT:
                from .text.anthropic_text import AnthropicTextProvider
                return AnthropicTextProvider(raw_name)
            raise ValueError(f"Unsupported Custom Endpoint API format: {api_format}")
        if provider_name in OPENAI_COMPATIBLE_TEXT_PROVIDERS:
            from .text.openai_text import OpenAITextProvider
            return OpenAITextProvider(provider_name)
        if provider_name == "ollama":
            from .text.ollama_text import OllamaTextProvider
            return OllamaTextProvider()
    elif service_type == "image":
        raise ValueError("Image generation providers are not available in this build")
    elif service_type == "audio":
        if provider_name == "kokoro_gradio":
            from .audio.kokoro_gradio import KokoroGradioProvider
            return KokoroGradioProvider()
        if provider_name == "breeze_gradio":
            from .audio.breeze_gradio import BreezeGradioProvider
            return BreezeGradioProvider()
        if provider_name in ("edge_tts", "edge-tts"):
            from .audio.edge_tts import EdgeTTSProvider
            return EdgeTTSProvider()

    raise ValueError(f"Unknown provider: {service_type}:{provider_name}")

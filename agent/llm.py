import os
from pathlib import Path

from langchain_openai import ChatOpenAI


def _get_config_value(key: str, default: str = "") -> str:
    value = os.getenv(key)
    if value:
        return value

    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return default

    for line in env_path.read_text().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        if k.strip() == key:
            return v.strip().strip("\"'")

    return default


def build_chat_llm(*, json_object: bool = False) -> ChatOpenAI:
    provider = _get_config_value("MODEL_PROVIDER", "groq").strip().lower()
    model_kwargs = {}
    if json_object and provider in {"openai", "vllm", "ollama"}:
        model_kwargs["response_format"] = {"type": "json_object"}

    timeout_seconds = float(_get_config_value("LLM_TIMEOUT_SECONDS", "20") or 20)
    common = {"temperature": 0, "timeout": timeout_seconds}
    if model_kwargs:
        common["model_kwargs"] = model_kwargs

    if provider == "groq":
        return ChatOpenAI(
            model=_get_config_value("GROQ_MODEL", "llama-3.1-8b-instant"),
            api_key=_get_config_value("GROQ_API_KEY"),
            base_url=_get_config_value("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
            **common,
        )
    if provider == "openai":
        return ChatOpenAI(
            model=_get_config_value("OPENAI_MODEL", "gpt-4o-mini"),
            api_key=_get_config_value("OPENAI_API_KEY"),
            **common,
        )
    if provider == "vllm":
        return ChatOpenAI(
            model=_get_config_value("VLLM_MODEL", "Qwen/Qwen2.5-14B-Instruct"),
            api_key=_get_config_value("VLLM_API_KEY", "EMPTY"),
            base_url=_get_config_value("VLLM_BASE_URL", "http://127.0.0.1:8000/v1"),
            **common,
        )
    if provider == "ollama":
        return ChatOpenAI(
            model=_get_config_value("OLLAMA_MODEL", "qwen2.5:14b"),
            api_key=_get_config_value("OLLAMA_API_KEY", "ollama"),
            base_url=_get_config_value("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1"),
            **common,
        )
    raise ValueError(
        f"Unsupported MODEL_PROVIDER '{provider}'. Use 'groq', 'openai', 'vllm', or 'ollama'."
    )

"""Runtime-selectable Ollama model provider for local and cloud models."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from threading import RLock
from typing import Any

import requests
from langchain_core.prompts import ChatPromptTemplate

from config import settings


_SETTINGS_PATH = Path(__file__).resolve().parent / "memory" / "model_settings.json"
_LOCK = RLock()


class ModelProviderError(RuntimeError):
    """A model endpoint is unavailable or incorrectly configured."""


def _normalise_base_url(value: str) -> str:
    return value.strip().rstrip("/")


class RuntimeModelSettings:
    def __init__(self) -> None:
        self.provider = settings.MODEL_PROVIDER
        self.base_url = settings.OLLAMA_BASE_URL
        self.model = settings.OLLAMA_MODEL
        self._api_key = settings.OLLAMA_API_KEY
        self._load()

    def _load(self) -> None:
        if not _SETTINGS_PATH.exists():
            return
        try:
            data = json.loads(_SETTINGS_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        self.provider = str(data.get("provider") or self.provider)
        self.base_url = str(data.get("base_url") or self.base_url)
        self.model = str(data.get("model") or self.model)

    def public(self) -> dict[str, Any]:
        with _LOCK:
            return {
                "provider": self.provider,
                "base_url": self.base_url,
                "model": self.model,
                "api_key_configured": bool(self._api_key),
            }

    def update(self, provider: str, base_url: str, model: str, api_key: str | None = None) -> dict[str, Any]:
        if provider not in {"ollama_local", "ollama_cloud"}:
            raise ValueError("Provider must be ollama_local or ollama_cloud.")
        effective_url = _normalise_base_url(
            base_url or (settings.OLLAMA_CLOUD_URL if provider == "ollama_cloud" else settings.OLLAMA_BASE_URL)
        )
        if not effective_url.startswith(("http://", "https://")):
            raise ValueError("Ollama base URL must start with http:// or https://.")
        if provider == "ollama_cloud" and not (api_key or self._api_key):
            raise ValueError("An Ollama API key is required for direct cloud access.")
        with _LOCK:
            self.provider = provider
            self.base_url = effective_url
            self.model = model.strip()
            if api_key is not None:
                self._api_key = api_key.strip()
            _SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            _SETTINGS_PATH.write_text(
                json.dumps(
                    {"provider": self.provider, "base_url": self.base_url, "model": self.model},
                    indent=2,
                ),
                encoding="utf-8",
            )
            return self.public()

    def headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers


runtime_models = RuntimeModelSettings()

_NON_GENERATIVE_MARKERS = ("embed", "nomic-bert", "modern-bert", "bge-", "all-minilm", "rerank", "laya:")
_NON_GENERATIVE_CAPABILITIES = {"embedding", "decision"}
_PREFERRED_LOCAL_MODELS = ("qwen2.5-coder:7b", "qwen2.5-coder:3b", "gemma4:e4b")
_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_ROLE_MAP = {"human": "user", "ai": "assistant", "system": "system"}


def _is_non_generative(name: str, item: dict[str, Any]) -> bool:
    """Hide embedding/classifier models that cannot answer chat prompts."""
    capabilities = {str(value).casefold() for value in item.get("capabilities") or []}
    if capabilities and "completion" not in capabilities and not capabilities - _NON_GENERATIVE_CAPABILITIES:
        return True
    details = item.get("details") or {}
    families = [str(details.get("family") or ""), *(str(value) for value in details.get("families") or [])]
    haystack = " ".join([name, *families]).casefold()
    return any(marker in haystack for marker in _NON_GENERATIVE_MARKERS)


def list_models(
    provider: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> list[dict[str, Any]]:
    current = runtime_models.public()
    selected_provider = provider or str(current["provider"])
    selected_url = _normalise_base_url(
        base_url
        or str(current["base_url"])
        or (settings.OLLAMA_CLOUD_URL if selected_provider == "ollama_cloud" else settings.OLLAMA_BASE_URL)
    )
    headers = runtime_models.headers()
    if api_key is not None:
        if api_key.strip():
            headers["Authorization"] = f"Bearer {api_key.strip()}"
        else:
            headers.pop("Authorization", None)
    try:
        response = requests.get(f"{selected_url}/api/tags", headers=headers, timeout=8)
        response.raise_for_status()
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        hint = "Start Ollama and retry." if selected_provider == "ollama_local" else "Check the cloud URL and API key."
        raise ModelProviderError(f"Could not reach Ollama at {selected_url}. {hint}") from exc
    models = []
    for item in payload.get("models", []):
        name = str(item.get("name") or item.get("model") or "").strip()
        if name and not _is_non_generative(name, item):
            details = item.get("details") or {}
            models.append(
                {
                    "name": name,
                    "size": int(item.get("size") or 0),
                    "parameter_size": str(details.get("parameter_size") or ""),
                    "quantization": str(details.get("quantization_level") or ""),
                }
            )
    return sorted(models, key=lambda item: item["name"].casefold())


def list_ollama_models(
    provider: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> list[dict[str, Any]]:
    """Installed generative chat models for the selected Ollama endpoint."""
    return list_models(provider, base_url, api_key)


def invoke_prompt(
    prompt: ChatPromptTemplate,
    variables: dict[str, Any],
    *,
    json_mode: bool = False,
    timeout: int = 120,
) -> str:
    current = runtime_models.public()
    model = str(current["model"]).strip()
    if not model:
        raise ModelProviderError("No Ollama model is selected. Open Settings, refresh models, and choose one.")
    formatted = prompt.format_messages(**variables)
    messages = [{"role": _ROLE_MAP.get(message.type, "user"), "content": str(message.content)} for message in formatted]
    try:
        num_ctx = int(os.getenv("OLLAMA_NUM_CTX", "8192"))
    except ValueError:
        num_ctx = 8192
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0, "num_ctx": num_ctx},
    }
    is_local = current["provider"] == "ollama_local"
    # Direct Ollama Cloud currently does not guarantee structured output.
    if json_mode and is_local:
        payload["format"] = "json"
        # Thinking models otherwise spend minutes reasoning before emitting JSON.
        payload["think"] = False

    def post() -> Any:
        response = requests.post(
            f"{str(current['base_url']).rstrip('/')}/api/chat",
            headers=runtime_models.headers(),
            json=payload,
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json().get("message", {}).get("content", "")

    try:
        try:
            content = post()
        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            fallback = _recover_local_model(model) if status == 404 and is_local else ""
            if not fallback:
                raise
            payload["model"] = model = fallback
            content = post()
    except (requests.RequestException, ValueError) as exc:
        raise ModelProviderError(f"Ollama request failed for model '{model}': {exc}") from exc
    content = _THINK_BLOCK.sub("", str(content or "")).strip()
    if not content:
        raise ModelProviderError(f"Ollama model '{model}' returned an empty response.")
    return content


def _recover_local_model(stale_model: str) -> str:
    """Switch away from a model that is not installed locally; return '' if nothing usable exists."""
    try:
        installed = [item["name"] for item in list_ollama_models()]
    except ModelProviderError:
        return ""
    installed = [name for name in installed if name != stale_model]
    if not installed:
        return ""
    chosen = next((name for name in _PREFERRED_LOCAL_MODELS if name in installed), installed[0])
    current = runtime_models.public()
    try:
        runtime_models.update("ollama_local", str(current["base_url"]), chosen)
    except (ValueError, OSError):
        with _LOCK:
            runtime_models.model = chosen
    return chosen

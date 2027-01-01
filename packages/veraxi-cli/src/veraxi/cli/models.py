"""Veraxi CLI Model Discovery & Selection.

Lists available LLM models per provider from the 3-layer catalog
(server ``/api/models/catalog`` when connected, or local ``ModelCatalogService``
and bundled ``models_dev_snapshot.json`` when standalone/offline), detects active
API credentials, and manages the active model selection.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from typing import Any

from veraxi.cli.config import load_cli_config, set_config_value

PROVIDER_KEY_VARS = {
    "OpenAI": ["OPENAI_API_KEY", "openai_api_key"],
    "Anthropic": ["ANTHROPIC_API_KEY", "anthropic_api_key"],
    "Google": ["GEMINI_API_KEY", "gemini_api_key", "LLM_API_KEY"],
    "Groq": ["GROQ_API_KEY", "groq_api_key"],
    "DeepSeek": ["DEEPSEEK_API_KEY", "deepseek_api_key"],
    "Mistral": ["MISTRAL_API_KEY", "mistral_api_key"],
    "Kimi": ["MOONSHOT_API_KEY", "moonshot_api_key"],
    "Local": [],  # Local, requires no API key
}


def _fetch_server_catalog(
    include_legacy: bool = False,
    force_refresh: bool = False,
) -> dict[str, list[str]] | None:
    """Query a configured Veraxi server's /api/models/catalog endpoint."""
    config = load_cli_config()
    endpoint = os.environ.get("VERAXI_API_URL") or config.get("endpoint")
    if not endpoint:
        return None
    base = endpoint.rstrip("/")
    url = f"{base}/api/models/catalog" if not base.endswith("/api") else f"{base}/models/catalog"
    if force_refresh:
        url = f"{url}?refresh=true"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            if resp.status != 200:
                return None
            payload = json.loads(resp.read().decode("utf-8"))
        providers = payload.get("providers")
        if not isinstance(providers, dict):
            return None
        result: dict[str, list[str]] = {}
        for pdata in providers.values():
            if not isinstance(pdata, dict):
                continue
            display = str(pdata.get("display_name") or "Unknown")
            models = [
                str(m["id"])
                for m in pdata.get("models", [])
                if isinstance(m, dict)
                and m.get("id")
                and (include_legacy or not m.get("is_legacy", False))
                and not m.get("is_deprecated", False)
            ]
            result[display] = models
        return result or None
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError):
        return None


def _get_supported_models(
    include_legacy: bool = False,
    force_refresh: bool = False,
) -> dict[str, list[str]]:
    """Retrieve supported models from server catalog or local ModelCatalogService."""
    server_catalog = _fetch_server_catalog(
        include_legacy=include_legacy,
        force_refresh=force_refresh,
    )
    if server_catalog is not None:
        return server_catalog

    from backend.services.model_catalog import get_model_catalog_service

    svc = get_model_catalog_service()
    if force_refresh:
        svc.get_catalog(force_refresh=True)
    return svc.get_default_provider_models(include_legacy=include_legacy)


def _is_provider_ready(provider: str, config: dict) -> bool:
    """Check if API keys are configured for this provider."""
    var_names = PROVIDER_KEY_VARS.get(provider, [])
    if not var_names:
        return True  # Local Ollama is always considered ready

    for var in var_names:
        if os.environ.get(var) or config.get(var.lower()) or config.get(var):
            return True
    return False


def get_current_active_model() -> str:
    """Detect active default model from config or environment."""
    config = load_cli_config()
    return (
        config.get("default_model")
        or os.environ.get("LLM_MODEL_NAME")
        or "gemini-3.5-flash"
    )


def run_models_list(
    provider_filter: str | None = None,
    as_json: bool = False,
    include_legacy: bool = False,
    force_refresh: bool = False,
) -> None:
    """List supported AI providers and models."""
    catalog = _get_supported_models(
        include_legacy=include_legacy,
        force_refresh=force_refresh,
    )
    config = load_cli_config()
    current_model = get_current_active_model()

    if provider_filter:
        provider_filter = provider_filter.strip().lower()
        matched = {
            k: v for k, v in catalog.items()
            if provider_filter in k.lower()
        }
        if not matched:
            print(
                f"Error: Unknown provider '{provider_filter}'. "
                f"Available: {', '.join(catalog.keys())}",
                file=sys.stderr,
            )
            sys.exit(1)
        catalog = matched

    if as_json:
        providers_payload: dict[str, Any] = {}
        result: dict[str, Any] = {
            "current_model": current_model,
            "providers": providers_payload,
        }
        for prov, models in catalog.items():
            providers_payload[prov] = {
                "ready": _is_provider_ready(prov, config),
                "models": models,
            }
        print(json.dumps(result, indent=2))
        return

    cyan = "\033[36m"
    bold = "\033[1m"
    green = "\033[32m"
    yellow = "\033[33m"
    dim = "\033[2m"
    reset = "\033[0m"

    print(f"\n{bold}{cyan}╔════════════════════════════════════════════════════════════════════╗{reset}")
    print(f"{bold}{cyan}║                 Veraxi Supported LLM Models Catalog                ║{reset}")
    print(f"{bold}{cyan}╚════════════════════════════════════════════════════════════════════╝{reset}")
    print(f"  Active Model: {bold}{green}{current_model}{reset}\n")

    for provider, models in catalog.items():
        is_ready = _is_provider_ready(provider, config)
        status_tag = (
            f"{green}[READY - KEY SET]{reset}"
            if is_ready
            else f"{yellow}[NO KEY CONFIGURED]{reset}"
        )
        print(f"  {bold}{provider:<16}{reset} {status_tag}")
        print("  " + "─" * 45)

        for m in models[:6]:
            is_active = m == current_model
            prefix = f"  {green}▶ {bold}" if is_active else "    • "
            suffix = f" (active default){reset}" if is_active else ""
            print(f"{prefix}{m}{suffix}")

        if len(models) > 6:
            print(f"    {dim}... and {len(models) - 6} more models (--all for snapshots){reset}")
        print()

    print(f"  {dim}Tip: Switch active model with: vx models use <model_name>{reset}\n")


def run_models_set(model_name: str) -> None:
    """Set the active default model (allows any custom day-0 model ID)."""
    if not model_name:
        print(
            "Error: Model name required. Example: vx models use gemini-3.5-flash",
            file=sys.stderr,
        )
        sys.exit(1)

    ok = set_config_value("default_model", model_name)
    if ok:
        print(f"✓ Active default model set to: {model_name}")
    else:
        sys.exit(1)

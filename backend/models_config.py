# Per-model pricing, in USD per 1M tokens, used ONLY to display an
# estimated cost alongside real token usage (see
# backend/mcp_server/formatter.py: shape_usage). This table is
# intentionally EMPTY by default: Veraxi is BYOK and ships no price
# list, so no cost is shown until an operator fills this in with the
# prices their provider actually charges them. Never invent prices
# here — a missing entry means "cost unknown" (null), not zero.
#
# Format:
#   MODEL_PRICING_USD_PER_1M_TOKENS = {
#       "gpt-4o": {"prompt": 2.50, "completion": 10.00},
#   }
# Keys are matched against the model name exactly, then against the
# name with any LiteLLM provider prefix ("openai/gpt-4o") stripped.
MODEL_PRICING_USD_PER_1M_TOKENS: dict[str, dict[str, float]] = {}


def get_default_provider_models() -> dict[str, list[str]]:
    """Return the active chat model map derived from the 3-layer catalog."""
    from backend.services.model_catalog import get_model_catalog_service

    return get_model_catalog_service().get_default_provider_models()


# Backwards-compatible module-level mapping populated from the dynamic
# models.dev catalog (and bundled offline snapshot fallback).
DEFAULT_PROVIDER_MODELS: dict[str, list[str]] = get_default_provider_models()

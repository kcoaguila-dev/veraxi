# 10. 3-Layer Hybrid Dynamic Model Registry

Date: 2026-12-02

## Status

Accepted

## Context

Veraxi previously maintained three separate hardcoded model lists:

1. `backend/models_config.py` (`DEFAULT_PROVIDER_MODELS`), which accumulated dead and non-chat models (`davinci-002`, `babbage-002`, `mistral-embed`, `canopylabs/orpheus-*` TTS, `meta-llama/llama-prompt-guard-*`, `-customtools` variants).
2. `app/lib/features/chat/view_models/chat_state.dart` (`providerModelsProvider`), a duplicate static Dart map that bypassed `ModelConfigRepository.getProviderModels()`.
3. `packages/veraxi-cli/src/veraxi/cli/models.py`, a third stale fallback dictionary.

In addition, `backend/routes/admin.py` only polled `/v1/models` for OpenAI (using the server key) and Local (`x-byod-local-url`), while `backend/mcp_server/orchestrator.py` and `backend/services/repo_files.py` inferred provider routing by checking membership in `DEFAULT_PROVIDER_MODELS`.

## Decision

1. **3-Layer Hybrid Registry (`backend/services/model_catalog.py`)**:
   - **Layer 1 (Community Metadata Backbone)**: Fetch `https://models.dev/api.json` with a configurable 24-hour TTL (`MODEL_CATALOG_TTL_SECONDS`) and fall back to a bundled snapshot (`backend/data/models_dev_snapshot.json`) refreshed weekly via GitHub Actions (`scripts/sync_model_catalog.py`). When `MODEL_CATALOG_OFFLINE=true`, no external request is made.
   - **Layer 2 (Live Provider Discovery)**: `backend/services/provider_discovery.py` queries native `/models` endpoints per provider using the user's BYOK key (or `X-BYOD-Local-URL` for Local/Ollama, guarded by SSRF validation). Cloud results are cached in a bounded in-memory TTL cache (15 minutes, max 256 entries) keyed by `PBKDF2-HMAC-SHA256(provider + "\x00" + key + "\x00" + base_url, process_salt, 100_000)` offloaded off the event loop — raw API keys are never persisted, logged, or sent in URL query parameters. Local keyless discovery uses a keyless URL cache key.
   - **Layer 3 (Client Picker + Custom Model Escape Hatch)**: Flutter, `vx` CLI, and MCP (`list_models`) consume `GET /api/models/catalog` and `POST /api/models/discover`. Users can also add arbitrary custom model IDs per provider for day-0 model launches.

2. **Non-Chat Filtering & Legacy Classification**:
   - Models whose `modalities.output` omits `"text"` or whose IDs match non-chat patterns (`embed`, `whisper`, `tts`, `audio`, `realtime`, `dall-e`, `imagen`, `veo`, `moderation`, `prompt-guard`, `orpheus`, `transcribe`, `rerank`, `instruct` completion-only) are excluded from chat pickers.
   - Dated snapshots (`-YYYYMMDD`, `-YYYY-MM-DD`, `-0613`, `-0314`, `-0301`, `-1106`, `-0125`), deprecated models, and superseded generations are marked `is_legacy=True` so they stay hidden by default while remaining searchable.
   - Unknown chat models returned live by a provider `/models` endpoint are preserved (`source="live"`, `is_legacy=False`) so day-0 releases work immediately.

3. **Explicit Provider Routing & Pricing Integrity**:
   - `ChatRequest`, `normalize_litellm_model`, and `code_budget_for_model` accept an explicit `provider` field so routing never depends on list membership.
   - `MODEL_PRICING_USD_PER_1M_TOKENS` in `backend/models_config.py` remains operator-only; Veraxi does not fabricate or auto-apply third-party pricing to user bills.
   - ADR-0004 (`backend/thinking_policy.py`) remains the single source of truth for thinking parameter translation, and ADR-0005 (`antigravity_acp`) remains isolated in the Subscriptions section.

## Consequences

- **Positive**: Zero manual maintenance of model lists across backend, Flutter, and CLI; clean chat pickers without embedding/TTS noise; works offline in air-gapped Docker; day-0 models work immediately.
- **Negative**: Weekly GitHub Action PRs keep `models_dev_snapshot.json` fresh; live discovery adds one cached HTTP call per configured BYOK provider when refreshing.

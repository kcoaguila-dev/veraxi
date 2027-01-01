import sys

BASH_COMPLETION = """
# Bash completion for veraxi / vx
_veraxi_completions() {
    local cur prev words cword
    _init_completion -n : || return

    local commands="chat init brief research review ingest login whoami logout stats hook schema trace check impact context remember resolve reopen memory memories cluster repo rules sync prune mcp completion config models doctor web eval xray vuln dbt briefing"
    local mcp_commands="install doctor query"
    local hook_commands="install uninstall"
    local cluster_commands="add list remove link"
    local memory_commands="list export import audit prune stats"
    local eval_commands="ablation"
    local memories_commands="list add edit expire delete"
    local xray_commands="index symbol impact"
    local vuln_commands="sync report"
    local dbt_commands="upload lineage"
    local rules_commands="sync list"
    local config_commands="list get set unset"
    local models_commands="list set"
    local web_commands="search fetch"
    local clients="claude cursor claude-code cline all"

    if [[ ${cword} -eq 1 ]]; then
        COMPREPLY=( $(compgen -W "${commands}" -- ${cur}) )
        return 0
    fi

    case "${prev}" in
        web)
            COMPREPLY=( $(compgen -W "${web_commands}" -- ${cur}) )
            return 0
            ;;
        config)
            COMPREPLY=( $(compgen -W "${config_commands}" -- ${cur}) )
            return 0
            ;;
        models)
            COMPREPLY=( $(compgen -W "${models_commands}" -- ${cur}) )
            return 0
            ;;
        mcp)
            COMPREPLY=( $(compgen -W "${mcp_commands}" -- ${cur}) )
            return 0
            ;;
        hook)
            COMPREPLY=( $(compgen -W "${hook_commands}" -- ${cur}) )
            return 0
            ;;
        cluster|repo)
            COMPREPLY=( $(compgen -W "${cluster_commands}" -- ${cur}) )
            return 0
            ;;
        memory)
            COMPREPLY=( $(compgen -W "${memory_commands}" -- ${cur}) )
            return 0
            ;;
        eval)
            COMPREPLY=( $(compgen -W "${eval_commands}" -- ${cur}) )
            return 0
            ;;
        memories)
            COMPREPLY=( $(compgen -W "${memories_commands}" -- ${cur}) )
            return 0
            ;;
        xray)
            COMPREPLY=( $(compgen -W "${xray_commands}" -- ${cur}) )
            return 0
            ;;
        vuln)
            COMPREPLY=( $(compgen -W "${vuln_commands}" -- ${cur}) )
            return 0
            ;;
        dbt)
            COMPREPLY=( $(compgen -W "${dbt_commands}" -- ${cur}) )
            return 0
            ;;
        rules)
            COMPREPLY=( $(compgen -W "${rules_commands}" -- ${cur}) )
            return 0
            ;;
        --client)
            COMPREPLY=( $(compgen -W "${clients}" -- ${cur}) )
            return 0
            ;;
        --endpoint|--key|--tenant|--limit|--commit|--context|--min-score|--hops)
            return 0
            ;;
        completion)
            COMPREPLY=( $(compgen -W "bash zsh" -- ${cur}) )
            return 0
            ;;
    esac

    if [[ "${words[1]}" == "mcp" && ${cword} -eq 2 ]]; then
        COMPREPLY=( $(compgen -W "${mcp_commands}" -- ${cur}) )
        return 0
    fi
}

complete -F _veraxi_completions veraxi
complete -F _veraxi_completions vx
"""

ZSH_COMPLETION = """
#compdef veraxi vx

_veraxi() {
    local -a commands
    commands=(
        'chat:Start interactive knowledge assistant'
        'init:Initialize Veraxi agent instructions'
        'brief:Generate structured briefing doc'
        'review:Audit git diff against knowledge base'
        'ingest:Ingest documents or URLs'
        'login:Authenticate and persist API credentials'
        'whoami:Display active user identity and status'
        'logout:Remove stored credentials'
        'stats:Display database and knowledge graph health'
        'hook:Manage Git pre-commit hooks for architectural review'
        'schema:Display knowledge graph ontology and schema'
        'trace:Trace multi-hop causal/dependency paths for an entity'
        'check:Grounding and factual accuracy gatekeeper for CI'
        'context:Assemble token-efficient grounding context for agents'
        'remember:Save an architectural rule or constraint to memory'
        'resolve:Mark an issue or caveat as resolved (prevents re-solving)'
        'memory:Inspect and list architectural memories'
        'cluster:Manage cross-repository microservice clusters'
        'repo:Manage repository registration and clusters'
        'impact:Architectural blast radius analysis before refactoring'
        'rules:Manage and sync rules with AI editors (CLAUDE.md, .cursorrules)'
        'sync:1-Command sync of architectural rules to AI editor files'
        'mcp:Manage MCP server configuration'
        'config:Manage CLI settings, endpoints, and provider API keys'
        'models:Discover supported AI providers and select default models'
        'doctor:Run system and connectivity diagnostics'
        'web:Zero-dependency web search and clean page reader'
        'eval:Evidence evals (ablation)'
        'xray:Repo X-Ray code graph'
        'vuln:Vulnerability intel'
        'dbt:dbt manifest and lineage'
        'briefing:Corpus briefing'
        'memories:User memories (Supabase, distinct from memory)'
        'completion:Generate shell auto-completion script'
    )

    if (( CURRENT == 2 )); then
        _describe 'command' commands
    fi
}

_veraxi "$@"
"""


def run_completion(shell: str = "bash") -> None:
    if shell == "bash":
        print(BASH_COMPLETION.strip())
    elif shell == "zsh":
        print(ZSH_COMPLETION.strip())
    else:
        print(f"Unsupported shell '{shell}'. Supported: bash, zsh.", file=sys.stderr)
        sys.exit(1)

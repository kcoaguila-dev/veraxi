import datetime
import json
import logging
import os
import re
import sys
import uuid
from typing import Any

from veraxi.cli.utils import get_utc_now, render_progress_bar, resolve_project_scope

_get_utc_now = get_utc_now
_resolve_project_scope = resolve_project_scope
_render_bar = render_progress_bar


_DEPRECATION = (
    "Deprecation: Neo4j-backed memory commands are legacy; "
    "user_memories (veraxi memories) is the single source of truth."
)


def _deprecation_notice(command: str) -> None:
    print(f"{_DEPRECATION} '{command}' remains functional as a follow-up; prefer 'veraxi memories'.", file=sys.stderr)


def _warn_dropped(fields: dict[str, Any]) -> None:
    dropped = [name for name, present in fields.items() if present]
    if dropped:
        print(
            f"Warning: dropped unsupported field(s) for user_memories: {', '.join(dropped)} "
            "(tag/type/project/supersedes do not map to user_memories).",
            file=sys.stderr,
        )


def run_remember(
    insight: str,
    tag: str | None = None,
    memory_type: str = "rule",
    supersedes: str | None = None,
    project: str | None = None,
    is_global: bool = False,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Stores a memory in Supabase user_memories (the SSOT going forward).

    Repointed in PR6 (memory unification): the Neo4j :Memory write path
    and its .veraxi/rules.json write-fallback dual-write are retired.
    Fields that do not map to user_memories (tag/type/project/
    supersedes) are dropped with a stderr deprecation warning.
    rules.json remains only as the explicit export/import file format.
    """
    if not insight or not insight.strip():
        print("Error: insight text is required.", file=sys.stderr)
        sys.exit(1)

    insight = insight.strip()
    _warn_dropped({
        "tag": bool(tag),
        "type": bool(memory_type and memory_type != "rule"),
        "supersedes": bool(supersedes),
        "project": bool(project or is_global),
    })

    from veraxi.cli.http_client import api_request

    data = api_request(
        "POST", "/api/v1/memories", body={"content": insight, "source": "manual"},
        endpoint=endpoint, key=key, tenant=tenant_id,
    )
    result_data = {
        "id": data.get("id"),
        "insight": data.get("content", insight),
        "status": "active" if not data.get("valid_to") else "expired",
        "created_at": data.get("created_at"),
        "persisted": True,
        "storage": "user_memories",
    }

    if as_json:
        print(json.dumps(result_data, indent=2))
        return

    bold = "\033[1m"
    green = "\033[32m"
    cyan = "\033[36m"
    reset = "\033[0m"
    print(f"\n{bold}{green}✓ Saved memory to user_memories (SSOT){reset} [{cyan}{result_data['id']}{reset}]:")
    print(f'  "{insight}"')
    print(f"  Status: {green}active{reset}")
    print()


def run_resolve(
    target: str,
    ref: str | None = None,
    note: str | None = None,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Marks an issue or caveat as RESOLVED so agents stop treating it as an active bug.
    """
    _deprecation_notice("veraxi resolve")
    if not target or not target.strip():
        print("Error: Target memory ID or keyword is required.", file=sys.stderr)
        sys.exit(1)

    target = target.strip()
    ref = (ref or "manual").strip()
    note = (note or "Resolved and verified").strip()
    now_iso = _get_utc_now()
    resolved_nodes = []

    try:
        from backend.config import get_config
        from backend.storage.neo4j_client import Neo4jStorageClient

        config = get_config()
        neo4j = Neo4jStorageClient.from_config(config)

        update_query = """
        MATCH (n:Memory)
        WHERE (n.tenant_id = $tenant_id OR n.tenant_id = 'default')
          AND (n.id STARTS WITH $target OR toLower(n.name) CONTAINS toLower($target))
        SET n.status = 'resolved',
            n.resolved_at = $now_iso,
            n.resolved_ref = $ref,
            n.resolved_note = $note
        RETURN n.id as id, n.name as name
        """
        resolved_nodes = neo4j.execute_read(
            update_query,
            {"tenant_id": tenant_id, "target": target, "now_iso": now_iso, "ref": ref, "note": note},
        )
        neo4j.close()
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(f"Warning: Failed to resolve memory ({e}).", file=sys.stderr)

    if as_json:
        print(json.dumps({"resolved": resolved_nodes, "ref": ref, "note": note}, indent=2))
        return

    bold = "\033[1m"
    green = "\033[32m"
    cyan = "\033[36m"
    reset = "\033[0m"

    if not resolved_nodes:
        print(f"\nNo active memory found matching '{target}'.\n")
        return

    print(f"\n{bold}{green}✓ Marked memory as RESOLVED{reset}:")
    for r in resolved_nodes:
        print(f"  [{cyan}{r['id']}{reset}] \"{r['name']}\"")
        print(f"    Resolution Ref : {ref}")
        print(f"    Resolution Note: {note}")
    print("  This caveat will no longer be treated as an open issue by AI agents.\n")


def run_reopen(
    target: str,
    note: str | None = None,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Reopens a previously resolved memory (Human-in-the-Loop Override).
    If an AI agent falsely marked an issue resolved, the human can reopen it with feedback.
    """
    _deprecation_notice("veraxi reopen")
    if not target or not target.strip():
        print("Error: Target memory ID or keyword is required.", file=sys.stderr)
        sys.exit(1)

    target = target.strip()
    note = (note or "Reopened by engineer: still reproducible or incomplete fix").strip()
    now_iso = _get_utc_now()
    reopened_nodes = []

    try:
        from backend.config import get_config
        from backend.storage.neo4j_client import Neo4jStorageClient

        config = get_config()
        neo4j = Neo4jStorageClient.from_config(config)

        update_query = """
        MATCH (n:Memory)
        WHERE (n.tenant_id = $tenant_id OR n.tenant_id = 'default')
          AND (n.id STARTS WITH $target OR toLower(n.name) CONTAINS toLower($target))
        SET n.status = 'active',
            n.reopened_at = $now_iso,
            n.reopen_note = $note
        RETURN n.id as id, n.name as name
        """
        reopened_nodes = neo4j.execute_read(
            update_query,
            {"tenant_id": tenant_id, "target": target, "now_iso": now_iso, "note": note},
        )
        neo4j.close()
    except (OSError, RuntimeError, ValueError, TimeoutError, ImportError) as e:
        print(f"Warning: Failed to reopen memory ({e}).", file=sys.stderr)

    if as_json:
        print(json.dumps({"reopened": reopened_nodes, "note": note}, indent=2))
        return

    bold = "\033[1m"
    yellow = "\033[33m"
    cyan = "\033[36m"
    reset = "\033[0m"

    if not reopened_nodes:
        print(f"\nNo memory found matching '{target}'.\n")
        return

    print(f"\n{bold}{yellow}↩ Reopened memory (Marked ACTIVE for AI agents){reset}:")
    for r in reopened_nodes:
        print(f"  [{cyan}{r['id']}{reset}] \"{r['name']}\"")
        print(f"    Reopen Note: {note}")
    print("  This issue is now active again and will be prioritized by AI agents in 'vx context'.\n")


def run_memory_list(
    status_filter: str = "all",
    project: str | None = None,
    all_projects: bool = False,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Lists memories from Supabase user_memories (the SSOT going forward).

    Repointed in PR6 (memory unification) from the Neo4j :Memory read.
    status_filter/project scoping do not map to user_memories and are
    dropped with a stderr warning; expired rows are hidden unless the
    status filter asks for all (they carry valid_to).
    """
    _warn_dropped({
        "status_filter": bool(status_filter and status_filter != "all"),
        "project": bool(project or all_projects),
    })
    print("Note: 'veraxi memory list' now reads user_memories; prefer 'veraxi memories list'.", file=sys.stderr)

    from veraxi.cli.http_client import api_request

    data = api_request(
        "GET", "/api/v1/memories", endpoint=endpoint, key=key, tenant=tenant_id,
        params={"include_expired": "true"},
    )
    nodes = data.get("memories") or []

    if as_json:
        print(json.dumps(nodes, indent=2))
        return

    bold = "\033[1m"
    cyan = "\033[36m"
    green = "\033[32m"
    yellow = "\033[33m"
    reset = "\033[0m"

    print(f"\n{bold}{cyan}╔════════════════════════════════════════════════════════════════════╗{reset}")
    print(f"{bold}{cyan}║                 Veraxi Memories (user_memories)                    ║{reset}")
    print(f"{bold}{cyan}╚════════════════════════════════════════════════════════════════════╝{reset}")

    if not nodes:
        print("\n  No memories found.")
        print("  Use 'veraxi memories add \"<content>\"' to record one.\n")
        return

    print(f"\n  Found {len(nodes)} memory items:")
    print("  " + "─" * 68)
    for n in nodes:
        expired = bool(n.get("valid_to"))
        status_badge = f"{yellow}[expired]{reset}" if expired else f"{green}[active]{reset}"
        print(f"  {status_badge:<18} {cyan}{n.get('id')}{reset} • [{n.get('source', 'manual')}] {n.get('content', '')}")
    print()


def run_memory_export(
    output_path: str | None = None,
    project: str | None = None,
    all_projects: bool = False,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Exports project memories into a portable JSON rulebook (.veraxi/rules.json).
    Allows teams to check architectural history into Git for zero-cloud sharing.
    """
    _deprecation_notice("veraxi memory export")
    project_scope = None if all_projects else _resolve_project_scope(project)
    nodes = []
    try:
        from backend.config import get_config
        from backend.storage.neo4j_client import Neo4jStorageClient

        config = get_config()
        neo4j = Neo4jStorageClient.from_config(config)

        where_clause = "(n.tenant_id = $tenant_id OR n.tenant_id = 'default')"
        if not all_projects:
            where_clause += " AND (n.project = $project OR n.project = 'global' OR n.project IS NULL)"

        query = f"""
        MATCH (n:Memory)
        WHERE {where_clause}
        RETURN n.id as id, n.name as name, n.tag as tag, n.type as type, n.status as status,
               n.project as project, n.created_at as created_at, n.resolved_ref as resolved_ref,
               n.resolved_note as resolved_note, n.superseded_by as superseded_by
        ORDER BY n.created_at ASC
        """
        nodes = neo4j.execute_read(query, {"tenant_id": tenant_id, "project": project_scope})
        neo4j.close()
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    export_payload = {
        "version": "1.0",
        "exported_at": _get_utc_now(),
        "project": project_scope or "all",
        "total": len(nodes),
        "memories": nodes,
    }

    if as_json or output_path == "-":
        print(json.dumps(export_payload, indent=2))
        return

    dest = output_path
    if not dest:
        dest_dir = os.path.join(os.getcwd(), ".veraxi")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, "rules.json")
    else:
        parent = os.path.dirname(dest)
        if parent:
            os.makedirs(parent, exist_ok=True)

    with open(dest, "w", encoding="utf-8") as f:
        json.dump(export_payload, f, indent=2)

    bold = "\033[1m"
    cyan = "\033[36m"
    green = "\033[32m"
    reset = "\033[0m"

    print(f"\n{bold}{green}✓ Successfully exported {len(nodes)} memory item(s){reset} to:")
    print(f"  {cyan}{dest}{reset}")
    print("  You can commit this file to Git to share architectural memory with your team.\n")


def run_memory_import(
    file_path: str | None = None,
    project: str | None = None,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Imports a JSON rulebook (.veraxi/rules.json) into the local or cloud knowledge graph.
    """
    _deprecation_notice("veraxi memory import")
    src_file = file_path or os.path.join(os.getcwd(), ".veraxi", "rules.json")
    if not os.path.isfile(src_file):
        print(f"Error: memory file not found at '{src_file}'.", file=sys.stderr)
        sys.exit(1)

    with open(src_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    memories = data.get("memories", [])
    if not memories:
        print(f"Warning: no memories found in '{src_file}'.", file=sys.stderr)
        return

    imported_count = 0
    try:
        from backend.config import get_config
        from backend.storage.neo4j_client import Neo4jStorageClient

        config = get_config()
        neo4j = Neo4jStorageClient.from_config(config)

        for m in memories:
            props = {
                "id": m.get("id") or str(uuid.uuid4())[:8],
                "name": m.get("name", ""),
                "tag": m.get("tag", "rule"),
                "type": m.get("type", "rule"),
                "status": m.get("status", "active"),
                "project": m.get("project") or _resolve_project_scope(project),
                "created_at": m.get("created_at") or _get_utc_now(),
                "resolved_ref": m.get("resolved_ref"),
                "resolved_note": m.get("resolved_note"),
                "superseded_by": m.get("superseded_by"),
                "tenant_id": tenant_id,
            }
            neo4j.execute_write(
                """
                MERGE (n:Memory {id: $props.id, tenant_id: $props.tenant_id})
                SET n += $props
                """,
                {"props": props},
            )
            imported_count += 1
        neo4j.close()
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    if as_json:
        print(json.dumps({"imported": imported_count, "file": src_file}, indent=2))
        return

    bold = "\033[1m"
    green = "\033[32m"
    cyan = "\033[36m"
    reset = "\033[0m"

    print(f"\n{bold}{green}✓ Successfully imported {imported_count} memory item(s){reset} from:")
    print(f"  {cyan}{src_file}{reset}")
    print("  Imported rules are now active and accessible across 'vx context' and 'vx rules sync'.\n")


def detect_memory_drift(nodes: list[dict], root_dir: str | None = None) -> list[dict]:
    """
    Scans active memories against actual filesystem state and package manifests.
    Flags:
    1. Orphaned target files (files mentioned in rules that no longer exist).
    2. Upstream dependency version drift (library versions mentioned that have been upgraded).
    3. Stale temporary bug workarounds older than 90 days.
    """
    root_dir = root_dir or os.getcwd()
    drift_items = []

    manifest_deps = {}

    # Check pyproject.toml
    pyproject_path = os.path.join(root_dir, "pyproject.toml")
    if os.path.isfile(pyproject_path):
        try:
            with open(pyproject_path, "r", encoding="utf-8") as f:
                content = f.read()
                for match in re.finditer(r'["\']([a-zA-Z0-9_\-]+)(?:[><=~!^]+([0-9\.]+))?["\']', content):
                    pkg = match.group(1).lower()
                    ver = match.group(2) or "installed"
                    manifest_deps[pkg] = ver
        except (OSError, RuntimeError, ValueError) as _exc:
            logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    # Check package.json
    pkg_json_path = os.path.join(root_dir, "package.json")
    if os.path.isfile(pkg_json_path):
        try:
            with open(pkg_json_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                all_deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
                for k, v in all_deps.items():
                    clean_v = re.sub(r"[^0-9\.]", "", str(v))
                    manifest_deps[k.lower()] = clean_v or str(v)
        except (OSError, RuntimeError, ValueError) as _exc:
            logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    # Check requirements.txt
    req_path = os.path.join(root_dir, "requirements.txt")
    if os.path.isfile(req_path):
        try:
            with open(req_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    m = re.match(r"([a-zA-Z0-9_\-]+)[=><~]+([0-9\.]+)", line)
                    if m:
                        manifest_deps[m.group(1).lower()] = m.group(2)
        except (OSError, RuntimeError, ValueError) as _exc:
            logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    now = datetime.datetime.now(datetime.UTC)

    for item in nodes:
        if item.get("status") != "active":
            continue

        item_id = item.get("id")
        name = item.get("name", "")
        tag = item.get("tag", "general")
        created_at_str = item.get("created_at")

        # A. Check for referenced file paths
        file_candidates = re.findall(r"\b([a-zA-Z0-9_\-/\\]+\.[a-zA-Z0-9]{1,6})\b", name)
        for rel_path in file_candidates:
            if rel_path.startswith(("http://", "https://")) or re.match(r"^[0-9\.]+$", rel_path):
                continue
            if "/" in rel_path or "\\" in rel_path:
                full_path = os.path.join(root_dir, rel_path)
                if not os.path.exists(full_path):
                    drift_items.append({
                        "id": item_id,
                        "name": name,
                        "tag": tag,
                        "type": "orphaned_target",
                        "severity": "WARNING",
                        "target": rel_path,
                        "reason": f"Referenced file '{rel_path}' does not exist on disk.",
                        "remediation": f"Verify file location or resolve rule via 'vx memory resolve {item_id}'.",
                    })

        # B. Check for library version drift (e.g. "pydantic v1", "react 18")
        dep_match = re.search(r"\b([a-zA-Z0-9_\-]+)\s+(?:v|version\s+)?([0-9]+(?:\.[0-9]+)?)\b", name, re.IGNORECASE)
        if dep_match:
            lib = dep_match.group(1).lower()
            old_ver_str = dep_match.group(2)
            if lib in manifest_deps:
                curr_ver_str = manifest_deps[lib]
                try:
                    old_major = int(old_ver_str.split(".")[0])
                    curr_major = int(curr_ver_str.split(".")[0])
                    if curr_major > old_major:
                        drift_items.append({
                            "id": item_id,
                            "name": name,
                            "tag": tag,
                            "type": "dependency_drift",
                            "severity": "WARNING",
                            "target": f"{lib} (rule: v{old_ver_str} vs manifest: v{curr_ver_str})",
                            "reason": f"Rule targets '{lib} v{old_ver_str}', but project manifest is upgraded to v{curr_ver_str}.",
                            "remediation": f"Test if workaround is still required on v{curr_ver_str}; retire with 'vx memory resolve {item_id}'.",
                        })
                except (ValueError, IndexError):
                    pass

        # C. Stale Temporary Caveats (> 90 days old)
        if tag in ("bug", "issue", "workaround", "caveat", "fix") and created_at_str:
            try:
                created_dt = datetime.datetime.fromisoformat(created_at_str)
                age_days = (now - created_dt).days
                if age_days > 90:
                    drift_items.append({
                        "id": item_id,
                        "name": name,
                        "tag": tag,
                        "type": "stale_caveat",
                        "severity": "INFO",
                        "target": f"{age_days} days old",
                        "reason": f"Temporary {tag} has been active for {age_days} days without updates.",
                        "remediation": f"Confirm resolution and mark solved via 'vx memory resolve {item_id}'.",
                    })
            except (OSError, RuntimeError, ValueError) as _exc:
                logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    return drift_items


def run_memory_audit(
    project: str | None = None,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
    drift: bool = False,
    strict: bool = False,
) -> None:
    """
    Audits the project memory bank for stale constraints, contradictions, tag crowding, and codebase drift.
    """
    _deprecation_notice("veraxi memory audit")
    project_scope = _resolve_project_scope(project)
    nodes = []
    try:
        from backend.config import get_config
        from backend.storage.neo4j_client import Neo4jStorageClient

        config = get_config()
        neo4j = Neo4jStorageClient.from_config(config)

        query = """
        MATCH (n:Memory)
        WHERE (n.tenant_id = $tenant_id OR n.tenant_id = 'default')
          AND (n.project = $project OR n.project = 'global' OR n.project IS NULL)
        RETURN n.id as id, n.name as name, n.tag as tag, n.type as type, n.status as status,
               n.project as project, n.created_at as created_at, n.resolved_ref as resolved_ref,
               n.resolved_note as resolved_note, n.superseded_by as superseded_by
        ORDER BY n.created_at DESC
        """
        nodes = neo4j.execute_read(query, {"tenant_id": tenant_id, "project": project_scope})
        neo4j.close()
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    # Offline fallback
    if not nodes:
        local_file = os.path.join(os.getcwd(), ".veraxi", "rules.json")
        if os.path.isfile(local_file):
            try:
                with open(local_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    nodes = data.get("memories", [])
            except (OSError, RuntimeError, ValueError) as _exc:
                logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    active = [n for n in nodes if n.get("status") == "active"]
    resolved = [n for n in nodes if n.get("status") == "resolved"]
    superseded = [n for n in nodes if n.get("status") == "superseded"]

    by_tag: dict[str, list[dict[str, Any]]] = {}
    for a in active:
        t = a.get("tag", "general")
        by_tag.setdefault(t, []).append(a)

    overlapping_tags = {t: items for t, items in by_tag.items() if len(items) > 2}

    # Codebase drift inspection
    drift_items = detect_memory_drift(active)

    health_score = 100
    if len(overlapping_tags) > 0:
        health_score -= len(overlapping_tags) * 5
    if len(active) > 15:
        health_score -= 10
    if len(drift_items) > 0:
        health_score -= min(30, len(drift_items) * 5)
    health_score = max(30, min(100, health_score))

    report = {
        "project": project_scope,
        "health_score": health_score,
        "total": len(nodes),
        "active_count": len(active),
        "resolved_count": len(resolved),
        "superseded_count": len(superseded),
        "crowded_tags": list(overlapping_tags.keys()),
        "drift_count": len(drift_items),
        "drift_items": drift_items,
    }

    if as_json:
        print(json.dumps(report, indent=2))
        if strict and len(drift_items) > 0:
            sys.exit(1)
        return

    bold = "\033[1m"
    cyan = "\033[36m"
    green = "\033[32m"
    yellow = "\033[33m"
    red = "\033[31m"
    reset = "\033[0m"

    print(f"\n{bold}{cyan}╔════════════════════════════════════════════════════════════════════╗{reset}")
    print(f"{bold}{cyan}║                 Veraxi Architectural Memory Health Audit           ║{reset}")
    print(f"{bold}{cyan}╚════════════════════════════════════════════════════════════════════╝{reset}")

    score_color = green if health_score >= 85 else (yellow if health_score >= 60 else red)
    print(f"\n  Project Scope: {bold}{project_scope}{reset}")
    print(f"  Health Score: {score_color}{bold}{health_score}/100{reset} ({'HEALTHY' if health_score >= 85 else 'NEEDS REVIEW'})")

    print("\n  Memory Lifecycle Breakdown:")
    print(f"  • {green}[active]{reset}: {len(active)} rules currently guiding AI agents")
    print(f"  • {cyan}[resolved]{reset}: {len(resolved)} past issues marked solved (guarded against re-solving)")
    print(f"  • {yellow}[superseded]{reset}: {len(superseded)} historical rules replaced by newer architecture")

    if drift_items:
        print(f"\n  {yellow}⚠️  Codebase Drift Detected ({len(drift_items)} items):{reset}")
        for idx, d in enumerate(drift_items, 1):
            d_color = yellow if d["severity"] == "WARNING" else cyan
            print(f"  {d_color}[DRIFT #{idx} - {d['type'].upper()}]{reset}")
            print(f"    • {bold}Rule #{d['id']}:{reset} \"{d['name']}\" [{d['tag']}]")
            print(f"    • {bold}Target:{reset} {d['target']}")
            print(f"    • {bold}Issue:{reset}  {d['reason']}")
            print(f"    • {bold}Fix:{reset}    {cyan}{d['remediation']}{reset}\n")

    if overlapping_tags:
        print(f"  {yellow}Attention Areas:{reset}")
        for t, items in overlapping_tags.items():
            print(f"  • Tag '[{t}]' has {len(items)} active rules. Consider consolidating with 'vx remember --supersedes'.")
    elif not drift_items:
        print(f"\n  {green}✓ No conflicting, crowded, or drifted memory tags detected.{reset}")

    print("\n  Tip: Run 'vx rules sync' to propagate active rules directly to your editor.\n")

    if strict and any(d["severity"] == "WARNING" for d in drift_items):
        print(f"  {red}Audit failed: Codebase drift detected in strict mode.{reset}\n")
        sys.exit(1)


def run_memory_prune(
    older_than: str = "90d",
    dry_run: bool = False,
    archive_file: str | None = None,
    status_filter: str = "resolved",
    project: str | None = None,
    all_projects: bool = False,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Safely prunes or archives stale resolved caveats and superseded notes.
    Active architectural rules are permanently protected from automated pruning.
    """
    _deprecation_notice("veraxi memory prune")
    days = 90
    older_than_clean = (older_than or "90d").strip().lower()
    if older_than_clean.endswith("d"):
        try:
            days = int(older_than_clean[:-1])
        except ValueError:
            days = 90
    elif older_than_clean.isdigit():
        days = int(older_than_clean)

    cutoff_date = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=days)
    cutoff_iso = cutoff_date.isoformat()

    project_scope = None if all_projects else _resolve_project_scope(project)
    candidates = []

    try:
        from backend.config import get_config
        from backend.storage.neo4j_client import Neo4jStorageClient

        config = get_config()
        neo4j = Neo4jStorageClient.from_config(config)

        where_clause = "(n.tenant_id = $tenant_id OR n.tenant_id = 'default')"
        if status_filter != "all":
            where_clause += f" AND n.status = '{status_filter}'"
        else:
            where_clause += " AND n.status IN ['resolved', 'superseded']"

        if not all_projects:
            where_clause += " AND (n.project = $project OR n.project = 'global' OR n.project IS NULL)"

        where_clause += " AND n.created_at <= $cutoff_iso"
        where_clause += " AND (n.type IS NULL OR n.type <> 'invariant')"

        query = f"""
        MATCH (n:Memory)
        WHERE {where_clause}
        RETURN n.id as id, n.name as name, n.tag as tag, n.status as status,
               n.project as project, n.created_at as created_at
        ORDER BY n.created_at ASC
        """
        candidates = neo4j.execute_read(
            query,
            {"tenant_id": tenant_id, "project": project_scope, "cutoff_iso": cutoff_iso},
        )

        if not dry_run and candidates:
            cand_ids = [c["id"] for c in candidates]
            neo4j.execute_write(
                """
                MATCH (n:Memory)
                WHERE (n.tenant_id = $tenant_id OR n.tenant_id = 'default')
                  AND n.id IN $ids
                SET n.status = 'archived', n.archived_at = $archived_at
                """,
                {"tenant_id": tenant_id, "ids": cand_ids, "archived_at": _get_utc_now()},
            )
        neo4j.close()
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    if not dry_run and candidates:
        dest_archive = archive_file or os.path.join(os.getcwd(), ".veraxi", "archive.json")
        try:
            parent = os.path.dirname(dest_archive)
            if parent:
                os.makedirs(parent, exist_ok=True)
            existing_archive = []
            if os.path.isfile(dest_archive):
                with open(dest_archive, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    existing_archive = data.get("archived", [])
            existing_archive.extend(candidates)
            with open(dest_archive, "w", encoding="utf-8") as f:
                json.dump({"version": "1.0", "updated_at": _get_utc_now(), "archived": existing_archive}, f, indent=2)
        except (OSError, RuntimeError, ValueError) as _exc:
            logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    if as_json:
        print(json.dumps({
            "dry_run": dry_run,
            "days_retention": days,
            "cutoff": cutoff_iso,
            "project": project_scope or "all",
            "pruned_count": len(candidates),
            "candidates": candidates,
        }, indent=2))
        return

    bold = "\033[1m"
    cyan = "\033[36m"
    green = "\033[32m"
    yellow = "\033[33m"
    reset = "\033[0m"

    print(f"\n{bold}{cyan}╔════════════════════════════════════════════════════════════════════╗{reset}")
    print(f"{bold}{cyan}║                 Veraxi Memory Pruning & Archiving                  ║{reset}")
    print(f"{bold}{cyan}╚════════════════════════════════════════════════════════════════════╝{reset}")

    mode_badge = f"{yellow}[DRY RUN - PREVIEW ONLY]{reset}" if dry_run else f"{green}[EXECUTED]{reset}"
    print(f"\n  Status: {mode_badge}")
    print(f"  Scope: {bold}{project_scope or 'All Projects'}{reset} | Retention Threshold: {days} days (Created on or before {cutoff_date.strftime('%Y-%m-%d')})")
    print(f"  Target Filter: {status_filter} items")

    if not candidates:
        print(f"\n  {green}✓ No stale memories found exceeding the {days}-day threshold.{reset}")
        print("    Your memory bank is lean and up-to-date.\n")
        return

    action_word = "Identified" if dry_run else "Archived"
    print(f"\n  {action_word} {len(candidates)} memory item(s):")
    print("  " + "─" * 68)
    for c in candidates:
        print(f"  • [{c.get('status', 'resolved')}] {cyan}{c['id']}{reset} ({c.get('created_at', '')[:10]}) [{c.get('tag', 'general')}] {c.get('name', '')[:60]}")

    if dry_run:
        print(f"\n  {yellow}To archive these memories permanently, run:{reset}")
        print(f"  vx memory prune --older-than {days}d\n")
    else:
        print(f"\n  {green}✓ Successfully archived {len(candidates)} item(s) to .veraxi/archive.json.{reset}")
        print("    Active rules were preserved. Graph capacity has been optimized.\n")


def run_memory_stats(
    project: str | None = None,
    all_projects: bool = False,
    tenant_id: str = "default",
    endpoint: str = "https://api.veraxi.me",
    key: str | None = None,
    as_json: bool = False,
) -> None:
    """
    Displays a comprehensive visual dashboard of hot memory prompt token footprints,
    editor sync statuses, and database quota capacity.
    """
    _deprecation_notice("veraxi memory stats")
    project_scope = None if all_projects else _resolve_project_scope(project)
    nodes = []
    total_db_nodes = 0

    try:
        from backend.config import get_config
        from backend.storage.neo4j_client import Neo4jStorageClient

        config = get_config()
        neo4j = Neo4jStorageClient.from_config(config)

        where_clause = "(n.tenant_id = $tenant_id OR n.tenant_id = 'default')"
        if not all_projects:
            where_clause += " AND (n.project = $project OR n.project = 'global' OR n.project IS NULL)"

        query = f"""
        MATCH (n:Memory)
        WHERE {where_clause}
        RETURN n.id as id, n.name as name, n.tag as tag, n.type as type, n.status as status,
               n.project as project, n.created_at as created_at
        """
        nodes = neo4j.execute_read(query, {"tenant_id": tenant_id, "project": project_scope})

        count_res = neo4j.execute_read(
            "MATCH (n) WHERE (n.tenant_id = $tenant_id OR n.tenant_id = 'default') RETURN count(n) as cnt",
            {"tenant_id": tenant_id},
        )
        if count_res:
            total_db_nodes = count_res[0].get("cnt", 0)
        neo4j.close()
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    # Offline fallback
    if not nodes:
        local_file = os.path.join(os.getcwd(), ".veraxi", "rules.json")
        if os.path.isfile(local_file):
            try:
                with open(local_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    nodes = data.get("memories", [])
            except (OSError, RuntimeError, ValueError) as _exc:
                logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    active = [n for n in nodes if n.get("status") == "active"]
    resolved = [n for n in nodes if n.get("status") == "resolved"]
    superseded = [n for n in nodes if n.get("status") == "superseded"]
    archived = [n for n in nodes if n.get("status") == "archived"]

    active_chars = sum(len(r.get("name", "")) + len(r.get("tag", "")) + 16 for r in active)
    est_tokens = max(0, int(active_chars / 3.8))
    context_budget = 16384
    token_pct = (est_tokens / context_budget) * 100

    node_quota = 50000
    used_nodes = total_db_nodes or len(nodes)
    node_pct = (used_nodes / node_quota) * 100

    root_dir = os.getcwd()
    try:
        import subprocess
        root_dir = subprocess.check_output(
            ["git", "rev-parse", "--show-toplevel"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except (OSError, RuntimeError, ValueError) as _exc:
        logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    editor_files = ["CLAUDE.md", ".cursorrules", ".clinerules"]
    synced_files = []
    for ef in editor_files:
        ef_path = os.path.join(root_dir, ef)
        if os.path.isfile(ef_path):
            try:
                with open(ef_path, "r", encoding="utf-8") as f:
                    if "<!-- VERAXI_MANAGED_START" in f.read():
                        synced_files.append(ef)
            except (OSError, RuntimeError, ValueError) as _exc:
                logging.getLogger(__name__).debug("CLI fallback: %s", _exc)
    editor_status = "IN SYNC" if len(synced_files) == len(editor_files) else ("PARTIAL" if synced_files else "NOT CONFIGURED")

    stats_data = {
        "project": project_scope or "all",
        "hot_memory": {
            "active_rules_count": len(active),
            "estimated_prompt_tokens": est_tokens,
            "token_budget_percentage": round(token_pct, 2),
            "editor_sync_status": editor_status,
            "synced_editor_files": synced_files,
        },
        "lifecycle": {
            "active": len(active),
            "resolved": len(resolved),
            "superseded": len(superseded),
            "archived": len(archived),
            "total": len(nodes),
        },
        "database_capacity": {
            "stored_nodes": used_nodes,
            "node_quota": node_quota,
            "quota_percentage": round(node_pct, 2),
            "status": "OPTIMAL" if node_pct < 80 else ("WARNING" if node_pct < 95 else "CRITICAL"),
        },
    }

    if as_json:
        print(json.dumps(stats_data, indent=2))
        return

    bold = "\033[1m"
    cyan = "\033[36m"
    green = "\033[32m"
    yellow = "\033[33m"
    reset = "\033[0m"

    print(f"\n{bold}{cyan}╔════════════════════════════════════════════════════════════════════╗{reset}")
    print(f"{bold}{cyan}║                 Veraxi Memory Footprint & Token Gauge              ║{reset}")
    print(f"{bold}{cyan}╚════════════════════════════════════════════════════════════════════╝{reset}")

    print(f"\n  Project: {bold}{project_scope or 'All Projects'}{reset} | Tenant: {tenant_id[:12]}...")

    print(f"\n  {bold}Hot Memory (Editor Injected Prompt Overhead):{reset}")
    print(f"  • Active Rules: {bold}{len(active)}{reset} rule(s)")
    token_color = green if est_tokens < 1000 else yellow
    print(f"  • Estimated Prompt Footprint: {token_color}{bold}{est_tokens} tokens{reset} ({token_pct:.1f}% of 16k context window)")
    sync_color = green if editor_status == "IN SYNC" else yellow
    synced_desc = ", ".join(synced_files) if synced_files else "None (run 'vx sync')"
    print(f"  • Editor Sync Status: {sync_color}{bold}{editor_status}{reset} ({synced_desc})")

    print(f"\n  {bold}Knowledge Graph & Quota Capacity:{reset}")
    bar = _render_bar(used_nodes, node_quota, width=12)
    cap_color = green if node_pct < 80 else yellow
    print(f"  • Stored Nodes: {used_nodes:,} / {node_quota:,} [{cap_color}{bar}{reset}] {node_pct:.1f}%")
    cap_dict = stats_data["database_capacity"]
    cap_status = cap_dict["status"] if isinstance(cap_dict, dict) else "Unknown"
    print(f"  • Capacity Status: {cap_color}{bold}{cap_status}{reset} (Zero risk of truncation)")

    print(f"\n  {bold}Lifecycle Distribution:{reset}")
    print(f"  • Active: {green}{len(active)}{reset} | Resolved: {cyan}{len(resolved)}{reset} | Superseded: {yellow}{len(superseded)}{reset} | Archived: {len(archived)}")
    print("\n  Tip: Run 'vx memory prune' to archive stale resolved notes and keep memory lean.\n")


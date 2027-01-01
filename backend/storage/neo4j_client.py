"""Pooled Neo4j storage client with BYOD URI validation and entity upsert helpers."""

import logging
import threading
import uuid
from collections import OrderedDict
from datetime import UTC, datetime
from typing import Any

from backend import context as byod_context
from backend.security.ssrf import validate_byod_neo4j_uri
from backend.storage.entity_keys import (
    acronym_of,
    entity_key,
    normalize_name,
    strip_generic_suffix,
)
from neo4j import GraphDatabase

logger = logging.getLogger(__name__)



_MAX_CACHE_SIZE = 32
_CACHE_LOCK = threading.Lock()
_PINNED_DRIVERS: dict[tuple[str, str, str], Any] = {}
_DRIVER_CACHE: OrderedDict[tuple[str, str, str], Any] = OrderedDict()
_ENSURED_LABELS_CACHE: set[tuple[str, str]] = set()


def _is_test_mock(obj: Any) -> bool:
    """Detect unittest.mock objects without importing unittest.mock in production."""
    return type(obj).__module__.startswith("unittest.mock") or hasattr(
        obj, "_mock_return_value"
    )


def _cache_put_driver(
    cache_key: tuple[str, str, str], driver: Any, *, pinned: bool = False
) -> None:
    """Insert into bounded LRU driver cache (or pinned hosted map)."""
    evicted_drivers: list[Any] = []
    with _CACHE_LOCK:
        if pinned:
            _PINNED_DRIVERS[cache_key] = driver
            return
        _DRIVER_CACHE[cache_key] = driver
        _DRIVER_CACHE.move_to_end(cache_key)
        while len(_DRIVER_CACHE) > _MAX_CACHE_SIZE:
            _, evicted = _DRIVER_CACHE.popitem(last=False)
            evicted_drivers.append(evicted)

    for evicted in evicted_drivers:
        try:
            evicted.close()
        except (OSError, RuntimeError) as err:
            logger.debug("Failed closing evicted Neo4j driver: %s", err)


def close_all_neo4j_drivers() -> None:
    """Explicitly close all cached Neo4j drivers (e.g., during app shutdown)."""
    with _CACHE_LOCK:
        drivers = list(_PINNED_DRIVERS.values()) + list(_DRIVER_CACHE.values())
        _PINNED_DRIVERS.clear()
        _DRIVER_CACHE.clear()
        _ENSURED_LABELS_CACHE.clear()

    for driver in drivers:
        try:
            driver.close()
        except (OSError, RuntimeError) as err:
            logger.debug("Failed closing cached Neo4j driver: %s", err)


class Neo4jStorageClient:
    """Thread-safe Neo4j client supporting pooled hosted and per-request BYOD drivers."""

    def __init__(
        self,
        uri: str | None = None,
        user: str | None = None,
        password: str | None = None,
    ):
        if uri is None or user is None or password is None:
            from backend.config import get_config

            cfg = get_config()
            uri = uri or cfg.neo4j_uri
            user = user or cfg.neo4j_user
            password = password if password is not None else cfg.neo4j_password

        is_mock = (
            _is_test_mock(GraphDatabase.driver)
            or _is_test_mock(uri)
            or not isinstance(uri, str)
        )
        if not isinstance(uri, str) or _is_test_mock(uri):
            uri = "bolt://localhost:7687"
        if not isinstance(user, str) or _is_test_mock(user):
            user = "neo4j"
        if not isinstance(password, str) or _is_test_mock(password):
            password = "password"

        cache_key = (uri, user, password)
        cached_driver = None
        if not is_mock:
            with _CACHE_LOCK:
                if cache_key in _PINNED_DRIVERS:
                    cached_driver = _PINNED_DRIVERS[cache_key]
                elif cache_key in _DRIVER_CACHE:
                    cached_driver = _DRIVER_CACHE[cache_key]
                    _DRIVER_CACHE.move_to_end(cache_key)

        if cached_driver is not None:
            self.driver = cached_driver
            self._is_pooled = True
        else:
            self.driver = GraphDatabase.driver(uri, auth=(user, password))
            if not is_mock:
                from backend.config import get_config as _get_cfg

                _cfg = _get_cfg()
                is_hosted = (
                    uri == _cfg.neo4j_uri
                    and user == _cfg.neo4j_user
                    and password == _cfg.neo4j_password
                )
                _cache_put_driver(cache_key, self.driver, pinned=is_hosted)
                self._is_pooled = True
            else:
                self._is_pooled = False

        self._driver = self.driver
        self._uri = uri
        self._ensured_labels: set[str] = set()

    def _ensure_single_label_constraint(self, label: str) -> None:
        if not label.isalnum():
            raise ValueError("Label must be alphanumeric")

        global_key = (self._uri, label)
        if label in self._ensured_labels or global_key in _ENSURED_LABELS_CACHE:
            return

        constraint_query = f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{label}) REQUIRE n.entity_key IS UNIQUE"
        index_query = f"CREATE INDEX IF NOT EXISTS FOR (n:{label}) ON (n.acronym_key)"
        name_index_query = (
            f"CREATE INDEX IF NOT EXISTS FOR (n:{label}) ON (n.tenant_id, n.name)"
        )
        id_index_query = (
            f"CREATE INDEX IF NOT EXISTS FOR (n:{label}) ON (n.tenant_id, n.id)"
        )
        tenant_index_query = (
            f"CREATE INDEX IF NOT EXISTS FOR (n:{label}) ON (n.tenant_id)"
        )

        with self.driver.session() as session:
            session.run(constraint_query)
            session.run(index_query)
            session.run(name_index_query)
            session.run(id_index_query)
            session.run(tenant_index_query)

        self._ensured_labels.add(label)
        if getattr(self, "_is_pooled", False):
            _ENSURED_LABELS_CACHE.add(global_key)

    def ensure_entity_constraint(self, label: str) -> None:
        """Ensure uniqueness constraints exist for ``label`` (and ``Entity`` when applicable)."""
        self._ensure_single_label_constraint(label)
        if label != "Chunk" and label != "Entity":
            self._ensure_single_label_constraint("Entity")

    @classmethod
    def from_config(cls, config: Any) -> "Neo4jStorageClient":
        """Build a client from BYOD request context if present, else from ``config``."""
        # Check if BYOD context variables are set (from request headers)
        request_uri = byod_context.request_neo4j_uri.get()
        request_user = byod_context.request_neo4j_user.get()
        request_pass = byod_context.request_neo4j_pass.get()

        if request_uri:
            allow_private = not bool(getattr(config, "is_enterprise", False))
            request_uri = validate_byod_neo4j_uri(
                request_uri, allow_private=allow_private
            )
            # Never fall back to hosted Neo4j credentials when connecting to a BYOD URI.
            return cls(
                uri=request_uri,
                user=request_user or "",
                password=request_pass or "",
            )

        return cls(
            uri=config.neo4j_uri,
            user=config.neo4j_user,
            password=config.neo4j_password,
        )

    def close(self, force: bool = False) -> None:
        """Close the underlying driver unless it is pooled and ``force`` is ``False``."""
        if force or not getattr(self, "_is_pooled", False):
            self.driver.close()

    def upsert_entity(
        self,
        label: str,
        tenant_id: str,
        name: str,
        aliases: list[str],
        properties: dict[str, Any],
        qdrant_point_ids: list[str],
    ) -> str:
        """Create or merge a tenant-scoped entity node linked to ``qdrant_point_ids``."""
        if not label.isalnum():
            raise ValueError("Label must be alphanumeric")

        self.ensure_entity_constraint(label)

        norm_name = normalize_name(name)
        norm_stripped = strip_generic_suffix(norm_name)
        ent_key = entity_key(tenant_id, label, name)
        acr_key = acronym_of(norm_name)

        props = properties.copy()
        for k in [
            "id",
            "tenant_id",
            "entity_key",
            "name",
            "aliases",
            "qdrant_point_ids",
            "acronym_key",
        ]:
            props.pop(k, None)

        lower_candidates = list(
            {name.strip().lower()}
            | {
                a.strip().lower()
                for a in (aliases or [])
                if isinstance(a, str) and a.strip()
            }
        )
        acr_entity_key = f"{tenant_id}::{label}::{acr_key}" if acr_key else None

        with self.driver.session() as session:
            # Cross-document resolution: check if an existing node in this tenant matches by
            # entity_key, acronym_key, reverse acronym entity_key, or any known alias.
            existing_lookup = session.run(
                f"""
                MATCH (n:{label})
                WHERE n.tenant_id = $tenant_id
                  AND (
                    n.entity_key = $entity_key
                    OR ($is_short_token AND n.acronym_key = $norm_stripped)
                    OR ($acr_entity_key IS NOT NULL AND n.entity_key = $acr_entity_key)
                    OR any(a IN coalesce(n.aliases, []) WHERE toLower(a) IN $lower_candidates)
                  )
                RETURN n.entity_key AS ek
                LIMIT 1
                """,
                tenant_id=tenant_id,
                entity_key=ent_key,
                is_short_token=(
                    2 <= len(norm_stripped) <= 6 and " " not in norm_stripped
                ),
                norm_stripped=norm_stripped,
                acr_entity_key=acr_entity_key,
                lower_candidates=lower_candidates,
            ).single()
            if existing_lookup and existing_lookup["ek"]:
                ent_key = existing_lookup["ek"]

            extra_label = ":Entity" if label != "Chunk" and label != "Entity" else ""
            extra_set = f"n{extra_label},\n                " if extra_label else ""
            query = f"""
            MERGE (n:{label} {{entity_key: $entity_key}})
            ON CREATE SET n.id = $new_id, n.tenant_id = $tenant_id, n.name = $name,
                          n.aliases = [], n.qdrant_point_ids = []
            SET {extra_set}n += $properties,
                n.acronym_key = coalesce(n.acronym_key, $acronym_key),
                n.name = CASE WHEN size($name) > size(n.name) THEN $name ELSE n.name END,
                n.aliases = reduce(acc = n.aliases, a IN $aliases | CASE WHEN a IN acc THEN acc ELSE acc + a END),
                n.qdrant_point_ids = reduce(acc = n.qdrant_point_ids, p IN $qdrant_point_ids | CASE WHEN p IN acc THEN acc ELSE acc + p END)
            RETURN n.id AS id
            """
            result = session.run(
                query,
                entity_key=ent_key,
                new_id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                name=name,
                properties=props,
                acronym_key=acr_key,
                aliases=aliases,
                qdrant_point_ids=qdrant_point_ids,
            )
            record = result.single()
            if record:
                return record["id"]
        return ""

    def upsert_relationship(
        self, from_id: str, to_id: str, rel_type: str, properties: dict[str, Any]
    ) -> None:
        """Merge a directed ``rel_type`` edge between ``from_id`` and ``to_id``."""
        if not rel_type.replace("_", "").isalnum():
            raise ValueError("Relationship type must be alphanumeric/underscores")

        now_iso = datetime.now(UTC).isoformat()
        props = (properties or {}).copy()
        props.setdefault("last_confirmed_at", now_iso)
        props.setdefault("active", True)
        first_seen = props.pop("first_seen_at", now_iso)

        query = f"""
        MATCH (a {{id: $from_id}})
        MATCH (b {{id: $to_id}})
        MERGE (a)-[r:{rel_type}]->(b)
        ON CREATE SET r.first_seen_at = $first_seen
        SET r += $props,
            r.first_seen_at = coalesce(r.first_seen_at, $first_seen)
        """

        with self.driver.session() as session:
            session.run(
                query,
                from_id=from_id,
                to_id=to_id,
                props=props,
                first_seen=first_seen,
            )

    def create_node(self, label: str, properties: dict[str, Any]) -> str:
        """Create a node with the given label and properties, returning its generated UUID."""
        node_id = str(uuid.uuid4())
        props = properties.copy()
        props["id"] = node_id

        if not label.isalnum():
            raise ValueError("Label must be alphanumeric")

        self.ensure_entity_constraint(label)

        extra_label = ":Entity" if label != "Chunk" and label != "Entity" else ""
        query = f"""
        CREATE (n:{label}{extra_label} $props)
        RETURN n.id AS id
        """

        with self.driver.session() as session:
            result = session.run(query, props=props)
            record = result.single()
            if record:
                return record["id"]
        return ""

    def create_relationship(
        self,
        from_id: str,
        to_id: str,
        rel_type: str,
        properties: dict[str, Any] | None = None,
    ) -> None:
        """Create a relationship between two nodes by their IDs."""
        if not rel_type.replace("_", "").isalnum():
            raise ValueError("Relationship type must be alphanumeric/underscores")

        props = properties or {}

        query = f"""
        MATCH (a {{id: $from_id}})
        MATCH (b {{id: $to_id}})
        CREATE (a)-[r:{rel_type} $props]->(b)
        """

        with self.driver.session() as session:
            session.run(query, from_id=from_id, to_id=to_id, props=props)

    def execute_read(
        self, query: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Execute a read query with parameters."""
        with self.driver.session() as session:
            result = session.run(query, parameters or {})
            return [record.data() for record in result]

    def execute_write(
        self, query: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Execute a write query with parameters."""
        with self.driver.session() as session:
            result = session.run(query, parameters or {})
            return [record.data() for record in result]

    def get_source_top_entities(
        self,
        tenant_id: str,
        source_ids: list[str],
        point_ids: list[str],
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        """Return highest-degree entities linked to the given source/point IDs."""
        clean_sources = [str(s) for s in source_ids if s]
        clean_points = [str(p) for p in point_ids if p][:500]
        if not clean_sources and not clean_points:
            return []

        query = """
        MATCH (n:Entity {tenant_id: $tenant_id})
        WHERE NOT n:CodeFile AND NOT n:CodeModule AND NOT n:Class AND NOT n:Function
          AND (
            ($source_ids <> [] AND coalesce(n.source, '') IN $source_ids)
            OR ($point_ids <> [] AND any(pid IN coalesce(n.qdrant_point_ids, []) WHERE pid IN $point_ids))
          )
        OPTIONAL MATCH (n)-[r]-(m:Entity {tenant_id: $tenant_id})
        WITH n, count(DISTINCT r) AS degree
        RETURN coalesce(n.name, n.id) AS name,
               [lbl IN labels(n) WHERE lbl <> 'Entity'] AS labels,
               degree
        ORDER BY degree DESC, name ASC
        LIMIT $limit
        """
        return self.execute_read(
            query,
            {
                "tenant_id": tenant_id,
                "source_ids": clean_sources,
                "point_ids": clean_points,
                "limit": int(limit),
            },
        )

    def get_source_top_relations(
        self,
        tenant_id: str,
        source_ids: list[str],
        point_ids: list[str],
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        """Return representative entity-relation-entity triples for a source."""
        clean_sources = [str(s) for s in source_ids if s]
        clean_points = [str(p) for p in point_ids if p][:500]
        if not clean_sources and not clean_points:
            return []

        query = """
        MATCH (a:Entity {tenant_id: $tenant_id})-[r]->(b:Entity {tenant_id: $tenant_id})
        WHERE NOT a:CodeFile AND NOT a:CodeModule AND NOT a:Class AND NOT a:Function
          AND NOT b:CodeFile AND NOT b:CodeModule AND NOT b:Class AND NOT b:Function
          AND (
            ($source_ids <> [] AND coalesce(a.source, '') IN $source_ids AND coalesce(b.source, '') IN $source_ids)
            OR (
                $point_ids <> []
                AND any(pid IN coalesce(a.qdrant_point_ids, []) WHERE pid IN $point_ids)
                AND any(pid IN coalesce(b.qdrant_point_ids, []) WHERE pid IN $point_ids)
            )
          )
        RETURN coalesce(a.name, a.id) AS from,
               type(r) AS relation,
               coalesce(b.name, b.id) AS to
        LIMIT $limit
        """
        return self.execute_read(
            query,
            {
                "tenant_id": tenant_id,
                "source_ids": clean_sources,
                "point_ids": clean_points,
                "limit": int(limit),
            },
        )

from __future__ import annotations

from typing import Any, Dict, List, Optional

import requests
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from .data_contracts import (
    DATA_CONTRACT_STRUCT_DEFS,
    DATA_CONTRACT_TYPE,
    DATA_CONTRACT_TYPEDEF,
    DATA_CONTRACT_TYPE_VERSION,
    build_data_contract_attributes,
    build_entity_typedef_upgrade,
    build_struct_typedef_upgrade,
    build_qualified_name,
    data_contract_typedef_status,
    parse_quality_rules,
    parse_table_bindings,
    preserve_contract_attributes,
    typedef_needs_upgrade,
)


class AtlasError(Exception):
    def __init__(self, message: str, status_code: Optional[int] = None, response_body: Optional[str] = None):
        self.status_code = status_code
        self.response_body = response_body
        super().__init__(message)

    def __str__(self) -> str:
        msg = super().__str__()
        if self.status_code:
            msg = f"[{self.status_code}] {msg}"
        if self.response_body:
            msg = f"{msg}\n\nAtlas API Response:\n{self.response_body}"
        return msg


_RETRYABLE = (AtlasError, requests.ConnectionError, requests.Timeout)

TABLE_ENTITY_TYPES = ("hive_table", "iceberg_table")


class AtlasClient:
    def __init__(self, base_url: str, session: requests.Session, timeout_seconds: int = 30):
        self.base_url = base_url.rstrip("/")
        self.session = session
        self.timeout = timeout_seconds

    def _url(self, path: str, *, v2: bool = True) -> str:
        if v2:
            return f"{self.base_url}/v2/{path.lstrip('/')}"
        return f"{self.base_url}/{path.lstrip('/')}"

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=5),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _get(self, path: str, params: Optional[Dict[str, Any]] = None, *, v2: bool = True) -> Any:
        resp = self.session.get(self._url(path, v2=v2), params=params, timeout=self.timeout)
        if not resp.ok:
            raise AtlasError(f"GET {path} failed: {resp.reason}", resp.status_code, resp.text or "(empty)")
        return resp.json()

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=5),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _post(self, path: str, data: Any, *, v2: bool = True) -> Any:
        resp = self.session.post(self._url(path, v2=v2), json=data, timeout=self.timeout)
        if not resp.ok:
            raise AtlasError(f"POST {path} failed: {resp.reason}", resp.status_code, resp.text or "(empty)")
        return resp.json() if resp.content else {}

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=5),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _put(self, path: str, data: Any, *, v2: bool = True) -> Any:
        resp = self.session.put(self._url(path, v2=v2), json=data, timeout=self.timeout)
        if not resp.ok:
            raise AtlasError(f"PUT {path} failed: {resp.reason}", resp.status_code, resp.text or "(empty)")
        return resp.json() if resp.content else {}

    @retry(
        retry=retry_if_exception_type(_RETRYABLE),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=5),
        stop=stop_after_attempt(3),
        reraise=True,
    )
    def _delete(self, path: str, params: Optional[Dict[str, Any]] = None, *, v2: bool = True) -> Any:
        resp = self.session.delete(self._url(path, v2=v2), params=params, timeout=self.timeout)
        if not resp.ok:
            raise AtlasError(f"DELETE {path} failed: {resp.reason}", resp.status_code, resp.text or "(empty)")
        return resp.json() if resp.content else {}

    # ── Admin ──────────────────────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        return self._get("admin/status", v2=False)

    def get_metrics(self) -> Dict[str, Any]:
        return self._get("admin/metrics", v2=False)

    def get_version(self) -> Dict[str, Any]:
        return self._get("admin/version", v2=False)

    # ── Search ─────────────────────────────────────────────────────────────

    def search_basic(
        self,
        query: str = "*",
        type_name: Optional[str] = None,
        classification: Optional[str] = None,
        limit: int = 25,
        offset: int = 0,
        exclude_deleted: bool = True,
        marker: Optional[str] = None,
        sort_by: Optional[str] = None,
        sort_order: Optional[str] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "query": query,
            "limit": limit,
            "offset": offset,
            "excludeDeletedEntities": str(exclude_deleted).lower(),
        }
        if type_name:
            params["typeName"] = type_name
        if classification:
            params["classification"] = classification
        if marker:
            params["marker"] = marker
        if sort_by:
            params["sortBy"] = sort_by
        if sort_order:
            params["sortOrder"] = sort_order
        return self._get("search/basic", params=params)

    def search_fulltext(
        self,
        query: str,
        limit: int = 25,
        offset: int = 0,
        exclude_deleted: bool = True,
    ) -> Dict[str, Any]:
        return self._get(
            "search/fulltext",
            params={
                "query": query,
                "limit": limit,
                "offset": offset,
                "excludeDeletedEntities": str(exclude_deleted).lower(),
            },
        )

    def search_dsl(
        self,
        query: Optional[str] = None,
        type_name: Optional[str] = None,
        classification: Optional[str] = None,
        limit: int = 25,
        offset: int = 0,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"limit": limit, "offset": offset}
        if query is not None:
            params["query"] = query
        if type_name is not None:
            params["typeName"] = type_name
        if classification is not None:
            params["classification"] = classification
        return self._get("search/dsl", params=params)

    def _summarize_table_entity(self, entity: Dict[str, Any]) -> Dict[str, Any]:
        attrs = entity.get("attributes") or {}
        db = attrs.get("db") or {}
        db_name = db.get("qualifiedName") or db.get("name") if isinstance(db, dict) else None
        return {
            "guid": entity.get("guid"),
            "typeName": entity.get("typeName"),
            "name": attrs.get("name"),
            "qualifiedName": attrs.get("qualifiedName"),
            "database": db_name,
            "status": entity.get("status"),
        }

    def search_tables(
        self,
        table_name: Optional[str] = None,
        database_name: Optional[str] = None,
        query: Optional[str] = None,
        table_types: Optional[List[str]] = None,
        limit: int = 25,
        offset: int = 0,
        exclude_deleted: bool = True,
    ) -> Dict[str, Any]:
        """Find hive_table and iceberg_table entities by database/name or free-text query."""
        types = list(table_types or TABLE_ENTITY_TYPES)
        unsupported = set(types) - set(TABLE_ENTITY_TYPES)
        if unsupported:
            supported = ", ".join(TABLE_ENTITY_TYPES)
            raise ValueError(f"Unsupported table_types {sorted(unsupported)}. Use: {supported}")

        results: List[Dict[str, Any]] = []
        seen_guids: set[str] = set()
        strategies: List[str] = []

        def _add_entities(entities: List[Dict[str, Any]], strategy: str) -> None:
            for entity in entities:
                guid = entity.get("guid")
                if not guid or guid in seen_guids:
                    continue
                seen_guids.add(guid)
                results.append(self._summarize_table_entity(entity))
                strategies.append(strategy)
                if len(results) >= limit:
                    return

        if database_name and table_name:
            for type_name in types:
                dsl = (
                    f'{type_name} where db.name="{database_name}" and name="{table_name}"'
                )
                try:
                    response = self.search_dsl(query=dsl, limit=limit, offset=offset)
                    _add_entities(response.get("entities") or [], f"dsl:{dsl}")
                except AtlasError:
                    continue
                if len(results) >= limit:
                    break
        elif table_name and len(results) < limit:
            for type_name in types:
                dsl = f'{type_name} where name="{table_name}"'
                try:
                    response = self.search_dsl(query=dsl, limit=limit, offset=offset)
                    _add_entities(response.get("entities") or [], f"dsl:{dsl}")
                except AtlasError:
                    continue
                if len(results) >= limit:
                    break

        search_query = query or (table_name if not database_name else None)
        if search_query and len(results) < limit:
            for type_name in types:
                response = self.search_basic(
                    query=search_query,
                    type_name=type_name,
                    limit=limit,
                    offset=offset,
                    exclude_deleted=exclude_deleted,
                )
                _add_entities(
                    response.get("entities") or [],
                    f"basic:{type_name}:{search_query}",
                )
                if len(results) >= limit:
                    break

        if not results and not search_query and not table_name:
            for type_name in types:
                response = self.search_basic(
                    query="*",
                    type_name=type_name,
                    limit=limit,
                    offset=offset,
                    exclude_deleted=exclude_deleted,
                )
                _add_entities(response.get("entities") or [], f"browse:{type_name}")
                if len(results) >= limit:
                    break

        return {
            "entities": results[:limit],
            "count": len(results[:limit]),
            "searchedTypes": types,
            "strategies": list(dict.fromkeys(strategies)),
            "deletedCount": sum(1 for entity in results[:limit] if entity.get("status") == "DELETED"),
            "hint": (
                "Iceberg tables are often registered as iceberg_table, not hive_table. "
                "Use qualifiedName from results with bind_contract_to_table and the matching table_type. "
                "If all matches are DELETED, set exclude_deleted=false or re-import the table into Atlas."
            ),
        }

    def search_by_classification(
        self,
        classification: str,
        entity_type: Optional[str] = None,
        limit: int = 25,
        offset: int = 0,
        exclude_deleted: bool = True,
    ) -> Dict[str, Any]:
        return self.search_basic(
            query="*",
            type_name=entity_type,
            classification=classification,
            limit=limit,
            offset=offset,
            exclude_deleted=exclude_deleted,
        )

    def search_saved(self) -> Dict[str, Any]:
        return self._get("search/saved")

    # ── Entity ─────────────────────────────────────────────────────────────

    def get_entity_by_guid(
        self, guid: str, min_ext_info: bool = False, ignore_relationships: bool = False
    ) -> Dict[str, Any]:
        return self._get(
            f"entity/guid/{guid}",
            params={
                "minExtInfo": str(min_ext_info).lower(),
                "ignoreRelationships": str(ignore_relationships).lower(),
            },
        )

    def get_entity_by_attribute(
        self,
        type_name: str,
        attr_name: str,
        attr_value: str,
        min_ext_info: bool = False,
        ignore_relationships: bool = False,
    ) -> Dict[str, Any]:
        return self._get(
            f"entity/uniqueAttribute/type/{type_name}",
            params={
                f"attr:{attr_name}": attr_value,
                "minExtInfo": str(min_ext_info).lower(),
                "ignoreRelationships": str(ignore_relationships).lower(),
            },
        )

    def get_entities_by_guids(self, guids: List[str]) -> Dict[str, Any]:
        return self._get("entity/bulk", params=[("guid", g) for g in guids])

    def get_entity_classifications(self, guid: str) -> Dict[str, Any]:
        return self._get(f"entity/guid/{guid}/classifications")

    def get_entity_labels(self, guid: str) -> Dict[str, Any]:
        return self._get(f"entity/guid/{guid}/labels")

    def get_entity_audit(
        self,
        guid: str,
        count: int = 100,
        offset: int = -1,
        start_key: Optional[str] = None,
        audit_action: Optional[str] = None,
        sort_by: Optional[str] = None,
        sort_order: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"count": count, "offset": offset}
        if start_key:
            params["startKey"] = start_key
        if audit_action:
            params["auditAction"] = audit_action
        if sort_by:
            params["sortBy"] = sort_by
        if sort_order:
            params["sortOrder"] = sort_order
        return self._get(f"entity/{guid}/audit", params=params)

    def get_entity_header(self, guid: str) -> Dict[str, Any]:
        return self._get(f"entity/guid/{guid}/header")

    def add_classification(self, guid: str, classifications: List[Dict[str, Any]]) -> None:
        self._post(f"entity/guid/{guid}/classifications", classifications)

    def remove_classification(self, guid: str, classification_name: str) -> None:
        self._delete(f"entity/guid/{guid}/classification/{classification_name}")

    def add_labels(self, guid: str, labels: List[str]) -> None:
        self._post(f"entity/guid/{guid}/labels", labels)

    def remove_labels(self, guid: str, labels: List[str]) -> None:
        self._delete(f"entity/guid/{guid}/labels")

    def update_entity_attribute(
        self, guid: str, attr_name: str, attr_value: Any
    ) -> Dict[str, Any]:
        return self._put(
            f"entity/guid/{guid}",
            params={"name": attr_name},
        )

    def create_or_update_entity(self, entity: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("entity", {"entity": entity})

    def register_typedefs(self, typedef_payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._post("types/typedefs", typedef_payload)

    def update_typedefs(self, typedef_payload: Dict[str, Any]) -> Dict[str, Any]:
        return self._put("types/typedefs", typedef_payload)

    def purge_entities(self, guids: List[str]) -> Any:
        return self._put("admin/purge/", guids, v2=False)

    def delete_entity_permanently(
        self,
        type_name: str,
        qualified_name: str,
    ) -> Dict[str, Any]:
        entity_resp = self.get_entity_by_attribute(type_name, "qualifiedName", qualified_name)
        guid = entity_resp["entity"]["guid"]
        delete_resp = self._delete(f"entity/guid/{guid}", params={"purge": "true"})
        purge_resp: Any = None
        try:
            purge_resp = self.purge_entities([guid])
        except AtlasError:
            pass
        return {
            "status": "purged",
            "guid": guid,
            "qualifiedName": qualified_name,
            "delete_response": delete_resp,
            "purge_response": purge_resp,
        }

    # ── Lineage ────────────────────────────────────────────────────────────

    def get_lineage_by_guid(
        self,
        guid: str,
        direction: str = "BOTH",
        depth: int = 3,
    ) -> Dict[str, Any]:
        return self._get(
            f"lineage/{guid}",
            params={"direction": direction, "depth": depth},
        )

    def get_lineage_by_attribute(
        self,
        type_name: str,
        attr_name: str,
        attr_value: str,
        direction: str = "BOTH",
        depth: int = 3,
    ) -> Dict[str, Any]:
        return self._get(
            f"lineage/uniqueAttribute/type/{type_name}",
            params={
                f"attr:{attr_name}": attr_value,
                "direction": direction,
                "depth": depth,
            },
        )

    # ── Types ──────────────────────────────────────────────────────────────

    def get_all_type_defs(self) -> Dict[str, Any]:
        return self._get("types/typedefs")

    def get_entity_type_def(self, type_name: str) -> Dict[str, Any]:
        return self._get(f"types/entitydef/name/{type_name}")

    def get_classification_type_def(self, type_name: str) -> Dict[str, Any]:
        return self._get(f"types/classificationdef/name/{type_name}")

    def get_type_def_by_name(self, type_name: str) -> Dict[str, Any]:
        return self._get(f"types/typedef/name/{type_name}")

    def list_type_names(self, type_category: Optional[str] = None) -> Any:
        params: Dict[str, Any] = {}
        if type_category:
            # Atlas expects lowercase category, e.g. classification, entity (see TypesREST).
            params["type"] = type_category.lower()
        return self._get("types/typedefs/headers", params=params or None)

    def summarize_classification_type_headers(self, headers: Any) -> List[str]:
        """Extract classification type names from typedef header list (array or wrapped object)."""
        rows: List[Dict[str, Any]]
        if isinstance(headers, list):
            rows = headers
        elif isinstance(headers, dict):
            for key in ("list", "AtlasTypeDefHeader", "classificationDefs", "entityDefs"):
                value = headers.get(key)
                if isinstance(value, list):
                    rows = value
                    break
            else:
                rows = []
        else:
            rows = []
        names: List[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            category = (row.get("category") or "").upper()
            if category and category != "CLASSIFICATION":
                continue
            name = row.get("name")
            if name:
                names.append(name)
        return sorted(set(names))

    # ── Glossary ───────────────────────────────────────────────────────────

    def list_glossaries(self, limit: int = 100, offset: int = 0) -> List[Dict[str, Any]]:
        return self._get("glossary", params={"limit": limit, "offset": offset})

    def get_glossary(self, glossary_guid: str) -> Dict[str, Any]:
        return self._get(f"glossary/{glossary_guid}")

    def list_glossary_terms(
        self, glossary_guid: Optional[str] = None, limit: int = 100, offset: int = 0
    ) -> Any:
        if glossary_guid:
            return self._get(
                f"glossary/{glossary_guid}/terms",
                params={"limit": limit, "offset": offset},
            )
        return self._get("glossary/terms", params={"limit": limit, "offset": offset})

    def get_glossary_term(self, term_guid: str) -> Dict[str, Any]:
        return self._get(f"glossary/term/{term_guid}")

    def get_entities_for_term(self, term_guid: str, limit: int = 25, offset: int = 0) -> Any:
        return self._get(
            f"glossary/terms/{term_guid}/assignedEntities",
            params={"limit": limit, "offset": offset},
        )

    # ── Relationships ──────────────────────────────────────────────────────

    def get_relationship_by_guid(self, guid: str) -> Dict[str, Any]:
        return self._get(f"relationship/guid/{guid}")

    # ── Data contracts ─────────────────────────────────────────────────────

    def _register_struct_typedefs(self) -> Optional[Dict[str, Any]]:
        last_result: Optional[Dict[str, Any]] = None
        for struct_def in DATA_CONTRACT_STRUCT_DEFS:
            try:
                existing = self._get(f"types/structdef/name/{struct_def['name']}")
                merged = build_struct_typedef_upgrade(existing, struct_def)
                existing_names = {a["name"] for a in existing.get("attributeDefs") or []}
                merged_names = {a["name"] for a in merged.get("attributeDefs") or []}
                if merged_names != existing_names or merged.get("typeVersion") != existing.get(
                    "typeVersion"
                ):
                    last_result = self.update_typedefs({"structDefs": [merged]})
            except AtlasError as exc:
                if exc.status_code == 404:
                    try:
                        last_result = self.register_typedefs({"structDefs": [struct_def]})
                    except AtlasError as create_exc:
                        if create_exc.status_code != 409:
                            raise
                elif exc.status_code != 409:
                    raise
        return last_result

    def upgrade_data_contract_typedef(
        self,
        existing: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        current = existing or self.get_entity_type_def(DATA_CONTRACT_TYPE)
        struct_mutation = self._register_struct_typedefs()
        entity_mutation = self.update_typedefs(
            {"entityDefs": [build_entity_typedef_upgrade(current)]}
        )
        updated = self.get_entity_type_def(DATA_CONTRACT_TYPE)
        return {
            "status": "upgraded",
            "typeName": DATA_CONTRACT_TYPE,
            "struct_mutation": struct_mutation,
            "entity_mutation": entity_mutation,
            **data_contract_typedef_status(updated),
        }

    def ensure_data_contract_typedef(self) -> Dict[str, Any]:
        try:
            existing = self.get_entity_type_def(DATA_CONTRACT_TYPE)
            if typedef_needs_upgrade(existing):
                return self.upgrade_data_contract_typedef(existing)
            return {
                "status": "exists",
                "typeName": DATA_CONTRACT_TYPE,
                **data_contract_typedef_status(existing),
            }
        except AtlasError as exc:
            if exc.status_code != 404:
                raise
            try:
                created = self.register_typedefs(DATA_CONTRACT_TYPEDEF)
                return {
                    **created,
                    "status": "created",
                    "typeName": DATA_CONTRACT_TYPE,
                    **data_contract_typedef_status(DATA_CONTRACT_TYPEDEF["entityDefs"][0]),
                }
            except AtlasError as create_exc:
                if create_exc.status_code == 409:
                    return self.upgrade_data_contract_typedef()
                raise

    def get_data_contract(
        self,
        contract_id: Optional[str] = None,
        version: Optional[str] = None,
        qualified_name: Optional[str] = None,
        ignore_relationships: bool = False,
    ) -> Dict[str, Any]:
        qn = qualified_name or build_qualified_name(
            _require(contract_id, "contract_id"),
            _require(version, "version"),
        )
        return self.get_entity_by_attribute(
            DATA_CONTRACT_TYPE,
            "qualifiedName",
            qn,
            ignore_relationships=ignore_relationships,
        )

    def search_data_contracts(
        self,
        query: str = "*",
        status: Optional[str] = None,
        contract_id: Optional[str] = None,
        limit: int = 25,
        offset: int = 0,
        exclude_deleted: bool = True,
    ) -> Dict[str, Any]:
        if status or contract_id:
            clauses: List[str] = []
            if status:
                clauses.append(f'status="{status}"')
            if contract_id:
                clauses.append(f'contractId="{contract_id}"')
            dsl_query = f"{DATA_CONTRACT_TYPE} where {' and '.join(clauses)}"
            return self.search_dsl(dsl_query, limit=limit, offset=offset)
        return self.search_basic(
            query=query,
            type_name=DATA_CONTRACT_TYPE,
            limit=limit,
            offset=offset,
            exclude_deleted=exclude_deleted,
        )

    def _data_contract_base_attributes(
        self,
        qualified_name: str,
        contract_id: Optional[str] = None,
        version: Optional[str] = None,
    ) -> Dict[str, Any]:
        try:
            existing = self.get_entity_by_attribute(
                DATA_CONTRACT_TYPE, "qualifiedName", qualified_name
            )
            return preserve_contract_attributes(existing["entity"]["attributes"])
        except AtlasError:
            return {
                "qualifiedName": qualified_name,
                "contractId": _require(contract_id, "contract_id"),
                "version": _require(version, "version"),
            }

    def create_data_contract(
        self,
        contract_id: str,
        version: str,
        status: str,
        quality_rules: Optional[List[str]] = None,
        qualified_name: Optional[str] = None,
        name: Optional[str] = None,
        domain: Optional[str] = None,
        data_product: Optional[str] = None,
        tenant: Optional[str] = None,
        description_purpose: Optional[str] = None,
        description_limitations: Optional[str] = None,
        tags: Optional[List[str]] = None,
        consumer: Optional[List[str]] = None,
        sla_default_element: Optional[str] = None,
        odcs_document: Optional[str] = None,
        schema_objects: Optional[List[Dict[str, Any]]] = None,
        quality: Optional[List[Dict[str, Any]]] = None,
        sla_properties: Optional[List[Dict[str, Any]]] = None,
        enforcement_policies: Optional[List[Dict[str, Any]]] = None,
        enforcement_default_action: Optional[str] = None,
        enforcement_mode: Optional[str] = None,
        auto_mark_broken_on_critical: Optional[bool] = None,
        ranger_service: Optional[str] = None,
    ) -> Dict[str, Any]:
        qn = qualified_name or build_qualified_name(contract_id, version)
        existing_attrs: Optional[Dict[str, Any]] = None
        try:
            existing = self.get_entity_by_attribute(DATA_CONTRACT_TYPE, "qualifiedName", qn)
            existing_attrs = existing["entity"]["attributes"]
        except AtlasError:
            pass

        attributes = build_data_contract_attributes(
            qualified_name=qn,
            contract_id=contract_id,
            version=version,
            status=status,
            quality_rules=quality_rules,
            name=name,
            domain=domain,
            data_product=data_product,
            tenant=tenant,
            description_purpose=description_purpose,
            description_limitations=description_limitations,
            tags=tags,
            consumer=consumer,
            sla_default_element=sla_default_element,
            odcs_document=odcs_document,
            schema_objects=schema_objects,
            quality=quality,
            sla_properties=sla_properties,
            enforcement_policies=enforcement_policies,
            enforcement_default_action=enforcement_default_action,
            enforcement_mode=enforcement_mode,
            auto_mark_broken_on_critical=auto_mark_broken_on_critical,
            ranger_service=ranger_service,
            existing_attrs=existing_attrs,
        )
        entity = {"typeName": DATA_CONTRACT_TYPE, "attributes": attributes}
        result = self.create_or_update_entity(entity)
        return {
            "status": "ok",
            "qualifiedName": qn,
            "contractId": contract_id,
            "version": version,
            "mutation": result,
        }

    def update_data_contract_status(
        self,
        status: str,
        contract_id: Optional[str] = None,
        version: Optional[str] = None,
        qualified_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        qn = qualified_name or build_qualified_name(
            _require(contract_id, "contract_id"),
            _require(version, "version"),
        )
        attributes = self._data_contract_base_attributes(qn, contract_id, version)
        attributes["status"] = status
        entity = {
            "typeName": DATA_CONTRACT_TYPE,
            "attributes": attributes,
        }
        result = self.create_or_update_entity(entity)
        return {"status": "ok", "qualifiedName": qn, "new_status": status, "mutation": result}

    def bind_contract_to_tables(
        self,
        table_qualified_names: List[Dict[str, str]],
        contract_id: Optional[str] = None,
        version: Optional[str] = None,
        qualified_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        qn = qualified_name or build_qualified_name(
            _require(contract_id, "contract_id"),
            _require(version, "version"),
        )
        assigned_datasets = [
            {
                "typeName": spec["type_name"],
                "uniqueAttributes": {"qualifiedName": spec["qualified_name"]},
            }
            for spec in table_qualified_names
        ]
        attributes = self._data_contract_base_attributes(qn, contract_id, version)
        entity = {
            "typeName": DATA_CONTRACT_TYPE,
            "attributes": attributes,
            "relationshipAttributes": {"assigned_datasets": assigned_datasets},
        }
        result = self.create_or_update_entity(entity)
        return {
            "status": "ok",
            "qualifiedName": qn,
            "bound_tables": [spec["qualified_name"] for spec in table_qualified_names],
            "mutation": result,
        }

    def delete_data_contract(
        self,
        contract_id: Optional[str] = None,
        version: Optional[str] = None,
        qualified_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        qn = qualified_name or build_qualified_name(
            _require(contract_id, "contract_id"),
            _require(version, "version"),
        )
        return self.delete_entity_permanently(DATA_CONTRACT_TYPE, qn)


def _require(value: Optional[str], name: str) -> str:
    if not value:
        raise ValueError(f"{name} is required when qualified_name is not provided")
    return value

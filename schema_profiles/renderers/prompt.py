from __future__ import annotations

from typing import Any


def _type_text(node: dict[str, Any]) -> str:
    value = node.get("type")
    if isinstance(value, list):
        return "|".join(str(item) for item in value)
    if value is None and "type" in node:
        return "null"
    return str(value or "unknown")


def _key_encoding_text(encoding: dict[str, Any]) -> str:
    kind = encoding.get("kind")
    if kind == "integer_range":
        width = encoding.get("width")
        suffix = f",width={width}" if width else ""
        return f"range({encoding.get('start')}..{encoding.get('end')}{suffix})"
    if kind == "prefix":
        suffixes = ",".join(str(item) for item in encoding.get("suffixes", [])[:8])
        extra = len(encoding.get("suffixes", [])) - 8
        if extra > 0:
            suffixes += f",+{extra}"
        return f"prefix({encoding.get('prefix')}:[{suffixes}])"
    values = encoding.get("values", [])
    shown = ",".join(str(item) for item in values[:8])
    extra = len(values) - 8
    if extra > 0:
        shown += f",+{extra}"
    return f"keys([{shown}])"


def render_prompt(wrapper: dict[str, Any]) -> str:
    profile = str(wrapper.get("profile", "unknown"))
    database = str(wrapper.get("database_name", "unknown"))
    lines = [f"database {database}", f"profile {profile}"]
    root = wrapper.get("root", {})

    def render_node(name: str, node: Any, depth: int) -> None:
        indent = "  " * depth
        if not isinstance(node, dict):
            lines.append(f"{indent}{name}:{type(node).__name__}")
            return
        if set(node) == {"$schemaRef"}:
            lines.append(f"{indent}{name} -> @{node['$schemaRef']}")
            return
        suffixes = []
        missing = node.get("missingOrNullPercentage")
        if isinstance(missing, (int, float)) and missing > 0:
            suffixes.append(f"missing={missing}%")
        presence = node.get("schemaPresencePercentage")
        if isinstance(presence, (int, float)) and presence < 100:
            suffixes.append(f"presence={presence}%")
        if node.get("template_ref"):
            suffixes.append(f"template=@{node['template_ref']}")
        components = node.get("property_components", [])
        if components:
            suffixes.append("components=" + ",".join(f"@{item}" for item in components))
        annotation = f" [{';'.join(suffixes)}]" if suffixes else ""
        lines.append(f"{indent}{name}:{_type_text(node)}{annotation}")
        properties = node.get("properties")
        if isinstance(properties, dict):
            for child_name, child in properties.items():
                render_node(child_name, child, depth + 1)
        items = node.get("items")
        if isinstance(items, dict):
            render_node("[]", items, depth + 1)
        for group in node.get("exact_key_groups", []):
            if not isinstance(group, dict):
                continue
            encoding = group.get("key_encoding", {})
            label = _key_encoding_text(encoding) if isinstance(encoding, dict) else "keys"
            render_node(label, group.get("value_schema", {}), depth + 1)
        for group in node.get("dynamic_keys", []):
            if not isinstance(group, dict):
                continue
            label = str(group.get("key_pattern", "DYNAMIC"))
            variant = group.get("variant_id")
            if variant:
                label += f"#{variant}"
            render_node(f"<{label}>", group.get("value_schema", {}), depth + 1)

    collections = root.get("collections", {}) if isinstance(root, dict) else {}
    if isinstance(collections, dict):
        for collection_name, collection in collections.items():
            lines.append(f"collection {collection_name}")
            schema = collection.get("schema", {}) if isinstance(collection, dict) else {}
            if isinstance(schema, dict):
                for field_name, node in schema.items():
                    render_node(field_name, node, 1)

    definitions = wrapper.get("definitions", {})
    if isinstance(definitions, dict):
        for category in ("subtrees", "templates", "components"):
            category_definitions = definitions.get(category, {})
            if not isinstance(category_definitions, dict) or not category_definitions:
                continue
            lines.append(f"definitions {category}")
            for definition_id, definition in category_definitions.items():
                render_node(f"@{definition_id}", definition, 1)
    return "\n".join(lines) + "\n"


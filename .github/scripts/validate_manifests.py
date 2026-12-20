#!/usr/bin/env python3
"""Validate JSON syntax and Reecopedia manifest consistency.

Uses only the Python 3 standard library. Exit 0 when every check passes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MCP_URL = "https://ia.reeco.eco/mcp"
SKIP_DIR_NAMES = {".git", ".venv", "node_modules", "__pycache__"}

REQUIRED_MANIFESTS = (
    ".cursor-plugin/marketplace.json",
    ".mcp.json",
    "gemini-extension.json",
    "plugins/reecopedia/.cursor-plugin/plugin.json",
    "plugins/reecopedia/mcp.json",
    "server.json",
)

errors: list[str] = []


def fail(message: str) -> None:
    errors.append(message)


def rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def load_json_files() -> dict[str, object]:
    loaded: dict[str, object] = {}
    for path in sorted(ROOT.rglob("*.json")):
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        relative = rel(path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            fail(f"{relative}: cannot read ({exc})")
            continue
        try:
            loaded[relative] = json.loads(text)
        except json.JSONDecodeError as exc:
            fail(f"{relative}: invalid JSON ({exc.msg} at line {exc.lineno} column {exc.colno})")
    if not loaded and not errors:
        fail("no .json files found")
    return loaded


def nonempty_str(value: object, location: str) -> str | None:
    if not isinstance(value, str) or not value.strip():
        fail(f"{location}: required non-empty string")
        return None
    return value


def require_mapping(value: object, location: str) -> dict | None:
    if not isinstance(value, dict):
        fail(f"{location}: expected object")
        return None
    return value


def require_list(value: object, location: str) -> list | None:
    if not isinstance(value, list) or not value:
        fail(f"{location}: required non-empty array")
        return None
    return value


def resolve_inside_repo(base: Path, raw: str, location: str) -> Path | None:
    if raw.startswith(("http://", "https://", "git@", "ssh://")):
        fail(f"{location}: expected a local relative path, got {raw!r}")
        return None
    candidate = (base / raw).resolve()
    try:
        candidate.relative_to(ROOT)
    except ValueError:
        fail(f"{location}: path {raw!r} escapes the repository")
        return None
    return candidate


def require_existing(base: Path, raw: object, location: str, *, expect: str) -> Path | None:
    path_str = nonempty_str(raw, location)
    if path_str is None:
        return None
    candidate = resolve_inside_repo(base, path_str, location)
    if candidate is None:
        return None
    if expect == "file" and not candidate.is_file():
        fail(f"{location}: referenced file does not exist: {path_str}")
        return None
    if expect == "dir" and not candidate.is_dir():
        fail(f"{location}: referenced directory does not exist: {path_str}")
        return None
    if expect == "any" and not candidate.exists():
        fail(f"{location}: referenced path does not exist: {path_str}")
        return None
    return candidate


def looks_like_local_path(value: str) -> bool:
    if value.startswith(("http://", "https://", "git@", "ssh://")):
        return False
    if value.startswith(("./", "../", "assets/", "plugins/")):
        return True
    suffixes = (".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".md", ".json", ".txt")
    return "/" in value and value.lower().endswith(suffixes)


def check_referenced_paths(data: object, json_path: Path, plugin_root: Path | None) -> None:
    """Verify local relative file/asset paths mentioned in a manifest."""

    def walk(node: object, trail: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{trail}.{key}" if trail else key)
            return
        if isinstance(node, list):
            for index, value in enumerate(node):
                walk(value, f"{trail}[{index}]")
            return
        if not isinstance(node, str) or not looks_like_local_path(node):
            return
        bases = [json_path.parent, ROOT]
        if plugin_root is not None:
            bases.insert(0, plugin_root)
        found = False
        escaped = False
        for base in bases:
            candidate = (base / node).resolve()
            try:
                candidate.relative_to(ROOT)
            except ValueError:
                escaped = True
                continue
            if candidate.exists():
                found = True
                break
        location = f"{rel(json_path)}:{trail}"
        if escaped and not found:
            fail(f"{location}: path {node!r} escapes the repository")
        elif not found:
            fail(f"{location}: referenced path does not exist: {node}")

    walk(data, "")


def mcp_url_from_server(entry: object, location: str) -> str | None:
    mapping = require_mapping(entry, location)
    if mapping is None:
        return None
    url = mapping.get("url", mapping.get("httpUrl"))
    return nonempty_str(url, f"{location}.url|httpUrl")


def check_mcp_servers(data: object, location: str) -> None:
    mapping = require_mapping(data, location)
    if mapping is None:
        return
    servers = require_mapping(mapping.get("mcpServers"), f"{location}.mcpServers")
    if servers is None:
        return
    if "reecopedia" not in servers:
        fail(f"{location}.mcpServers: missing reecopedia")
        return
    url = mcp_url_from_server(servers["reecopedia"], f"{location}.mcpServers.reecopedia")
    if url is not None and url != MCP_URL:
        fail(f"{location}.mcpServers.reecopedia: MCP URL {url!r} != {MCP_URL!r}")


def check_marketplace(data: object) -> None:
    location = ".cursor-plugin/marketplace.json"
    mapping = require_mapping(data, location)
    if mapping is None:
        return
    nonempty_str(mapping.get("name"), f"{location}.name")
    owner = require_mapping(mapping.get("owner"), f"{location}.owner")
    if owner is not None:
        nonempty_str(owner.get("name"), f"{location}.owner.name")
    metadata = mapping.get("metadata")
    if metadata is not None:
        meta = require_mapping(metadata, f"{location}.metadata")
        if meta is not None:
            nonempty_str(meta.get("description"), f"{location}.metadata.description")
            nonempty_str(meta.get("version"), f"{location}.metadata.version")
    plugins = require_list(mapping.get("plugins"), f"{location}.plugins")
    if plugins is None:
        return
    for index, plugin in enumerate(plugins):
        item_loc = f"{location}.plugins[{index}]"
        item = require_mapping(plugin, item_loc)
        if item is None:
            continue
        name = nonempty_str(item.get("name"), f"{item_loc}.name")
        nonempty_str(item.get("description"), f"{item_loc}.description")
        source_dir = require_existing(ROOT, item.get("source"), f"{item_loc}.source", expect="dir")
        if source_dir is None:
            continue
        plugin_manifest = source_dir / ".cursor-plugin" / "plugin.json"
        if not plugin_manifest.is_file():
            fail(f"{item_loc}.source: missing {rel(plugin_manifest)}")
            continue
        if name is None:
            continue
        try:
            plugin_data = json.loads(plugin_manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        plugin_name = plugin_data.get("name") if isinstance(plugin_data, dict) else None
        if plugin_name != name:
            fail(
                f"{item_loc}.name {name!r} does not match "
                f"{rel(plugin_manifest)}.name {plugin_name!r}"
            )


def check_plugin(data: object) -> None:
    location = "plugins/reecopedia/.cursor-plugin/plugin.json"
    mapping = require_mapping(data, location)
    if mapping is None:
        return
    for field in ("name", "displayName", "version", "description", "license"):
        nonempty_str(mapping.get(field), f"{location}.{field}")
    author = require_mapping(mapping.get("author"), f"{location}.author")
    if author is not None:
        nonempty_str(author.get("name"), f"{location}.author.name")
    keywords = require_list(mapping.get("keywords"), f"{location}.keywords")
    if keywords is not None:
        for index, keyword in enumerate(keywords):
            nonempty_str(keyword, f"{location}.keywords[{index}]")
    plugin_root = ROOT / "plugins" / "reecopedia"
    require_existing(plugin_root, mapping.get("logo"), f"{location}.logo", expect="file")
    if "icon" in mapping:
        require_existing(plugin_root, mapping.get("icon"), f"{location}.icon", expect="file")


def check_gemini(data: object) -> None:
    location = "gemini-extension.json"
    mapping = require_mapping(data, location)
    if mapping is None:
        return
    for field in ("name", "version", "description"):
        nonempty_str(mapping.get(field), f"{location}.{field}")
    check_mcp_servers(mapping, location)
    servers = mapping.get("mcpServers")
    if isinstance(servers, dict) and isinstance(servers.get("reecopedia"), dict):
        tools = require_list(
            servers["reecopedia"].get("includeTools"),
            f"{location}.mcpServers.reecopedia.includeTools",
        )
        if tools is not None:
            for index, tool in enumerate(tools):
                nonempty_str(tool, f"{location}.mcpServers.reecopedia.includeTools[{index}]")
    require_existing(ROOT, mapping.get("contextFileName"), f"{location}.contextFileName", expect="file")


def check_server(data: object) -> None:
    location = "server.json"
    mapping = require_mapping(data, location)
    if mapping is None:
        return
    for field in ("name", "title", "description", "version", "websiteUrl"):
        nonempty_str(mapping.get(field), f"{location}.{field}")
    repository = require_mapping(mapping.get("repository"), f"{location}.repository")
    if repository is not None:
        nonempty_str(repository.get("url"), f"{location}.repository.url")
        nonempty_str(repository.get("source"), f"{location}.repository.source")
    remotes = require_list(mapping.get("remotes"), f"{location}.remotes")
    if remotes is None:
        return
    for index, remote in enumerate(remotes):
        item_loc = f"{location}.remotes[{index}]"
        item = require_mapping(remote, item_loc)
        if item is None:
            continue
        nonempty_str(item.get("type"), f"{item_loc}.type")
        url = nonempty_str(item.get("url"), f"{item_loc}.url")
        if url is not None and url != MCP_URL:
            fail(f"{item_loc}.url: MCP URL {url!r} != {MCP_URL!r}")


def main() -> int:
    loaded = load_json_files()

    for required in REQUIRED_MANIFESTS:
        if required not in loaded:
            fail(f"missing required manifest: {required}")

    if ".cursor-plugin/marketplace.json" in loaded:
        check_marketplace(loaded[".cursor-plugin/marketplace.json"])
    if "plugins/reecopedia/.cursor-plugin/plugin.json" in loaded:
        check_plugin(loaded["plugins/reecopedia/.cursor-plugin/plugin.json"])
    if ".mcp.json" in loaded:
        check_mcp_servers(loaded[".mcp.json"], ".mcp.json")
    if "plugins/reecopedia/mcp.json" in loaded:
        check_mcp_servers(loaded["plugins/reecopedia/mcp.json"], "plugins/reecopedia/mcp.json")
    if "gemini-extension.json" in loaded:
        check_gemini(loaded["gemini-extension.json"])
    if "server.json" in loaded:
        check_server(loaded["server.json"])

    plugin_roots = {
        ".cursor-plugin/marketplace.json": ROOT,
        "plugins/reecopedia/.cursor-plugin/plugin.json": ROOT / "plugins" / "reecopedia",
        "plugins/reecopedia/mcp.json": ROOT / "plugins" / "reecopedia",
        "gemini-extension.json": ROOT,
        ".mcp.json": ROOT,
        "server.json": ROOT,
    }
    for relative, data in loaded.items():
        check_referenced_paths(data, ROOT / relative, plugin_roots.get(relative))

    json_count = len(loaded)
    if errors:
        print(f"FAIL: {len(errors)} error(s) in {json_count} JSON file(s)", file=sys.stderr)
        for message in errors:
            print(f"  - {message}", file=sys.stderr)
        return 1

    print(f"OK: {json_count} JSON file(s) valid; manifests consistent; MCP URL {MCP_URL}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

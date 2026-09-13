"""Thunderstore-backed mod management for Quest Control game instances.

The public functions in this module deliberately separate catalog/packaging
logic from AMP deployment. That keeps package parsing testable without ever
touching a live game server.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import io
import json
import logging
import os
import re
import stat
import tempfile
import time
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse

import requests
from django.core.cache import cache
from django.core.signing import TimestampSigner
from sqlalchemy import text

from app.db import get_engine


logger = logging.getLogger(__name__)

PROVIDER = "thunderstore"
COMMUNITY = "v-rising"
CATALOG_URL = "https://thunderstore.io/c/v-rising/api/v1/package/"
CATALOG_CACHE_KEY = "quest-control:mods:thunderstore:v-rising:v2"
CATALOG_CACHE_SECONDS = 10 * 60
BEPINEX_KEY = ("BepInEx", "BepInExPack_V_Rising")
AMP_MANAGED_BEPINEX_MESSAGE = (
    "BepInEx is managed by AMP Runtime Configuration and cannot be installed, "
    "updated, or removed through Quest Control."
)
AMP_ACTION_PERMISSIONS = {
    "start": ("Core.AppManagement.StartApplication", "Start Application"),
    "stop": ("Core.AppManagement.StopApplication", "Stop Application"),
    "restart": ("Core.AppManagement.RestartApplication", "Restart Application"),
}
ARTIFACT_DIR = Path(tempfile.gettempdir()) / "questlog-mod-artifacts"
ARTIFACT_SIGNER = TimestampSigner(salt="quest-control-mod-artifact-v1")
ARTIFACT_MAX_AGE = 10 * 60
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_FILES = 5000
PACKAGE_PART_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-+][A-Za-z0-9_.-]+)?$")
ALLOWED_DOWNLOAD_HOSTS = frozenset({"thunderstore.io", "gcdn.thunderstore.io"})
PACKAGE_METADATA_FILES = frozenset({
    "icon.png", "manifest.json", "readme.md", "changelog.md", "changelog.txt",
})
OVERRIDE_DIRS = frozenset({"plugins", "patchers", "core", "config", "monomod"})
QUESTLOG_QL_STAGED_PATH = "QuestLogMods/staging/ql/ql-0.3.1.dll"
QUESTLOG_QL_TARGET_PATH = "BepInEx/plugins/QuestLog-ql/ql.dll"
QUESTLOG_QL_SHA256 = "7946adbfd6322674627db1c0510b11a99d3e99f94324636282e6faac6486d1f5"


class ModManagerError(RuntimeError):
    """A safe, user-displayable mod-manager failure."""


class ModManagerBusy(ModManagerError):
    """Another mutation is already running for this instance."""


def _version_key(value):
    main = str(value or "0.0.0").split("-", 1)[0].split("+", 1)[0]
    try:
        return tuple(int(part) for part in main.split("."))
    except (TypeError, ValueError):
        return (0, 0, 0)


def _display_description(package, latest):
    """Turn Thunderstore's short manifest text into a clear list-card summary."""
    description = re.sub(r"\s+", " ", str(latest.get("description") or "")).strip()
    description = description.rstrip(" .")
    categories = {str(item).lower() for item in package.get("categories", [])}
    identity = f"{package.get('name', '')} {description}".lower()
    if (package.get("namespace"), package.get("name")) == BEPINEX_KEY:
        role = "Mod loader and required foundation for V Rising server plugins."
    elif any(term in identity for term in ("framework", " api", "api ", "library", "platform")):
        role = "Framework or dependency used by other V Rising mods."
    elif "server" in categories:
        role = "V Rising dedicated-server mod."
    elif "client" in categories:
        role = "Client-side V Rising mod."
    elif "tools" in categories:
        role = "V Rising modding utility or tool."
    else:
        role = "V Rising Thunderstore package."
    if not description:
        return role
    sentence = description + ("" if description.endswith(("!", "?")) else ".")
    if sentence.lower() in role.lower() or role.lower() in sentence.lower():
        return sentence
    return f"{role} {sentence}"


def _validate_identifier(namespace, package_name):
    if not PACKAGE_PART_RE.fullmatch(str(namespace or "")):
        raise ModManagerError("Invalid package namespace.")
    if not PACKAGE_PART_RE.fullmatch(str(package_name or "")):
        raise ModManagerError("Invalid package name.")


def _normalize_version(raw):
    return {
        "version_number": str(raw.get("version_number") or ""),
        "full_name": str(raw.get("full_name") or ""),
        "description": str(raw.get("description") or "")[:500],
        "dependencies": [str(item) for item in (raw.get("dependencies") or [])],
        "download_url": str(raw.get("download_url") or ""),
        "downloads": int(raw.get("downloads") or 0),
        "file_size": int(raw.get("file_size") or 0),
        "date_created": str(raw.get("date_created") or ""),
        "website_url": str(raw.get("website_url") or ""),
        "icon": str(raw.get("icon") or ""),
        "is_active": bool(raw.get("is_active", True)),
    }


def normalize_catalog(raw_packages):
    """Return a compact, validated representation of Thunderstore's v1 list."""
    packages = []
    for raw in raw_packages if isinstance(raw_packages, list) else []:
        namespace = str(raw.get("owner") or "")
        package_name = str(raw.get("name") or "")
        if not PACKAGE_PART_RE.fullmatch(namespace) or not PACKAGE_PART_RE.fullmatch(package_name):
            continue
        versions = [
            _normalize_version(item)
            for item in (raw.get("versions") or [])
            if item.get("is_active", True) and VERSION_RE.fullmatch(str(item.get("version_number") or ""))
        ]
        versions.sort(key=lambda item: _version_key(item["version_number"]), reverse=True)
        if not versions:
            continue
        packages.append({
            "namespace": namespace,
            "name": package_name,
            "full_name": f"{namespace}-{package_name}",
            "package_url": str(raw.get("package_url") or ""),
            "categories": [str(item) for item in (raw.get("categories") or [])],
            "is_deprecated": bool(raw.get("is_deprecated")),
            "is_nsfw": bool(raw.get("has_nsfw_content")),
            "is_pinned": bool(raw.get("is_pinned")),
            "rating_score": int(raw.get("rating_score") or 0),
            "date_updated": str(raw.get("date_updated") or ""),
            "versions": versions,
            "latest": versions[0],
        })
    return packages


def fetch_catalog(force=False):
    if not force:
        cached = cache.get(CATALOG_CACHE_KEY)
        if isinstance(cached, list):
            return cached
    try:
        response = requests.get(
            CATALOG_URL,
            timeout=(5, 30),
            headers={"User-Agent": "QuestLog-ModManager/1.0"},
        )
        response.raise_for_status()
        packages = normalize_catalog(response.json())
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Thunderstore catalog fetch failed: %s", exc)
        cached = cache.get(CATALOG_CACHE_KEY)
        if isinstance(cached, list):
            return cached
        raise ModManagerError("Thunderstore is temporarily unavailable.") from exc
    cache.set(CATALOG_CACHE_KEY, packages, CATALOG_CACHE_SECONDS)
    return packages


def package_index(catalog):
    return {(item["namespace"], item["name"]): item for item in catalog}


def find_package(catalog, namespace, package_name):
    _validate_identifier(namespace, package_name)
    package = package_index(catalog).get((namespace, package_name))
    if not package:
        raise ModManagerError("Package was not found in the V Rising Thunderstore catalog.")
    return package


def _find_version(package, version_number):
    for version in package["versions"]:
        if version["version_number"] == version_number:
            return version
    raise ModManagerError(
        f"{package['full_name']} version {version_number} is unavailable."
    )


def _find_dependency_version(package, minimum_version):
    """Choose the newest active version satisfying a Thunderstore minimum."""
    minimum_key = _version_key(minimum_version)
    for version in package["versions"]:
        if _version_key(version["version_number"]) >= minimum_key:
            return version
    raise ModManagerError(
        f"{package['full_name']} {minimum_version} or newer is required, "
        "but no compatible active version is available."
    )


def _parse_dependency(dependency, index):
    """Match a dependency against catalog names, including hyphenated owners."""
    candidates = []
    value = str(dependency or "")
    for key, package in index.items():
        prefix = f"{package['full_name']}-"
        if value.startswith(prefix):
            version = value[len(prefix):]
            if VERSION_RE.fullmatch(version):
                candidates.append((key, version))
    if len(candidates) != 1:
        raise ModManagerError(f"Unsupported or ambiguous dependency string: {value}")
    return candidates[0]


def resolve_install_plan(catalog, namespace, package_name, version_number=None):
    """Resolve dependencies as minimum versions in dependency-first order."""
    index = package_index(catalog)
    target_key = (namespace, package_name)
    target = find_package(catalog, namespace, package_name)
    if "Server" not in target["categories"] and target_key != BEPINEX_KEY:
        raise ModManagerError("Only packages marked Server can be installed on this instance.")
    requested = version_number or target["latest"]["version_number"]
    resolved = {}
    visiting = set()
    plan = []

    def visit(key, wanted, is_dependency=False):
        if key in resolved:
            if _version_key(resolved[key]) < _version_key(wanted):
                raise ModManagerError(
                    f"Dependency conflict for {key[0]}-{key[1]}: "
                    f"resolved {resolved[key]}, but {wanted} or newer is required."
                )
            return
        if key in visiting:
            raise ModManagerError(f"Dependency cycle detected at {key[0]}-{key[1]}.")
        package = index.get(key)
        if not package:
            raise ModManagerError(f"Required dependency {key[0]}-{key[1]} is unavailable.")
        version = (
            _find_dependency_version(package, wanted)
            if is_dependency else _find_version(package, wanted)
        )
        visiting.add(key)
        for dependency in version["dependencies"]:
            dependency_key, dependency_version = _parse_dependency(dependency, index)
            visit(dependency_key, dependency_version, is_dependency=True)
        visiting.remove(key)
        resolved[key] = version["version_number"]
        plan.append({
            "package": package,
            "version": version,
            "is_dependency": key != target_key,
            "minimum_version": wanted if key != target_key else None,
        })

    visit(target_key, requested)
    return plan


def _safe_zip_path(filename):
    normalized = str(filename or "").replace("\\", "/")
    path = PurePosixPath(normalized)
    if not normalized or normalized.startswith("/") or ".." in path.parts:
        raise ModManagerError("Package archive contains an unsafe path.")
    if any(":" in part or not part for part in path.parts):
        raise ModManagerError("Package archive contains an unsupported path.")
    return path


def _package_target_path(source_path, package_key, preserve_config):
    parts = list(source_path.parts)
    first = parts[0].lower() if parts else ""
    package_dir = f"{package_key[0]}-{package_key[1]}"
    if first == "bepinex" and len(parts) > 2 and parts[1].lower() in OVERRIDE_DIRS:
        first = parts[1].lower()
        parts = parts[1:]
    if first in OVERRIDE_DIRS and len(parts) > 1:
        remainder = PurePosixPath(*parts[1:])
        if first == "config":
            if preserve_config:
                return None
            return PurePosixPath("BepInEx", "config") / remainder
        return PurePosixPath("BepInEx", first, package_dir) / remainder
    return PurePosixPath("BepInEx", "plugins", package_dir) / source_path


def build_deployment_archive(package, version, archive_bytes, preserve_config=False):
    """Validate and repack a Thunderstore ZIP into the AMP game-root layout."""
    if len(archive_bytes) > MAX_ARCHIVE_BYTES:
        raise ModManagerError("Package archive is larger than the allowed limit.")
    package_key = (package["namespace"], package["name"])
    source = io.BytesIO(archive_bytes)
    if not zipfile.is_zipfile(source):
        raise ModManagerError("Thunderstore returned an invalid package archive.")
    source.seek(0)
    output = io.BytesIO()
    installed_files = []
    seen_targets = set()
    found_plugin_dll = False
    total_size = 0

    with zipfile.ZipFile(source, "r") as source_zip:
        infos = source_zip.infolist()
        if len(infos) > MAX_ARCHIVE_FILES:
            raise ModManagerError("Package archive contains too many files.")
        safe_infos = []
        for info in infos:
            source_path = _safe_zip_path(info.filename)
            if info.is_dir():
                continue
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise ModManagerError("Package archive contains a symbolic link.")
            total_size += int(info.file_size or 0)
            if total_size > MAX_UNCOMPRESSED_BYTES:
                raise ModManagerError("Package archive expands beyond the allowed limit.")
            safe_infos.append((info, source_path))

        loader_prefix = None
        if package_key == BEPINEX_KEY:
            wrapper_candidates = {
                path.parts[0]
                for _, path in safe_infos
                if len(path.parts) > 1 and path.parts[0].lower().startswith("bepinexpack")
            }
            if len(wrapper_candidates) == 1:
                loader_prefix = next(iter(wrapper_candidates))

        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as target_zip:
            for info, source_path in safe_infos:
                if package_key == BEPINEX_KEY:
                    parts = list(source_path.parts)
                    if loader_prefix and parts and parts[0] == loader_prefix:
                        parts = parts[1:]
                    elif len(parts) == 1 and source_path.name.lower() in PACKAGE_METADATA_FILES:
                        continue
                    if not parts:
                        continue
                    target_path = PurePosixPath(*parts)
                    if preserve_config and str(target_path).lower().startswith("bepinex/config/"):
                        continue
                else:
                    if len(source_path.parts) == 1 and source_path.name.lower() in PACKAGE_METADATA_FILES:
                        continue
                    target_path = _package_target_path(source_path, package_key, preserve_config)
                    if target_path is None:
                        continue
                target_name = str(target_path)
                target_key = target_name.lower()
                if len(target_name) > 240 or target_key in seen_targets:
                    raise ModManagerError("Package archive contains conflicting or overlong paths.")
                seen_targets.add(target_key)
                data = source_zip.read(info)
                target_zip.writestr(target_name, data)
                installed_files.append(target_name)
                if target_name.lower().endswith(".dll") and target_name.lower().startswith("bepinex/plugins/"):
                    found_plugin_dll = True

    if package_key == BEPINEX_KEY:
        required = {"winhttp.dll", "doorstop_config.ini"}
        if not required.issubset({item.lower() for item in installed_files}):
            raise ModManagerError("BepInEx package is missing required loader files.")
    elif not found_plugin_dll:
        raise ModManagerError("Package does not contain a BepInEx plugin DLL.")
    if not installed_files:
        raise ModManagerError("Package did not contain installable files.")
    return output.getvalue(), installed_files


def download_package_archive(version):
    url = str(version.get("download_url") or "")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise ModManagerError("Package download URL is not trusted.")
    try:
        response = requests.get(
            url,
            timeout=(5, 60),
            allow_redirects=True,
            headers={"User-Agent": "QuestLog-ModManager/1.0"},
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ModManagerError("Package download failed.") from exc
    final = urlparse(response.url)
    if final.scheme != "https" or final.hostname not in ALLOWED_DOWNLOAD_HOSTS:
        raise ModManagerError("Package download redirected to an untrusted host.")
    if len(response.content) > MAX_ARCHIVE_BYTES:
        raise ModManagerError("Package archive is larger than the allowed limit.")
    return response.content


def stage_artifact(data):
    ARTIFACT_DIR.mkdir(mode=0o750, parents=True, exist_ok=True)
    artifact_id = uuid.uuid4().hex
    filename = f"questlog-mod-{artifact_id}.zip"
    path = ARTIFACT_DIR / filename
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    descriptor = os.open(path, flags, 0o640)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    signature = ARTIFACT_SIGNER.sign(f"{artifact_id}:{filename}")
    return {"id": artifact_id, "filename": filename, "path": path, "signature": signature}


def validate_artifact(artifact_id, filename, signature):
    if not re.fullmatch(r"[a-f0-9]{32}", str(artifact_id or "")):
        raise ModManagerError("Invalid artifact identifier.")
    expected_filename = f"questlog-mod-{artifact_id}.zip"
    if filename != expected_filename:
        raise ModManagerError("Invalid artifact filename.")
    try:
        unsigned = ARTIFACT_SIGNER.unsign(signature, max_age=ARTIFACT_MAX_AGE)
    except Exception as exc:
        raise ModManagerError("Artifact link is invalid or expired.") from exc
    if unsigned != f"{artifact_id}:{filename}":
        raise ModManagerError("Artifact signature does not match.")
    path = ARTIFACT_DIR / filename
    if not path.is_file():
        raise ModManagerError("Artifact is no longer available.")
    return path


def remove_staged_artifact(artifact):
    try:
        artifact["path"].unlink(missing_ok=True)
    except OSError:
        logger.warning("Could not remove staged mod artifact %s", artifact.get("path"))


def list_installed(instance_name):
    with get_engine().connect() as connection:
        rows = connection.execute(text(
            "SELECT * FROM quest_control_mod_packages "
            "WHERE instance_name=:instance AND provider=:provider "
            "ORDER BY is_dependency ASC, namespace ASC, package_name ASC"
        ), {"instance": instance_name, "provider": PROVIDER}).fetchall()
    installed = []
    for row in rows:
        item = dict(row._mapping)
        try:
            item["installed_files"] = json.loads(item.pop("installed_files_json") or "[]")
        except (TypeError, ValueError):
            item["installed_files"] = []
        try:
            item["dependencies"] = json.loads(item.pop("dependencies_json") or "[]")
        except (TypeError, ValueError):
            item["dependencies"] = []
        item["is_dependency"] = bool(item.get("is_dependency"))
        installed.append(item)
    return installed


def _save_installed(instance_name, prepared, user_id):
    now = int(time.time())
    package = prepared["package"]
    version = prepared["version"]
    with get_engine().begin() as connection:
        connection.execute(text(
            "INSERT INTO quest_control_mod_packages "
            "(instance_name, provider, namespace, package_name, version_number, "
            "installed_files_json, dependencies_json, is_dependency, "
            "installed_by_user_id, installed_at, updated_at) "
            "VALUES (:instance, :provider, :namespace, :package_name, :version, "
            ":files, :dependencies, :is_dependency, :user_id, :now, :now) "
            "ON DUPLICATE KEY UPDATE version_number=VALUES(version_number), "
            "installed_files_json=VALUES(installed_files_json), "
            "dependencies_json=VALUES(dependencies_json), "
            "is_dependency=LEAST(is_dependency, VALUES(is_dependency)), "
            "installed_by_user_id=VALUES(installed_by_user_id), updated_at=VALUES(updated_at)"
        ), {
            "instance": instance_name,
            "provider": PROVIDER,
            "namespace": package["namespace"],
            "package_name": package["name"],
            "version": version["version_number"],
            "files": json.dumps(prepared["installed_files"], separators=(",", ":")),
            "dependencies": json.dumps(version["dependencies"], separators=(",", ":")),
            "is_dependency": 1 if prepared["is_dependency"] else 0,
            "user_id": user_id,
            "now": now,
        })


def _delete_installed(instance_name, namespace, package_name):
    with get_engine().begin() as connection:
        connection.execute(text(
            "DELETE FROM quest_control_mod_packages "
            "WHERE instance_name=:instance AND provider=:provider "
            "AND namespace=:namespace AND package_name=:package_name"
        ), {
            "instance": instance_name,
            "provider": PROVIDER,
            "namespace": namespace,
            "package_name": package_name,
        })


def _set_restart_required(instance_name, required):
    with get_engine().begin() as connection:
        connection.execute(text(
            "INSERT INTO quest_control_mod_state "
            "(instance_name, provider, restart_required, updated_at) "
            "VALUES (:instance, :provider, :required, :updated_at) "
            "ON DUPLICATE KEY UPDATE restart_required=VALUES(restart_required), "
            "updated_at=VALUES(updated_at)"
        ), {
            "instance": instance_name,
            "provider": PROVIDER,
            "required": 1 if required else 0,
            "updated_at": int(time.time()),
        })


def _restart_is_required(instance_name):
    with get_engine().connect() as connection:
        row = connection.execute(text(
            "SELECT restart_required FROM quest_control_mod_state "
            "WHERE instance_name=:instance AND provider=:provider LIMIT 1"
        ), {"instance": instance_name, "provider": PROVIDER}).fetchone()
    return bool(row and row[0])


def _operation_start(instance_name, action, namespace, package_name, from_version, to_version, user_id):
    now = int(time.time())
    with get_engine().begin() as connection:
        result = connection.execute(text(
            "INSERT INTO quest_control_mod_operations "
            "(instance_name, provider, action, namespace, package_name, from_version, "
            "to_version, status, requested_by_user_id, created_at) "
            "VALUES (:instance, :provider, :action, :namespace, :package_name, "
            ":from_version, :to_version, 'running', :user_id, :now)"
        ), {
            "instance": instance_name,
            "provider": PROVIDER,
            "action": action,
            "namespace": namespace,
            "package_name": package_name,
            "from_version": from_version,
            "to_version": to_version,
            "user_id": user_id,
            "now": now,
        })
        return int(result.lastrowid)


def _operation_finish(operation_id, status, details):
    with get_engine().begin() as connection:
        connection.execute(text(
            "UPDATE quest_control_mod_operations SET status=:status, "
            "details_json=:details, completed_at=:completed WHERE id=:id"
        ), {
            "status": status,
            "details": json.dumps(details, separators=(",", ":"))[:65000],
            "completed": int(time.time()),
            "id": operation_id,
        })


@contextmanager
def instance_mod_lock(instance_name):
    import fcntl

    safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", instance_name)
    lock_path = Path(tempfile.gettempdir()) / f"questlog-mod-{safe_name}.lock"
    with open(lock_path, "a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ModManagerBusy("Another mod operation is already running for this server.") from exc
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _raw_name(item):
    return str(item.get("filename") or item.get("Filename") or "") if isinstance(item, dict) else ""


def _raw_is_directory(item):
    return bool(item.get("is_directory", item.get("IsDirectory", False))) if isinstance(item, dict) else False


def _amp_path(path, allow_empty=True):
    """Validate a game-root-relative path without ampapi's underscore ban."""
    normalized = str(path or "").replace("\\", "/").strip("/")
    if not normalized:
        if allow_empty:
            return ""
        raise ModManagerError("AMP returned an invalid empty file path.")
    parsed = PurePosixPath(normalized)
    if ".." in parsed.parts or any(not part or ":" in part for part in parsed.parts):
        raise ModManagerError("AMP file operation contains an unsafe path.")
    return str(parsed)


def _require_amp_success(result, action):
    """Convert AMP's raw ActionResult failures into user-safe exceptions."""
    if isinstance(result, Exception):
        raise ModManagerError(f"AMP could not {action}.") from result
    if result is False:
        raise ModManagerError(f"AMP could not {action}.")
    if isinstance(result, dict):
        status = result.get("status", result.get("Status"))
        reason = str(result.get("reason", result.get("Reason")) or "").strip()
    else:
        status = getattr(result, "status", None)
        reason = str(getattr(result, "reason", "") or "").strip()
    if status is False:
        suffix = f" {reason[:200]}" if reason else ""
        raise ModManagerError(f"AMP could not {action}.{suffix}")
    return result


async def _require_amp_action_permission(instance, action):
    permission = AMP_ACTION_PERMISSIONS.get(action)
    if not permission:
        raise ModManagerError("Unsupported AMP server action.")
    node, label = permission
    try:
        allowed = await instance.current_session_has_permission(node)
    except Exception as exc:
        raise ModManagerError(
            f"AMP could not verify the {label} permission."
        ) from exc
    if not allowed:
        raise ModManagerError(
            "Quest Control's AMP service account is missing the "
            f'"{label}" permission ({node}). Grant it in AMP and retry.'
        )


async def _amp_file_call(instance, api, parameters, action):
    """Call FileManagerPlugin directly so legitimate underscores are preserved."""
    await instance._connect()
    result = await instance._call_api(
        api=f"FileManagerPlugin/{api}",
        parameters=parameters,
        format_data=False,
    )
    return _require_amp_success(result, action)


async def _remote_listing(instance, path=""):
    result = await _amp_file_call(
        instance,
        "GetDirectoryListing",
        {"Dir": _amp_path(path)},
        "read the server directory",
    )
    return result if isinstance(result, list) else []


async def _remote_exists(instance, path, directory=None):
    normalized = str(PurePosixPath(path))
    parent, _, name = normalized.rpartition("/")
    for item in await _remote_listing(instance, parent):
        if _raw_name(item) == name and (directory is None or _raw_is_directory(item) == directory):
            return True
    return False


async def _ensure_remote_directory(instance, path):
    current = []
    for part in PurePosixPath(path).parts:
        current.append(part)
        candidate = str(PurePosixPath(*current))
        if not await _remote_exists(instance, candidate, directory=True):
            await _amp_file_call(
                instance,
                "CreateDirectory",
                {"NewPath": _amp_path(candidate, allow_empty=False)},
                "create the mod staging directory",
            )


async def _trash_file_if_present(instance, path):
    if await _remote_exists(instance, path, directory=False):
        await _amp_file_call(
            instance,
            "TrashFile",
            {"Filename": _amp_path(path, allow_empty=False)},
            "move the old mod file to trash",
        )


async def _trash_directory_if_present(instance, path):
    if await _remote_exists(instance, path, directory=True):
        await _amp_file_call(
            instance,
            "TrashDirectory",
            {"DirectoryName": _amp_path(path, allow_empty=False)},
            "move the old mod directory to trash",
        )


async def _prepare_existing_package_for_update(instance, package_key):
    if package_key == BEPINEX_KEY:
        return
    package_dir = f"{package_key[0]}-{package_key[1]}"
    for root in ("plugins", "patchers", "core", "monomod"):
        await _trash_directory_if_present(instance, f"BepInEx/{root}/{package_dir}")


async def _deploy_artifact(instance, prepared):
    await _ensure_remote_directory(instance, "QuestLogMods/staging")
    remote_archive = f"QuestLogMods/staging/{prepared['artifact']['filename']}"
    await _trash_file_if_present(instance, remote_archive)
    await _amp_file_call(
        instance,
        "DownloadFileFromURL",
        {
            "Source": prepared["artifact_url"],
            "TargetDirectory": "QuestLogMods/staging",
        },
        "download the prepared mod package",
    )
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if await _remote_exists(instance, remote_archive, directory=False):
            break
        await asyncio.sleep(1)
    else:
        raise ModManagerError("AMP did not finish downloading the prepared package.")
    previous_installed = prepared.get("previous_installed")
    if previous_installed:
        # Remove every tracked file from the old package before extracting the
        # replacement. _remove_remote_package deliberately preserves config.
        await _remove_remote_package(instance, previous_installed)
    else:
        await _prepare_existing_package_for_update(
            instance,
            (prepared["package"]["namespace"], prepared["package"]["name"]),
        )
    await _amp_file_call(
        instance,
        "ExtractArchive",
        {"ArchivePath": _amp_path(remote_archive, allow_empty=False), "DestinationPath": ""},
        "extract the prepared mod package",
    )
    await _trash_file_if_present(instance, remote_archive)


async def _remove_remote_package(instance, installed):
    package_key = (installed["namespace"], installed["package_name"])
    if package_key != BEPINEX_KEY:
        package_dir = f"{package_key[0]}-{package_key[1]}"
        for root in ("plugins", "patchers", "core", "monomod"):
            await _trash_directory_if_present(instance, f"BepInEx/{root}/{package_dir}")
    for path in installed.get("installed_files", []):
        # Generated/user-edited mod configuration survives remove and reinstall.
        if str(path).lower().startswith("bepinex/config/"):
            continue
        await _trash_file_if_present(instance, path)


async def _connect_amp_instance(instance_name):
    from ampapi.bridge import Bridge
    from ampapi.controller import AMPControllerInstance
    from ampapi.dataclass import APIParams

    Bridge(api_params=APIParams(
        url=os.getenv("AMP_URL"),
        user=os.getenv("AMP_USER"),
        password=os.getenv("AMP_PASSWORD"),
    ))
    controller = AMPControllerInstance()
    await controller.get_instances()
    instance = next(
        (item for item in controller.instances if item.instance_name == instance_name),
        None,
    )
    if instance is None:
        raise ModManagerError(f'AMP instance "{instance_name}" was not found.')
    return instance


async def _run_amp_mutation(instance_name, prepared=None, remove_item=None):
    instance = await _connect_amp_instance(instance_name)
    initial_state = getattr(instance.app_state, "name", str(instance.app_state))
    was_running = initial_state in {
        "pre_start", "configuring", "starting", "ready", "restarting",
    }
    if remove_item is not None:
        await _remove_remote_package(instance, remove_item)
    else:
        for item in prepared or []:
            await _deploy_artifact(instance, item)
    return {
        "server_restarted": False,
        "restart_required": was_running,
        "initial_state": initial_state,
    }


async def _restart_amp_after_mod_changes(instance_name):
    instance = await _connect_amp_instance(instance_name)
    initial_state = getattr(instance.app_state, "name", str(instance.app_state))
    is_running = initial_state in {
        "pre_start", "configuring", "starting", "ready", "restarting",
    }
    bridge_update_pending = await _remote_exists(
        instance, QUESTLOG_QL_STAGED_PATH, directory=False
    )
    bridge_updated = False
    if bridge_update_pending:
        if is_running:
            await _require_amp_action_permission(instance, "stop")
            await _require_amp_action_permission(instance, "start")
            result = await instance.stop_application()
            _require_amp_success(result, "stop the server for the pending ql bridge update")
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                await asyncio.sleep(1)
                instance = await _connect_amp_instance(instance_name)
                state = getattr(instance.app_state, "name", str(instance.app_state))
                if state not in {
                    "pre_start", "configuring", "starting", "ready", "restarting", "stopping",
                }:
                    break
            else:
                raise ModManagerError(
                    "AMP did not stop the server in time for the pending ql bridge update."
                )
        try:
            await _activate_pending_questlog_ql(instance)
            bridge_updated = True
        finally:
            if is_running:
                result = await instance.start_application(format_data=False)
                _require_amp_success(result, "start the server after the ql bridge update")
    elif is_running:
        await _require_amp_action_permission(instance, "restart")
        result = await instance.restart_application(format_data=False)
        _require_amp_success(result, "restart the server")
    return {
        "server_restarted": is_running,
        "server_was_stopped": not is_running,
        "bridge_updated": bridge_updated,
        "restart_required": False,
        "initial_state": initial_state,
    }


async def _activate_pending_questlog_ql(instance):
    """Activate a checksum-pinned internal bridge only while V Rising is stopped."""
    from .quest_control_bloodyboss import _read_remote_file, _write_remote_file

    staged = await _read_remote_file(instance, QUESTLOG_QL_STAGED_PATH, missing=b"")
    if hashlib.sha256(staged).hexdigest() != QUESTLOG_QL_SHA256:
        raise ModManagerError("The staged ql bridge failed checksum verification.")

    previous = await _read_remote_file(instance, QUESTLOG_QL_TARGET_PATH, missing=b"")
    await _ensure_remote_directory(instance, "QuestLogMods/backups/ql")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    backup = f"QuestLogMods/backups/ql/ql-before-0.3.1-{stamp}.dll"
    if previous:
        await _write_remote_file(instance, backup, previous)
        if await _read_remote_file(instance, backup, missing=b"") != previous:
            raise ModManagerError("The ql bridge backup could not be verified.")

    temporary = f"BepInEx/plugins/QuestLog-ql/.ql-{uuid.uuid4().hex}.tmp"
    await _write_remote_file(instance, temporary, staged)
    if hashlib.sha256(await _read_remote_file(instance, temporary, missing=b"")).hexdigest() != QUESTLOG_QL_SHA256:
        raise ModManagerError("The ql bridge temporary upload could not be verified.")
    try:
        await _trash_file_if_present(instance, QUESTLOG_QL_TARGET_PATH)
        await _amp_file_call(
            instance,
            "RenameFile",
            {"Filename": temporary, "NewFilename": "ql.dll"},
            "activate ql 0.3.1",
        )
        active = await _read_remote_file(instance, QUESTLOG_QL_TARGET_PATH, missing=b"")
        if hashlib.sha256(active).hexdigest() != QUESTLOG_QL_SHA256:
            raise ModManagerError("The activated ql bridge could not be verified.")
    except Exception:
        if previous:
            await _write_remote_file(instance, QUESTLOG_QL_TARGET_PATH, previous)
        raise
    await _trash_file_if_present(instance, QUESTLOG_QL_STAGED_PATH)


async def _run_amp_server_action(instance_name, action):
    """Perform a lifecycle action after checking the AMP service account."""
    if action not in AMP_ACTION_PERMISSIONS:
        raise ModManagerError("Unsupported AMP server action.")
    instance = await _connect_amp_instance(instance_name)
    await _require_amp_action_permission(instance, action)
    initial_state = getattr(instance.app_state, "name", str(instance.app_state))
    if action == "start":
        result = await instance.start_application(format_data=False)
    elif action == "stop":
        result = await instance.stop_application()
    else:
        result = await instance.restart_application(format_data=False)
    _require_amp_success(result, f"{action} the server")
    return {"action": action, "instance": instance_name, "initial_state": initial_state}


def perform_server_action(instance_name, action):
    try:
        return asyncio.run(asyncio.wait_for(
            _run_amp_server_action(instance_name, action), timeout=90
        ))
    except ModManagerError:
        raise
    except Exception as exc:
        logger.exception("Quest Control AMP server action failed")
        raise ModManagerError(f"AMP could not {action} the server.") from exc


def _installed_map(instance_name):
    rows = list_installed(instance_name)
    return {(item["namespace"], item["package_name"]): item for item in rows}


def _validate_installed_dependency_change(installed, package_key, new_version, ignored_keys=None):
    full_dependency_prefix = f"{package_key[0]}-{package_key[1]}-"
    ignored_keys = set(ignored_keys or ())
    for item in installed.values():
        item_key = (item["namespace"], item["package_name"])
        if item_key == package_key or item_key in ignored_keys:
            continue
        for dependency in item.get("dependencies", []):
            if not dependency.startswith(full_dependency_prefix):
                continue
            required_version = dependency[len(full_dependency_prefix):]
            if (
                VERSION_RE.fullmatch(required_version)
                and _version_key(new_version) < _version_key(required_version)
            ):
                raise ModManagerError(
                    f"{item['namespace']}-{item['package_name']} requires "
                    f"{package_key[0]}-{package_key[1]} {required_version} or newer; "
                    f"it prevents changing it to {new_version}."
                )


def _installed_update_blockers(installed, catalog_index, package_key, new_version):
    """Return installed packages whose minimum dependency blocks a version."""
    blockers = []
    for item_key, item in installed.items():
        if item_key == package_key:
            continue
        for dependency in item.get("dependencies", []):
            try:
                dependency_key, required_version = _parse_dependency(
                    dependency, catalog_index
                )
            except ModManagerError:
                continue
            if (
                dependency_key == package_key
                and _version_key(new_version) < _version_key(required_version)
            ):
                blockers.append(f"{item['namespace']}-{item['package_name']}")
                break
    return sorted(set(blockers), key=str.lower)


def perform_install_or_update(instance_name, namespace, package_name, user_id, artifact_url_builder):
    _validate_identifier(namespace, package_name)
    if (namespace, package_name) == BEPINEX_KEY:
        raise ModManagerError(AMP_MANAGED_BEPINEX_MESSAGE)
    catalog = fetch_catalog()
    plan = resolve_install_plan(catalog, namespace, package_name)
    installed = _installed_map(instance_name)
    target_key = (namespace, package_name)
    target_current = installed.get(target_key)
    action = "update" if target_current else "install"
    target_version = plan[-1]["version"]["version_number"]
    if target_current and target_current["version_number"] == target_version:
        raise ModManagerError("This package is already up to date.")

    plan_keys = {
        (item["package"]["namespace"], item["package"]["name"])
        for item in plan
    }
    for item in plan:
        key = (item["package"]["namespace"], item["package"]["name"])
        if key == BEPINEX_KEY:
            continue
        _validate_installed_dependency_change(
            installed,
            key,
            item["version"]["version_number"],
            ignored_keys=plan_keys,
        )

    operation_id = _operation_start(
        instance_name, action, namespace, package_name,
        target_current["version_number"] if target_current else None,
        target_version, user_id,
    )
    artifacts = []
    prepared = []
    try:
        for item in plan:
            key = (item["package"]["namespace"], item["package"]["name"])
            # AMP owns the loader and its version. It satisfies the runtime
            # dependency but must never be deployed from Thunderstore here.
            if key == BEPINEX_KEY:
                continue
            current = installed.get(key)
            if current:
                current_version = current["version_number"]
                if current_version == item["version"]["version_number"]:
                    continue
                if (
                    item.get("is_dependency")
                    and _version_key(current_version)
                    >= _version_key(item["minimum_version"])
                ):
                    continue
            archive = download_package_archive(item["version"])
            deployment_zip, installed_files = build_deployment_archive(
                item["package"],
                item["version"],
                archive,
                preserve_config=bool(current),
            )
            artifact = stage_artifact(deployment_zip)
            artifacts.append(artifact)
            prepared_item = dict(item)
            prepared_item["installed_files"] = installed_files
            prepared_item["artifact"] = artifact
            prepared_item["artifact_url"] = artifact_url_builder(artifact)
            prepared_item["previous_installed"] = dict(current) if current else None
            prepared.append(prepared_item)

        if not prepared:
            raise ModManagerError("All resolved packages are already installed.")
        amp_result = asyncio.run(asyncio.wait_for(
            _run_amp_mutation(instance_name, prepared=prepared), timeout=240
        ))
        for item in prepared:
            _save_installed(instance_name, item, user_id)
        _set_restart_required(instance_name, amp_result["restart_required"])
        details = {
            **amp_result,
            "installed": [
                f"{item['package']['full_name']}-{item['version']['version_number']}"
                for item in prepared
            ],
        }
        _operation_finish(operation_id, "succeeded", details)
        return {"action": action, "version": target_version, **details}
    except Exception as exc:
        _operation_finish(operation_id, "failed", {"error": str(exc)[:500]})
        if isinstance(exc, ModManagerError):
            raise
        logger.exception("Quest Control mod deployment failed")
        raise ModManagerError("The AMP mod deployment failed.") from exc
    finally:
        for artifact in artifacts:
            remove_staged_artifact(artifact)


def perform_remove(instance_name, namespace, package_name, user_id):
    _validate_identifier(namespace, package_name)
    if (namespace, package_name) == BEPINEX_KEY:
        raise ModManagerError(AMP_MANAGED_BEPINEX_MESSAGE)
    installed = _installed_map(instance_name)
    key = (namespace, package_name)
    item = installed.get(key)
    if not item:
        raise ModManagerError("This package is not installed.")
    dependency_prefix = f"{namespace}-{package_name}-"
    dependents = [
        f"{other['namespace']}-{other['package_name']}"
        for other_key, other in installed.items()
        if other_key != key and any(
            dependency.startswith(dependency_prefix)
            for dependency in other.get("dependencies", [])
        )
    ]
    if dependents:
        raise ModManagerError(
            "This package is required by: " + ", ".join(sorted(dependents))
        )
    operation_id = _operation_start(
        instance_name, "remove", namespace, package_name,
        item["version_number"], None, user_id,
    )
    try:
        amp_result = asyncio.run(asyncio.wait_for(
            _run_amp_mutation(instance_name, remove_item=item), timeout=180
        ))
        _delete_installed(instance_name, namespace, package_name)
        _set_restart_required(instance_name, amp_result["restart_required"])
        details = {**amp_result, "removed": f"{namespace}-{package_name}"}
        _operation_finish(operation_id, "succeeded", details)
        return {"action": "remove", **details}
    except Exception as exc:
        _operation_finish(operation_id, "failed", {"error": str(exc)[:500]})
        if isinstance(exc, ModManagerError):
            raise
        logger.exception("Quest Control mod removal failed")
        raise ModManagerError("The AMP mod removal failed.") from exc


def perform_restart(instance_name, user_id):
    operation_id = _operation_start(
        instance_name, "restart", "", "", None, None, user_id,
    )
    try:
        result = asyncio.run(asyncio.wait_for(
            _restart_amp_after_mod_changes(instance_name), timeout=90
        ))
        _set_restart_required(instance_name, False)
        _operation_finish(operation_id, "succeeded", result)
        return {"action": "restart", **result}
    except Exception as exc:
        _operation_finish(operation_id, "failed", {"error": str(exc)[:500]})
        if isinstance(exc, ModManagerError):
            raise
        logger.exception("Quest Control mod restart failed")
        raise ModManagerError("The AMP server restart failed.") from exc


def catalog_page(instance_name, search="", page=1, page_size=24):
    catalog = fetch_catalog()
    catalog_index = package_index(catalog)
    installed = _installed_map(instance_name)
    search_value = str(search or "").strip().lower()
    items = []
    for package in catalog:
        key = (package["namespace"], package["name"])
        latest = package["latest"]
        haystack = " ".join((
            package["namespace"], package["name"], latest["description"],
            " ".join(package["categories"]),
        )).lower()
        if search_value and search_value not in haystack:
            continue
        current = installed.get(key)
        managed_by_amp = key == BEPINEX_KEY
        newer_version_exists = bool(
            not managed_by_amp
            and current
            and _version_key(latest["version_number"])
            > _version_key(current["version_number"])
        )
        update_blocked_by = (
            _installed_update_blockers(
                installed, catalog_index, key, latest["version_number"]
            )
            if newer_version_exists else []
        )
        items.append({
            "namespace": package["namespace"],
            "name": package["name"],
            "full_name": package["full_name"],
            "description": _display_description(package, latest),
            "icon": latest["icon"],
            "package_url": (
                f"https://thunderstore.io/c/v-rising/p/"
                f"{package['namespace']}/{package['name']}/"
            ),
            "categories": package["categories"],
            "is_pinned": package["is_pinned"],
            "is_deprecated": package["is_deprecated"],
            "is_nsfw": package["is_nsfw"],
            "server_compatible": "Server" in package["categories"] or key == BEPINEX_KEY,
            "rating_score": package["rating_score"],
            "downloads": latest["downloads"],
            "latest_version": latest["version_number"],
            "installed_version": current["version_number"] if current else None,
            "is_dependency": bool(current and current["is_dependency"]),
            "managed_by_amp": managed_by_amp,
            "newer_version_exists": newer_version_exists,
            "update_available": newer_version_exists and not update_blocked_by,
            "update_blocked_by": update_blocked_by,
            "dependencies": latest["dependencies"],
        })
    items.sort(key=lambda item: (
        not bool(item["installed_version"] or item["managed_by_amp"]),
        not item["is_pinned"],
        -item["downloads"],
        item["name"].lower(),
    ))
    total = len(items)
    page = max(1, int(page or 1))
    page_size = max(1, min(48, int(page_size or 24)))
    start = (page - 1) * page_size
    page_items = items[start:start + page_size]
    for item in page_items:
        item["install_blocked_reason"] = None
        if (
            item["installed_version"]
            or item["managed_by_amp"]
            or not item["server_compatible"]
        ):
            continue
        try:
            resolve_install_plan(catalog, item["namespace"], item["name"])
        except ModManagerError as exc:
            item["install_blocked_reason"] = str(exc)
    return {
        "provider": PROVIDER,
        "community": COMMUNITY,
        "restart_required": _restart_is_required(instance_name),
        "items": page_items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "pages": max(1, (total + page_size - 1) // page_size),
    }

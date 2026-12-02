"""Allowlist-oriented ScarletRCON transport for Quest Control.

AMP owns ScarletRCON's single connection, so live ``ql.*`` commands travel
exclusively through AMP's Console API. Only the bridge's explicit command
allowlist can reach that transport.
"""

from __future__ import annotations

import json
import os
import asyncio
import re


QL_COMMAND_RE = re.compile(
    r'\A(?:ql\.status|ql\.bb\.(?:list|reload|random)|'
    r'ql\.bb\.near-schedule\.(?:status|disable)|'
    r'ql\.bb\.near-schedule\.set-random [0-9]{1,4} '
    r'[0-9]{1,3}(?:\.[0-9]{1,3})? [0-9]{1,3}(?:\.[0-9]{1,3})?|'
    r'ql\.bb\.near-schedule\.set-selected "[^"\\\r\n]{1,64}" [0-9]{1,4} '
    r'[0-9]{1,3}(?:\.[0-9]{1,3})? [0-9]{1,3}(?:\.[0-9]{1,3})?|'
    r'ql\.bb\.spawn-near-player "[^"\\\r\n]{1,64}" '
    r'[0-9]{1,3}(?:\.[0-9]{1,3})? [0-9]{1,3}(?:\.[0-9]{1,3})?|'
    r'ql\.bb\.(?:status|spawn|despawn|pause|resume) "[^"\\\r\n]{1,64}"|'
    r'ql\.loc\.(?:scan|status|list)|ql\.loc\.validate [a-zA-Z0-9-]{8,32})\Z'
)


class RconError(RuntimeError):
    """A safe RCON failure suitable for the Quest Control UI."""

    def __init__(self, public_message):
        super().__init__(public_message)
        self.public_message = public_message


def vrising_rcon_configured():
    return bool(
        str(os.getenv("AMP_URL") or "").strip()
        and str(os.getenv("AMP_USER") or "").strip()
        and os.getenv("AMP_PASSWORD")
    )


def _console_contents(updates):
    entries = getattr(updates, "console_entries", None)
    if entries is None and isinstance(updates, dict):
        entries = updates.get("console_entries") or updates.get("ConsoleEntries")
    for entry in entries or []:
        if isinstance(entry, dict):
            value = entry.get("contents", entry.get("Contents", ""))
        else:
            value = getattr(entry, "contents", getattr(entry, "Contents", ""))
        if value:
            yield str(value).strip()


def _parse_ql_console_response(lines):
    for line in reversed(list(lines)):
        start = line.find("{")
        end = line.rfind("}")
        if start >= 0 and end > start:
            try:
                parsed = json.loads(line[start:end + 1])
            except (TypeError, ValueError):
                continue
            if isinstance(parsed, dict) and "ok" in parsed:
                return parsed
        if "unknown command" in line.lower() and "ql." in line.lower():
            raise RconError("The ql bridge is not loaded yet. Restart the server once, then retry.")
    raise RconError("AMP did not return a readable ql response.")


async def _execute_ql_via_amp(instance_name, command):
    # Imported lazily to keep the transport independent from the mod service.
    from .quest_control_mods import _connect_amp_instance

    instance = await _connect_amp_instance(instance_name)
    try:
        await instance.get_updates()  # discard buffered console lines
    except Exception:
        pass
    try:
        await instance.send_console_message(command)
    except Exception as exc:
        raise RconError(
            "AMP could not send the ql command. Verify the SiteOps role has Console permission."
        ) from exc

    lines = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + (25.0 if command == "ql.loc.scan" else 8.0)
    while loop.time() < deadline:
        await asyncio.sleep(0.35)
        try:
            updates = await instance.get_updates()
        except Exception as exc:
            raise RconError("AMP could not read the ScarletRCON response.") from exc
        lines.extend(_console_contents(updates))
        try:
            return _parse_ql_console_response(lines)
        except RconError as exc:
            if "did not return" not in str(exc):
                raise
    return _parse_ql_console_response(lines)


def execute_ql(instance_name, command):
    command = str(command or "").strip()
    if not QL_COMMAND_RE.fullmatch(command):
        raise RconError("The ql bridge command is not allowed.")
    try:
        parsed = asyncio.run(asyncio.wait_for(
            _execute_ql_via_amp(str(instance_name or "").strip(), command),
            timeout=35 if command == "ql.loc.scan" else 15,
        ))
    except RconError:
        raise
    except asyncio.TimeoutError as exc:
        raise RconError("AMP timed out waiting for the ql response.") from exc
    except Exception as exc:
        raise RconError("Quest Control could not reach the AMP console.") from exc
    if not parsed.get("ok"):
        raise RconError("The ql command failed.")
    return parsed

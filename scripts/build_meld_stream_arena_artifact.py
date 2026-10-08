#!/usr/bin/env python3
"""Build the paste-ready Meld overlay from the preserved visual artifact."""

from pathlib import Path
import sys


SOURCE_MARKER = "    // --- PERSISTENT PLAYER DATABASE (LocalStorage) ---"
CLOSING_SCRIPT = "  </script>"
SESSION_ID = "033aa14cff3dd850d44c0566f93644a6"
ADAPTER_VERSION = "287d9d85"


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: build_meld_stream_arena_artifact.py SOURCE OUTPUT")
    source = Path(sys.argv[1])
    output = Path(sys.argv[2])
    document = source.read_text(encoding="utf-8")
    start = document.find(SOURCE_MARKER)
    end = document.rfind(CLOSING_SCRIPT)
    if start < 0 or end <= start:
        raise SystemExit("expected overlay controller markers were not found")

    bridge = f'''    // --- QUESTLOG AUTHORITATIVE STREAM ARENA ---
    // No secret is embedded in Meld. Twitch independently signs the same chat
    // event; QuestLog calculates damage, encounter state, and Hero Points.
    window.QUESTLOG_ARENA_CONFIG = {{
      apiBase: "https://questlog.casual-heroes.com",
      sessionId: "{SESSION_ID}",
      mode: "souls",
      pollMs: 900
    }};
'''
    adapter = (
        '  <script src="https://questlog.casual-heroes.com/static/'
        f'questlog_web/meld_stream_arena_v1.js?v={ADAPTER_VERSION}"></script>\n'
    )
    document = document[:start] + bridge + document[end:end + len(CLOSING_SCRIPT)] + "\n" + adapter + document[end + len(CLOSING_SCRIPT):]
    document = document.replace(
        '<span class="cmd-chip">!scavenge</span>',
        '<span class="cmd-chip">!cast</span>',
    )
    document = document.replace(
        '<span id="runeRewardText">+120 Hero Points</span>',
        '<span id="runeRewardText">TESTING • 0 HP</span>',
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(document, encoding="utf-8")
    print(f"Wrote {output} ({len(document.encode('utf-8'))} bytes)")


if __name__ == "__main__":
    main()

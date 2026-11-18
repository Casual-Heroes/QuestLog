#!/usr/bin/env python3
"""Build only a new local versioned FFXIV reference index; never activate it."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from questlog_ffxiv_world.index import build, WorldError


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--expected-sha256',required=True)
    parser.add_argument('--release',required=True)
    parser.add_argument('--game-version',required=True)
    parser.add_argument('--language',required=True)
    args = parser.parse_args()
    try:
        result = build(args.source,args.output,expected_sha256=args.expected_sha256,
            release=args.release,game_version=args.game_version,language=args.language)
    except Exception as error:
        print(json.dumps({'status':'index_not_activated','reason':str(error) if type(error) is WorldError else 'index_build_failed',
                          'services_changed':False,'private_records_changed':False}))
        raise SystemExit(1)
    print(json.dumps(result,indent=2))

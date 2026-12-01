"""Export current public FFXIV source only; no build, install or worker changes."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import sys

from prepare_current_product_packages import sha


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan-sha256',required=True)
    args=parser.parse_args()
    if sys.platform!='win32' or os.environ.get('USERNAME','').lower()!='tom' or ctypes.windll.shell32.IsUserAnAdmin():
        raise RuntimeError('normal_tom_windows_terminal_required')
    home=Path(__file__).resolve().parent;plan_path=home/'ffxiv-source-plan03.json'
    if sha(plan_path)!=args.plan_sha256:raise RuntimeError('exact_ffxiv_source_plan_required')
    plan=json.loads(plan_path.read_text())
    for name,pin in plan['files'].items():
        path=home/name
        if path.is_symlink() or not path.is_file() or sha(path)!=pin:raise RuntimeError('ffxiv_source_export_code_changed')
    sys.path.insert(0,str(home/'operator-runtime'))
    from collect_ffxiv_public_source import export
    print('Exporting public FFXIV source only; environments and generated outputs excluded. No build or installation.',flush=True)
    print(json.dumps(export(plan['ffxiv_source'],home)))


if __name__=='__main__':main()

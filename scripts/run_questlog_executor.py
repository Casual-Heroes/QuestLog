#!/usr/bin/env python3
"""Direct native entrypoint; staging/building this file starts nothing."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='operator-step':
        sys.argv.pop(1)
        from questlog_executor.operator_terminal import main
    elif len(sys.argv)>1 and sys.argv[1]=='prepare':
        sys.argv.pop(1)
        from questlog_executor.prepare import main
    elif len(sys.argv)>1 and sys.argv[1]=='install-launcher':
        sys.argv.pop(1)
        from questlog_executor.install_launcher import main
    elif len(sys.argv)>1 and sys.argv[1]=='file-recipes':
        sys.argv.pop(1)
        from questlog_executor.recipe_builder import main
    elif len(sys.argv)>1 and sys.argv[1]=='upgrade-config':
        sys.argv.pop(1)
        from questlog_executor.upgrade_config import main
    else:
        from questlog_executor.__main__ import main
    try:main()
    except Exception as error:
        import json
        from questlog_executor.state import Halt
        reason=str(error) if isinstance(error,Halt) and len(str(error))<200 else type(error).__name__
        print(json.dumps({'state':'blocked','reason':reason,'unknown_execution_requires_reconciliation':True}),flush=True)
        raise SystemExit(1)

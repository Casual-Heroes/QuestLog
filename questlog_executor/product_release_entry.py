"""Fixed recipe entry point; artifact contents never become executable commands."""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from questlog_executor.product_release import execute

def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=('install','verify','rollback','verify-rollback'))
    p.add_argument('--artifact',type=Path,required=True);p.add_argument('--product',required=True)
    p.add_argument('--target',type=Path,required=True);p.add_argument('--storage',type=Path,required=True)
    a=p.parse_args();print(json.dumps(execute(a.action,a.artifact,a.product,a.target,a.storage)))

if __name__=='__main__':
    try:main()
    except Exception as error:
        from questlog_executor.state import Halt
        reason=str(error) if isinstance(error,Halt) else type(error).__name__
        print(json.dumps({'status':'failed','reason':reason}));raise SystemExit(1)

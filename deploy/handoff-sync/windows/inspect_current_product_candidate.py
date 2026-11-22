"""Read-only candidate/baseline check, with no installation entry point."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).parent/'operator-runtime'))
from questlog_executor.product_release import describe,inventory,tree_pin


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifact',type=Path,required=True)
    parser.add_argument('--target',type=Path,required=True)
    parser.add_argument('--product',choices=('desktop','ffxiv','wow-forever'),required=True)
    args=parser.parse_args()
    manifest,_=describe(args.artifact,args.product)
    actual=inventory(args.target)
    desired={v['path']:v['sha256'] for v in manifest['files']}
    if actual!=desired or tree_pin(actual)!=manifest['expected_tree_sha256']:
        raise RuntimeError('exact_current_candidate_and_baseline_required')
    print(json.dumps({'native_candidate_and_baseline_read_verified':True,
        'product':args.product,'files':len(actual),'installed':False,'files_changed':False}))


if __name__=='__main__':main()

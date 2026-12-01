"""Read-only candidate/baseline check, with no installation entry point."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0,str(Path(__file__).parent/'operator-runtime'))
from questlog_executor.product_release import describe,inventory,tree_pin
from questlog_executor.state import Halt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--artifact',type=Path,required=True)
    parser.add_argument('--target',type=Path,required=True)
    parser.add_argument('--product',choices=('desktop','ffxiv','wow-forever'),required=True)
    args=parser.parse_args()
    phase='read_candidate_manifest'
    try:
        manifest,_=describe(args.artifact,args.product)
        phase='verify_complete_candidate_payload'
        with zipfile.ZipFile(args.artifact) as archive:
            for item in manifest['files']:
                with archive.open('files/'+item['path']) as stream:
                    digest=hashlib.file_digest(stream,'sha256').hexdigest()
                if digest!=item['sha256']:raise RuntimeError('candidate_payload_changed')
        phase='read_installed_program_files'
        if manifest['expected_tree_sha256'] is None:
            from questlog_executor.product_release import directory
            directory(args.target,exists=False)
            if args.target.exists():raise RuntimeError('fresh_install_target_must_be_absent')
            actual=None
        else:actual=inventory(args.target)
        phase='compare_candidate_and_installed_tree'
        desired={v['path']:v['sha256'] for v in manifest['files']}
        if actual is not None and (actual!=desired or tree_pin(actual)!=manifest['expected_tree_sha256']):
            raise RuntimeError('exact_current_candidate_and_baseline_required')
    except Exception as error:
        value={'status':'blocked','probe_step':phase,'exception_type':type(error).__name__}
        if isinstance(error,(Halt,RuntimeError)):value['reason']=str(error)
        if isinstance(error,OSError):value['errno']=error.errno
        print(json.dumps(value));raise SystemExit(1)
    print(json.dumps({'native_candidate_and_baseline_read_verified':True,
        'product':args.product,'files':len(desired),'baseline_absent':actual is None,'installed':False,'files_changed':False}))


if __name__=='__main__':main()

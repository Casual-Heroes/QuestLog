"""Wrap a complete public program folder as immutable installer data."""
import argparse,hashlib,json,os,re,zipfile
from pathlib import Path
from .product_release import directory,inventory,tree_pin,SCHEMA
from .state import Halt,file_sha,canonical,regular

def build(source,installed,product,version,output):
    source=directory(source);installed=directory(installed,exists=False);output=Path(output)
    if output.exists() or output.is_symlink():raise Halt('existing_product_package_preserved')
    before=tree_pin(inventory(installed)) if installed.exists() else None
    files=inventory(source)
    # Scan in bounded chunks before creating any archive. Never leave a refused
    # package containing a key/token behind after a failed publication check.
    pattern=re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|sk_live_[A-Za-z0-9]{16,}')
    for name in files:
        carry=b''
        with regular(source/name).open('rb') as f:
            while chunk:=f.read(1048576):
                data=carry+chunk
                if pattern.search(data):raise Halt('product_package_secret_scan_failed')
                carry=data[-256:]
    manifest={'schema':SCHEMA,'product':product,'version':version,'expected_tree_sha256':before,
        'files':[{'path':n,'sha256':pin,'mode':0o755 if os.name!='nt' and (source/n).stat().st_mode&0o111 else 0o644}
            for n,pin in sorted(files.items())]}
    # No build hook or received executable is run. The caller supplies a complete
    # tested release; wrapping these bytes does not certify release acceptance.
    with zipfile.ZipFile(output,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        z.writestr('PRODUCT.json',canonical(manifest))
        for entry in manifest['files']:
            path=regular(source/entry['path'])
            if file_sha(path)!=entry['sha256']:raise Halt('product_changed_during_packaging')
            z.write(path,'files/'+entry['path'])
    from .product_release import describe
    describe(output,product)
    with zipfile.ZipFile(output) as z:
        for entry in manifest['files']:
            h=hashlib.sha256()
            with z.open('files/'+entry['path']) as f:
                while block:=f.read(1048576):h.update(block)
            if h.hexdigest()!=entry['sha256']:raise Halt('product_changed_during_packaging')
    return {'schema':'questlog.product-package.prepared.v1','product':product,'version':version,
        'artifact':str(output),'artifact_sha256':file_sha(output),'expected_tree_sha256':before,
        'files':len(files),'installed':False,'release_acceptance_inferred':False}

def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--installed',type=Path,required=True)
    p.add_argument('--product',required=True);p.add_argument('--version',required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();print(json.dumps(build(a.source,a.installed,a.product,a.version,a.output)))

if __name__=='__main__':main()

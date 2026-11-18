"""Produce literal file-only deployment recipes, not shell or service authority."""
import argparse,json,sys
from pathlib import Path
from .state import canonical,file_sha,regular,Halt,digest

def build(target,python):
    target=Path(target);runtime=Path(__file__).resolve().parents[1]
    if not target.is_absolute() or not target.is_dir():raise Halt('existing_literal_target_required')
    python=regular(Path(python).resolve());entry=regular(runtime/'questlog_executor/file_deploy_entry.py')
    def step(action):return {'argv':[str(python),'-I','-B',str(entry),action,'--artifact','{artifact}','--target',str(target)],
        'cwd':str(target),'pins':{str(python):file_sha(python),str(entry):file_sha(entry)},
        'read_roots':[str(runtime)],'timeout_seconds':120}
    return {'recipes':{name:{'action':action,'write_roots':[str(target)],'steps':[step(action)],
        'public_deployment':{'target':str(target),'changes':'Replace only hash-listed files; preserve prior bytes.',
            'restart':'No service or application restart included.','rollback':'Separate approved file rollback, preserving displaced files.'}}
        for name,action in (('verified-file-install','install'),('verified-file-rollback','rollback'))},
        'checks':{'installed_file_bytes':{'steps':[step('verify')]},'rolled_back_file_bytes':{'steps':[step('verify-rollback')]}},
        'required_checks':{'install':['installed_file_bytes'],'rollback':['rolled_back_file_bytes']}}

def main():
    p=argparse.ArgumentParser();p.add_argument('--target',required=True);p.add_argument('--python',default=sys.executable)
    p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    if a.output.exists():raise Halt('new_recipe_output_required')
    value=build(a.target,a.python);a.output.write_bytes(canonical(value))
    print(json.dumps({'status':'file_recipes_prepared_not_registered','output':str(a.output),'sha256':file_sha(a.output),
        'recipe_sha256':{name:digest(recipe) for name,recipe in value['recipes'].items()},'services_changed':False}))

if __name__=='__main__':main()

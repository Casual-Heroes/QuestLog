"""Closed public installer output, never arbitrary command logs or authority."""
import json,re
from .state import Halt

FIELDS={'status','task_id','product','version','archive_sha256','files','restart_performed',
    'previous_program_preserved','displaced_files_preserved','replayed_without_install','replayed_without_writes'}
BOOLEANS={'restart_performed','previous_program_preserved','displaced_files_preserved','replayed_without_install','replayed_without_writes'}

def parse(raw,task):
    if not isinstance(raw,str) or len(raw.encode())>4096:raise Halt('bounded_public_installation_result_required')
    def unique(items):
        out={}
        for key,value in items:
            if key in out:raise Halt('duplicate_public_installation_result_field')
            out[key]=value
        return out
    value=json.loads(raw,object_pairs_hook=unique)
    if not isinstance(value,dict) or not set(value)<=FIELDS or not {'status','restart_performed'}<=set(value):raise Halt('closed_public_installation_result_required')
    if value['status'] not in ('installed_product_verified','installed_bytes_verified','product_rolled_back','product_rollback_verified'):
        raise Halt('known_public_installation_status_required')
    for key,item in value.items():
        if key in BOOLEANS:
            if type(item) is not bool:raise Halt('typed_public_installation_result_required')
        elif key=='files':
            if type(item) is not int or not 0<=item<=30000:raise Halt('bounded_public_installation_file_count_required')
        elif not isinstance(item,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,150}',item):raise Halt('public_installation_result_code_required')
    if value['restart_performed'] is not False:raise Halt('owner_only_production_restart_preserved')
    if 'task_id' in value and value['task_id']!=task['id']:raise Halt('foreign_public_installation_task')
    if 'archive_sha256' in value and value['archive_sha256']!=task['artifact_sha256']:raise Halt('foreign_public_installation_artifact')
    return value

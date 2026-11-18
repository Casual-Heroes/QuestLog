#!/usr/bin/env python3
"""Read-only origin transport/logging verification. No registration or restarts."""
import json
import os
from pathlib import Path
import pwd
import stat
import sys

ROOT=Path('/srv/ch-webserver')
sys.path.insert(0,str(ROOT))


def verify():
    if os.geteuid()!=0:raise RuntimeError('root_operator_required')
    from scripts.security.verify_alfador_ai_research import run,probe
    from questlog_ffxiv_world.deployment import FILES,INCLUDE
    for target,source in FILES.items():
        path=Path(target);info=path.lstat()
        if (path.is_symlink() or info.st_uid!=0 or stat.S_IMODE(info.st_mode)!=0o644
                or path.read_bytes()!=(ROOT/'deploy/ffxiv-journeys'/source).read_bytes()):
            raise RuntimeError('installed_world_transport_mismatch')
    nginx=run(['/usr/sbin/nginx','-T'])
    if INCLUDE not in nginx:raise RuntimeError('world_include_not_effective')
    for unit in ('questlog-ffxiv-world.service','questlog-ffxiv-world-control.service','questlog-ffxiv-world-prune.timer'):
        if run(['/usr/bin/systemctl','is-active',unit]).strip()!='active':raise RuntimeError('world_service_not_active')
    account=pwd.getpwnam('www-data')
    for filename in ('/run/questlog-ffxiv-world/reference.sock','/run/questlog-ffxiv-world-control/control.sock'):
        path=Path(filename);info=path.lstat()
        if (path.is_symlink() or path.parent.is_symlink() or not stat.S_ISSOCK(info.st_mode)
                or info.st_mode&0o007 or info.st_uid!=account.pw_uid or info.st_gid!=account.pw_gid):
            raise RuntimeError('world_socket_permissions_invalid')
    logging=json.loads(run(['/usr/bin/python3','-I',str(ROOT/'scripts/security/verify_tracker_logging.py'),'--verify-active'],
        logging_failure=True))
    if logging.get('status')!='live_logging_verified':raise RuntimeError('logging_not_verified')
    denied={}
    for operation in ('manifest','openapi','start','status','execute','end'):
        code,_=probe('/api/v1/alfador-ai/research/ffxiv-world/'+operation+'/',
            'GET' if operation in ('manifest','openapi') else 'POST')
        if code!=403:raise RuntimeError('world_no_certificate_route_not_denied')
        denied[operation]=code
    return {'schema':'questlog.ffxiv-world-transport-receipt.v1','status':'world_reference_transport_verified',
        'origin_no_certificate':denied,'effective_logging_verified':True,'separate_listeners':True,
        'positive_core_mtls_acceptance':False,'real_user_acceptance':False,'services_reloaded':False,'registration_changed':False}


def main():
    # The operator deliberately invokes /usr/bin/python3 -I. Debian's Python
    # has no application dependencies; use the same fixed, approved interpreter
    # boundary as the installer before importing deployment/SQLAlchemy.
    if os.geteuid()!=0:raise RuntimeError('root_operator_required')
    script=ROOT/'scripts/security/verify_ffxiv_world_reference.py'
    if Path(__file__).resolve()!=script:raise RuntimeError('fixed_verifier_path_required')
    if Path(sys.prefix).resolve()!=ROOT/'chwebsiteprj':
        executable=str(ROOT/'chwebsiteprj/bin/python')
        os.execv(executable,[executable,'-I',str(script),*sys.argv[1:]])
    return verify()


if __name__=='__main__':
    try:print(json.dumps(main(),indent=2))
    except Exception as error:
        import re
        reason=str(error) if type(error) is RuntimeError and re.fullmatch('[a-z0-9_]{1,100}',str(error)) else 'transport_verification_incomplete'
        print(json.dumps({'status':'verification_not_complete','reason':reason,'registration_changed':False}));sys.exit(1)

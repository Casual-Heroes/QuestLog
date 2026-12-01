"""Root-owned Linux helper. No keys, network, shell or password handling.

Install separately into /usr/local/lib/questlog with root-owned ancestors.
The human terminal authenticates sudo; the worker never invokes this helper.
Loss of the parent's live-authority heartbeat kills the entire child group.
"""
import hashlib,json,os,selectors,signal,stat,subprocess,sys,time
from pathlib import Path

def protected(name,pin=None):
    p=Path(name)
    if not p.is_absolute() or not p.is_file():raise ValueError('root_protected_file_required')
    for part in (p,*p.parents):
        st=part.lstat()
        if stat.S_ISLNK(st.st_mode) or st.st_uid!=0 or st.st_mode & 0o022:
            raise ValueError('root_protected_file_required')
    if pin and hashlib.sha256(p.read_bytes()).hexdigest()!=pin:raise ValueError('root_code_changed')
    return p

def run(spec,stream,reply):
    if set(spec)!= {'argv','cwd','pins','timeout_seconds'}:raise ValueError('closed_command_required')
    argv=spec['argv'];seconds=spec['timeout_seconds']
    if not isinstance(argv,list) or not argv or len(argv)>64 or any(not isinstance(v,str) or len(v)>4096 or '\x00' in v for v in argv):
        raise ValueError('bounded_argv_required')
    if type(seconds) is not int or not 1<=seconds<=300:raise ValueError('bounded_command_required')
    if not isinstance(spec['pins'],dict) or not 1<=len(spec['pins'])<=32 or argv[0] not in spec['pins']:
        raise ValueError('executable_pin_required')
    for name,pin in spec['pins'].items():protected(name,pin)
    exe=Path(argv[0]).name.lower()
    if exe in ('sh','bash','dash','zsh','env','sudo','pkexec','su','cmd.exe','powershell.exe','pwsh.exe'):
        raise ValueError('indirect_shell_forbidden')
    if exe.startswith(('python','node')):
        args=[v for v in argv[1:] if v not in ('-I','-B','-S','-u','--no-warnings')]
        if not args or args[0] not in spec['pins'] or (exe.startswith('python') and '-I' not in argv):
            raise ValueError('isolated_root_script_required')
    cwd=Path(spec['cwd'])
    if not cwd.is_absolute() or not cwd.is_dir() or any(p.is_symlink() for p in (cwd,*cwd.parents)):
        raise ValueError('literal_working_directory_required')
    child=subprocess.Popen(argv,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
        start_new_session=True,env={'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LANG':'C.UTF-8'})
    hashes={'stdout':hashlib.sha256(),'stderr':hashlib.sha256()};sizes={'stdout':0,'stderr':0}
    sel=selectors.DefaultSelector();sel.register(stream,selectors.EVENT_READ,'heartbeat')
    sel.register(child.stdout,selectors.EVENT_READ,'stdout');sel.register(child.stderr,selectors.EVENT_READ,'stderr')
    started=last=time.monotonic();reason='exited';buffer=b''
    try:
        while True:
            now=time.monotonic()
            if now-started>seconds or now-last>5:
                reason='command_timeout' if now-started>seconds else 'authority_heartbeat_lost';break
            for key,_ in sel.select(.1):
                raw=os.read(key.fd,4096)
                if key.data=='heartbeat':
                    if not raw:reason='authority_heartbeat_lost';break
                    buffer+=raw
                    if len(buffer)>128:reason='invalid_heartbeat';break
                    while b'\n' in buffer:
                        line,buffer=buffer.split(b'\n',1)
                        if line!=b'live':reason='invalid_heartbeat';break
                        last=time.monotonic()
                elif raw:
                    hashes[key.data].update(raw);sizes[key.data]+=len(raw)
                else:sel.unregister(key.fileobj)
            if reason!='exited':break
            if child.poll() is not None and len(sel.get_map())==1:break
    finally:
        # Kill descendants even if the command exited but left background jobs.
        try:os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        child.wait(timeout=5);sel.close();child.stdout.close();child.stderr.close()
    value={'exitCode':child.returncode if reason=='exited' else 125,'reason':reason,
           'stdout_sha256':hashes['stdout'].hexdigest(),'stderr_sha256':hashes['stderr'].hexdigest(),
           'stdout_bytes':sizes['stdout'],'stderr_bytes':sizes['stderr']}
    reply.write(json.dumps(value)+'\n');reply.flush()
    return value

def main():
    if os.geteuid()!=0:raise ValueError('operator_root_required')
    protected(__file__)
    raw=b''
    while len(raw)<=16000 and not raw.endswith(b'\n'):
        part=os.read(sys.stdin.fileno(),1)
        if not part:break
        raw+=part
    if len(raw)>16000 or not raw.endswith(b'\n'):raise ValueError('bounded_command_required')
    # Do not wrap in a buffered reader: heartbeat fd reads must see all bytes.
    run(json.loads(raw),sys.stdin.buffer,sys.stdout)

if __name__=='__main__':
    try:main()
    except Exception:
        print(json.dumps({'error':'operator_command_failed_closed'}));raise SystemExit(1)

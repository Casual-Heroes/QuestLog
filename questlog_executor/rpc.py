"""Pinned private stdio, exact threads, no approval escalation or dynamic tools."""
import collections,json,os,queue,re,subprocess,threading,time,tomllib
from pathlib import Path
from .state import Halt,regular,file_sha

class RPCRejected(Halt):
    """Keep structured diagnostics private; ordinary status exposes only code."""
    def __init__(self,error):
        self.code=error.get('code');self.detail=str(error.get('message',''))[:8192]
        super().__init__('rpc_rejected_'+str(self.code))

class RPC:
    METHODS={'initialize','thread/resume','thread/read','thread/turns/list','turn/start','turn/interrupt',
        'permissionProfile/list','mcpServerStatus/list','command/exec','command/exec/terminate'}
    def __init__(self,binary,sha,filesystem,profile='questlog_executor'):
        if file_sha(regular(binary))!=sha:raise Halt('codex_binary_pin_changed')
        self.profile=profile;self.filesystem=filesystem
        table='{'+','.join(json.dumps(k)+'='+json.dumps(v) for k,v in filesystem.items())+'}'
        options=['--disable','plugins','--disable','apps','--disable','hooks','-c','web_search="disabled"',
            '-c','apps._default.enabled=false','-c','default_permissions='+json.dumps(profile),
            '-c','permissions.'+profile+'.filesystem='+table,'-c','permissions.'+profile+'.network.enabled=false',
            '-c','shell_environment_policy.inherit="none"']
        home=Path(os.environ.get('USERPROFILE') or os.environ.get('HOME',''))
        config=home/'.codex/config.toml'
        if config.is_file():
            for name in tomllib.loads(config.read_text(encoding='utf-8')).get('mcp_servers',{}):
                if not re.fullmatch('[A-Za-z0-9_-]+',name):raise Halt('unsupported_mcp_name')
                options+=['-c','mcp_servers.'+name+'.enabled=false','-c','mcp_servers.'+name+'.required=false']
        env={k:v for k,v in os.environ.items() if k.upper() in {
            'HOME','USERPROFILE','APPDATA','LOCALAPPDATA','SYSTEMROOT','WINDIR','PATH','TEMP','TMP','LANG','LC_ALL','USER','LOGNAME'}}
        self.process=subprocess.Popen([str(binary),*options,'app-server','--listen','stdio://'],env=env,
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        self.job=None
        if os.name=='nt':
            from .windows_job import Job
            try:self.job=Job(self.process._handle)
            except BaseException:
                self.process.kill();self.process.wait(timeout=5);raise
        self.messages=queue.Queue(maxsize=8192);self.pending={};self.events=collections.deque(maxlen=4096);self.sequence=0;self.send_lock=threading.RLock()
        def read():
            try:
                while line:=self.process.stdout.readline(2097153):
                    if len(line)>2097152:break
                    self.messages.put(json.loads(line),timeout=2)
            finally:
                try:self.messages.put(None,timeout=2)
                except queue.Full:pass
        threading.Thread(target=read,daemon=True).start()
        try:
            self.call('initialize',{'clientInfo':{'name':'questlog_execution_worker','version':'1.0.0'},
                'capabilities':{'experimentalApi':True}})
            self.send({'method':'initialized','params':{}})
            profiles=self.call('permissionProfile/list',{})
            if profiles.get('nextCursor') or not any(p['id']==profile and p['allowed'] for p in profiles.get('data',[])):
                raise Halt('named_profile_not_available')
            servers=self.call('mcpServerStatus/list',{})
            if servers.get('nextCursor') or any(p.get('tools') or p.get('resources') or p.get('resourceTemplates') for p in servers.get('data',[])):
                raise Halt('external_tools_not_disabled')
        except BaseException:self.close();raise
    def send(self,value):
        with self.send_lock:
            self.process.stdin.write((json.dumps(value,separators=(',',':'))+'\n').encode());self.process.stdin.flush()
    def call(self,method,params,timeout=30,tick=None):
        if method not in self.METHODS:raise Halt('rpc_method_not_allowed')
        with self.send_lock:
            self.sequence+=1;identity=self.sequence;self.send({'id':identity,'method':method,'params':params})
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            if tick:tick()
            if identity in self.pending:
                value=self.pending.pop(identity)
                if 'error' in value:raise RPCRejected(value['error'])
                return value['result']
            try:value=self.messages.get(timeout=min(.5,max(.01,deadline-time.monotonic())))
            except queue.Empty:continue
            if value is None:raise Halt('rpc_disconnected_reconcile_required')
            if 'method' in value and 'id' in value:
                self.send({'id':value['id'],'error':{'code':-32601,'message':'Escalation and dynamic tools are not authorized'}})
            elif 'id' in value:self.pending[value['id']]=value
            else:self.events.append(value)
        raise Halt('rpc_timeout_reconcile_required')
    def command(self,argv,cwd,seconds=60,process_id=None,tick=None):
        # Every command has a bounded named profile, no shell string or prompt.
        params={'command':argv,'cwd':str(cwd),'permissionProfile':self.profile,
            'processId':process_id,'timeoutMs':int(seconds*1000),
            'env':{'PYTHONDONTWRITEBYTECODE':'1','PIP_NO_INDEX':'1','GIT_TERMINAL_PROMPT':'0'}}
        # Windows restricted-token command/exec accepts only its bounded server
        # default. Omitting this optional field preserves that sandbox; retrying
        # a launched command with different parameters is never permitted.
        if os.name!='nt':params['outputBytesCap']=32768
        result=self.call('command/exec',params,timeout=seconds+15,tick=tick)
        for name in ('stdout','stderr'):
            value=result[name].encode()
            if len(value)>32768:
                result[name]=value[:32768].decode(errors='replace');result[name+'_truncated']=True
        return result
    def close(self):
        if self.job is not None:self.job.close()
        if self.process.poll() is not None:return
        try:self.process.stdin.close();self.process.wait(timeout=5)
        except (OSError,subprocess.TimeoutExpired):
            self.process.terminate()
            try:self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:self.process.kill();self.process.wait(timeout=5)
    def cancel(self,process_id):
        if self.job is not None:self.close()
        else:self.call('command/exec/terminate',{'processId':process_id},timeout=5)

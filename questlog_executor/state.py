"""Durable intent, receipts and process exclusion. Never infer success on restart."""
import contextlib,hashlib,json,os,sqlite3
from pathlib import Path

def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def digest(value):return hashlib.sha256(canonical(value)).hexdigest()
def file_sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1048576),b''):h.update(block)
    return h.hexdigest()

class Halt(RuntimeError):pass

def linklike(path):return path.is_symlink() or getattr(path,'is_junction',lambda:False)()

def regular(path):
    path=Path(path)
    if not path.is_absolute() or not path.is_file() or any(linklike(p) for p in (path,*path.parents)):
        raise Halt('regular_non_symlink_file_required')
    return path

class Journal:
    def __init__(self,path):
        path=Path(path)
        if not path.is_absolute() or any(linklike(p) for p in (path,*path.parents)):raise Halt('unsafe_state_path')
        path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.db=sqlite3.connect(path,timeout=5,isolation_level=None)
        self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA synchronous=FULL')
        self.db.executescript('CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v BLOB NOT NULL);'
            'CREATE TABLE IF NOT EXISTS operations(k TEXT PRIMARY KEY,v BLOB NOT NULL);')
        if os.name!='nt':os.chmod(path,0o600)
        self.lock_path=path.with_suffix('.lock')
    def get(self,key):
        row=self.db.execute('SELECT v FROM state WHERE k=?',(key,)).fetchone()
        return json.loads(row[0]) if row else None
    def put(self,key,value):self.db.execute('INSERT OR REPLACE INTO state VALUES(?,?)',(key,canonical(value)))
    def operation(self,key,make):
        row=self.db.execute('SELECT v FROM operations WHERE k=?',(key,)).fetchone()
        if row:return json.loads(row[0])
        value=make();self.db.execute('INSERT INTO operations VALUES(?,?)',(key,canonical(value)));return value
    @contextlib.contextmanager
    def exclusive(self):
        with self.lock_path.open('a+b') as stream:
            if os.name=='nt':
                import msvcrt
                if stream.tell()==0:stream.write(b'0');stream.flush()
                stream.seek(0)
                try:msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                except OSError as error:
                    if error.errno in (13,11):raise Halt('worker_journal_busy') from None
                    raise
            else:
                import fcntl
                try:fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:raise Halt('worker_journal_busy') from None
            yield
    def close(self):self.db.close()

"""Own one unnamed Windows job; closing it kills only this controller's tree."""
import ctypes as c,threading
from ctypes import wintypes as w
from .state import Halt

class Basic(c.Structure):
    _fields_=[('PerProcessUserTimeLimit',c.c_longlong),('PerJobUserTimeLimit',c.c_longlong),
        ('LimitFlags',w.DWORD),('MinimumWorkingSetSize',c.c_size_t),('MaximumWorkingSetSize',c.c_size_t),
        ('ActiveProcessLimit',w.DWORD),('Affinity',c.c_size_t),('PriorityClass',w.DWORD),('SchedulingClass',w.DWORD)]
class IO(c.Structure):
    _fields_=[(name,c.c_ulonglong) for name in ('ReadOperationCount','WriteOperationCount','OtherOperationCount',
        'ReadTransferCount','WriteTransferCount','OtherTransferCount')]
class Extended(c.Structure):
    _fields_=[('BasicLimitInformation',Basic),('IoInfo',IO),('ProcessMemoryLimit',c.c_size_t),
        ('JobMemoryLimit',c.c_size_t),('PeakProcessMemoryUsed',c.c_size_t),('PeakJobMemoryUsed',c.c_size_t)]

class Job:
    def __init__(self,process_handle):
        k=c.WinDLL('kernel32',use_last_error=True);self.k=k;self.handle=None;self.lock=threading.Lock()
        k.CreateJobObjectW.argtypes=[c.c_void_p,w.LPCWSTR];k.CreateJobObjectW.restype=w.HANDLE
        k.SetInformationJobObject.argtypes=[w.HANDLE,c.c_int,c.c_void_p,w.DWORD];k.SetInformationJobObject.restype=w.BOOL
        k.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE];k.AssignProcessToJobObject.restype=w.BOOL
        k.CloseHandle.argtypes=[w.HANDLE];k.CloseHandle.restype=w.BOOL
        handle=k.CreateJobObjectW(None,None)
        if not handle:raise Halt('windows_worker_job_creation_failed')
        limits=Extended();limits.BasicLimitInformation.LimitFlags=0x2000
        if not k.SetInformationJobObject(handle,9,c.byref(limits),c.sizeof(limits)) or not k.AssignProcessToJobObject(handle,w.HANDLE(int(process_handle))):
            k.CloseHandle(handle);raise Halt('windows_worker_job_assignment_failed')
        self.handle=handle
    def close(self):
        with self.lock:
            if self.handle is None:return
            if not self.k.CloseHandle(self.handle):raise Halt('windows_worker_job_close_failed')
            self.handle=None

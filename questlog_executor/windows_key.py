"""CurrentUser DPAPI, no key export, subprocess arguments or model access."""
import ctypes,os
from ctypes import wintypes
from .state import Halt

def unprotect(raw):
    if os.name!='nt':raise Halt('windows_dpapi_required')
    class Blob(ctypes.Structure):_fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]
    buffer=ctypes.create_string_buffer(raw);source=Blob(len(raw),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte)));dest=Blob()
    crypt=ctypes.WinDLL('crypt32',use_last_error=True);kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    fn=crypt.CryptUnprotectData;fn.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    fn.restype=wintypes.BOOL;kernel.LocalFree.argtypes=[ctypes.c_void_p]
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(dest)):raise Halt('dpapi_failed')
    try:return ctypes.string_at(dest.data,dest.size)
    finally:kernel.LocalFree(dest.data)

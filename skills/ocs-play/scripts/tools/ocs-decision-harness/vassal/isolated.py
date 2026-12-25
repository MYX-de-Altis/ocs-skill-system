"""Windows native worker launcher. Never switch to or display the private desktop."""
import os
import subprocess
import uuid

class LaunchError(OSError):
    """CreateProcessW failed before the Java worker started."""

def run(cmd, cwd, timeout=120):
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt
    u=c.WinDLL('user32',use_last_error=True)
    k=c.WinDLL('kernel32',use_last_error=True)
    class Startup(c.Structure):
        _fields_=[('cb',w.DWORD),('reserved',w.LPWSTR),('desktop',w.LPWSTR),('title',w.LPWSTR),
                  ('position_sizes',w.DWORD*7),('flags',w.DWORD),('show',w.WORD),('reserved2',w.WORD),
                  ('bytes',c.c_void_p),('stdin',w.HANDLE),('stdout',w.HANDLE),('stderr',w.HANDLE)]
    class Process(c.Structure):
        _fields_=[('process',w.HANDLE),('thread',w.HANDLE),('pid',w.DWORD),('tid',w.DWORD)]
    def api(lib,name,result,*args):
        f=getattr(lib,name)
        f.restype=result
        f.argtypes=args
        return f
    create=api(u,'CreateDesktopW',w.HANDLE,w.LPCWSTR,c.c_void_p,c.c_void_p,w.DWORD,w.DWORD,c.c_void_p)
    release=api(u,'CloseDesktop',w.BOOL,w.HANDLE)
    launch=api(k,'CreateProcessW',w.BOOL,w.LPCWSTR,w.LPWSTR,c.c_void_p,c.c_void_p,w.BOOL,w.DWORD,
               c.c_void_p,w.LPCWSTR,c.POINTER(Startup),c.POINTER(Process))
    wait=api(k,'WaitForSingleObject',w.DWORD,w.HANDLE,w.DWORD)
    terminate=api(k,'TerminateProcess',w.BOOL,w.HANDLE,w.UINT)
    status=api(k,'GetExitCodeProcess',w.BOOL,w.HANDLE,c.POINTER(w.DWORD))
    close=api(k,'CloseHandle',w.BOOL,w.HANDLE)
    name='OCS_'+uuid.uuid4().hex
    desk=create(name,None,None,0,0x0002|0x0001|0x0080,None)
    if not desk:raise c.WinError(c.get_last_error())
    try:
        with open(os.devnull,'rb') as null, (cwd/'worker.log').open('w+b') as log:
            si,pi=Startup(),Process()
            si.cb,si.desktop,si.flags=c.sizeof(si),name,0x101
            si.stdin=msvcrt.get_osfhandle(null.fileno())
            si.stdout=si.stderr=msvcrt.get_osfhandle(log.fileno())
            args=c.create_unicode_buffer(subprocess.list2cmdline(list(map(str,cmd))))
            for h in (si.stdin,si.stdout):os.set_handle_inheritable(h,True)
            if not launch(str(cmd[0]),args,None,None,True,0x08000000,None,str(cwd),c.byref(si),c.byref(pi)):
                raise LaunchError(str(c.WinError(c.get_last_error())))
            try:
                result=wait(pi.process,timeout*1000)
                if result==258:  # WAIT_TIMEOUT
                    if not terminate(pi.process,124) or wait(pi.process,10000)!=0:
                        raise RuntimeError('Native worker exit not confirmed. Stop and reconcile.')
                    raise subprocess.TimeoutExpired(cmd,timeout)
                if result!=0:
                    raise RuntimeError('Native worker wait failed. Stop and reconcile.')
                code=w.DWORD()
                if not status(pi.process,c.byref(code)):raise c.WinError(c.get_last_error())
                log.seek(0)
                return subprocess.CompletedProcess(cmd,code.value,stdout=log.read())
            finally:
                close(pi.thread)
                close(pi.process)
    finally:
        release(desk)

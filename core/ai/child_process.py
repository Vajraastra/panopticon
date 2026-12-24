"""Adaptado de Rena. Si Panopticon se cierra de golpe, el motor se cierra con ella y no se queda ocupando la VRAM."""
from __future__ import annotations

import shutil
import subprocess
import sys

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _Basico(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                    ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class _Extendido(ctypes.Structure):
        _fields_ = [("Basico", _Basico), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]

    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _k.CreateJobObjectW.restype = wintypes.HANDLE
    _k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _trabajo = None

    def lanzar(cmd: list[str], **kw) -> subprocess.Popen:
        global _trabajo
        if _trabajo is None:
            _trabajo = _k.CreateJobObjectW(None, None)
            info = _Extendido()
            info.Basico.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE: al morir Panopticon, Windows cierra el grupo
            if not _trabajo or not _k.SetInformationJobObject(_trabajo, 9, ctypes.byref(info), ctypes.sizeof(info)):
                _trabajo = None
                raise ctypes.WinError(ctypes.get_last_error())
        p = subprocess.Popen(cmd, creationflags=subprocess.CREATE_NO_WINDOW, **kw)
        if not _k.AssignProcessToJobObject(_trabajo, int(p._handle)):
            error = ctypes.WinError(ctypes.get_last_error())
            p.kill()
            p.wait()
            raise error
        return p
else:
    def lanzar(cmd: list[str], **kw) -> subprocess.Popen:
        """Debe llamarse desde el hilo que vigila el proceso: en Linux el aviso sigue al hilo, no al programa."""
        setpriv = shutil.which("setpriv")
        return subprocess.Popen(([setpriv, "--pdeathsig", "KILL", "--"] if setpriv else []) + cmd, **kw)

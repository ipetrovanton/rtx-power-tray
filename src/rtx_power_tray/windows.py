"""Read local PnP state without launching PowerShell. Elevate only PnPUtil."""

from __future__ import annotations

import ctypes as ct
import winreg
from ctypes import wintypes as wt
from pathlib import Path

DN_STARTED = 0x00000008
DN_HAS_PROBLEM = 0x00000400
CM_PROB_DISABLED = 22
NOT_STARTED = -1
DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 1

_cfg = ct.WinDLL("cfgmgr32")
_user = ct.WinDLL("user32")
_shell = ct.WinDLL("shell32", use_last_error=True)
_kernel = ct.WinDLL("kernel32", use_last_error=True)
_ole = ct.WinDLL("ole32")

_cfg.CM_Locate_DevNodeW.argtypes = [wt.PDWORD, wt.LPWSTR, wt.ULONG]
_cfg.CM_Get_DevNode_Status.argtypes = [wt.PULONG, wt.PULONG, wt.DWORD, wt.ULONG]


def device_problem(instance_id: str) -> int:
    """Return zero only once the driver is running, including during a switch."""
    device, flags, problem = wt.DWORD(), wt.ULONG(), wt.ULONG()
    result = _cfg.CM_Locate_DevNodeW(ct.byref(device), instance_id, 0)
    if result:
        raise OSError(f"Не удалось найти RTX в Windows (CM {result}).")
    result = _cfg.CM_Get_DevNode_Status(ct.byref(flags), ct.byref(problem), device, 0)
    if result:
        raise OSError(f"Не удалось прочитать состояние RTX (CM {result}).")
    if flags.value & DN_HAS_PROBLEM:
        return problem.value or NOT_STARTED
    return 0 if flags.value & DN_STARTED else NOT_STARTED


def driver_info(instance_id: str) -> tuple[str | None, str | None]:
    base = r"SYSTEM\CurrentControlSet"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base + "\\Enum\\" + instance_id) as device:
            driver = winreg.QueryValueEx(device, "Driver")[0]
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base + "\\Control\\Class\\" + driver) as key:
            return winreg.QueryValueEx(key, "DriverVersion")[0], winreg.QueryValueEx(key, "InfPath")[0]
    except OSError:
        return None, None


class _DisplayDevice(ct.Structure):
    _fields_ = [
        ("cb", wt.DWORD), ("DeviceName", wt.WCHAR * 32), ("DeviceString", wt.WCHAR * 128),
        ("StateFlags", wt.DWORD), ("DeviceID", wt.WCHAR * 128), ("DeviceKey", wt.WCHAR * 128),
    ]


_user.EnumDisplayDevicesW.argtypes = [wt.LPCWSTR, wt.DWORD, ct.POINTER(_DisplayDevice), wt.DWORD]


def nvidia_display_active() -> bool | None:
    """Only count attached display adapters. WMI can retain a stale resolution."""
    adapter = _DisplayDevice(cb=ct.sizeof(_DisplayDevice))
    found_display = False
    index = 0
    while _user.EnumDisplayDevicesW(None, index, ct.byref(adapter), 0):
        index += 1
        if adapter.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP:
            if "VEN_10DE" in adapter.DeviceID.upper() or "NVIDIA" in adapter.DeviceString.upper():
                return True
            if not adapter.DeviceID:
                return None
            found_display = True
    return False if found_display else None


class _ShellExecuteInfo(ct.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND),
        ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR),
        ("lpDirectory", wt.LPCWSTR), ("nShow", ct.c_int), ("hInstApp", wt.HINSTANCE),
        ("lpIDList", wt.LPVOID), ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY),
        ("dwHotKey", wt.DWORD), ("hIcon", wt.HANDLE), ("hProcess", wt.HANDLE),
    ]


_shell.ShellExecuteExW.argtypes = [ct.POINTER(_ShellExecuteInfo)]
_kernel.GetSystemDirectoryW.argtypes = [wt.LPWSTR, wt.UINT]
_kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel.GetExitCodeProcess.argtypes = [wt.HANDLE, wt.PDWORD]
_kernel.CloseHandle.argtypes = [wt.HANDLE]


def set_device_enabled(instance_id: str, enabled: bool) -> int:
    directory = ct.create_unicode_buffer(260)
    if not 0 < _kernel.GetSystemDirectoryW(directory, len(directory)) < len(directory):
        raise OSError("Системная папка Windows недоступна.")
    verb = "/enable-device" if enabled else "/disable-device"
    info = _ShellExecuteInfo(
        cbSize=ct.sizeof(_ShellExecuteInfo),
        fMask=0x40 | 0x100 | 0x400,  # NOCLOSEPROCESS | NOASYNC | FLAG_NO_UI
        lpVerb="runas",
        lpFile=str(Path(directory.value) / "pnputil.exe"),
        lpDirectory=directory.value,
        lpParameters=f'{verb} "{instance_id}"',
        nShow=0,  # SW_HIDE
    )
    return _run_elevated(info)


def _run_elevated(info: _ShellExecuteInfo) -> int:
    # Shell extensions may need a COM apartment in this worker thread.
    initialized = _ole.CoInitializeEx(None, 0x2 | 0x4) >= 0
    try:
        if not _shell.ShellExecuteExW(ct.byref(info)):
            raise ct.WinError(ct.get_last_error())
        if not info.hProcess:
            raise OSError("Windows не вернула процесс PnPUtil.")
        try:
            result = _kernel.WaitForSingleObject(info.hProcess, 60_000)
            if result == 258:  # WAIT_TIMEOUT
                raise TimeoutError("PnPUtil не завершился за 60 секунд. Проверьте состояние RTX.")
            code = wt.DWORD()
            if result != 0 or not _kernel.GetExitCodeProcess(info.hProcess, ct.byref(code)):
                raise ct.WinError(ct.get_last_error())
            return code.value
        finally:
            _kernel.CloseHandle(info.hProcess)
    finally:
        if initialized:
            _ole.CoUninitialize()

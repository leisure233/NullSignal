"""
file: localinput.py
description: 基于 Raw Input 的本机鼠标活动检测，过滤 UU 远程虚拟输入
copyright: Copyright (c) 2026 IYATT-yx.
           Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
import ctypes
import threading
import time
import uuid
from ctypes import wintypes

from displaypolicy import isKnownLocalMouseDevice, isRemoteMouseDevice

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WM_INPUT = 0x00FF
WM_INPUT_DEVICE_CHANGE = 0x00FE
WM_CLOSE = 0x0010
WM_DESTROY = 0x0002
RID_INPUT = 0x10000003
RIDI_DEVICENAME = 0x20000007
RIM_TYPEMOUSE = 0
RIDEV_INPUTSINK = 0x00000100
RIDEV_DEVNOTIFY = 0x00002000

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [
        ("usUsagePage", wintypes.USHORT),
        ("usUsage", wintypes.USHORT),
        ("dwFlags", wintypes.DWORD),
        ("hwndTarget", wintypes.HWND),
    ]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [
        ("dwType", wintypes.DWORD),
        ("dwSize", wintypes.DWORD),
        ("hDevice", wintypes.HANDLE),
        ("wParam", wintypes.WPARAM),
    ]


class RAWMOUSE(ctypes.Structure):
    _fields_ = [
        ("usFlags", wintypes.USHORT),
        ("usButtonFlags", wintypes.USHORT),
        ("usButtonData", wintypes.USHORT),
        ("ulRawButtons", wintypes.ULONG),
        ("lLastX", wintypes.LONG),
        ("lLastY", wintypes.LONG),
        ("ulExtraInformation", wintypes.ULONG),
    ]


class RAWINPUT(ctypes.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("mouse", RAWMOUSE)]


class RAWINPUTDEVICELIST(ctypes.Structure):
    _fields_ = [("hDevice", wintypes.HANDLE), ("dwType", wintypes.UINT)]


user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.UnregisterClassW.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wintypes.UINT, wintypes.UINT]
user32.RegisterRawInputDevices.restype = wintypes.BOOL
user32.GetRawInputData.argtypes = [
    wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT), wintypes.UINT,
]
user32.GetRawInputData.restype = wintypes.UINT
user32.GetRawInputDeviceInfoW.argtypes = [
    wintypes.HANDLE, wintypes.UINT, wintypes.LPVOID, ctypes.POINTER(wintypes.UINT),
]
user32.GetRawInputDeviceInfoW.restype = wintypes.UINT
user32.GetRawInputDeviceList.argtypes = [
    ctypes.POINTER(RAWINPUTDEVICELIST), ctypes.POINTER(wintypes.UINT), wintypes.UINT,
]
user32.GetRawInputDeviceList.restype = wintypes.UINT
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

_HWND_MESSAGE = ctypes.c_void_p(-3 & ((1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1))


def rawInputDeviceName(deviceHandle) -> str:
    size = wintypes.UINT(0)
    user32.GetRawInputDeviceInfoW(deviceHandle, RIDI_DEVICENAME, None, ctypes.byref(size))
    if size.value == 0:
        return ""
    buffer = ctypes.create_unicode_buffer(size.value + 1)
    size.value = len(buffer)
    user32.GetRawInputDeviceInfoW(deviceHandle, RIDI_DEVICENAME, buffer, ctypes.byref(size))
    return buffer.value


def listRawMouseDeviceNames():
    """枚举当前存在的 Raw Input 鼠标设备名，作为本机设备白名单基线。"""
    count = wintypes.UINT(0)
    if user32.GetRawInputDeviceList(None, ctypes.byref(count), ctypes.sizeof(RAWINPUTDEVICELIST)) == 0xFFFFFFFF:
        return set()
    if count.value == 0:
        return set()
    devices = (RAWINPUTDEVICELIST * count.value)()
    result = user32.GetRawInputDeviceList(devices, ctypes.byref(count), ctypes.sizeof(RAWINPUTDEVICELIST))
    if result == 0xFFFFFFFF:
        return set()
    names = set()
    for device in devices[:count.value]:
        if device.dwType != RIM_TYPEMOUSE:
            continue
        name = rawInputDeviceName(device.hDevice)
        if name:
            names.add(name)
    return names


class LocalMouseMonitor:
    """在后台消息线程监听 Raw Input，只记录非远程虚拟鼠标的本机活动。"""

    def __init__(self):
        self.available = False
        self._lastLocalActivity = 0.0
        self._thread = None
        self._ready = threading.Event()
        self._hwnd = None
        self._className = f"NullSignalRawInput_{uuid.uuid4().hex}"
        self._wndProc = WNDPROC(self._windowProc)
        self._deviceCache = {}
        self._unknownIsRemote = False
        self._knownLocalNames = set()
        self._baselineLocalNames = set()
        self.deviceNames = set()

    def start(self, timeout: float = 2.0, unknownIsRemote: bool = False) -> bool:
        if self._thread is not None:
            return self.available
        self._unknownIsRemote = unknownIsRemote
        # 记录黑屏开始前已存在的本机鼠标；UU 存在时，新出现的未知设备按远程处理。
        self._knownLocalNames = {
            name for name in listRawMouseDeviceNames() if not isRemoteMouseDevice(name)
        }
        self._baselineLocalNames = set(self._knownLocalNames)
        self._thread = threading.Thread(target=self._run, name="NullSignalRawInput", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        return self.available

    @property
    def unknownIsRemote(self) -> bool:
        return self._unknownIsRemote

    def setUnknownIsRemote(self, value: bool):
        """UU 后启动/退出时同步策略；切换为存在时收回期间误加入的未知设备。"""
        value = bool(value)
        if value == self._unknownIsRemote:
            return
        self._unknownIsRemote = value
        self._deviceCache.clear()
        current = listRawMouseDeviceNames()
        if value:
            self._knownLocalNames = self._baselineLocalNames & current
        else:
            self._knownLocalNames = {
                name for name in current if not isRemoteMouseDevice(name)
            }

    def stop(self):
        hwnd = self._hwnd
        if hwnd:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        self._thread = None
        self._hwnd = None

    def hasRecentLocalActivity(self, maxAge: float = 0.75) -> bool:
        return self._lastLocalActivity > 0 and (time.monotonic() - self._lastLocalActivity) <= maxAge

    def _run(self):
        hInstance = kernel32.GetModuleHandleW(None)
        windowClass = WNDCLASSEXW()
        windowClass.cbSize = ctypes.sizeof(WNDCLASSEXW)
        windowClass.lpfnWndProc = self._wndProc
        windowClass.hInstance = hInstance
        windowClass.lpszClassName = self._className
        atom = user32.RegisterClassExW(ctypes.byref(windowClass))
        if not atom:
            self._ready.set()
            return
        hwnd = user32.CreateWindowExW(
            0, self._className, "NullSignalRawInput", 0, 0, 0, 0, 0,
            _HWND_MESSAGE, None, hInstance, None,
        )
        if not hwnd:
            user32.UnregisterClassW(self._className, hInstance)
            self._ready.set()
            return
        self._hwnd = hwnd
        device = RAWINPUTDEVICE(0x01, 0x02, RIDEV_INPUTSINK | RIDEV_DEVNOTIFY, hwnd)
        registered = bool(user32.RegisterRawInputDevices(ctypes.byref(device), 1, ctypes.sizeof(RAWINPUTDEVICE)))
        self.available = registered
        self._ready.set()
        if not registered:
            user32.DestroyWindow(hwnd)
            self._hwnd = None
            user32.UnregisterClassW(self._className, hInstance)
            return

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        self.available = False
        self._hwnd = None
        user32.UnregisterClassW(self._className, hInstance)

    def _windowProc(self, hwnd, msg, wParam, lParam):
        if msg == WM_INPUT:
            try:
                self._handleInput(lParam)
            except Exception:
                pass
            # 文档要求 WM_INPUT 处理后交给 DefWindowProc，便于系统清理 Raw Input 缓冲。
            return user32.DefWindowProcW(hwnd, msg, wParam, lParam)
        if msg == WM_INPUT_DEVICE_CHANGE:
            try:
                self._handleDeviceChange()
            except Exception:
                pass
            return 0
        if msg == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wParam, lParam)

    def _handleDeviceChange(self):
        # 设备热插拔后句柄可能复用：清空缓存，并只收缩/扩展可信的本机设备集合。
        self._deviceCache.clear()
        current = listRawMouseDeviceNames()
        if self._unknownIsRemote:
            self._knownLocalNames &= current
        else:
            self._knownLocalNames = {name for name in current if not isRemoteMouseDevice(name)}

    def _handleInput(self, rawHandle):
        size = wintypes.UINT(0)
        headerSize = ctypes.sizeof(RAWINPUTHEADER)
        if user32.GetRawInputData(rawHandle, RID_INPUT, None, ctypes.byref(size), headerSize) != 0:
            return
        if size.value < ctypes.sizeof(RAWINPUT):
            return
        buffer = ctypes.create_string_buffer(size.value)
        copied = user32.GetRawInputData(rawHandle, RID_INPUT, buffer, ctypes.byref(size), headerSize)
        if copied != size.value:
            return
        data = ctypes.cast(buffer, ctypes.POINTER(RAWINPUT)).contents
        if data.header.dwType != RIM_TYPEMOUSE:
            return
        mouse = data.mouse
        if mouse.lLastX == 0 and mouse.lLastY == 0 and mouse.usButtonFlags == 0:
            return
        deviceHandle = data.header.hDevice
        if not deviceHandle:
            # SendInput / 部分远程工具注入的合成事件没有设备句柄，不作为本机物理鼠标唤醒。
            return
        isRemote = self._deviceCache.get(deviceHandle)
        if isRemote is None:
            name = rawInputDeviceName(deviceHandle)
            isLocal = isKnownLocalMouseDevice(name, self._knownLocalNames, self._unknownIsRemote)
            isRemote = not isLocal
            self._deviceCache[deviceHandle] = isRemote
            if isLocal:
                self.deviceNames.add(name)
        if not isRemote:
            self._lastLocalActivity = time.monotonic()



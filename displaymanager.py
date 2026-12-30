"""
file: displaymanager.py
description: Windows CCD 显示拓扑查询与精确切换（替代 displayswitch /external）
copyright: Copyright (c) 2026 IYATT-yx.
           Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
import copy
import ctypes
import time
from ctypes import wintypes
from typing import Optional, Sequence

from displaypolicy import (
    DisplayTarget,
    classifyBlackout,
    isOwnVirtualTarget,
    isPhysicalTarget,
)

user32 = ctypes.WinDLL("user32", use_last_error=True)

QDC_ALL_PATHS = 0x00000001
QDC_ONLY_ACTIVE_PATHS = 0x00000002

DISPLAYCONFIG_PATH_ACTIVE = 0x00000001
DISPLAYCONFIG_PATH_MODE_IDX_INVALID = 0xFFFFFFFF

SDC_USE_SUPPLIED_DISPLAY_CONFIG = 0x00000020
SDC_VALIDATE = 0x00000040
SDC_APPLY = 0x00000080
SDC_ALLOW_CHANGES = 0x00000400

DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME = 2

ERROR_SUCCESS = 0
ERROR_INSUFFICIENT_BUFFER = 122


class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class DISPLAYCONFIG_RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", wintypes.UINT), ("Denominator", wintypes.UINT)]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("statusFlags", wintypes.UINT),
    ]


class DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [
        ("adapterId", LUID),
        ("id", wintypes.UINT),
        ("modeInfoIdx", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("rotation", wintypes.UINT),
        ("scaling", wintypes.UINT),
        ("refreshRate", DISPLAYCONFIG_RATIONAL),
        ("scanLineOrdering", wintypes.UINT),
        ("targetAvailable", wintypes.BOOL),
        ("statusFlags", wintypes.UINT),
    ]


class DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [
        ("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
        ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO),
        ("flags", wintypes.UINT),
    ]


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("size", wintypes.UINT),
        ("adapterId", LUID),
        ("id", wintypes.UINT),
    ]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("viewGdiDeviceName", wintypes.WCHAR * 32),
    ]


class DISPLAYCONFIG_TARGET_DEVICE_NAME(ctypes.Structure):
    _fields_ = [
        ("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
        ("flags", wintypes.UINT),
        ("outputTechnology", wintypes.UINT),
        ("edidManufactureId", wintypes.USHORT),
        ("edidProductCodeId", wintypes.USHORT),
        ("connectorInstance", wintypes.UINT),
        ("monitorFriendlyDeviceName", wintypes.WCHAR * 64),
        ("monitorDevicePath", wintypes.WCHAR * 128),
    ]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("DeviceName", wintypes.WCHAR * 32),
        ("DeviceString", wintypes.WCHAR * 128),
        ("StateFlags", wintypes.DWORD),
        ("DeviceID", wintypes.WCHAR * 128),
        ("DeviceKey", wintypes.WCHAR * 128),
    ]


user32.QueryDisplayConfig.argtypes = [
    wintypes.UINT, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(DISPLAYCONFIG_PATH_INFO),
    ctypes.POINTER(wintypes.UINT), ctypes.c_void_p, ctypes.POINTER(wintypes.UINT),
]
user32.QueryDisplayConfig.restype = wintypes.LONG
user32.SetDisplayConfig.argtypes = [
    wintypes.UINT, ctypes.POINTER(DISPLAYCONFIG_PATH_INFO), wintypes.UINT, ctypes.c_void_p, wintypes.UINT,
]
user32.SetDisplayConfig.restype = wintypes.LONG
user32.DisplayConfigGetDeviceInfo.argtypes = [ctypes.c_void_p]
user32.DisplayConfigGetDeviceInfo.restype = wintypes.LONG
user32.EnumDisplayDevicesW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DISPLAY_DEVICEW), wintypes.DWORD,
]
user32.EnumDisplayDevicesW.restype = wintypes.BOOL

_adapterInfoCache = {}


class DisplayConfigError(RuntimeError):
    def __init__(self, action: str, code: int):
        self.action = action
        self.code = int(code)
        message = ctypes.FormatError(self.code).strip() if self.code else "未知错误"
        super().__init__(f"{action}失败（Win32 错误 {self.code}: {message}）")


def _enumerateAdapters():
    _adapterInfoCache.clear()
    index = 0
    while True:
        device = DISPLAY_DEVICEW()
        device.cb = ctypes.sizeof(DISPLAY_DEVICEW)
        if not user32.EnumDisplayDevicesW(None, index, ctypes.byref(device), 0):
            break
        _adapterInfoCache[device.DeviceName.strip()] = (
            device.DeviceString.strip(), device.DeviceID.strip()
        )
        index += 1


def _adapterInfo(sourceName: str):
    r"""由 CCD 的 GDI 源名（如 \\?\DISPLAY46）找到适配器名称与设备 ID。"""
    if not _adapterInfoCache or (sourceName and sourceName not in _adapterInfoCache):
        # 虚拟屏可能在程序运行期间才挂载，缓存未命中时重新枚举。
        _enumerateAdapters()
    return _adapterInfoCache.get(sourceName, ("", ""))


def _sourceNameForPath(path: DISPLAYCONFIG_PATH_INFO) -> str:
    name = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
    name.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
    name.header.size = ctypes.sizeof(DISPLAYCONFIG_SOURCE_DEVICE_NAME)
    name.header.adapterId = path.sourceInfo.adapterId
    name.header.id = path.sourceInfo.id
    if user32.DisplayConfigGetDeviceInfo(ctypes.byref(name)) != ERROR_SUCCESS:
        return ""
    return name.viewGdiDeviceName.strip()


def _queryPaths(flags: int):
    """查询路径与模式。模式结构仅占位（当前流程只使用路径，切换时由系统选择最佳模式）。"""
    lastError = ERROR_SUCCESS
    for _ in range(4):
        numPath = wintypes.UINT(0)
        numMode = wintypes.UINT(0)
        rc = user32.GetDisplayConfigBufferSizes(flags, ctypes.byref(numPath), ctypes.byref(numMode))
        if rc != ERROR_SUCCESS:
            raise DisplayConfigError("获取显示配置缓冲区", rc)
        paths = (DISPLAYCONFIG_PATH_INFO * max(numPath.value, 1))()
        modes = (ctypes.c_byte * (max(numMode.value, 1) * 128))()
        rc = user32.QueryDisplayConfig(
            flags, ctypes.byref(numPath), paths, ctypes.byref(numMode), modes, None
        )
        if rc == ERROR_SUCCESS:
            return [copy.copy(paths[i]) for i in range(numPath.value)]
        lastError = rc
        if rc != ERROR_INSUFFICIENT_BUFFER:
            break
    raise DisplayConfigError("查询显示拓扑", lastError)


def _targetKey(path: DISPLAYCONFIG_PATH_INFO):
    return (int(path.targetInfo.adapterId.LowPart), int(path.targetInfo.adapterId.HighPart), int(path.targetInfo.id))


def _describePath(path: DISPLAYCONFIG_PATH_INFO, active: bool, available: bool) -> DisplayTarget:
    sourceName = _sourceNameForPath(path)
    adapterName, adapterId = _adapterInfo(sourceName)
    return DisplayTarget(
        key=_targetKey(path),
        targetId=int(path.targetInfo.id),
        sourceName=sourceName,
        adapterName=adapterName,
        adapterId=adapterId,
        active=active,
        available=available,
    )


def queryActiveTargets():
    """返回当前活动的显示目标（每块屏一项）。"""
    paths = _queryPaths(QDC_ONLY_ACTIVE_PATHS)
    seen = set()
    targets = []
    for path in paths:
        if not (path.flags & DISPLAYCONFIG_PATH_ACTIVE):
            continue
        key = _targetKey(path)
        if key in seen:
            continue
        seen.add(key)
        targets.append(_describePath(path, active=True, available=bool(path.targetInfo.targetAvailable)))
    return targets


def queryAvailableTargets():
    """返回当前可用（包括未激活）的显示目标。"""
    paths = _queryPaths(QDC_ALL_PATHS)
    seen = set()
    targets = []
    for path in paths:
        if not path.targetInfo.targetAvailable:
            continue
        key = _targetKey(path)
        if key in seen:
            continue
        seen.add(key)
        targets.append(_describePath(path, active=bool(path.flags & DISPLAYCONFIG_PATH_ACTIVE), available=True))
    return targets


def getCurrentBlackoutState():
    return classifyBlackout(queryActiveTargets())


def _findAvailablePath(allPaths, key, preferredSource: Optional[str] = None):
    matches = [p for p in allPaths if p.targetInfo.targetAvailable and _targetKey(p) == key]
    if not matches:
        return None
    if preferredSource:
        for path in matches:
            if _sourceNameForPath(path) == preferredSource:
                return path
    return matches[0]


def _makeActive(path: DISPLAYCONFIG_PATH_INFO) -> DISPLAYCONFIG_PATH_INFO:
    result = copy.copy(path)
    result.flags |= DISPLAYCONFIG_PATH_ACTIVE
    result.sourceInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID
    result.targetInfo.modeInfoIdx = DISPLAYCONFIG_PATH_MODE_IDX_INVALID
    result.sourceInfo.statusFlags = 0
    result.targetInfo.statusFlags = 0
    result.targetInfo.targetAvailable = True
    return result


def _setPaths(paths: Sequence[DISPLAYCONFIG_PATH_INFO], validateOnly: bool = False):
    if not paths:
        raise DisplayConfigError("切换显示拓扑", 87)
    array = (DISPLAYCONFIG_PATH_INFO * len(paths))(*paths)
    flags = SDC_USE_SUPPLIED_DISPLAY_CONFIG | SDC_ALLOW_CHANGES
    rc = user32.SetDisplayConfig(len(paths), array, 0, None, flags | SDC_VALIDATE)
    if rc != ERROR_SUCCESS:
        raise DisplayConfigError("验证显示拓扑", rc)
    if validateOnly:
        return True
    rc = user32.SetDisplayConfig(len(paths), array, 0, None, flags | SDC_APPLY)
    if rc != ERROR_SUCCESS:
        raise DisplayConfigError("应用显示拓扑", rc)
    return True


def _waitForActiveKeys(expectedKeys, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    expected = set(expectedKeys)
    while time.monotonic() < deadline:
        if {t.key for t in queryActiveTargets()} == expected:
            return True
        time.sleep(0.1)
    return False


def _waitForPhysicalRestore(physicalKeys, timeout: float = 3.0) -> bool:
    """确认原始物理屏（至少所有期望的物理目标）已经重新活动。"""
    expected = set(physicalKeys)
    if not expected:
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        active = queryActiveTargets()
        activeKeys = {t.key for t in active}
        if expected.issubset(activeKeys) and any(isPhysicalTarget(t) for t in active):
            return True
        time.sleep(0.1)
    return False


def activateOnlyTarget(key) -> bool:
    """将桌面精确切换到指定显示目标（其余显示器全部关闭）。返回是否实际切换。"""
    current = queryActiveTargets()
    if len(current) == 1 and current[0].key == key:
        return False
    allPaths = _queryPaths(QDC_ALL_PATHS)
    path = _findAvailablePath(allPaths, key)
    if path is None:
        raise DisplayConfigError("查找目标显示器", 1168)
    _setPaths([_makeActive(path)])
    if not _waitForActiveKeys([key]):
        raise DisplayConfigError("确认显示拓扑", 1460)
    return True


def validateOnlyTarget(key) -> bool:
    """仅验证切换到单个目标的配置是否受支持，不改变桌面。"""
    allPaths = _queryPaths(QDC_ALL_PATHS)
    path = _findAvailablePath(allPaths, key)
    if path is None:
        raise DisplayConfigError("查找目标显示器", 1168)
    return _setPaths([_makeActive(path)], validateOnly=True)


def restoreDisplayTargets(originalTargets: Sequence[DisplayTarget]) -> bool:
    """恢复黑屏前的显示目标；若原始快照没有物理屏（异常残留），则恢复所有可用物理屏。"""
    allPaths = _queryPaths(QDC_ALL_PATHS)
    availableTargets = queryAvailableTargets()
    byKey = {t.key: t for t in availableTargets}

    specs = []
    seen = set()
    for target in originalTargets:
        if isOwnVirtualTarget(target) or target.key in seen:
            continue
        if target.key in byKey:
            specs.append((target.key, target.sourceName))
            seen.add(target.key)

    needsPhysical = not any(isPhysicalTarget(t) for t in originalTargets) or not any(
        isPhysicalTarget(byKey[key]) for key, _ in specs if key in byKey
    )
    if needsPhysical:
        for target in availableTargets:
            if isPhysicalTarget(target) and target.key not in seen:
                specs.append((target.key, target.sourceName))
                seen.add(target.key)

    paths = []
    for key, preferredSource in specs:
        path = _findAvailablePath(allPaths, key, preferredSource)
        if path is not None:
            paths.append(_makeActive(path))
    if not paths:
        raise DisplayConfigError("恢复显示拓扑", 1168)

    _setPaths(paths)
    physicalKeys = {
        key for key, _ in specs if key in byKey and isPhysicalTarget(byKey[key])
    }
    if physicalKeys and not _waitForPhysicalRestore(physicalKeys):
        raise DisplayConfigError("确认物理显示器恢复", 1460)
    return True


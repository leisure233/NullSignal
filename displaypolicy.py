"""
file: displaypolicy.py
description: 显示拓扑分类与远程息屏兼容策略（纯逻辑，便于测试）
copyright: Copyright (c) 2026 IYATT-yx.
           Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class DisplayTarget:
    """一个 CCD 显示目标（一块显示器）。key 为 (adapterLow, adapterHigh, targetId)。"""
    key: Tuple[int, int, int]
    targetId: int
    sourceName: str
    adapterName: str
    adapterId: str
    active: bool = False
    available: bool = False


_VIRTUAL_MARKERS = (
    "virtual display", "virtual monitor", "idddriver", "indirect display",
    "usb mobile monitor", "usbmmidd", "gameviewer", "mumu", "oray", "asklink",
)
_UU_MARKERS = ("gameviewer", "mumu", "uuyc", "netease")
_OWN_MARKERS = ("usbmmidd", "usb mobile monitor")
_REMOTE_MOUSE_MARKERS = ("uuyc", "gameviewer", "mumu", "netease", "uu remote", "root#", "virtual", "vhid", "rdp")


def _identityText(target: DisplayTarget) -> str:
    return f"{target.adapterName} {target.adapterId}".lower()


def isVirtualTarget(target: DisplayTarget) -> bool:
    """是否为虚拟显示器（含 USB 虚拟屏、各类 IddDriver）。"""
    text = _identityText(target)
    return any(marker in text for marker in _VIRTUAL_MARKERS)


def isPhysicalTarget(target: DisplayTarget) -> bool:
    """是否为会发光的物理显示器。"""
    return not isVirtualTarget(target)


def isOwnVirtualTarget(target: DisplayTarget) -> bool:
    """是否为本项目挂载的 usbmmidd 虚拟屏。"""
    text = _identityText(target)
    return any(marker in text for marker in _OWN_MARKERS)


def isUuVirtualTarget(target: DisplayTarget) -> bool:
    """是否为 UU 远程（GameViewer / MuMuRemote）的虚拟屏。"""
    text = _identityText(target)
    return isVirtualTarget(target) and any(marker in text for marker in _UU_MARKERS)


@dataclass(frozen=True)
class BlackoutState:
    """当前活动显示拓扑对黑屏状态的判定。"""
    activeTargets: Tuple[DisplayTarget, ...]

    @property
    def physicalTargets(self):
        return tuple(t for t in self.activeTargets if isPhysicalTarget(t))

    @property
    def ownVirtualTargets(self):
        return tuple(t for t in self.activeTargets if isOwnVirtualTarget(t))

    @property
    def uuVirtualTargets(self):
        return tuple(t for t in self.activeTargets if isUuVirtualTarget(t))

    @property
    def externalVirtualTargets(self):
        return tuple(
            t for t in self.activeTargets
            if isVirtualTarget(t) and not isOwnVirtualTarget(t)
        )

    @property
    def hasPhysicalDisplay(self) -> bool:
        return bool(self.physicalTargets)

    @property
    def isHostBlackedOut(self) -> bool:
        """没有任何物理屏处于活动状态，且至少有一块虚拟屏在承载桌面。"""
        return bool(self.activeTargets) and not self.hasPhysicalDisplay

    @property
    def isManagedByExternalDisplay(self) -> bool:
        """UU 等远程软件的虚拟屏正在独立承载桌面（如 UU 的“关闭显示屏”）。"""
        return self.isHostBlackedOut and bool(self.externalVirtualTargets)

    @property
    def isManagedByUu(self) -> bool:
        return self.isManagedByExternalDisplay and bool(self.uuVirtualTargets)

    @property
    def isManagedByOwnVirtualDisplay(self) -> bool:
        """仅由本项目的 usbmmidd 虚拟屏承载桌面。"""
        return self.isHostBlackedOut and not self.externalVirtualTargets and bool(self.ownVirtualTargets)


def classifyBlackout(activeTargets) -> BlackoutState:
    return BlackoutState(tuple(activeTargets))


def shouldDeferToExternalBlackout(state: BlackoutState, uuProcessRunning) -> bool:
    """是否应沿用外部远程软件正在维持的黑屏。

    uuProcessRunning 为 True/False/None（未知）。只有明确确认 UU 进程不存在（False）
    且活动虚拟屏全部属于 UU 时，才把该状态视为残留黑屏并恢复物理屏；未知按仍存在处理。
    """
    if not state.isManagedByExternalDisplay:
        return False
    external = state.externalVirtualTargets
    if external and all(isUuVirtualTarget(t) for t in external) and uuProcessRunning is False:
        return False
    return True


def isRemoteMouseDevice(deviceName: str) -> bool:
    """判断 Raw Input 鼠标设备是否来自 UU 远程的虚拟输入设备。"""
    if not deviceName:
        return True
    text = deviceName.lower()
    return any(marker in text for marker in _REMOTE_MOUSE_MARKERS)


def isKnownLocalInputDevice(deviceName: str, knownLocalNames, unknownIsRemote: bool) -> bool:
    """只接受已确认的本机键盘/鼠标；UU 存在时，黑屏期间新出现的未知设备按远程处理。"""
    if isRemoteMouseDevice(deviceName):
        return False
    if deviceName in knownLocalNames:
        return True
    return not unknownIsRemote


isKnownLocalMouseDevice = isKnownLocalInputDevice


def shouldUseMouseWake(hasRawInput: bool, uuRemotePresent: bool) -> bool:
    """Raw Input 可用时优先按本机鼠标唤醒；不可用且存在 UU 时禁用鼠标唤醒以防远程误唤醒。"""
    return hasRawInput or not uuRemotePresent


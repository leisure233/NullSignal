"""
file: win32utils.py
description: Win32 API、系统电源、虚拟显示驱动与 UU 远程兼容的黑屏流程
copyright: Copyright (c) 2026 IYATT-yx.
           Licensed under the MIT License. See LICENSE file in the project root for full license information.
"""
import os
import time
import threading
import subprocess
import ctypes

from config import getDriverDir
from displaypolicy import (
    isOwnVirtualTarget,
    isPhysicalTarget,
    isUuVirtualTarget,
    isVirtualTarget,
    shouldDeferToExternalBlackout,
    shouldUseMouseWake,
)
from displaymanager import (
    activateOnlyTarget,
    getCurrentBlackoutState,
    queryAvailableTargets,
    restoreDisplayTargets,
)
from localinput import LocalMouseMonitor

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

esContinuous = 0x80000000
esSystemRequired = 0x00000001

TOPOLOGY_POLL_INTERVAL = 0.25
UU_RELEASE_STABLE_SECONDS = 1.2
UU_PROCESS_POLL_INTERVAL = 1.0


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _hiddenStartupInfo():
    startupInfo = subprocess.STARTUPINFO()
    startupInfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    return startupInfo


def verifyDriverFiles():
    """检查驱动文件夹和关键文件是否存在。"""
    drvDir = getDriverDir()
    requiredFiles = ["deviceinstaller64.exe", "usbmmIdd.inf"]

    if not os.path.exists(drvDir):
        return False, f"未找到驱动目录: {drvDir}"

    for fileName in requiredFiles:
        filePath = os.path.join(drvDir, fileName)
        if not os.path.exists(filePath):
            return False, f"驱动关键文件缺失: {fileName}\n路径: {filePath}"

    return True, ""


def isDriverInstalled():
    """检查系统中是否已经存在 usbmmidd 设备节点。"""
    try:
        result = subprocess.run(
            ["pnputil", "/enum-devices", "/deviceid", "usbmmidd"],
            capture_output=True,
            text=True,
            encoding="oem",
            startupinfo=_hiddenStartupInfo(),
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        )

        output = result.stdout.lower()
        if "usb mobile monitor" in output:
            return True
    except Exception as e:
        print(f"pnputil 驱动检查异常: {e}")

    return False


def runCmd(cmd, cwdDir):
    try:
        return subprocess.run(
            cmd, shell=True, cwd=cwdDir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=20,
        )
    except subprocess.TimeoutExpired:
        return None


def enableVirtualDisplay(onProgress=None):
    """挂载/激活虚拟屏。"""
    drvDir = getDriverDir()

    if not isDriverInstalled():
        filesOk, errText = verifyDriverFiles()
        if not filesOk:
            raise FileNotFoundError(errText)

        if onProgress:
            onProgress("首次运行，正在向系统注入虚拟显示驱动...")
        runCmd("deviceinstaller64.exe install usbmmidd.inf usbmmidd", drvDir)

    if onProgress:
        onProgress("正在激活虚拟显示屏...")
    runCmd("deviceinstaller64.exe enableidd 1", drvDir)


def disableVirtualDisplay():
    """关闭虚拟显示屏。"""
    drvDir = getDriverDir()
    if os.path.exists(drvDir):
        runCmd("deviceinstaller64.exe enableidd 0", drvDir)


def isUuRemotePresent():
    """检测 UU 远程相关进程是否存在。返回 True/False；检测失败返回 None（未知）。"""
    try:
        output = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            text=True,
            encoding="oem",
            startupinfo=_hiddenStartupInfo(),
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=5,
        ).lower()
        return any(name in output for name in ("gameviewer", "mumuremote", "uuyc"))
    except Exception:
        # 未知不能当作“已退出”，否则可能在 UU 隐私黑屏期间误抢显示拓扑。
        return None


def _findOwnVirtualTarget():
    for target in queryAvailableTargets():
        if isOwnVirtualTarget(target):
            return target
    return None


def _waitForOwnVirtualTarget(timeout: float = 4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        target = _findOwnVirtualTarget()
        if target is not None:
            return target
        time.sleep(0.2)
    return None


def forceRestorePhysicalDisplays():
    """用户显式强制恢复物理显示器（覆盖 UU 隐私黑屏或清理残留虚拟屏）。"""
    restoreDisplayTargets(())
    disableVirtualDisplay()


def executeBlackoutSequence(
    onProgressCallback=None,
    onCompleteCallback=None,
    onErrorCallback=None,
    onStateCallback=None,
    stopEvent=None,
    forceRestoreEvent=None,
):
    """黑屏核心逻辑：识别 UU 接管 -> 精确切到虚拟屏 -> 监听本机唤醒/显式停止。"""
    stopEvent = stopEvent or threading.Event()
    forceRestoreEvent = forceRestoreEvent or threading.Event()

    def report(text, color="orange"):
        if onProgressCallback:
            onProgressCallback(text, color)

    def notifyState(state):
        if onStateCallback:
            onStateCallback(state)

    def worker():
        kernel32.SetThreadExecutionState(esContinuous | esSystemRequired)
        originalTargets = None
        ownVirtualPrepared = False
        uuManaged = False
        mouseMonitor = None
        uuPresent = isUuRemotePresent()

        def takeOverOwnBlackout(currentState):
            nonlocal originalTargets, ownVirtualPrepared, uuManaged
            if originalTargets is None:
                originalTargets = tuple(t for t in currentState.activeTargets if isPhysicalTarget(t))
            ownTarget = _findOwnVirtualTarget()
            if ownTarget is None:
                enableVirtualDisplay(onProgress=onProgressCallback)
                ownTarget = _waitForOwnVirtualTarget()
            if ownTarget is None:
                raise RuntimeError("重新接管黑屏失败：虚拟显示屏未就绪。")
            ownVirtualPrepared = True
            activateOnlyTarget(ownTarget.key)
            uuManaged = False
            notifyState("ownBlackout")
            if mouseMonitor is not None:
                mouseMonitor.clearActivity()
            report("已恢复硬件黑屏（本机键盘/鼠标操作或按快捷键可退出）")

        try:
            state = getCurrentBlackoutState()
            if shouldDeferToExternalBlackout(state, uuPresent):
                # UU 的“关闭显示屏”等隐私模式已经在承载桌面：直接接管状态，不碰显示拓扑。
                uuManaged = True
                notifyState("uuManaged")
                if state.isManagedByUu:
                    report("UU远程正在关闭主机显示屏，本工具保持硬件黑屏")
                else:
                    report("检测到远程虚拟屏正在承载桌面，保持现有硬件黑屏")
            else:
                if state.uuVirtualTargets and uuPresent is False:
                    # UU 进程已不存在但虚拟屏残留：恢复时只恢复物理屏，不复活残留虚拟屏。
                    originalTargets = tuple(t for t in state.activeTargets if isPhysicalTarget(t))
                else:
                    originalTargets = tuple(state.activeTargets)
                notifyState("ownBlackout")
                if not state.isManagedByOwnVirtualDisplay:
                    ownTarget = _findOwnVirtualTarget()
                    if ownTarget is None:
                        enableVirtualDisplay(onProgress=onProgressCallback)
                        ownTarget = _waitForOwnVirtualTarget()
                    if ownTarget is None:
                        raise RuntimeError("虚拟显示屏未能就绪，请确认 usbmmidd_v2 驱动已正确安装。")
                    ownVirtualPrepared = True
                    report("正在关闭物理显示器并将桌面切换到虚拟屏...")
                    activateOnlyTarget(ownTarget.key)
                else:
                    # 上次异常退出遗留的 usbmmidd 黑屏：复用并纳入本次管理。
                    ownVirtualPrepared = True
                    report("检测到已存在的虚拟屏黑屏，继续接管...")

                uuPresent = isUuRemotePresent()
                afterState = getCurrentBlackoutState()
                if shouldDeferToExternalBlackout(afterState, uuPresent):
                    uuManaged = True
                    notifyState("uuManaged")
                    report("UU远程已接管黑屏，主机物理屏保持关闭")
                elif afterState.hasPhysicalDisplay or not afterState.isHostBlackedOut:
                    raise RuntimeError("切换后物理显示器仍处于活动状态，硬件黑屏未生效。")
                else:
                    report("已进入硬件黑屏（本机键盘/鼠标操作或按快捷键可退出）")

            mouseMonitor = LocalMouseMonitor()
            uuPresentOrUnknown = uuPresent is not False
            hasRawInput = mouseMonitor.start(unknownIsRemote=uuPresentOrUnknown)
            mouseMonitor.clearActivity()
            useMouseWake = shouldUseMouseWake(hasRawInput, uuPresentOrUnknown)
            if not useMouseWake:
                report("UU远程正在运行，已禁用键鼠唤醒；请按快捷键或使用托盘恢复", "orange")

            lastPos = POINT()
            user32.GetCursorPos(ctypes.byref(lastPos))
            lastTopologyCheck = time.monotonic()
            lastUuCheck = lastTopologyCheck
            releaseCandidateSince = None
            releaseWaitingReported = False

            while not stopEvent.is_set():
                time.sleep(0.1)
                now = time.monotonic()

                if now - lastUuCheck >= UU_PROCESS_POLL_INTERVAL:
                    uuPresent = isUuRemotePresent()
                    lastUuCheck = now
                    if mouseMonitor is not None:
                        mouseMonitor.setUnknownIsRemote(uuPresent is not False)

                # 远程软件可能在连接、断开或切换隐私模式时改动显示拓扑。
                if now - lastTopologyCheck >= TOPOLOGY_POLL_INTERVAL:
                    lastTopologyCheck = now
                    currentState = getCurrentBlackoutState()
                    externalManaged = shouldDeferToExternalBlackout(currentState, uuPresent)
                    if externalManaged:
                        releaseCandidateSince = None
                        releaseWaitingReported = False
                        if mouseMonitor is not None:
                            mouseMonitor.setUnknownIsRemote(True)
                        if not uuManaged:
                            uuManaged = True
                            notifyState("uuManaged")
                            report("UU远程已接管黑屏，主机物理屏保持关闭")
                    else:
                        needsTakeover = (
                            uuManaged
                            or currentState.hasPhysicalDisplay
                            or not currentState.isHostBlackedOut
                        )
                        if not needsTakeover:
                            releaseCandidateSince = None
                            releaseWaitingReported = False
                        elif stopEvent.is_set():
                            break
                        else:
                            # UU 开启/退出隐私模式时会短暂出现“UU 虚拟屏 + 物理屏”或空拓扑，
                            # 需等待状态稳定后再接管，避免双方反复抢显示器。
                            uuPossible = bool(currentState.uuVirtualTargets) or uuPresent
                            readyForTakeover = True
                            if uuPossible:
                                if releaseCandidateSince is None:
                                    releaseCandidateSince = now
                                if now - releaseCandidateSince < UU_RELEASE_STABLE_SECONDS:
                                    readyForTakeover = False
                                    if not releaseWaitingReported:
                                        report("检测到显示模式切换，等待 UU 远程稳定后再接管...")
                                        releaseWaitingReported = True
                            if readyForTakeover and currentState.uuVirtualTargets:
                                # 接管前再确认一次 UU 状态；检测失败（未知）时继续等待，不抢拓扑。
                                uuPresent = isUuRemotePresent()
                                if mouseMonitor is not None:
                                    mouseMonitor.setUnknownIsRemote(uuPresent is not False)
                                if uuPresent is None:
                                    readyForTakeover = False
                                    if not releaseWaitingReported:
                                        report("无法确认 UU 远程状态，继续等待后再接管...")
                                        releaseWaitingReported = True
                            if readyForTakeover:
                                releaseCandidateSince = None
                                releaseWaitingReported = False
                                report("UU远程已释放黑屏，正在重新关闭物理显示器...")
                                takeOverOwnBlackout(currentState)

                currentPos = POINT()
                user32.GetCursorPos(ctypes.byref(currentPos))

                if uuManaged:
                    # UU 隐私黑屏期间远程鼠标会移动光标；此时只允许显式停止，绝不点亮物理屏。
                    lastPos = currentPos
                    continue

                moved = abs(currentPos.x - lastPos.x) > 5 or abs(currentPos.y - lastPos.y) > 5
                localInput = False
                if useMouseWake:
                    if hasRawInput:
                        # 键盘按下、鼠标移动/按键都会刷新本机输入时间戳，不依赖光标是否移动。
                        localInput = mouseMonitor.hasRecentLocalActivity()
                    else:
                        # Raw Input 不可用且本机没有 UU 进程时，保持旧版鼠标唤醒行为。
                        localInput = moved
                if localInput:
                    report("检测到本机键盘/鼠标动作，正在恢复显示...")
                    break
                lastPos = currentPos

        except Exception as e:
            if onErrorCallback:
                onErrorCallback(str(e))
        finally:
            cleanupSucceeded = True
            if mouseMonitor is not None:
                try:
                    mouseMonitor.stop()
                except Exception:
                    pass

            try:
                currentState = getCurrentBlackoutState()
                forceRestore = forceRestoreEvent.is_set()
                uuPresentNow = isUuRemotePresent()
                externalStillManaged = (
                    not forceRestore and shouldDeferToExternalBlackout(currentState, uuPresentNow)
                )
                if externalStillManaged:
                    # 远程软件仍在关闭物理屏：只清理本工具自己的虚拟屏，绝不恢复物理显示。
                    if ownVirtualPrepared:
                        report("UU远程仍在保持黑屏，跳过恢复物理显示器...")
                        disableVirtualDisplay()
                        ownVirtualPrepared = False
                    report("已退出本工具，硬件黑屏仍由远程软件保持")
                else:
                    needsRestore = (
                        ownVirtualPrepared
                        or originalTargets is not None
                        or currentState.isManagedByExternalDisplay
                    )
                    if needsRestore:
                        report("正在恢复物理显示器...")
                        # 保留黑屏期间 UU 新增且仍活动的外部虚拟屏，避免退出时误关 UU 的扩展屏。
                        restoreTargets = list(originalTargets or ())
                        for target in currentState.activeTargets:
                            if not isVirtualTarget(target) or isOwnVirtualTarget(target):
                                continue
                            if isUuVirtualTarget(target) and not uuPresentNow:
                                continue
                            if target not in restoreTargets:
                                restoreTargets.append(target)
                        restoreDisplayTargets(tuple(restoreTargets))
                    if ownVirtualPrepared:
                        report("正在清理虚拟设备...")
                        disableVirtualDisplay()
                        ownVirtualPrepared = False
            except Exception as e:
                cleanupSucceeded = False
                # 恢复失败时保留虚拟屏，避免本地/远程同时无画面可操作。
                if onErrorCallback:
                    onErrorCallback(f"恢复显示失败: {e}")

            kernel32.SetThreadExecutionState(esContinuous)
            if onCompleteCallback:
                onCompleteCallback(cleanupSucceeded)

    thread = threading.Thread(target=worker, name="NullSignalBlackout", daemon=True)
    thread.start()
    return thread

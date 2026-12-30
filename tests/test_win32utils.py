import threading

import win32utils
from displaypolicy import DisplayTarget, classifyBlackout


PHYSICAL = DisplayTarget(
    key=(1, 0, 512), targetId=512, sourceName="\\\\.\\DISPLAY1",
    adapterName="AMD Radeon 780M", adapterId=r"PCI\VEN_1002&DEV_15BF", active=True, available=True,
)
OWN = DisplayTarget(
    key=(3, 0, 256), targetId=256, sourceName="\\\\.\\DISPLAY46",
    adapterName="USB Mobile Monitor Virtual Display", adapterId="usbmmidd", active=True, available=True,
)
UU = DisplayTarget(
    key=(2, 0, 256), targetId=256, sourceName="\\\\.\\DISPLAY50",
    adapterName="GameViewer Virtual Display Adapter", adapterId=r"Root\GameViewerIddDriver", active=True, available=True,
)


class FakeMonitor:
    activityAfterClear = False

    def __init__(self):
        self.available = True
        self.stopped = False
        self.recentLocalActivity = False

    def start(self, timeout=2.0, unknownIsRemote=False):
        self.unknownIsRemote = unknownIsRemote
        return True

    def stop(self):
        self.stopped = True

    def setUnknownIsRemote(self, value):
        self.unknownIsRemote = bool(value)

    def clearActivity(self):
        self.recentLocalActivity = self.activityAfterClear

    def hasRecentLocalActivity(self, maxAge=0.75):
        return self.recentLocalActivity


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def installFakes(monkeypatch, states, uuPresent=True):
    calls = {
        "enable": 0, "disable": 0, "activate": [], "restore": [],
        "complete": 0, "cleanupSuccess": [], "errors": [], "progress": [],
    }
    iterator = iter(states)

    def currentState():
        return next(iterator)

    monkeypatch.setattr(win32utils, "getCurrentBlackoutState", currentState)
    monkeypatch.setattr(win32utils, "LocalMouseMonitor", FakeMonitor)
    monkeypatch.setattr(win32utils, "isUuRemotePresent", lambda: uuPresent)
    monkeypatch.setattr(win32utils, "_findOwnVirtualTarget", lambda: OWN)
    monkeypatch.setattr(win32utils, "enableVirtualDisplay", lambda onProgress=None: calls.__setitem__("enable", calls["enable"] + 1))
    monkeypatch.setattr(win32utils, "disableVirtualDisplay", lambda: calls.__setitem__("disable", calls["disable"] + 1))
    monkeypatch.setattr(win32utils, "activateOnlyTarget", lambda key: calls["activate"].append(key))
    monkeypatch.setattr(win32utils, "restoreDisplayTargets", lambda targets: calls["restore"].append(tuple(targets)))

    def progress(text, color="orange"):
        calls["progress"].append(text)

    def complete(success=True):
        calls["complete"] += 1
        calls["cleanupSuccess"].append(success)

    def error(message):
        calls["errors"].append(message)

    return calls, progress, complete, error


def test_uu_managed_blackout_does_not_touch_display_topology(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch, [classifyBlackout([UU]), classifyBlackout([UU])], uuPresent=True
    )
    stop = threading.Event()
    stop.set()
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["enable"] == 0
    assert calls["activate"] == []
    assert calls["restore"] == []
    assert calls["disable"] == 0
    assert calls["errors"] == []
    assert calls["complete"] == 1
    assert any("UU远程" in text for text in calls["progress"])


def test_unknown_uu_process_state_still_defers_to_external_blackout(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch, [classifyBlackout([UU]), classifyBlackout([UU])], uuPresent=None
    )
    stop = threading.Event()
    stop.set()
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["enable"] == 0
    assert calls["activate"] == []
    assert calls["restore"] == []
    assert calls["disable"] == 0
    assert calls["errors"] == []


def test_own_blackout_restores_original_physical_display_on_stop(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch,
        [classifyBlackout([PHYSICAL]), classifyBlackout([OWN]), classifyBlackout([OWN])],
        uuPresent=False,
    )
    targets = iter([None, OWN])
    monkeypatch.setattr(win32utils, "_findOwnVirtualTarget", lambda: next(targets))
    stop = threading.Event()
    stop.set()
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["enable"] == 1
    assert calls["activate"] == [OWN.key]
    assert calls["restore"] == [(PHYSICAL,)]
    assert calls["disable"] == 1
    assert calls["errors"] == []
    assert calls["complete"] == 1


def test_local_keyboard_or_mouse_activity_wakes_without_cursor_movement(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch,
        [classifyBlackout([PHYSICAL]), classifyBlackout([OWN]), classifyBlackout([OWN])],
        uuPresent=False,
    )
    monkeypatch.setattr(FakeMonitor, "activityAfterClear", True)
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["activate"] == [OWN.key]
    assert calls["restore"] == [(PHYSICAL,)]
    assert calls["disable"] == 1
    assert calls["errors"] == []
    assert calls["cleanupSuccess"] == [True]
    assert any("本机键盘/鼠标动作" in text for text in calls["progress"])


def test_uu_takeover_during_blackout_skips_physical_restore(monkeypatch):
    stop = threading.Event()

    def externalState():
        stop.set()
        return classifyBlackout([UU])

    calls, progress, complete, error = installFakes(monkeypatch, [], uuPresent=True)
    reads = {"n": 0}

    def currentState():
        reads["n"] += 1
        if reads["n"] == 1:
            return classifyBlackout([PHYSICAL])
        if reads["n"] == 2:
            return classifyBlackout([OWN])
        if reads["n"] == 3:
            return externalState()
        return classifyBlackout([UU])

    monkeypatch.setattr(win32utils, "getCurrentBlackoutState", currentState)
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(3.0)
    assert not thread.is_alive()
    assert reads["n"] >= 4
    assert calls["activate"] == [OWN.key]
    assert calls["restore"] == []
    assert calls["disable"] == 1
    assert calls["errors"] == []
    assert any("UU远程已接管黑屏" in text for text in calls["progress"])
    assert calls["complete"] == 1


def test_uu_transition_state_waits_before_taking_over(monkeypatch):
    clock = FakeClock()
    monkeypatch.setattr(win32utils, "time", clock)
    stop = threading.Event()
    reads = {"n": 0}

    def currentState():
        reads["n"] += 1
        if reads["n"] == 1:
            return classifyBlackout([PHYSICAL])
        if reads["n"] == 2:
            return classifyBlackout([OWN])
        if reads["n"] <= 6:
            # UU 正在建立隐私黑屏：其虚拟屏已出现，物理屏尚未关闭。
            return classifyBlackout([UU, PHYSICAL])
        stop.set()
        return classifyBlackout([UU])

    calls, progress, complete, error = installFakes(monkeypatch, [], uuPresent=True)
    monkeypatch.setattr(win32utils, "getCurrentBlackoutState", currentState)
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(3.0)
    assert not thread.is_alive()
    assert calls["activate"] == [OWN.key]  # 过渡期没有重复抢占拓扑
    assert calls["restore"] == []
    assert calls["errors"] == []
    assert any("等待 UU 远程稳定" in text for text in calls["progress"])


def test_residual_uu_virtual_without_process_is_restored(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch,
        [classifyBlackout([UU]), classifyBlackout([OWN]), classifyBlackout([OWN])],
        uuPresent=False,
    )
    stop = threading.Event()
    stop.set()
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["activate"] == [OWN.key]
    assert calls["restore"] == [()]  # 不把残留的 UU 虚拟屏当作原始物理布局
    assert calls["disable"] == 1
    assert calls["errors"] == []


def test_force_restore_overrides_uu_managed_blackout(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch, [classifyBlackout([UU]), classifyBlackout([UU])], uuPresent=True
    )
    stop = threading.Event()
    stop.set()
    force = threading.Event()
    force.set()
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error,
        stopEvent=stop, forceRestoreEvent=force,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["restore"] == [(UU,)]
    assert calls["errors"] == []


def test_restore_keeps_uu_virtual_display_added_during_blackout(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch,
        [
            classifyBlackout([PHYSICAL]),
            classifyBlackout([OWN]),
            classifyBlackout([UU, PHYSICAL]),
        ],
        uuPresent=True,
    )
    stop = threading.Event()
    stop.set()
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["restore"] == [(PHYSICAL, UU)]
    assert calls["disable"] == 1
    assert calls["errors"] == []


def test_restore_failure_keeps_virtual_display_active(monkeypatch):
    calls, progress, complete, error = installFakes(
        monkeypatch,
        [classifyBlackout([PHYSICAL]), classifyBlackout([OWN]), classifyBlackout([OWN])],
        uuPresent=False,
    )

    def failingRestore(targets):
        raise RuntimeError("物理屏未恢复")

    monkeypatch.setattr(win32utils, "restoreDisplayTargets", failingRestore)
    stop = threading.Event()
    stop.set()
    thread = win32utils.executeBlackoutSequence(
        onProgressCallback=progress, onCompleteCallback=complete, onErrorCallback=error, stopEvent=stop,
    )
    thread.join(2.0)
    assert not thread.is_alive()
    assert calls["disable"] == 0
    assert any("恢复显示失败" in message for message in calls["errors"])
    assert calls["complete"] == 1
    assert calls["cleanupSuccess"] == [False]


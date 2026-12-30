import sys
import types

import pytest


class FakeButton:
    def __init__(self, text=""):
        self.text = text
        self.state = "normal"
        self.invokes = 0

    def config(self, **kwargs):
        if "text" in kwargs:
            self.text = kwargs["text"]
        if "state" in kwargs:
            self.state = kwargs["state"]

    def invoke(self):
        self.invokes += 1


class FakeLabel:
    def __init__(self):
        self.text = ""
        self.color = ""

    def config(self, **kwargs):
        if "text" in kwargs:
            self.text = kwargs["text"]
        if "foreground" in kwargs:
            self.color = kwargs["foreground"]


class FakeRoot:
    def __init__(self):
        self.scheduled = []
        self.destroyed = False

    def after(self, delay, callback, *args):
        self.scheduled.append((delay, callback, args))

    def update_idletasks(self):
        pass

    def destroy(self):
        self.destroyed = True


class FakeHotkey:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakeTray:
    def __init__(self):
        self.stopped = False

    def stopSystemTray(self):
        self.stopped = True


@pytest.fixture
def ui(monkeypatch):
    pystray = types.ModuleType("pystray")

    class MenuItem:
        def __init__(self, *args, **kwargs):
            pass

    class Menu:
        def __init__(self, *args, **kwargs):
            pass

    pystray.MenuItem = MenuItem
    pystray.Menu = Menu
    monkeypatch.setitem(sys.modules, "pystray", pystray)

    pystartup = types.ModuleType("pystartup")

    class StartupManager:
        MODE_TASK_SCHEDULER = 1

    pystartup.StartupManager = StartupManager
    monkeypatch.setitem(sys.modules, "pystartup", pystartup)

    systemtray = types.ModuleType("systemtray")
    systemtray.SystemTray = object
    monkeypatch.setitem(sys.modules, "systemtray", systemtray)

    sys.modules.pop("ui", None)
    import ui as uiModule
    yield uiModule
    sys.modules.pop("ui", None)


def makeApp(ui):
    app = ui.NullSignalApp.__new__(ui.NullSignalApp)
    app.root = FakeRoot()
    app.sleepButton = FakeButton(" 触发硬件黑屏(Ctrl+Shift+Alt+A) ")
    app.statusLabel = FakeLabel()
    app.hotkey = FakeHotkey()
    app.systemTray = FakeTray()
    app.isRunningBlackout = False
    app.blackoutStopEvent = None
    app.forceRestoreEvent = None
    app.blackoutThread = None
    app._quitting = False
    app._cleanupFailed = False
    app._forceRestoreInProgress = False
    return app


def test_hotkey_toggle_starts_and_stops_blackout(ui, monkeypatch):
    app = makeApp(ui)
    calls = []

    def fakeExecute(**kwargs):
        calls.append(kwargs)
        return "thread"

    monkeypatch.setattr(ui, "executeBlackoutSequence", fakeExecute)
    app.toggleBlackout()
    assert app.isRunningBlackout
    assert app.blackoutStopEvent is not None
    assert "恢复显示" in app.sleepButton.text
    assert len(calls) == 1
    assert calls[0]["stopEvent"] is app.blackoutStopEvent
    assert calls[0]["forceRestoreEvent"] is app.forceRestoreEvent

    app.toggleBlackout()
    assert app.blackoutStopEvent.is_set()
    assert app.sleepButton.state == "disabled"
    assert "正在恢复" in app.sleepButton.text

    app.resetUiState()
    assert not app.isRunningBlackout
    assert app.sleepButton.state == "normal"
    assert "触发硬件黑屏" in app.sleepButton.text


def test_force_restore_sets_flag_and_requests_stop(ui):
    app = makeApp(ui)
    app.isRunningBlackout = True
    app.blackoutStopEvent = __import__("threading").Event()
    app.forceRestoreEvent = __import__("threading").Event()
    app.forceRestoreBlackout()
    assert app.blackoutStopEvent.is_set()
    assert app.forceRestoreEvent.is_set()
    assert app.sleepButton.state == "disabled"


def test_failed_force_restore_blocks_quit_until_retry_succeeds(ui, monkeypatch):
    app = makeApp(ui)
    errors = []
    warnings = []
    monkeypatch.setattr(ui.messagebox, "showerror", lambda title, text: errors.append((title, text)))
    monkeypatch.setattr(ui.messagebox, "showwarning", lambda title, text: warnings.append((title, text)))
    app._forceRestoreInProgress = True
    app._beginQuit()
    assert app._quitting
    assert not app.root.destroyed

    app._onForceRestoreFailure(RuntimeError("物理屏未恢复"))
    assert app._cleanupFailed
    assert not app._forceRestoreInProgress
    assert not app.root.destroyed
    assert errors

    app._waitForForceRestoreQuit()
    assert not app.root.destroyed
    assert not app._quitting

    app._beginQuit()
    assert not app.root.destroyed
    assert warnings

    app._onForceRestoreSuccess()
    assert not app._cleanupFailed
    app._beginQuit()
    assert app.root.destroyed


def test_quit_waits_for_blackout_cleanup_before_destroy(ui):
    app = makeApp(ui)
    app.isRunningBlackout = True
    app.blackoutStopEvent = __import__("threading").Event()
    app._beginQuit()
    assert app._quitting
    assert app.blackoutStopEvent.is_set()
    assert not app.root.destroyed
    assert any(callback == app._waitForQuit for _, callback, _ in app.root.scheduled)

    app._waitForQuit()  # 恢复尚未完成时必须继续等待，不能销毁窗口
    assert not app.root.destroyed

    app.resetUiState()  # 模拟工作线程已完成恢复
    app._waitForQuit()
    assert app.root.destroyed
    assert app.hotkey.stopped
    assert app.systemTray.stopped


def test_cleanup_failure_blocks_quit_and_offers_retry(ui, monkeypatch):
    app = makeApp(ui)
    warnings = []
    monkeypatch.setattr(ui.messagebox, "showwarning", lambda title, text: warnings.append((title, text)))
    app.isRunningBlackout = True
    app.blackoutStopEvent = __import__("threading").Event()
    app._quitting = True

    app._onBlackoutFinished(False)
    assert app._cleanupFailed
    assert not app.isRunningBlackout
    assert not app._quitting
    assert not app.root.destroyed
    assert app.sleepButton.state == "normal"
    assert "重试恢复物理显示器" in app.sleepButton.text
    assert warnings  # 退出过程中失败必须明确提示

    app._waitForQuit()
    app._beginQuit()
    assert not app.root.destroyed
    assert len(warnings) >= 2

    # 重试按钮走强制恢复，成功后清除失败状态并允许退出。
    calls = []
    monkeypatch.setattr(ui.threading, "Thread", lambda **kwargs: type("T", (), {"start": lambda self: calls.append(kwargs)})())
    app.toggleBlackout()
    assert len(calls) == 1
    app._forceRestoreInProgress = True
    app._onForceRestoreSuccess()
    assert not app._cleanupFailed
    assert "触发硬件黑屏" in app.sleepButton.text

    app._beginQuit()
    assert app.root.destroyed


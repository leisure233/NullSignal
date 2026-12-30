import localinput
from localinput import LocalMouseMonitor


def test_device_change_does_not_add_unknown_device_when_uu_present(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = True
    monitor._knownLocalNames = {"mouse-a", "mouse-b"}
    monitor._deviceCache = {123: False}
    monkeypatch.setattr(localinput, "listRawMouseDeviceNames", lambda: {"mouse-b", "unknown-new"})
    monitor._handleDeviceChange()
    assert monitor._knownLocalNames == {"mouse-b"}
    assert monitor._deviceCache == {}


def test_device_change_adds_new_local_mouse_when_no_uu(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = False
    monitor._knownLocalNames = {"mouse-a"}
    monitor._baselineLocalNames = {"mouse-a"}
    monkeypatch.setattr(
        localinput, "listRawMouseDeviceNames",
        lambda: {"mouse-a", "mouse-b", r"\\?\HID#UUYCInput#1"},
    )
    monitor._handleDeviceChange()
    assert monitor._knownLocalNames == {"mouse-a", "mouse-b"}


def test_set_unknown_remote_removes_devices_added_after_start(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = False
    monitor._baselineLocalNames = {"mouse-a"}
    monitor._knownLocalNames = {"mouse-a", "unknown-device"}
    monitor._deviceCache = {1: False}
    monkeypatch.setattr(
        localinput, "listRawMouseDeviceNames",
        lambda: {"mouse-a", "unknown-device"},
    )
    monitor.setUnknownIsRemote(True)
    assert monitor.unknownIsRemote
    assert monitor._knownLocalNames == {"mouse-a"}
    assert monitor._deviceCache == {}
    monitor.setUnknownIsRemote(False)
    assert monitor._knownLocalNames == {"mouse-a", "unknown-device"}


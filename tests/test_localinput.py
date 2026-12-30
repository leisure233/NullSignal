import ctypes
from ctypes import wintypes

import localinput
from localinput import LocalMouseMonitor


def _fakeKeyboardRawInput(monkeypatch, vkey=0x41, flags=0, message=None, device=123):
    data = localinput.RAWINPUTKEYBOARD()
    data.header.dwType = localinput.RIM_TYPEKEYBOARD
    data.header.dwSize = ctypes.sizeof(data)
    data.header.hDevice = device
    data.keyboard.VKey = vkey
    data.keyboard.Flags = flags
    data.keyboard.Message = localinput.WM_KEYDOWN if message is None else message
    raw = ctypes.string_at(ctypes.addressof(data), ctypes.sizeof(data))

    def fakeGetRawInputData(hRawInput, command, pData, pcbSize, headerSize):
        size = ctypes.cast(pcbSize, ctypes.POINTER(wintypes.UINT)).contents
        if not pData:
            size.value = len(raw)
            return 0
        ctypes.memmove(pData, raw, len(raw))
        return len(raw)

    monkeypatch.setattr(localinput.user32, "GetRawInputData", fakeGetRawInputData)
    monkeypatch.setattr(localinput, "rawInputDeviceName", lambda handle: "keyboard-a")


def test_local_keyboard_keydown_marks_activity(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = True
    monitor._knownLocalNames = {"keyboard-a"}
    _fakeKeyboardRawInput(monkeypatch)
    monitor._handleInput(999)
    assert monitor.hasRecentLocalActivity()


def test_keyboard_keyup_or_injected_event_does_not_wake(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = True
    monitor._knownLocalNames = {"keyboard-a"}
    _fakeKeyboardRawInput(monkeypatch, flags=localinput.RI_KEY_BREAK)
    monitor._handleInput(999)
    assert not monitor.hasRecentLocalActivity()

    _fakeKeyboardRawInput(monkeypatch, device=0)
    monitor._handleInput(999)
    assert not monitor.hasRecentLocalActivity()


def test_device_change_keeps_trusted_devices_that_temporarily_disappear(monkeypatch):
    # 长时间黑屏后 USB 键鼠可能因省电暂时从设备列表消失；重新出现时不能丢掉本机身份。
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = True
    monitor._baselineLocalNames = {"mouse-a", "keyboard-a"}
    monitor._knownLocalNames = {"mouse-a", "keyboard-a"}
    monitor._deviceCache = {123: False}
    monkeypatch.setattr(
        localinput, "listRawInputDeviceNames",
        lambda deviceType: {"mouse-a", "unknown-new"},
    )
    monitor._handleDeviceChange()
    assert monitor._knownLocalNames == {"mouse-a", "keyboard-a"}
    assert "unknown-new" not in monitor._knownLocalNames
    assert monitor._deviceCache == {}


def test_device_change_adds_new_local_mouse_when_no_uu(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = False
    monitor._knownLocalNames = {"mouse-a"}
    monitor._baselineLocalNames = {"mouse-a"}
    monkeypatch.setattr(
        localinput, "listRawInputDeviceNames",
        lambda deviceType: {"mouse-a", "mouse-b", r"\\?\HID#UUYCInput#1"},
    )
    monitor._handleDeviceChange()
    assert monitor._knownLocalNames == {"mouse-a", "mouse-b"}
    assert "mouse-b" in monitor._baselineLocalNames


def test_set_unknown_remote_removes_devices_added_after_start(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = False
    monitor._baselineLocalNames = {"mouse-a"}
    monitor._knownLocalNames = {"mouse-a", "unknown-device"}
    monitor._deviceCache = {1: False}
    monkeypatch.setattr(
        localinput, "listRawInputDeviceNames",
        lambda deviceType: {"mouse-a", "unknown-device"},
    )
    monitor.setUnknownIsRemote(True)
    assert monitor.unknownIsRemote
    assert monitor._knownLocalNames == {"mouse-a"}
    assert monitor._deviceCache == {}
    monitor.setUnknownIsRemote(False)
    assert monitor._knownLocalNames == {"mouse-a", "unknown-device"}


def test_set_unknown_remote_keeps_baseline_device_that_is_currently_asleep(monkeypatch):
    monitor = LocalMouseMonitor()
    monitor._unknownIsRemote = False
    monitor._baselineLocalNames = {"mouse-a", "keyboard-a"}
    monkeypatch.setattr(localinput, "listRawInputDeviceNames", lambda deviceType: {"mouse-a"})
    monitor.setUnknownIsRemote(True)
    assert monitor._knownLocalNames == {"mouse-a", "keyboard-a"}


def test_clear_activity_ignores_startup_click():
    monitor = LocalMouseMonitor()
    monitor._lastLocalActivity = 123.0
    monitor.clearActivity()
    assert not monitor.hasRecentLocalActivity()


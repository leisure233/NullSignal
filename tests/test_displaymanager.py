import ctypes

import displaymanager as dm
from displaypolicy import DisplayTarget


def makePath(targetId=256, adapterLow=3, sourceId=0, available=True, active=False):
    path = dm.DISPLAYCONFIG_PATH_INFO()
    path.sourceInfo.adapterId.LowPart = adapterLow
    path.sourceInfo.adapterId.HighPart = 0
    path.sourceInfo.id = sourceId
    path.targetInfo.adapterId.LowPart = adapterLow
    path.targetInfo.adapterId.HighPart = 0
    path.targetInfo.id = targetId
    path.targetInfo.targetAvailable = available
    path.targetInfo.statusFlags = 0x1234
    path.sourceInfo.statusFlags = 0x5678
    path.sourceInfo.modeInfoIdx = 1
    path.targetInfo.modeInfoIdx = 2
    path.flags = 1 if active else 0
    return path


def makeTarget(key, name, adapterId, source="\\\\.\\DISPLAY46"):
    return DisplayTarget(
        key=key, targetId=key[2], sourceName=source,
        adapterName=name, adapterId=adapterId, active=True, available=True,
    )


def test_make_active_clears_mode_and_status():
    path = makePath()
    active = dm._makeActive(path)
    assert active.flags & dm.DISPLAYCONFIG_PATH_ACTIVE
    assert active.sourceInfo.modeInfoIdx == dm.DISPLAYCONFIG_PATH_MODE_IDX_INVALID
    assert active.targetInfo.modeInfoIdx == dm.DISPLAYCONFIG_PATH_MODE_IDX_INVALID
    assert active.sourceInfo.statusFlags == 0
    assert active.targetInfo.statusFlags == 0
    assert path.flags == 0  # 不修改查询到的原对象


def test_find_available_path_prefers_original_source(monkeypatch):
    first = makePath(sourceId=0)
    preferred = makePath(sourceId=1)
    unavailable = makePath(sourceId=2, available=False)
    monkeypatch.setattr(dm, "_sourceNameForPath", lambda p: f"\\\\.\\DISPLAY{p.sourceInfo.id}")
    found = dm._findAvailablePath([first, preferred, unavailable], dm._targetKey(first), "\\\\.\\DISPLAY1")
    assert found is preferred


def test_set_paths_validates_then_applies(monkeypatch):
    calls = []

    def fakeSet(count, array, modeCount, modes, flags):
        calls.append(flags)
        return 0

    monkeypatch.setattr(dm.user32, "SetDisplayConfig", fakeSet)
    assert dm._setPaths([makePath()]) is True
    assert len(calls) == 2
    assert calls[0] & dm.SDC_VALIDATE
    assert not (calls[0] & dm.SDC_APPLY)
    assert calls[1] & dm.SDC_APPLY
    assert not (calls[1] & dm.SDC_VALIDATE)
    assert calls[0] & dm.SDC_USE_SUPPLIED_DISPLAY_CONFIG
    assert calls[0] & dm.SDC_ALLOW_CHANGES


def test_set_paths_validation_failure_does_not_apply(monkeypatch):
    calls = []

    def fakeSet(count, array, modeCount, modes, flags):
        calls.append(flags)
        return 87

    monkeypatch.setattr(dm.user32, "SetDisplayConfig", fakeSet)
    try:
        dm._setPaths([makePath()])
    except dm.DisplayConfigError as err:
        assert err.code == 87
    else:
        raise AssertionError("应当抛出 DisplayConfigError")
    assert len(calls) == 1


def test_activate_only_target_switches_exact_single_target(monkeypatch):
    path = makePath(targetId=256)
    applied = []
    monkeypatch.setattr(dm, "queryActiveTargets", lambda: [])
    monkeypatch.setattr(dm, "_queryPaths", lambda flags: [path])
    monkeypatch.setattr(dm, "_setPaths", lambda paths: applied.extend(paths) or True)
    monkeypatch.setattr(dm, "_waitForActiveKeys", lambda keys: True)
    assert dm.activateOnlyTarget(dm._targetKey(path)) is True
    assert len(applied) == 1
    assert dm._targetKey(applied[0]) == dm._targetKey(path)
    assert applied[0].flags & dm.DISPLAYCONFIG_PATH_ACTIVE


def test_activate_only_target_is_noop_when_already_exact(monkeypatch):
    target = makeTarget((3, 0, 256), "USB Mobile Monitor Virtual Display", "usbmmidd")
    monkeypatch.setattr(dm, "queryActiveTargets", lambda: [target])
    monkeypatch.setattr(dm, "_setPaths", lambda paths: (_ for _ in ()).throw(AssertionError("不应切换")))
    assert dm.activateOnlyTarget(target.key) is False


def test_restore_falls_back_to_physical_when_snapshot_has_only_own_virtual(monkeypatch):
    own = makeTarget((3, 0, 256), "USB Mobile Monitor Virtual Display", "usbmmidd")
    physical = makeTarget((1, 0, 512), "AMD Radeon 780M", r"PCI\VEN_1002&DEV_15BF", "\\\\.\\DISPLAY1")
    ownPath = makePath(targetId=256, adapterLow=3)
    physicalPath = makePath(targetId=512, adapterLow=1)
    applied = []
    monkeypatch.setattr(dm, "queryAvailableTargets", lambda: [own, physical])
    monkeypatch.setattr(dm, "_queryPaths", lambda flags: [ownPath, physicalPath])
    monkeypatch.setattr(dm, "_sourceNameForPath", lambda p: f"\\\\.\\DISPLAY{p.targetInfo.id}")
    monkeypatch.setattr(dm, "_setPaths", lambda paths: applied.extend(paths) or True)
    monkeypatch.setattr(dm, "_waitForPhysicalRestore", lambda keys: True)
    assert dm.restoreDisplayTargets([own]) is True
    assert [p.targetInfo.id for p in applied] == [512]


def test_restore_uses_original_physical_targets(monkeypatch):
    physical = makeTarget((1, 0, 512), "AMD Radeon 780M", r"PCI\VEN_1002&DEV_15BF", "\\\\.\\DISPLAY1")
    own = makeTarget((3, 0, 256), "USB Mobile Monitor Virtual Display", "usbmmidd")
    physicalPath = makePath(targetId=512, adapterLow=1)
    ownPath = makePath(targetId=256, adapterLow=3)
    applied = []
    monkeypatch.setattr(dm, "queryAvailableTargets", lambda: [own, physical])
    monkeypatch.setattr(dm, "_queryPaths", lambda flags: [ownPath, physicalPath])
    monkeypatch.setattr(dm, "_sourceNameForPath", lambda p: f"\\\\.\\DISPLAY{p.targetInfo.id}")
    monkeypatch.setattr(dm, "_setPaths", lambda paths: applied.extend(paths) or True)
    monkeypatch.setattr(dm, "_waitForPhysicalRestore", lambda keys: True)
    assert dm.restoreDisplayTargets([physical]) is True
    assert [p.targetInfo.id for p in applied] == [512]


def test_restore_raises_when_physical_display_does_not_come_back(monkeypatch):
    physical = makeTarget((1, 0, 512), "AMD Radeon 780M", r"PCI\VEN_1002&DEV_15BF", "\\\\.\\DISPLAY1")
    own = makeTarget((3, 0, 256), "USB Mobile Monitor Virtual Display", "usbmmidd")
    physicalPath = makePath(targetId=512, adapterLow=1)
    ownPath = makePath(targetId=256, adapterLow=3)
    monkeypatch.setattr(dm, "queryAvailableTargets", lambda: [own, physical])
    monkeypatch.setattr(dm, "_queryPaths", lambda flags: [ownPath, physicalPath])
    monkeypatch.setattr(dm, "_sourceNameForPath", lambda p: f"\\\\.\\DISPLAY{p.targetInfo.id}")
    monkeypatch.setattr(dm, "_setPaths", lambda paths: True)
    monkeypatch.setattr(dm, "_waitForPhysicalRestore", lambda keys: False)
    try:
        dm.restoreDisplayTargets([physical])
    except dm.DisplayConfigError as err:
        assert err.action == "确认物理显示器恢复"
    else:
        raise AssertionError("物理屏未恢复时必须抛出异常，不能继续禁用虚拟屏")


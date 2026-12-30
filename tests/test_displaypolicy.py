from displaypolicy import (
    DisplayTarget,
    classifyBlackout,
    isKnownLocalMouseDevice,
    isPhysicalTarget,
    isRemoteMouseDevice,
    isUuVirtualTarget,
    shouldDeferToExternalBlackout,
    shouldUseMouseWake,
)


def makeTarget(name, adapterId, key=(1, 0, 1)):
    return DisplayTarget(
        key=key, targetId=key[2], sourceName=f"\\\\.\\DISPLAY{key[2]}",
        adapterName=name, adapterId=adapterId, active=True, available=True,
    )


PHYSICAL = makeTarget("AMD Radeon 780M", r"PCI\VEN_1002&DEV_15BF", (1, 0, 512))
UU_VIRTUAL = makeTarget("GameViewer Virtual Display Adapter", r"Root\GameViewerIddDriver", (2, 0, 256))
OWN_VIRTUAL = makeTarget("USB Mobile Monitor Virtual Display", "usbmmidd", (3, 0, 256))


def test_physical_and_virtual_detection():
    assert isPhysicalTarget(PHYSICAL)
    assert not isPhysicalTarget(UU_VIRTUAL)
    assert isUuVirtualTarget(UU_VIRTUAL)
    assert not isUuVirtualTarget(OWN_VIRTUAL)


def test_uu_privacy_blackout_is_delegated():
    state = classifyBlackout([UU_VIRTUAL])
    assert state.isHostBlackedOut
    assert state.isManagedByExternalDisplay
    assert state.isManagedByUu
    assert not state.isManagedByOwnVirtualDisplay


def test_uu_virtual_with_physical_active_is_not_blackout():
    state = classifyBlackout([UU_VIRTUAL, PHYSICAL])
    assert state.hasPhysicalDisplay
    assert not state.isHostBlackedOut
    assert not state.isManagedByUu


def test_own_virtual_only_is_own_blackout():
    state = classifyBlackout([OWN_VIRTUAL])
    assert state.isManagedByOwnVirtualDisplay
    assert not state.isManagedByExternalDisplay
    assert not state.isManagedByUu


def test_own_and_uu_virtual_still_delegates_to_external_blackout():
    state = classifyBlackout([OWN_VIRTUAL, UU_VIRTUAL])
    assert state.isHostBlackedOut
    assert state.isManagedByExternalDisplay
    assert state.isManagedByUu


def test_remote_mouse_device_classification():
    assert isRemoteMouseDevice(r"\\?\HID#UUYCInput#1&2")
    assert isRemoteMouseDevice(r"\\?\HID#GameViewerVirtualMouse#3")
    assert isRemoteMouseDevice(r"\\?\ROOT#VIRTUAL#0000")
    assert isRemoteMouseDevice(r"\\?\HID#RDP_MOU#1")
    assert not isRemoteMouseDevice(r"\\?\HID#VID_046D&PID_C52B&Col01#7")
    assert isRemoteMouseDevice("")


def test_mouse_wake_fallback_policy():
    assert shouldUseMouseWake(True, True)
    assert shouldUseMouseWake(True, False)
    assert shouldUseMouseWake(False, False)
    assert not shouldUseMouseWake(False, True)


def test_unknown_mouse_device_is_remote_when_uu_is_present():
    known = {r"\\?\HID#linklook&Col01#1"}
    assert isKnownLocalMouseDevice(r"\\?\HID#linklook&Col01#1", known, True)
    assert not isKnownLocalMouseDevice(r"\\?\HID#NewDevice#9", known, True)
    assert isKnownLocalMouseDevice(r"\\?\HID#NewDevice#9", known, False)
    assert not isKnownLocalMouseDevice(r"\\?\HID#UUYCInput#1", known, False)


def test_external_blackout_liveness_distinguishes_uu_crash_residual():
    uu_state = classifyBlackout([UU_VIRTUAL])
    assert shouldDeferToExternalBlackout(uu_state, True)
    assert shouldDeferToExternalBlackout(uu_state, None)  # 检测失败/未知时按仍存在处理
    assert not shouldDeferToExternalBlackout(uu_state, False)
    own_state = classifyBlackout([OWN_VIRTUAL])
    assert not shouldDeferToExternalBlackout(own_state, True)
    physical_state = classifyBlackout([UU_VIRTUAL, PHYSICAL])
    assert not shouldDeferToExternalBlackout(physical_state, True)


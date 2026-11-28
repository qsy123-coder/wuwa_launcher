"""Read one NVIDIA DRS setting for a driver profile (prototype for P0/P1).

    py -3.12 tools/nvapi_drs_read.py --profile "Wuthering Waves" --setting 0xB0CC0875

All NvAPI entry points are resolved through NvAPI_QueryInterface, so nothing
here depends on the export table beyond `nvapi64.dll` itself.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes

NVAPI_OK = 0
NVAPI_PROFILE_NOT_FOUND = -137
NVAPI_SETTING_NOT_FOUND = -141

NVAPI_INITIALIZE = 0x0150E828
NVAPI_DRS_CREATE_SESSION = 0x0694D52E
NVAPI_DRS_DESTROY_SESSION = 0xDAD9CFF8
NVAPI_DRS_LOAD_SETTINGS = 0x375DBD6B
NVAPI_DRS_FIND_PROFILE_BY_NAME = 0x7E4A9A0B
NVAPI_DRS_GET_SETTING = 0x73BF8338

UNICODE_MAX = 2048
BINARY_MAX = 4096


class NvBinary(ctypes.Structure):
    _fields_ = [("valueLength", ctypes.c_uint), ("valueData", ctypes.c_ubyte * BINARY_MAX)]


class NvValue(ctypes.Union):
    _fields_ = [
        ("u32Value", ctypes.c_uint),
        ("s32Value", ctypes.c_int),
        ("binary", NvBinary),
    ]


class NvSetting(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint),
        ("settingId", ctypes.c_uint),
        ("settingType", ctypes.c_uint),
        ("settingLocation", ctypes.c_uint),
        ("isCurrentPredefined", ctypes.c_uint),
        ("isPredefinedValid", ctypes.c_uint),
        ("predefinedValue", NvValue),
        ("currentValue", NvValue),
    ]


class NvProfileName(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint), ("profileName", wintypes.WCHAR * UNICODE_MAX)]


def make_version(struct_type, version: int = 1) -> int:
    return ctypes.sizeof(struct_type) | (version << 16)


class NvApi:
    def __init__(self) -> None:
        self.lib = ctypes.WinDLL("nvapi64.dll")
        query = self.lib.nvapi_QueryInterface  # nvapi64.dll exports the lower-case name
        query.restype = ctypes.c_void_p
        query.argtypes = [ctypes.c_uint]
        self._query = query
        self._cache: dict[int, ctypes.CFUNCTYPE] = {}

    def fn(self, ident: int, restype=ctypes.c_int, argtypes=None):
        if ident not in self._cache:
            address = self._query(ident)
            if not address:
                raise RuntimeError(f"NvAPI_QueryInterface(0x{ident:08X}) returned NULL")
            proto = ctypes.WINFUNCTYPE(
                restype, *(argtypes if argtypes is not None else [ctypes.c_void_p] * 4)
            )
            self._cache[ident] = proto(address)
        return self._cache[ident]


def read_setting(profile: str, setting_id: int) -> int:
    api = NvApi()
    status = api.fn(NVAPI_INITIALIZE, argtypes=[])()
    if status != NVAPI_OK:
        raise RuntimeError(f"NvAPI_Initialize -> {status} (run as admin?)")

    session = ctypes.c_void_p()
    status = api.fn(
        NVAPI_DRS_CREATE_SESSION, argtypes=[ctypes.POINTER(ctypes.c_void_p)]
    )(ctypes.byref(session))
    if status != NVAPI_OK:
        raise RuntimeError(f"NvAPI_DRS_CreateSession -> {status}")

    try:
        status = api.fn(NVAPI_DRS_LOAD_SETTINGS, argtypes=[ctypes.c_void_p])(session)
        if status != NVAPI_OK:
            raise RuntimeError(f"NvAPI_DRS_LoadSettings -> {status}")

        name = NvProfileName()
        name.version = make_version(NvProfileName)
        name.profileName = profile
        handle = ctypes.c_void_p()
        status = api.fn(
            NVAPI_DRS_FIND_PROFILE_BY_NAME,
            argtypes=[ctypes.c_void_p, ctypes.POINTER(NvProfileName), ctypes.POINTER(ctypes.c_void_p)],
        )(session, ctypes.byref(name), ctypes.byref(handle))
        if status == NVAPI_PROFILE_NOT_FOUND:
            raise RuntimeError(f"profile not found: {profile!r}")
        if status != NVAPI_OK:
            raise RuntimeError(f"NvAPI_DRS_FindProfileByName -> {status}")

        setting = NvSetting()
        setting.version = make_version(NvSetting)
        setting.settingId = setting_id
        status = api.fn(
            NVAPI_DRS_GET_SETTING,
            argtypes=[ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(NvSetting)],
        )(session, handle, setting_id, ctypes.byref(setting))
        if status == NVAPI_SETTING_NOT_FOUND:
            raise RuntimeError(f"setting 0x{setting_id:08X} not present in profile")
        if status != NVAPI_OK:
            raise RuntimeError(f"NvAPI_DRS_GetSetting -> {status}")

        print(f"profile={profile}")
        print(f"setting=0x{setting.settingId:08X} type={setting.settingType} "
              f"location={setting.settingLocation} predefined={setting.isCurrentPredefined} "
              f"predefinedValid={setting.isPredefinedValid}")
        if setting.settingType in (0, 1):  # dword
            print(f"  current.u32 = 0x{setting.currentValue.u32Value:08X}")
            print(f"  predefined.u32 = 0x{setting.predefinedValue.u32Value:08X}")
        else:
            length = setting.currentValue.binary.valueLength
            data = bytes(setting.currentValue.binary.valueData[: min(length, 64)])
            print(f"  current.binary[{length}] = {data.hex()}")
        return 0
    finally:
        try:
            api.fn(NVAPI_DRS_DESTROY_SESSION, argtypes=[ctypes.c_void_p])(session)
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", default="Wuthering Waves")
    parser.add_argument("--setting", default="0xB0CC0875")
    args = parser.parse_args()
    return read_setting(args.profile, int(args.setting, 0))


if __name__ == "__main__":
    raise SystemExit(main())

"""Read Overtone mod options and replay their keys for an F7 menu.

Overtone's importer turns each WWMI ``[Key*]`` switch into an
``[option.<name>]`` block in the converted ``overtone.mod.toml``:

    [option.hair]
    choices = [0, 1]
    key     = "'"
    0.show  = ["Part 1.001"]
    1.show  = ["1_A.001", "1_B"]

The runtime binds that ``key`` (its release notes say a slider "moves while you
hold its key"), which is why the key still changes the mod under Overtone.  The
JASM F7 menu cannot be drawn there — it is a 3DMigoto shader menu — so this
module gives the launcher the data and the key replay needed to offer the same
menu as an external window: list the active mods' key-bound options and send
the key with ``SendInput`` when a row is clicked.

Only options with a key are actionable.  ``kind = "detected"`` options and
options the author never bound are listed as unavailable; Overtone offers no
external way to set those.
"""

from __future__ import annotations

import ctypes
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import psutil

from .errors import AppError, ErrorCode
from .overtone_mods import MOD_TOML, OvertoneMod, OvertoneModLibrary
from .win32 import is_admin

# --------------------------------------------------------------------------- keys
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_MENU = 0x12

EXTENDED_VKS = {
    0x21,  # PageUp
    0x22,  # PageDown
    0x23,  # End
    0x24,  # Home
    0x25,  # Left
    0x26,  # Up
    0x27,  # Right
    0x28,  # Down
    0x2C,  # PrintScreen
    0x2D,  # Insert
    0x2E,  # Delete
    0x6F,  # NumpadDivide
    0x90,  # NumLock
}

_NAMED_VKS = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": VK_SHIFT,
    "control": VK_CONTROL,
    "ctrl": VK_CONTROL,
    "alt": VK_MENU,
    "menu": VK_MENU,
    "pause": 0x13,
    "capslock": 0x14,
    "escape": 0x1B,
    "esc": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "numlock": 0x90,
    "scrolllock": 0x91,
    "printscreen": 0x2C,
    "numpad0": 0x60,
    "numpad1": 0x61,
    "numpad2": 0x62,
    "numpad3": 0x63,
    "numpad4": 0x64,
    "numpad5": 0x65,
    "numpad6": 0x66,
    "numpad7": 0x67,
    "numpad8": 0x68,
    "numpad9": 0x69,
    "numpadmultiply": 0x6A,
    "numpadadd": 0x6B,
    "numpadsubtract": 0x6D,
    "numpaddecimal": 0x6E,
    "numpaddivide": 0x6F,
    "numpadenter": 0x0D,
    "insert": 0x2D,
    "apps": 0x5D,
    "lbutton": 0x01,
    "rbutton": 0x02,
    "mbutton": 0x04,
    "xbutton1": 0x05,
    "xbutton2": 0x06,
}

_PUNCT_VKS = {
    "`": 0xC0,
    "~": 0xC0,
    "-": 0xBD,
    "_": 0xBD,
    "=": 0xBB,
    "+": 0xBB,
    "[": 0xDB,
    "{": 0xDB,
    "]": 0xDD,
    "}": 0xDD,
    "\\": 0xDC,
    "|": 0xDC,
    ";": 0xBA,
    ":": 0xBA,
    "'": 0xDE,
    '"': 0xDE,
    ",": 0xBC,
    "<": 0xBC,
    ".": 0xBE,
    ">": 0xBE,
    "/": 0xBF,
    "?": 0xBF,
}

# 3DMigoto's VK_1..VK_7 are mouse buttons.
_MOUSE_VKS = {1: 0x01, 2: 0x02, 3: 0x04, 4: 0x05, 5: 0x06}


@dataclass
class KeyChord:
    text: str
    vk: int = 0
    modifiers: tuple[int, ...] = ()
    mouse: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.vk > 0 and not self.error

    def describe(self) -> str:
        return self.text


def parse_key(text: str) -> KeyChord:
    """Parse a 3DMigoto key token (``F7``, ``[``, ``Alt+R``, ``VK_1``)."""
    raw = (text or "").strip()
    chord = KeyChord(text=raw)
    if not raw or raw.lower() in {"none", "nil", "-"}:
        chord.error = "没有绑定按键"
        return chord
    tokens = [part.strip() for part in raw.split("+") if part.strip()]
    if not tokens:
        chord.error = "没有绑定按键"
        return chord
    modifiers: list[int] = []
    key_token = ""
    for token in tokens:
        low = token.lower()
        if low in {"ctrl", "control"}:
            modifiers.append(VK_CONTROL)
        elif low == "shift":
            modifiers.append(VK_SHIFT)
        elif low in {"alt", "menu"}:
            modifiers.append(VK_MENU)
        else:
            key_token = token
    if not key_token:
        chord.error = "只有修饰键"
        return chord
    low = key_token.lower()

    if low.startswith("vk_"):
        rest = low[3:]
        if rest.isdigit() and int(rest) in _MOUSE_VKS:
            chord.vk = _MOUSE_VKS[int(rest)]
            chord.mouse = True
        elif rest.isdigit():
            chord.vk = int(rest)
        else:
            chord.vk = _NAMED_VKS.get(rest, 0)
    elif low in _NAMED_VKS:
        chord.vk = _NAMED_VKS[low]
    elif len(key_token) == 1:
        char = key_token.upper()
        if "A" <= char <= "Z" or "0" <= char <= "9":
            chord.vk = ord(char)
        else:
            chord.vk = _PUNCT_VKS.get(key_token, _PUNCT_VKS.get(char, 0))
    elif re.fullmatch(r"F(?:[1-9]|1[0-9]|2[0-4])", key_token, re.IGNORECASE):
        chord.vk = 0x70 + int(key_token[1:]) - 1
    else:
        chord.vk = 0

    if not chord.vk:
        chord.error = f"不认识的按键：{key_token}"
        return chord
    chord.modifiers = tuple(modifiers)
    return chord


# --------------------------------------------------------------------------- options
_OPTION_HEADER = re.compile(r"(?m)^\s*\[option\.(.+?)\]\s*$")
_NEXT_SECTION = re.compile(r"(?m)^\s*\[")
_VALUE = {
    key: re.compile(
        rf"(?m)^\s*{key}\s*=\s*(\"(?:[^\"\\]|\\.)*\"|'[^']*'|[^\s#]+)"
    )
    for key in ("key", "kind", "default")
}
_ARRAY = re.compile(r"(?m)^\s*choices\s*=\s*\[(.*?)\]", re.DOTALL)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    return value.replace('\\"', '"').replace("\\\\", "\\")


def _field(body: str, key: str) -> str:
    match = _VALUE[key].search(body)
    return _unquote(match.group(1)) if match else ""


@dataclass
class OptionDef:
    name: str
    key: str = ""
    choices: list[str] | None = None
    kind: str = ""
    default: str = ""
    toggle: bool = False

    @property
    def has_key(self) -> bool:
        return bool(self.key and self.key.lower() not in {"none", "nil", "-"})

    @property
    def mode(self) -> str:
        if self.kind == "detected":
            return "自动检测"
        if self.kind:
            return self.kind
        if self.choices:
            return f"{len(self.choices)} 档"
        if self.default or self.toggle:
            return "开关"
        return "无按键"

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "label": option_label(self.name),
            "key": self.key,
            "choices": self.choices or [],
            "kind": self.kind,
            "default": self.default,
            "has_key": self.has_key,
            "mode": self.mode,
        }


_LABELS = {
    "belt": "腰带",
    "fur": "毛领",
    "hair": "发型",
    "bunhair": "丸子头",
    "bun_hair": "丸子头",
    "hat": "帽子",
    "headdress": "头饰",
    "skirt": "裙子",
    "stocking": "丝袜",
    "stockings": "丝袜",
    "siwa": "丝袜",
    "shoutao": "手套",
    "xiezi": "鞋子",
    "qunzi": "裙子",
    "xianglian": "项链",
    "xiong": "胸部",
    "weiba": "尾巴",
    "tousha": "头纱",
    "touguan": "头冠",
    "lian": "脸",
    "miansha": "面纱",
    "fashi": "发饰",
    "hudiejie": "蝴蝶结",
    "qunbai": "裙摆",
    "sleeve": "袖子",
    "glove": "手套",
    "shoe": "鞋子",
    "necklace": "项链",
    "earrings": "耳环",
    "choker": "颈环",
    "cuffs": "袖口",
    "bra": "内衣",
    "corset": "束腰",
    "legbelt": "腿环",
    "gripband": "缠带",
    "eyes": "眼睛",
    "makeup": "妆容",
    "haircolor": "发色",
    "clothcolor": "衣服颜色",
    "waterbody": "身体油光",
    "waterclothing": "衣服油光",
    "waterrain": "雨滴油光",
    "waterskin": "皮肤油光",
    "waterstocking": "丝袜油光",
}


def option_label(name: str) -> str:
    key = name.strip().lower()
    if key in _LABELS:
        return _LABELS[key]
    # Names like LilyMD1_key_12 or key_X are author placeholders; keep them.
    return name


def parse_options(path: Path | str) -> list[OptionDef]:
    """The ``[option.*]`` blocks of one converted ``overtone.mod.toml``."""
    target = Path(path)
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    matches = list(_OPTION_HEADER.finditer(text))
    options: list[OptionDef] = []
    for index, match in enumerate(matches):
        next_header = _NEXT_SECTION.search(text, match.end())
        end = next_header.start() if next_header else len(text)
        body = text[match.end() : end]
        name = match.group(1).strip().strip('"\'')
        choices: list[str] | None = None
        array = _ARRAY.search(body)
        if array:
            raw = array.group(1).strip()
            choices = (
                [_unquote(item.strip()) for item in raw.split(",") if item.strip()]
                if raw
                else []
            )
        options.append(
            OptionDef(
                name=name,
                key=_field(body, "key"),
                choices=choices,
                kind=_field(body, "kind"),
                default=_field(body, "default"),
                toggle=bool(re.search(r"(?m)^\s*(?:on|off)\.", body)),
            )
        )
    return options


# --------------------------------------------------------------------------- active mods
@dataclass
class ModOptions:
    mod: OvertoneMod
    options: list[OptionDef] = field(default_factory=list)

    @property
    def actionable(self) -> int:
        return sum(1 for option in self.options if option.has_key)

    def to_dict(self) -> dict[str, object]:
        return {
            "mod": self.mod.to_dict(),
            "options": [option.to_dict() for option in self.options],
        }


def active_mod_options(library: OvertoneModLibrary) -> list[ModOptions]:
    """Drawn mods from ``overtone.profile.toml`` and their option rows."""
    if not library.has_profile():
        return []
    profile = library.read_profile()
    drawn = {entry.get_str("id") for entry in profile.entries if entry.get_str("id")}
    mods = library.scan(profile.entries)
    result: list[ModOptions] = []
    for mod in mods:
        if not (mod.converted and mod.enabled and mod.mod_id and mod.mod_id in drawn):
            continue
        options = parse_options(mod.path / MOD_TOML)
        result.append(ModOptions(mod=mod, options=options))
    return result


# --------------------------------------------------------------------------- SendInput
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_EXTENDEDKEY = 0x0001
_INPUT_KEYBOARD = 1
_INPUT_MOUSE = 0
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_XDOWN = 0x0080
_MOUSEEVENTF_XUP = 0x0100

_ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_ushort),
        ("wParamH", ctypes.c_ushort),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [
        ("ki", _KEYBDINPUT),
        ("mi", _MOUSEINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTUNION)]


def _user32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SendInput.argtypes = [
        ctypes.c_uint,
        ctypes.POINTER(_INPUT),
        ctypes.c_int,
    ]
    user32.SendInput.restype = ctypes.c_uint
    user32.EnumWindows.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    user32.EnumWindows.restype = ctypes.c_int
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    user32.SetForegroundWindow.restype = ctypes.c_int
    user32.IsWindow.argtypes = [ctypes.c_void_p]
    user32.IsWindow.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    user32.IsWindowVisible.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    return user32


_ENUM_PROC = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)

GAME_PROCESS_NAMES = ("client-win64-shipping.exe", "wuthering waves.exe")


def _process_name(pid: int) -> str:
    try:
        return psutil.Process(pid).name().lower()
    except Exception:
        return ""


def find_game_windows(names: Iterable[str] = GAME_PROCESS_NAMES) -> list[int]:
    """Visible top-level windows owned by the game process, largest first."""
    wanted = {name.lower() for name in names}
    user32 = _user32()
    found: list[tuple[int, int]] = []

    def callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return 1
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if _process_name(pid.value) not in wanted:
                return 1
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 256)
            # The game has tool/hidden windows too; a titled one is the frame.
            found.append((hwnd, len(title.value)))
            return 1
        except Exception:
            return 1

    user32.EnumWindows(_ENUM_PROC(callback), None)
    if not found:
        return []
    titled = [hwnd for hwnd, length in found if length]
    return titled or [hwnd for hwnd, _ in found]


def _send(events: list[_INPUT]) -> int:
    if not events:
        return 0
    array = (_INPUT * len(events))(*events)
    return int(
        _user32().SendInput(len(events), ctypes.cast(array, ctypes.POINTER(_INPUT)), ctypes.sizeof(_INPUT))
    )


def _key_event(vk: int, up: bool) -> _INPUT:
    flags = _KEYEVENTF_KEYUP if up else 0
    if vk in EXTENDED_VKS:
        flags |= _KEYEVENTF_EXTENDEDKEY
    event = _INPUT()
    event.type = _INPUT_KEYBOARD
    event.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    return event


def _mouse_event(vk: int, up: bool) -> _INPUT:
    flags = {
        0x01: _MOUSEEVENTF_LEFTUP if up else _MOUSEEVENTF_LEFTDOWN,
        0x02: _MOUSEEVENTF_RIGHTUP if up else _MOUSEEVENTF_RIGHTDOWN,
        0x04: _MOUSEEVENTF_MIDDLEUP if up else _MOUSEEVENTF_MIDDLEDOWN,
    }.get(vk, _MOUSEEVENTF_XUP if up else _MOUSEEVENTF_XDOWN)
    data = 0
    if vk in (0x05, 0x06):
        data = 1 if vk == 0x05 else 2
    event = _INPUT()
    event.type = _INPUT_MOUSE
    event.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=data, dwFlags=flags, time=0, dwExtraInfo=0)
    return event


def send_key_chord(
    chord: KeyChord,
    *,
    hold_ms: int = 40,
    overlay_hwnd: int | None = None,
) -> dict[str, object]:
    """Focus the game, replay *chord*, then hand focus back to the overlay."""
    if not chord.ok:
        raise AppError(
            ErrorCode.OVERTONE_MOD_NOT_FOUND,
            f"这个选项没有可发送的按键：{chord.error or chord.text}",
            hint="Overtone 只接受 Mod 作者绑定的按键",
        )
    if not is_admin():
        raise AppError(
            ErrorCode.ELEVATION_REQUIRED,
            "F7 菜单发送按键需要管理员权限",
            hint="点菜单里的“以管理员重启”，UAC 选“是”后再试",
        )
    windows = find_game_windows()
    if not windows:
        raise AppError(
            ErrorCode.GAME_NOT_FOUND,
            "没有找到游戏窗口",
            hint="先进游戏，并确认是用本启动器以 DX12 Overtone 启动的",
        )
    user32 = _user32()
    game = windows[0]
    previous = int(user32.GetForegroundWindow() or 0)
    if previous != game:
        user32.SetForegroundWindow(game)
        time.sleep(0.06)

    events: list[_INPUT] = []
    for modifier in chord.modifiers:
        events.append(_key_event(modifier, False))
    if chord.mouse:
        events.append(_mouse_event(chord.vk, False))
    else:
        events.append(_key_event(chord.vk, False))
    for modifier in reversed(chord.modifiers):
        events.append(_key_event(modifier, True))
    if chord.mouse:
        events.append(_mouse_event(chord.vk, True))
    else:
        events.append(_key_event(chord.vk, True))

    # Press, wait for Overtone's key pass, release; SendInput batches all events
    # without inter-event delay, so split the down and up halves.
    down = events[: len(chord.modifiers) + 1]
    up = events[len(chord.modifiers) + 1 :]
    inserted = _send(down)
    time.sleep(max(0.01, hold_ms / 1000.0))
    inserted += _send(up)
    error = ctypes.get_last_error() if inserted == 0 else 0

    if overlay_hwnd and user32.IsWindow(overlay_hwnd) and int(user32.GetForegroundWindow() or 0) != overlay_hwnd:
        try:
            user32.SetForegroundWindow(overlay_hwnd)
        except Exception:
            pass

    if inserted == 0:
        raise AppError(
            ErrorCode.ELEVATION_REQUIRED,
            "按键没有送到游戏",
            hint="确认启动器与游戏权限一致（都用管理员），再试；UIPI 会挡下跨权限的 SendInput",
            detail=f"SendInput=0 WinError={error}",
            context={"hwnd": game, "key": chord.text},
        )
    return {
        "sent": True,
        "key": chord.text,
        "vk": chord.vk,
        "mouse": chord.mouse,
        "hwnd": game,
    }


# --------------------------------------------------------------------------- hotkey
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012


class GlobalHotkey(threading.Thread):
    """A system-wide hotkey; falls back to polling when registration fails.

    ``on_press`` runs on this thread.  The GUI queue-uploads it to Tk.
    """

    def __init__(self, vk: int, on_press, name: str = "hotkey") -> None:
        super().__init__(name=name, daemon=True)
        self.vk = vk
        self.on_press = on_press
        self.error = ""
        self._stop_event = threading.Event()
        self._tid = 0
        self._registered = False
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    def _message_loop(self) -> None:
        class MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_ulong),
                ("pt_x", ctypes.c_long),
                ("pt_y", ctypes.c_long),
            ]

        msg = MSG()
        while not self._stop_event.is_set():
            result = self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result <= 0:
                break
            if msg.message == WM_HOTKEY:
                try:
                    self.on_press()
                except Exception:
                    pass

    def _poll_loop(self) -> None:
        previous = False
        while not self._stop_event.wait(0.03):
            state = int(self._user32.GetAsyncKeyState(self.vk))
            down = bool(state & 0x8000)
            if down and not previous:
                try:
                    self.on_press()
                except Exception:
                    pass
            previous = down

    def run(self) -> None:  # pragma: no cover - thread entry
        if self._stop_event.is_set():
            return
        self._tid = int(self._kernel32.GetCurrentThreadId())
        # RegisterHotKey needs the thread's message queue; forcing one with
        # PeekMessage is the documented-safe order on older Windows builds.
        class _MSG(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("message", ctypes.c_uint),
                ("wParam", ctypes.c_size_t),
                ("lParam", ctypes.c_ssize_t),
                ("time", ctypes.c_ulong),
                ("pt_x", ctypes.c_long),
                ("pt_y", ctypes.c_long),
            ]

        self._user32.PeekMessageW(ctypes.byref(_MSG()), None, 0, 0, 0)
        try:
            self._registered = bool(self._user32.RegisterHotKey(None, 1, 0, self.vk))
            if self._registered:
                self._message_loop()
            else:
                self.error = f"RegisterHotKey={ctypes.get_last_error()}"
                self._poll_loop()
        finally:
            if self._registered:
                try:
                    self._user32.UnregisterHotKey(None, 1)
                except Exception:
                    pass

    def stop(self) -> None:  # pragma: no cover - thread shutdown
        self._stop_event.set()
        if self._tid:
            try:
                self._user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self.is_alive():
            self.join(timeout=1.5)

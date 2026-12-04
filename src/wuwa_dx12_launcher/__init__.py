"""WuWa DX11 / DX12 dual-mode mod launcher.

DX11 reuses the user's XXMI + WWMI + ReShade/RenoDX injection chain through
``XXMI Launcher.exe -x WWMI -n``.  DX12 swaps Win64 to the WWMI-DX12 ReShade
add-on layout and starts the game with ``-dx12``.
"""

__version__ = "0.5.11"

APP_NAME = "鸣潮 DX11 / DX12 三模式启动器"
APP_ID = "WuWaDX12Launcher"
APP_MUTEX = "WuWaDX12Launcher.SingleInstance"

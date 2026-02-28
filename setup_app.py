"""py2app build configuration for Harvest.app

Usage:
    python setup_app.py py2app          # build release .app
    python setup_app.py py2app -A       # alias mode (development, faster)

Output: dist/Harvest.app
Install: cp -r dist/Harvest.app /Applications/
"""

from pathlib import Path
from setuptools import setup

ASSETS = Path(__file__).parent / "assets"

APP = ["app_launcher.py"]
DATA_FILES = []
OPTIONS = {
    "argv_emulation": False,
    "iconfile": str(ASSETS / "harvest.icns"),
    "plist": {
        "CFBundleName": "Harvest",
        "CFBundleDisplayName": "Harvest",
        "CFBundleIdentifier": "com.devjoaocastro.harvest",
        "CFBundleVersion": "0.1.0",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleSignature": "HVSТ",
        # Menu bar app — no Dock icon, lives in status bar
        "LSUIElement": True,
        # Privacy strings (required for clipboard access on newer macOS)
        "NSPasteboardUsageDescription": "Harvest reads URLs from your clipboard to extract content.",
        # Allow running from Applications without quarantine issues
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        # Launch at login support
        "LSBackgroundOnly": False,
    },
    "packages": [
        "harvest",
        "rumps",
        "yt_dlp",
        "pydantic",
        "pydantic_settings",
        "httpx",
        "structlog",
        "diskcache",
        "platformdirs",
        "anyio",
        "rich",
        "typer",
    ],
    "excludes": [
        "torch", "torchaudio", "faster_whisper",
        "pytest", "mypy", "ruff",
    ],
    "semi_standalone": False,
    "site_packages": True,
}

setup(
    app=APP,
    name="Harvest",
    data_files=DATA_FILES,
    options={"py2app": OPTIONS},
    setup_requires=["py2app"],
)

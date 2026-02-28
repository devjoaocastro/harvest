"""Harvest macOS menu bar application.

A native macOS menu bar app (status bar) that provides:
  - One-click harvest from clipboard URL
  - Live background processing with notifications
  - Recent results browser
  - Quick access to settings and status
  - Launch at login support

Run with:  harvest-app
Build .app: python setup_app.py py2app
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import rumps

# ─── Constants ────────────────────────────────────────────────────────────────

APP_NAME = "Harvest"
APP_VERSION = "0.1.0"
MAX_RECENT = 10

# Menu bar icon: "🌾" text fallback if PNG not available
_ICON_PATH = Path(__file__).parent.parent.parent.parent.parent / "assets" / "icons" / "icon_16_template.png"


# ─── State ────────────────────────────────────────────────────────────────────

class AppState:
    """Shared application state."""

    def __init__(self) -> None:
        self.recent: list[dict[str, Any]] = _load_recent()
        self.processing: bool = False
        self.last_error: str | None = None


def _state_path() -> Path:
    from platformdirs import user_data_dir
    p = Path(user_data_dir("harvest")) / "recent.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_recent() -> list[dict[str, Any]]:
    p = _state_path()
    if not p.exists():
        return []
    try:
        return json.loads(p.read_text())[:MAX_RECENT]
    except Exception:
        return []


def _save_recent(recent: list[dict[str, Any]]) -> None:
    _state_path().write_text(json.dumps(recent[:MAX_RECENT], indent=2))


# ─── Main App ─────────────────────────────────────────────────────────────────

class HarvestApp(rumps.App):
    """Harvest menu bar application."""

    def __init__(self) -> None:
        icon = str(_ICON_PATH) if _ICON_PATH.exists() else None
        super().__init__(
            name=APP_NAME,
            title=None if icon else "🌾",
            icon=icon,
            template=True,  # macOS template icon (adapts to dark/light mode)
            quit_button=None,  # we add our own at the bottom
        )
        self._state = AppState()
        self._build_menu()

    # ── Menu construction ─────────────────────────────────────────────────────

    def _build_menu(self) -> None:
        self.menu.clear()
        self.menu = [
            self._harvest_clipboard_item(),
            None,  # separator
            self._recent_menu(),
            None,
            rumps.MenuItem("Open Terminal", callback=self._open_terminal),
            rumps.MenuItem("Settings...", callback=self._open_settings),
            rumps.MenuItem("Status", callback=self._show_status),
            None,
            rumps.MenuItem("About Harvest", callback=self._show_about),
            rumps.MenuItem("Quit Harvest", callback=rumps.quit_application),
        ]

    def _harvest_clipboard_item(self) -> rumps.MenuItem:
        item = rumps.MenuItem(
            "Harvest from Clipboard  ⌘V",
            callback=self._harvest_clipboard,
        )
        if self._state.processing:
            item.title = "⠿ Processing..."
            item.set_callback(None)  # disable while processing
        return item

    def _recent_menu(self) -> rumps.MenuItem:
        recent = self._state.recent
        item = rumps.MenuItem("Recent")

        if not recent:
            empty = rumps.MenuItem("No recent harvests", callback=None)
            item.add(empty)
        else:
            for entry in recent[:MAX_RECENT]:
                title = entry.get("title") or entry.get("url", "Unknown")
                platform = entry.get("platform", "")
                label = f"{_platform_icon(platform)}  {title[:55]}"
                sub = rumps.MenuItem(label, callback=self._open_result)
                sub._entry = entry  # type: ignore[attr-defined]
                item.add(sub)
            item.add(None)
            item.add(rumps.MenuItem("Clear History", callback=self._clear_recent))

        return item

    # ── Actions ───────────────────────────────────────────────────────────────

    @rumps.clicked("Harvest from Clipboard  ⌘V")
    def _harvest_clipboard(self, _: rumps.MenuItem) -> None:
        url = _get_clipboard()
        if not url or not _is_url(url):
            rumps.notification(
                title="Harvest",
                subtitle="No URL in clipboard",
                message="Copy a social media URL first.",
                sound=False,
            )
            return
        self._run_harvest(url)

    def _open_result(self, sender: rumps.MenuItem) -> None:
        entry = getattr(sender, "_entry", None)
        if not entry:
            return
        url = entry.get("url", "")
        if url:
            subprocess.run(["open", url], check=False)

    def _open_terminal(self, _: rumps.MenuItem) -> None:
        """Open a new Terminal window with harvest ready to use."""
        script = '''
        tell application "Terminal"
            activate
            do script "echo '🌾 harvest — extract intelligence from any link\\n'; harvest --help"
        end tell
        '''
        subprocess.run(["osascript", "-e", script], check=False)

    def _open_settings(self, _: rumps.MenuItem) -> None:
        """Open harvest settings in Terminal."""
        script = '''
        tell application "Terminal"
            activate
            do script "harvest settings"
        end tell
        '''
        subprocess.run(["osascript", "-e", script], check=False)

    def _show_status(self, _: rumps.MenuItem) -> None:
        """Open harvest status in Terminal."""
        script = '''
        tell application "Terminal"
            activate
            do script "harvest status"
        end tell
        '''
        subprocess.run(["osascript", "-e", script], check=False)

    def _clear_recent(self, _: rumps.MenuItem) -> None:
        self._state.recent = []
        _save_recent([])
        self._rebuild_recent()
        rumps.notification(
            title="Harvest",
            subtitle="History cleared",
            message="",
            sound=False,
        )

    def _show_about(self, _: rumps.MenuItem) -> None:
        rumps.alert(
            title=f"Harvest {APP_VERSION}",
            message=(
                "Extract intelligence from any social media link.\n\n"
                "1000+ platforms · Local transcription · AI analysis\n\n"
                "github.com/devjoaocastro/harvest"
            ),
            ok="Close",
        )

    # ── Processing ────────────────────────────────────────────────────────────

    def _run_harvest(self, url: str) -> None:
        """Run harvest in a background thread, show notification on completion."""
        if self._state.processing:
            rumps.notification("Harvest", "Already processing", "Wait for current harvest to finish.", sound=False)
            return

        self._state.processing = True
        self._set_title_processing(True)

        def worker() -> None:
            try:
                result = self._call_harvest(url)
                self._on_harvest_done(url, result)
            except Exception as exc:
                self._on_harvest_error(url, str(exc))

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()

    def _call_harvest(self, url: str) -> dict[str, Any]:
        """Run harvest CLI and capture JSON output."""
        import shutil
        harvest_bin = shutil.which("harvest") or "harvest"
        proc = subprocess.run(
            [harvest_bin, url, "--no-transcribe", "--format", "json"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        # Try to parse JSON from stdout
        text = proc.stdout.strip()
        if text:
            try:
                results = json.loads(text)
                if isinstance(results, list) and results:
                    return results[0]
            except json.JSONDecodeError:
                pass
        return {"url": url, "status": "done" if proc.returncode == 0 else "failed"}

    def _on_harvest_done(self, url: str, result: dict[str, Any]) -> None:
        self._state.processing = False
        status = result.get("status", "done")

        media = result.get("media") or {}
        title = media.get("title") or url[:60]
        platform = media.get("platform", "unknown")
        duration = media.get("duration_seconds")

        entry = {
            "url": url,
            "title": title,
            "platform": platform,
            "duration": duration,
            "status": status,
        }
        self._state.recent.insert(0, entry)
        _save_recent(self._state.recent)

        msg = f"{_platform_icon(platform)} {title[:50]}"
        if duration:
            m, s = divmod(int(duration), 60)
            msg += f"  ·  {m}:{s:02d}"

        rumps.notification(
            title="Harvest complete",
            subtitle=msg,
            message="Click to open in browser.",
            sound=True,
        )

        # Rebuild menu on main thread
        rumps.timer(0)(lambda _: self._finalize_harvest())

    def _on_harvest_error(self, url: str, error: str) -> None:
        self._state.processing = False
        self._state.last_error = error
        rumps.notification(
            title="Harvest failed",
            subtitle=url[:60],
            message=error[:120],
            sound=True,
        )
        rumps.timer(0)(lambda _: self._finalize_harvest())

    def _finalize_harvest(self) -> None:
        self._set_title_processing(False)
        self._rebuild_recent()

    def _set_title_processing(self, processing: bool) -> None:
        """Update menu bar icon/title to show processing state."""
        if processing:
            self.title = "⠿" if not _ICON_PATH.exists() else None
        else:
            self.title = None if _ICON_PATH.exists() else "🌾"

    def _rebuild_recent(self) -> None:
        """Refresh the Recent submenu in-place."""
        try:
            recent_item = self.menu.get("Recent")
            if recent_item:
                recent_item.clear()
                recent = self._state.recent
                if not recent:
                    recent_item.add(rumps.MenuItem("No recent harvests", callback=None))
                else:
                    for entry in recent[:MAX_RECENT]:
                        title = entry.get("title") or entry.get("url", "Unknown")
                        platform = entry.get("platform", "")
                        label = f"{_platform_icon(platform)}  {title[:55]}"
                        sub = rumps.MenuItem(label, callback=self._open_result)
                        sub._entry = entry  # type: ignore[attr-defined]
                        recent_item.add(sub)
                    recent_item.add(None)
                    recent_item.add(rumps.MenuItem("Clear History", callback=self._clear_recent))
        except Exception:
            pass  # non-critical


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _get_clipboard() -> str:
    """Read current clipboard content."""
    try:
        proc = subprocess.run(["pbpaste"], capture_output=True, text=True)
        return proc.stdout.strip()
    except Exception:
        return ""


def _is_url(text: str) -> bool:
    return text.startswith(("http://", "https://"))


def _platform_icon(platform: str) -> str:
    return {
        "youtube": "▶",
        "twitter": "✦",
        "instagram": "◈",
        "tiktok": "◉",
        "reddit": "●",
        "linkedin": "◼",
        "facebook": "◆",
        "twitch": "◈",
        "vimeo": "◇",
    }.get(platform.lower(), "○")


# ─── Entrypoint ───────────────────────────────────────────────────────────────

def main() -> None:
    app = HarvestApp()
    app.run()


if __name__ == "__main__":
    main()

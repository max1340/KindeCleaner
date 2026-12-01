"""Native Windows 10/11 toast notifications via PowerShell WinRT (zero extra dependencies)."""

from __future__ import annotations

import subprocess
from xml.sax.saxutils import escape

from kindle_cleaner import APP_DISPLAY_NAME
from kindle_cleaner.calibre import CREATE_NO_WINDOW
from kindle_cleaner.logging_setup import get_logger

logger = get_logger()


def show_windows_toast(title: str, message: str) -> None:
    """Display a Windows toast notification asynchronously; never raises."""
    safe_title = escape(title)
    safe_msg = escape(message)
    safe_app = escape(APP_DISPLAY_NAME)

    ps_script = f"""
$ErrorActionPreference = 'SilentlyContinue'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>{safe_title}</text><text>{safe_msg}</text></binding></visual></toast>")
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{safe_app}').Show($toast)
"""
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_script],
            capture_output=True,
            timeout=6,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        logger.debug("Windows toast failed (non-fatal): %s", exc)

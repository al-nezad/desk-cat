"""Start with Windows: a Desk Cat.lnk in the user's Startup folder, written by PowerShell."""
import os
import subprocess
import sys

from .paths import APP_DIR, ENTRY

STARTUP_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup\Desk Cat.lnk")


def is_enabled():
    return os.path.exists(STARTUP_LNK)


def set_enabled(on):
    """Create or remove the shortcut; returns whether it exists afterwards."""
    if on:
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pyw):
            pyw = sys.executable
        ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
              "$s.TargetPath=$env:TGT;$s.Arguments='\"'+$env:ARG+'\"';$s.WorkingDirectory=$env:WD;$s.Save()")
        env = {**os.environ, "LNK": STARTUP_LNK, "TGT": pyw, "ARG": ENTRY, "WD": APP_DIR}
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env,
                       creationflags=0x08000000)
    elif os.path.exists(STARTUP_LNK):
        os.remove(STARTUP_LNK)
    return is_enabled()

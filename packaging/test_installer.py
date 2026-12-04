"""CI check for the installer: silent per-user install, verify, silent uninstall, verify.

Usage: python packaging/test_installer.py <path>\\DeskCat-Setup.exe
Checks: DeskCat.exe in %LOCALAPPDATA%\\Programs\\Desk Cat, the Start menu shortcut (what Windows search finds), the
"Start with Windows" shortcut when that task is chosen, the Settings > Apps uninstall entry; then that the
uninstaller removes all of them. The app itself is not started (postinstall "run" is skipped when silent).
"""
import os
import subprocess
import sys
import time
import winreg

APP_ID = "{6F1C2B7A-4D3E-4E8B-9C1A-DE5CA7A11CE1}_is1"
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall" + "\\" + APP_ID
LOCAL = os.environ["LOCALAPPDATA"]
ROAMING = os.environ["APPDATA"]
INSTALL_DIR = os.path.join(LOCAL, "Programs", "Desk Cat")
EXE = os.path.join(INSTALL_DIR, "DeskCat.exe")
START_MENU = os.path.join(ROAMING, r"Microsoft\Windows\Start Menu\Programs\Desk Cat.lnk")
STARTUP = os.path.join(ROAMING, r"Microsoft\Windows\Start Menu\Programs\Startup\Desk Cat.lnk")


def uninstall_entry():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as k:
            return {n: winreg.QueryValueEx(k, n)[0] for n in ("DisplayName", "DisplayVersion", "UninstallString")}
    except OSError:
        return None


def wait_for(cond, secs=60):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.5)
    return cond()


def main(setup):
    problems = []
    log = os.path.join(os.environ.get("TEMP", "."), "deskcat_setup.log")
    rc = subprocess.run([setup, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER",
                         "/TASKS=startup", "/NORELAUNCH", "/LOG=" + log], timeout=300).returncode
    print("setup exit code:", rc)
    if rc != 0:
        problems.append("setup returned %d" % rc)
    entry = uninstall_entry()
    for label, ok in (("program installed", os.path.isfile(EXE)),
                      ("Start menu shortcut", os.path.isfile(START_MENU)),
                      ("Start with Windows shortcut (task)", os.path.isfile(STARTUP)),
                      ("Settings > Apps entry", entry is not None)):
        print(("ok   " if ok else "MISS ") + label)
        if not ok:
            problems.append("missing after install: " + label)
    print("uninstall entry:", entry)
    if entry:
        unins = entry["UninstallString"].strip('"')
        subprocess.run([unins, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=300)
        gone = wait_for(lambda: not os.path.exists(EXE) and not os.path.exists(START_MENU)
                        and not os.path.exists(STARTUP) and uninstall_entry() is None)
        print("uninstall removed everything:", gone)
        if not gone:
            problems.append("uninstall left: " + ", ".join(p for p in (EXE, START_MENU, STARTUP) if os.path.exists(p))
                            + (" registry entry" if uninstall_entry() else ""))
    for p in problems:
        print("FAIL:", p)
    print("PASS" if not problems else "FAIL")
    if problems and os.path.exists(log):
        print(open(log, encoding="utf-8", errors="replace").read()[-4000:])
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))

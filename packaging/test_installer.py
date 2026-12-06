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


HOLDER = ("import ctypes, sys, time; h = ctypes.windll.kernel32.CreateMutexW(None, False, 'DeskCat.SingleInstance'); "
          "print('held', flush=True); time.sleep(float(sys.argv[1]))")


def in_app_update(setup, hold_s=5.0):
    """The in-app update path, as the app runs it: the cat still holds its mutex when it starts the installer
    through updater.launch_installer (then it quits). The setup must wait for the mutex, then install."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from deskcat import updater
    problems = []
    import shutil
    os.remove(EXE)                  # proof the update writes the program (Inno keeps the source file's timestamp)
    cache = updater.cache_dir()                            # as the app does: the download sits in the cache
    os.makedirs(cache, exist_ok=True)
    cached = os.path.join(cache, "DeskCat-Setup-9.9.9.exe")
    shutil.copyfile(setup, cached)
    holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(hold_s)], stdout=subprocess.PIPE, text=True)
    holder.stdout.readline()                               # "held": the mutex exists now
    t0 = time.time()
    p = updater.launch_installer(cached, extra=["/NORELAUNCH"])
    rc = p.wait(180)
    took = time.time() - t0
    holder.wait(30)
    removed = updater.clean_cache([cache])                 # what the restarted app does 30 s after start
    log = os.path.join(cache, updater.LOG_NAME)
    text = open(log, encoding="utf-8", errors="replace").read() if os.path.exists(log) else ""
    print("in-app update: exit %d after %.1f s (mutex held %.0f s); log %s" % (rc, took, hold_s,
                                                                               "found" if text else "MISSING"))
    for label, ok in (("update exit code 0", rc == 0),
                      ("update waited for the running cat", took >= hold_s - 1.0),
                      ("update installed the program", os.path.isfile(EXE)),
                      ("update log says it waited", "DeskCat: waited" in text),
                      ("cache cleaned after the update", removed == 1 and not os.path.exists(cached))):
        print(("ok   " if ok else "MISS ") + label)
        if not ok:
            problems.append(label)
    if problems and text:
        print(text[-3000:])
    return problems


LAUNCHER = '''import subprocess, sys
# Like Desk Cat 1.1.5/1.1.6: a one-file app starting the installer with its own (_PYI_*) environment, then quitting.
subprocess.Popen([sys.argv[1], "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/DESKCATWAIT",
                  "/LOG=" + sys.argv[2]])
'''


def deskcat_pids():
    out = subprocess.run(["tasklist", "/fo", "csv", "/nh", "/fi", "IMAGENAME eq DeskCat.exe"], capture_output=True,
                         text=True).stdout
    return [int(l.split(",")[1].strip('"')) for l in out.splitlines() if l.startswith('"')]


def relaunch_from_frozen_app(setup):
    """The cat restarted by the installer must really run, even when the installer was started by a frozen
    (PyInstaller one-file) app whose _PYI_* variables it inherited. Before the fix the restarted cat died with
    'Failed to load Python DLL ...\\_MEIxxxx\\python313.dll'."""
    work = os.path.join(os.environ.get("TEMP", "."), "deskcat_launcher")
    os.makedirs(work, exist_ok=True)
    src = os.path.join(work, "launcher.py")
    with open(src, "w") as f:
        f.write(LAUNCHER)
    b = subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--name", "launcher",
                        "--distpath", work, "--workpath", os.path.join(work, "build"), "--specpath", work, src],
                       capture_output=True, text=True, timeout=600)
    exe = os.path.join(work, "launcher.exe")
    if b.returncode != 0 or not os.path.isfile(exe):
        print(b.stdout[-2000:], b.stderr[-2000:])
        return ["could not build the frozen launcher"]
    log = os.path.join(work, "relaunch.log")
    # Run it as the installed DeskCat.exe: PyInstaller only reuses inherited _PYI_* variables when the restarted
    # program is the same exe (_PYI_ARCHIVE_FILE), which is exactly the in-app update case.
    import shutil
    shutil.copyfile(exe, EXE)
    subprocess.run([EXE, setup, log], timeout=60)          # starts the setup and quits (its _MEI dir is removed)
    done = wait_for(lambda: os.path.exists(log) and "Installation process succeeded"
                    in open(log, encoding="utf-8", errors="replace").read(), 120)
    time.sleep(12)                                         # the restarted cat: bootloader + Python child
    pids = deskcat_pids()
    print("relaunch after update from a frozen app: setup done %s, DeskCat processes %d" % (done, len(pids)))
    problems = []
    for label, ok in (("relaunch: setup finished", done),
                      ("relaunch: the restarted cat runs (2 processes, no 'Failed to load Python DLL')",
                       len(pids) >= 2)):
        print(("ok   " if ok else "MISS ") + label)
        if not ok:
            problems.append(label)
    subprocess.run(["taskkill", "/f", "/im", "DeskCat.exe"], capture_output=True)
    wait_for(lambda: not deskcat_pids(), 20)
    return problems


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
        problems += in_app_update(setup)
        problems += relaunch_from_frozen_app(setup)
        entry = uninstall_entry() or entry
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

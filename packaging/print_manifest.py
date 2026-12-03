"""Print the application manifest embedded in a Windows exe (or dll), without running it.

    python packaging/print_manifest.py dist/DeskCat.exe

The file is mapped as a data/image resource file (LoadLibraryExW with LOAD_LIBRARY_AS_DATAFILE |
LOAD_LIBRARY_AS_IMAGE_RESOURCE), so none of its code runs. Prints every RT_MANIFEST resource and a one-line
summary of its DPI settings (dpiAware / dpiAwareness). A manifest that declares them makes the app's own
SetProcessDpiAwareness call fail silently (report 01, R2). Always exits 0: this is information for the CI
log, the smoke test decides pass/fail from the running process.
"""
import ctypes
import ctypes.wintypes as wt
import re
import sys

RT_MANIFEST = 24
LOAD_LIBRARY_AS_DATAFILE, LOAD_LIBRARY_AS_IMAGE_RESOURCE = 0x2, 0x20

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.LoadLibraryExW.restype = ctypes.c_void_p
_k32.LoadLibraryExW.argtypes = [wt.LPCWSTR, ctypes.c_void_p, wt.DWORD]
_k32.FreeLibrary.argtypes = [ctypes.c_void_p]
_k32.FindResourceW.restype = ctypes.c_void_p
_k32.FindResourceW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
_k32.SizeofResource.restype = wt.DWORD
_k32.SizeofResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_k32.LoadResource.restype = ctypes.c_void_p
_k32.LoadResource.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_k32.LockResource.restype = ctypes.c_void_p
_k32.LockResource.argtypes = [ctypes.c_void_p]
_ENUMNAMEPROC = ctypes.WINFUNCTYPE(wt.BOOL, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t)
_k32.EnumResourceNamesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, _ENUMNAMEPROC, ctypes.c_ssize_t]


def read_manifests(path):
    """[(resource_id, text)] for every RT_MANIFEST in the file. Raises OSError if it cannot be mapped."""
    h = _k32.LoadLibraryExW(path, None, LOAD_LIBRARY_AS_DATAFILE | LOAD_LIBRARY_AS_IMAGE_RESOURCE)
    if not h:
        raise OSError("LoadLibraryExW(%s) failed (winerror %d)" % (path, ctypes.get_last_error()))
    ids, out = [], []
    try:
        def cb(hmod, rtype, name, lp):
            if name and name >> 16 == 0:                # integer ids only (manifests are 1, 2 or 3)
                ids.append(name)
            return True

        _k32.EnumResourceNamesW(h, ctypes.c_void_p(RT_MANIFEST), _ENUMNAMEPROC(cb), 0)
        for rid in ids:
            res = _k32.FindResourceW(h, ctypes.c_void_p(rid), ctypes.c_void_p(RT_MANIFEST))
            if not res:
                continue
            size = _k32.SizeofResource(h, res)
            ptr = _k32.LockResource(_k32.LoadResource(h, res))
            if ptr and size:
                raw = ctypes.string_at(ptr, size)
                out.append((rid, raw.decode("utf-8-sig", "replace")))
    finally:
        _k32.FreeLibrary(h)
    return out


def dpi_settings(text):
    """{'dpiAware': value, 'dpiAwareness': value} for the elements present in a manifest text."""
    found = {}
    for tag in ("dpiAware", "dpiAwareness"):
        m = re.search(r"<(?:\w+:)?%s\b[^>]*>\s*([^<]*?)\s*</" % tag, text)
        if m:
            found[tag] = m.group(1)
    return found


def summary(path):
    """One human-readable line per manifest, for logs."""
    try:
        mans = read_manifests(path)
    except OSError as ex:
        return ["manifest: cannot read (%s)" % ex]
    if not mans:
        return ["manifest: none embedded"]
    return ["manifest #%d: DPI %s" % (rid, dpi_settings(t) or "not declared (the app's own call decides)")
            for rid, t in mans]


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 0
    path = argv[1]
    try:
        mans = read_manifests(path)
    except OSError as ex:
        print("cannot read manifest:", ex)
        return 0
    if not mans:
        print("no RT_MANIFEST resource in", path)
    for rid, text in mans:
        print("---- RT_MANIFEST #%d (%d chars) ----" % (rid, len(text)))
        print(text.strip())
    for line in summary(path):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

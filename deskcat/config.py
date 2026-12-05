"""Settings: defaults, size presets, coat names, and load/save of settings.json (schema v2).

Guarantees (PHASE2_DECISIONS section 12):
- `load_cfg()` never raises and always returns a complete, valid dict: every DEFAULTS key with a value
  of the right type and range, plus any unknown keys from the file (kept for forward compatibility).
- A UTF-8 BOM (Notepad) or a UTF-16 BOM is tolerated.
- An unparsable file (truncated, empty, not a JSON object) is renamed to `settings.json.bad-<timestamp>`
  before defaults are used, so the user's file is never silently overwritten.
- `save_cfg(cfg)` is atomic (temp file in the same folder, fsync, `os.replace`, retried for up to 0.2 s while
  another process briefly locks settings.json). It returns True/False and never raises, so a failed save
  cannot break the UI or the frame loop.
- Loading removes `settings.*.tmp` files older than 60 s that a crash during a save left behind.
- Importing this module has no side effects (no file or folder is created or read).

Paths are module globals read at call time, so tests can patch `CFG_DIR` and `CFG` together.
"""
import json
import math
import re
import os
import tempfile
import time

import catart

from .ai import PROVIDER_IDS as AI_PROVIDERS

from .paths import APP_DIR as HERE

CFG_DIR = os.path.join(os.environ.get("APPDATA", HERE), "DeskCat")
CFG = os.path.join(CFG_DIR, "settings.json")
SCHEMA_VERSION = 2
DEFAULTS = dict(coat="pepper", size="Normal", desk="classic", letters=True, green=False, x=None, y=None,
                nap_after=45, schema=SCHEMA_VERSION, input_backend="poll", paused=False, hidden_until=None,
                first_run=True, update_check=True, update_last_check=None, update_notified="", update_skipped="",
                ai_provider="", ai_cat_voice=True)
SIZES = {"Big": 0.35, "Normal": 0.24, "Small": 0.18, "Mini": 0.13}
COAT_NAMES = {"pepper": "Black · green eyes", "gold": "Black · gold eyes", "calico": "Calico",
              "greywhite": "Grey & white", "silver": "Silver shaded", "mochi": "Mochi", "luna": "Luna",
              "tortie": "Tortie"}

NAP_MIN, NAP_MAX = 15, 300                 # seconds; out-of-range values are clamped
POS_LIMIT = 1_000_000                      # |x|, |y| beyond this are treated as garbage (bottom-right)
HIDE_MAX_AHEAD = 3600 + 60                 # "hide for 1 hour" + clock-skew slack, in wall-clock seconds
HIDDEN_FOREVER = -1                        # in-memory only: indefinite hide is never persisted
INPUT_BACKENDS = {"raw": "raw", "rawinput": "raw", "poll": "poll", "polling": "poll"}
TMP_PREFIX, TMP_SUFFIX = "settings.", ".tmp"  # save_cfg's temp files (tempfile.mkstemp in CFG_DIR)
STALE_TMP_AGE = 60.0                       # s; older temp files are leftovers of a crash during a save
REPLACE_RETRY_DELAYS = (0.01, 0.02, 0.04, 0.06, 0.07)   # s, 0.2 s in total: AV/indexer locks on settings.json
_sleep = time.sleep                        # module attribute so tests can patch it
UPDATE_CHECK_SKEW = 86400                  # s; a last-check time further in the future than this is rejected
VERSION_RE = re.compile(r"v?\d{1,4}(\.\d{1,4}){1,3}([-+][0-9A-Za-z.-]{1,20})?")   # "1.1.3", "v1.2.0-rc1"


# ------------------------------------------------------------------ validation (pure)
def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _choice(v, allowed):
    """Exact key, else a case-insensitive match, else None."""
    if not isinstance(v, str):
        return None
    if v in allowed:
        return v
    low = {a.lower(): a for a in allowed}
    return low.get(v.strip().lower())


def _pos(v):
    if _is_num(v) and abs(v) <= POS_LIMIT and float(v).is_integer():
        return int(v)
    return None


def validate_cfg(raw, now=None, existed=True):
    """Return (cfg, problems). `cfg` holds every DEFAULTS key with a valid value plus the unknown keys of
    `raw` (unchanged). `problems` lists human-readable notes (never key data, settings only).
    `now` is wall-clock time for the `hidden_until` guard (default `time.time()`); `existed` says whether a
    settings file existed (an existing file without `first_run` belongs to an existing user: False)."""
    now = time.time() if now is None else now
    raw = raw if isinstance(raw, dict) else {}
    out = {k: v for k, v in raw.items() if k not in DEFAULTS}          # unknown keys preserved
    problems = []

    def bad(key, why):
        problems.append(f"{key}: {why} -> {out[key]!r}")

    coats = [c for c in COAT_NAMES if c in catart.COATS]
    for key, allowed in (("coat", coats), ("desk", list(catart.DESKS)), ("size", list(SIZES))):
        v = raw.get(key, DEFAULTS[key])
        out[key] = _choice(v, allowed) or DEFAULTS[key]
        if key in raw and out[key] != v:
            bad(key, f"invalid {v!r}")

    for key in ("letters", "green", "paused", "update_check", "ai_cat_voice"):
        v = raw.get(key, DEFAULTS[key])
        out[key] = v if isinstance(v, bool) else DEFAULTS[key]
        if key in raw and not isinstance(v, bool):
            bad(key, f"not a bool {v!r}")

    x, y = _pos(raw.get("x")), _pos(raw.get("y"))
    if x is None or y is None:                                           # both or neither
        if raw.get("x") is not None or raw.get("y") is not None:
            problems.append(f"x/y: invalid {raw.get('x')!r}, {raw.get('y')!r} -> bottom-right")
        x = y = None
    out["x"], out["y"] = x, y

    v = raw.get("nap_after", DEFAULTS["nap_after"])
    if _is_num(v):
        out["nap_after"] = int(min(NAP_MAX, max(NAP_MIN, round(v))))
        if out["nap_after"] != v:
            bad("nap_after", f"out of range or not whole {v!r}")
    else:
        out["nap_after"] = DEFAULTS["nap_after"]
        bad("nap_after", f"not a number {v!r}")

    v = raw.get("input_backend", DEFAULTS["input_backend"])
    out["input_backend"] = INPUT_BACKENDS.get(v.strip().lower(), None) if isinstance(v, str) else None
    if out["input_backend"] is None:
        out["input_backend"] = DEFAULTS["input_backend"]
        bad("input_backend", f"unknown {v!r}")

    v = raw.get("hidden_until")
    if v is None:
        out["hidden_until"] = None
    elif _is_num(v) and v == HIDDEN_FOREVER:
        out["hidden_until"] = HIDDEN_FOREVER
    elif _is_num(v) and now < v <= now + HIDE_MAX_AHEAD:
        out["hidden_until"] = float(v)
    else:
        out["hidden_until"] = None
        if not (_is_num(v) and v <= now):                                # an expired deadline is normal
            bad("hidden_until", f"invalid or too far ahead {v!r}")

    v = raw.get("update_last_check")                                     # wall-clock epoch s of the last check
    if v is None:
        out["update_last_check"] = None
    elif _is_num(v) and 0 <= v <= now + UPDATE_CHECK_SKEW:
        out["update_last_check"] = float(v)
    else:
        out["update_last_check"] = None                                  # garbage or clock skew: check again
        bad("update_last_check", f"invalid or in the future {v!r}")

    for key in ("update_notified", "update_skipped"):                    # a release version, or "" for none
        v = raw.get(key, "")
        ok = isinstance(v, str) and (v == "" or VERSION_RE.fullmatch(v.strip()) is not None)
        out[key] = v.strip() if ok else ""
        if not ok:
            bad(key, f"not a version {v!r}")

    v = raw.get("ai_provider", "")                                      # the connected AI app, "" for none
    out["ai_provider"] = v if isinstance(v, str) and v in AI_PROVIDERS else ""
    if v not in ("", None) and out["ai_provider"] != v:
        bad("ai_provider", f"unknown {v!r}")

    schema = raw.get("schema")
    v1 = not (isinstance(schema, int) and not isinstance(schema, bool) and schema >= 2)
    out["schema"] = SCHEMA_VERSION if v1 else schema                     # a newer schema number is kept

    v = raw.get("first_run")
    if isinstance(v, bool) and not v1:
        out["first_run"] = v
    else:
        out["first_run"] = not existed                                   # a v1 / unreadable file: existing user
    return out, problems


# ------------------------------------------------------------------ load
def _decode(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def _backup_corrupt(path):
    """Rename an unparsable settings file aside; returns the new path or None. Never raises."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for i in range(100):
        dst = f"{path}.bad-{stamp}" + (f"-{i}" if i else "")
        if os.path.exists(dst):
            continue
        try:
            os.replace(path, dst)
            return dst
        except OSError:
            return None
    return None


def _remove_stale_temps(folder, now=None):
    """Delete save_cfg temp files (settings.*.tmp) older than STALE_TMP_AGE in `folder`: they are left over
    from a crash or power loss during a save. Never touches other files and never raises. Returns the
    number of files removed."""
    now = time.time() if now is None else now
    removed = 0
    try:
        entries = list(os.scandir(folder))
    except OSError:                                                      # no folder yet, or unreadable
        return 0
    for e in entries:
        name = e.name
        if not (name.startswith(TMP_PREFIX) and name.endswith(TMP_SUFFIX)) or name == os.path.basename(CFG):
            continue
        try:
            if e.is_file(follow_symlinks=False) and now - e.stat(follow_symlinks=False).st_mtime > STALE_TMP_AGE:
                os.remove(e.path)
                removed += 1
        except OSError:
            pass
    return removed


def load_cfg_detailed():
    """Return (cfg, problems, backup_path). Never raises. `backup_path` is set when a corrupt file was
    moved aside. Problems are for an error log or the About page; they never contain typed keys."""
    path = CFG
    problems, backup = [], None
    _remove_stale_temps(CFG_DIR)
    try:
        with open(path, "rb") as f:
            data = f.read()
    except FileNotFoundError:
        cfg, _ = validate_cfg({}, existed=False)
        return cfg, problems, None
    except OSError as ex:                                                # unreadable: keep the file as is
        cfg, _ = validate_cfg({}, existed=True)
        return cfg, [f"settings unreadable ({ex.__class__.__name__}); using defaults"], None
    try:
        raw = json.loads(_decode(data))
        if not isinstance(raw, dict):
            raise ValueError(f"top level is {type(raw).__name__}, not an object")
    except (ValueError, UnicodeDecodeError, RecursionError) as ex:
        backup = _backup_corrupt(path)
        problems.append(f"settings unparsable ({ex.__class__.__name__}); moved to {backup}; using defaults"
                        if backup else f"settings unparsable ({ex.__class__.__name__}); using defaults")
        raw = {}
    if raw.get("hidden_until") == HIDDEN_FOREVER:                        # indefinite hide is not persisted
        raw = {**raw, "hidden_until": None}
    cfg, p = validate_cfg(raw, existed=True)
    return cfg, problems + p, backup


def load_cfg():
    """Validated settings dict (DEFAULTS keys + unknown keys). Never raises."""
    try:
        return load_cfg_detailed()[0]
    except Exception:                                                    # last-resort guard: never crash start-up
        return dict(DEFAULTS, first_run=False)


# ------------------------------------------------------------------ save
def to_disk(cfg):
    """The dict that save_cfg writes: validated, current schema, indefinite hide dropped. Pure."""
    out, _ = validate_cfg(cfg if isinstance(cfg, dict) else {})
    if out["hidden_until"] == HIDDEN_FOREVER:
        out["hidden_until"] = None
    return out


def _replace_with_retry(src, dst):
    """os.replace, retried on PermissionError (an antivirus scanner or the search indexer briefly holding
    settings.json open) for at most sum(REPLACE_RETRY_DELAYS) = 0.2 s. Other errors are raised at once."""
    for delay in REPLACE_RETRY_DELAYS + (None,):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if delay is None:
                raise
            _sleep(delay)


def save_cfg(cfg):
    """Atomically write settings.json. Returns True on success, False on any failure. Never raises.
    The caller's dict is not modified."""
    tmp = None
    try:
        text = json.dumps(to_disk(cfg), indent=2)
        os.makedirs(CFG_DIR, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=TMP_PREFIX, suffix=TMP_SUFFIX, dir=CFG_DIR)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _replace_with_retry(tmp, CFG)
        tmp = None
        return True
    except Exception:
        return False
    finally:
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                pass

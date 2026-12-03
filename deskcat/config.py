"""Settings: defaults, size presets, coat names, load/save of settings.json."""
import json
import os

from .paths import APP_DIR as HERE

CFG_DIR = os.path.join(os.environ.get("APPDATA", HERE), "DeskCat")
CFG = os.path.join(CFG_DIR, "settings.json")
DEFAULTS = dict(coat="pepper", size="Normal", desk="classic", letters=True, green=False, x=None, y=None,
                nap_after=45)
SIZES = {"Big": 0.35, "Normal": 0.24, "Small": 0.18, "Mini": 0.13}
COAT_NAMES = {"pepper": "Black · green eyes", "gold": "Black · gold eyes", "calico": "Calico",
              "greywhite": "Grey & white", "silver": "Silver shaded", "mochi": "Mochi", "luna": "Luna",
              "tortie": "Tortie"}


def load_cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            return {**DEFAULTS, **json.load(f)}
    except Exception:
        return dict(DEFAULTS)


def save_cfg(cfg):
    os.makedirs(CFG_DIR, exist_ok=True)
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)

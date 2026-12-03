"""Where the app lives. APP_DIR is the folder holding desk_cat.pyw (the monolith's HERE)."""
import os
import sys

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENTRY = os.path.join(APP_DIR, "desk_cat.pyw")


def resource_path(rel):
    """Bundled data file: inside the PyInstaller one-file temp dir when frozen, else next to the app."""
    return os.path.join(getattr(sys, "_MEIPASS", APP_DIR), rel)

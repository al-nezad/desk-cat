"""Desk Cat unit tests (stdlib unittest). Run from the repo root:
    python -m unittest discover -s tests -t .      or      python tests/run_all.py

Importing this package isolates the process first (temp APPDATA/LOCALAPPDATA, withdrawn Tk windows,
no bytecode files); see tests/helpers.py. Test modules should import `tests.helpers` before deskcat."""
from . import helpers  # noqa: F401  (isolation side effects must run before any deskcat import)

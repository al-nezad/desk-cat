"""The right-click menu. `build_menu(self)` receives the DeskCat app (moved verbatim)."""
import os
import tkinter as tk

import catart as A

from .config import COAT_NAMES, SIZES
from .startup import STARTUP_LNK


def build_menu(self):
    m = tk.Menu(self.root, tearoff=0)
    self.v_coat = tk.StringVar(value=self.cfg["coat"])
    self.v_size = tk.StringVar(value=self.cfg["size"])
    self.v_desk = tk.StringVar(value=self.cfg["desk"])
    self.v_letters = tk.BooleanVar(value=self.cfg["letters"])
    self.v_green = tk.BooleanVar(value=self.cfg["green"])
    self.v_startup = tk.BooleanVar(value=os.path.exists(STARTUP_LNK))
    coats = tk.Menu(m, tearoff=0)
    for key, label in COAT_NAMES.items():
        coats.add_radiobutton(label=label, variable=self.v_coat, value=key, command=self.apply)
    sizes = tk.Menu(m, tearoff=0)
    for s in SIZES:
        sizes.add_radiobutton(label=s, variable=self.v_size, value=s, command=self.apply)
    desks = tk.Menu(m, tearoff=0)
    for d in A.DESKS:
        desks.add_radiobutton(label=d.capitalize(), variable=self.v_desk, value=d, command=self.apply)
    m.add_cascade(label="Coat", menu=coats)
    m.add_cascade(label="Size", menu=sizes)
    m.add_cascade(label="Desk colours", menu=desks)
    m.add_separator()
    m.add_checkbutton(label="Show key letters", variable=self.v_letters, command=self.apply)
    m.add_checkbutton(label="Green screen", variable=self.v_green, command=self.apply)
    m.add_checkbutton(label="Start with Windows", variable=self.v_startup, command=self.toggle_startup)
    m.add_separator()
    m.add_command(label="Move to bottom-right", command=self.reset_pos)
    m.add_command(label="Quit", command=self.quit)
    self.menu = m

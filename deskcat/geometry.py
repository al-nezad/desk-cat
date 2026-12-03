"""Coordinate-space constants: the reel crop shown in the cat window, supersampling, critter canvas."""
X0, Y0, RW, RH = 150, 640, 810, 840          # crop of the reel's coordinate space shown in the window
SS = 3                                       # supersample (3x keeps the small cat crisp)
HEAD = (570, 870)
CRIT = 180                     # critter canvas in its own units; feet rest at y=172
CRIT_SCALE = 1.25              # relative to the cat's size

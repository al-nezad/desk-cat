"""The animal mouse's two poses, drawn in its 180x180 canvas units, and the sprite build (render_mouse)."""
import math

from PIL import Image

import catart as A

from .geometry import SS
from .render import CritCtx

GREY, GREY_D, BELLY = (152, 150, 160), (100, 98, 110), (228, 224, 228)
PINK, PINK_D, BEAD, WHITE = (244, 168, 178), (214, 120, 136), (20, 20, 24), (255, 255, 255)


def draw_mouse_sitting(c, blink, sniff, ear):
    """Sitting up, facing you."""
    c.line(A.bezier((112, 160), (152, 170), (172, 138), (150, 110), 14), PINK_D, 5)        # tail
    for ex in (56, 124):                                                                    # ears
        c.ell(ex, 50 - ear, 24, 24, GREY_D)
        c.ell(ex, 50 - ear, 22, 22, GREY)
        c.ell(ex, 52 - ear, 14, 14, PINK)
    c.ell(90, 128, 40, 44, GREY_D)                                                          # body
    c.ell(90, 128, 38, 42, GREY)
    c.ell(90, 140, 25, 28, BELLY)
    c.ell(72, 169, 11, 5, PINK)                                                             # feet
    c.ell(108, 169, 11, 5, PINK)
    c.ell(90, 82, 36, 32, GREY_D)                                                           # head
    c.ell(90, 82, 34, 30, GREY)
    c.ell(90, 97, 16, 11, BELLY)                                                            # muzzle
    c.ell(80, 121, 6.5, 5.5, PINK)                                                          # little hands
    c.ell(100, 121, 6.5, 5.5, PINK)
    for x in (76, 104):                                                                     # bead eyes
        if blink:
            c.line([(x - 6, 81), (x + 6, 81)], BEAD, 3, caps=False)
        else:
            c.ell(x, 80, 6.5, 7.5, BEAD)
            c.ell(x - 2, 77, 2.3, 2.3, WHITE)
    c.ell(90, 91 + sniff, 5.5, 4.2, PINK_D)                                                 # nose
    c.line([(90, 95 + sniff), (90, 100)], GREY_D, 1.6, caps=False)
    for sgn in (-1, 1):                                                                     # whiskers
        for dy, ang in ((-3, -7), (1, 0), (5, 7)):
            c.line([(90 + sgn * 12, 95 + dy + sniff), (90 + sgn * 44, 95 + dy + ang)], (118, 116, 126), 1.4,
                   caps=False)


def draw_mouse_running(c, ph):
    """Side view, running right (mirrored for left)."""
    bob = -3 * abs(math.sin(ph))
    tail = [(42 - i * 4, 140 + bob + 7 * math.sin(ph * 0.8 + i * 0.55) * (i / 9)) for i in range(10)]
    c.line(tail, PINK_D, 4.5)
    for lx, off in ((64, 0.0), (114, math.pi)):                                             # far legs
        a = ph + off + math.pi / 2
        c.ell(lx + 8 * math.sin(a), 166 - max(0.0, math.cos(a)) * 6, 9, 4.5, PINK_D)
    c.ell(84, 135 + bob, 47, 30, GREY_D)                                                    # body
    c.ell(84, 135 + bob, 45, 28, GREY)
    c.ell(90, 149 + bob, 32, 11, BELLY)
    for lx, off in ((72, math.pi), (122, 0.0)):                                             # near legs
        a = ph + off
        c.ell(lx + 9 * math.sin(a), 167 - max(0.0, math.cos(a)) * 7, 10, 5, PINK)
    c.ell(130, 120 + bob, 27, 23, GREY_D)                                                   # head
    c.ell(130, 120 + bob, 25, 21, GREY)
    c.ell(152, 125 + bob, 19, 12, GREY)                                                     # snout
    c.ell(170, 123 + bob, 4.5, 4, PINK_D)                                                   # nose
    c.ell(117, 95 + bob, 18, 18, GREY_D)                                                    # ear
    c.ell(117, 95 + bob, 16, 16, GREY)
    c.ell(119, 96 + bob, 10, 10, PINK)
    c.ell(143, 114 + bob, 4.5, 5.2, BEAD)                                                   # eye
    c.ell(142, 112 + bob, 1.7, 1.7, WHITE)
    for dy, ang in ((-3, -6), (1, 0), (5, 6)):
        c.line([(160, 126 + dy + bob), (178, 126 + dy + ang + bob)], (118, 116, 126), 1.3, caps=False)


def render_mouse(mode, blink, sniff, ear, ph, face, kc, s):
    """The mouse sprite for Critter.draw: returns (img, xoff), img RGBA straight alpha.

    mode "sit": s x s px, drawn facing you (blink/sniff/ear used, ph/face ignored), xoff 0.
    mode "run": (s + 1) x s px, side view at leg phase ph, mirrored when face < 0 (blink/sniff/ear
    ignored). The running whiskers reach x ~178.6 of the 180-unit canvas, so one extra px column keeps
    them from being cut at some sizes; when mirrored the sprite is shown 1 px further left (xoff -1), so
    every pixel lands exactly where the s x s sprite put it. Show the sprite at x = int(px - s / 2) + xoff.
    kc = app.k * CRIT_SCALE, s = Critter.side()."""
    pad = 1 if mode == "run" else 0
    img = Image.new("RGBA", ((s + pad) * SS, s * SS), (0, 0, 0, 0))
    c = CritCtx(img, kc)
    if mode == "sit":
        draw_mouse_sitting(c, blink, sniff, ear)
    else:
        draw_mouse_running(c, ph)
        if face < 0:
            img = img.transpose(Image.FLIP_LEFT_RIGHT)
    return img.reduce(SS), (-pad if mode == "run" and face < 0 else 0)

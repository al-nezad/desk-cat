"""Cat behaviour: frame state (eyes, head, paws, pops, z's, hearts, tail), hearts and the
"is anything animating" test. Functions taking `self` receive the DeskCat app (moved verbatim)."""
import math

from .timing import CAT_BLINK, TAIL_BURST, in_window


def spawn_heart(self, now):
    if now - self.last_heart > 0.45:
        self.hearts.append((now, 480 + 220 * (len(self.hearts) % 2)))
        self.last_heart = now

def state(self, now):
    idle = now - self.last_input
    sleeping = idle > self.cfg["nap_after"]
    if sleeping and self.sleep_start is None:
        self.sleep_start = now
    if not sleeping:
        self.sleep_start = None
    petting = now < self.pet_until or now < self.happy_until

    m = self.critter
    if m.speed > 25 or now - self.last_move < 1.4 or now - self.last_key > 1.0:
        look = self.to_reel(*m.center())                    # watch the mouse
    else:
        look = (600, 1360)                                  # typing: eyes on the keys

    lp = rp = 0.0
    pops = []
    for t0, paw, label in self.taps:
        age = now - t0
        if age < 0.2:
            lift = math.sin(math.pi * age / 0.2)
            if paw == 0:
                lp = max(lp, lift)
            else:
                rp = max(rp, lift)
        if label and self.cfg["letters"] and not self.password and age < 0.75:
            pops.append((age, label, paw))
    pops = pops[-4:]

    eyes = "open"
    head = (max(-12, min(12, (look[0] - 570) * 0.03)), max(-6, min(8, (look[1] - 900) * 0.015)))
    zs = []
    if sleeping:
        eyes = "closed"
        ts = now - self.sleep_start
        head = (0, 18 + 5 * math.sin(ts * 2.6))
        zs = [((((ts + i * 0.45) % 1.35) / 1.3), i) for i in range(3) if ((ts + i * 0.45) % 1.35) < 1.3]
        look = None
    elif petting:
        eyes = "happy"
        wig = math.sin(now * 7)
        head = (6 * wig, 6 + 4 * abs(wig))
    elif self.password:
        eyes = "slit"
    elif in_window(now, CAT_BLINK):
        eyes = "blink"

    self.hearts = [h for h in self.hearts if now - h[0] < 1.0]
    hearts = [((now - t0) / 1.0, hx) for t0, hx in self.hearts]
    click = (now - self.click_t) / 0.35 if now - self.click_t < 0.35 else None
    return dict(coat=self.cfg["coat"], desk=self.cfg["desk"], head=head, look=look, eyes=eyes, lp=lp, rp=rp, pops=pops, zs=zs, hearts=hearts, click=click, wag=self.wag(now, idle))

def wag(self, now, idle):
    # tail sways while you're active, then only in short lazy bursts (lets idle frames be skipped)
    if idle < 6:
        amp = 1.0
    else:
        period, duration = TAIL_BURST
        ph = now % period
        amp = math.sin(math.pi * ph / duration) if ph < duration else 0.0
    return round(14 * amp * math.sin(now * 2.4), 1)

def animating(self, now):
    """True while anything on screen can change: the renderer then runs on 60 fps deadlines."""
    idle = now - self.last_input
    mouse = self.critter
    return bool(
        self.drag or self.taps or self.hearts
        or mouse.speed > 1 or now - self.last_move < 1.5          # chase + eyes following
        or now - self.click_t < 0.4                               # mouse hop
        or now < self.pet_until or now < self.happy_until
        or idle > self.cfg["nap_after"]                           # napping: head bob + z's
        or idle < 6 or in_window(now, TAIL_BURST)                 # tail sway
        or in_window(now, CAT_BLINK)
        or (mouse.mode == "sit" and mouse.sit_animating(now)))

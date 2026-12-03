"""Cat behaviour with the approved TUNING (no Win32): taps, event kinds, keycaps, transitions, nap,
pause, hide. LEGACY parity with v1.0.2 is covered by test_behaviour_traces."""
import math
import unittest

from tests.test_behaviour_helpers import DT, B, C, Ev, Host, Sim, head_screen

KEY = lambda label="A", **k: Ev(B.KEY_DOWN, label=label, **k)  # noqa: E731


def max_step(frames, get):
    """Largest per-frame change of a scalar or 2-vector over consecutive frames."""
    worst, prev = 0.0, None
    for _, S in frames:
        v = get(S)
        if prev is not None and v is not None:
            if isinstance(v, (tuple, list)):
                worst = max(worst, max(abs(a - b) for a, b in zip(v, prev)))
            else:
                worst = max(worst, abs(v - prev))
        prev = v
    return worst


class Taps(unittest.TestCase):
    def test_alternation_and_labels(self):
        h = Host()
        sim = Sim(h)
        for lab in "ABCD":
            sim.tick([KEY(lab)])
            sim.run(0.1)
        self.assertEqual([(p, l) for _, p, l in h.taps if l], [(1, "A"), (0, "B"), (1, "C"), (0, "D")][-len(h.taps):])

    def test_chord_lifts_both_paws(self):
        h = Host()
        sim = Sim(h)
        sim.tick([KEY("A"), KEY("B")])
        S = sim.run(0.1) or sim.S
        self.assertGreater(sim.S["lp"] + sim.S["rp"], 0)
        self.assertEqual({p for _, p, _ in h.taps}, {0, 1})

    def test_clicks_and_wheel_never_tap(self):
        h = Host()
        sim = Sim(h)
        sim.run(1.0)
        t_before = h.last_input
        for ev in (Ev(B.BUTTON_DOWN, button=1), Ev(B.ACTIVITY), Ev(B.BUTTON_DOWN, button=2), Ev(B.ACTIVITY)):
            sim.tick([ev])
            sim.run(0.3)
        self.assertEqual(h.taps, [])
        self.assertEqual(h.last_key, -9.0)
        self.assertGreater(h.last_input, t_before)                 # but they all wake the cat

    def test_button_down_hops(self):
        h = Host()
        sim = Sim(h)
        sim.tick([Ev(B.BUTTON_DOWN, button=1)])
        self.assertAlmostEqual(h.click_t, sim.now)
        self.assertGreater(h.critter.hop(sim.now + 0.1), 0)

    def test_guessed_key_is_a_tap(self):
        """Input only guesses from key evidence (bit 0 on that VK): every key_down taps."""
        h = Host()
        sim = Sim(h)
        sim.tick([KEY("Q", guessed=True)])
        self.assertEqual([l for _, _, l in h.taps], ["Q"])
        self.assertEqual(h.last_key, sim.now)

    def test_keycaps_hidden_by_letters_off_and_password(self):
        for cfg, pw in (({"letters": False}, False), ({}, True)):
            h = Host(cfg=cfg)
            sim = Sim(h)
            sim.tick([Ev(B.PASSWORD, on=pw), KEY("Q")], state=True)
            self.assertEqual(sim.S["pops"], [])
            self.assertTrue(h.taps)                                # the paw still taps

    def _type(self, rate, secs=2.0):
        """Type at `rate` keys/s; yields every frame's pops (60 fps)."""
        h = Host()
        sim = Sim(h)
        nxt, n = sim.now, 0
        for _ in range(int(secs / DT)):
            ev = []
            if sim.now + DT >= nxt:
                ev = [KEY("ABCDEFGHIJ"[n % 10])]
                n += 1
                nxt += 1 / rate
            S = sim.tick(ev)
            if sim.n % 2 == 0:
                yield sim.now, S["pops"]

    @staticmethod
    def _alpha(age):
        x = min(1.0, max(0.0, (age - 0.4) / 0.35))       # catart.draw_keypops: 1 - smooth((age-0.4)/0.35)
        return 1 - x * x * (3 - 2 * x)

    def test_keycaps_at_most_four_plus_one_fading(self):
        for rate in (6, 10, 12, 15, 20, 30):
            worst = max(len(p) for _, p in self._type(rate, 3.0))
            self.assertLessEqual(worst, 5, f"{rate}/s: {worst} keycaps drawn")

    def test_pushed_out_keycap_fades_quickly(self):
        """The 5th-newest keycap fades out within 0.1 s. Measured alpha on its last visible frame: 0.015 at
        6 keys/s, 0.10 at 10, 0.21 at 12 (about 140 wpm). Faster, the fade only spans 1-2 frames: with at most
        5 caps and ages driving both rise and fade, a longer alpha-only fade needs a renderer change."""
        for rate, limit in ((6, 0.05), (8, 0.1), (10, 0.12), (12, 0.25)):
            prev = {}
            for now, pops in self._type(rate, 3.0):
                cur = {(label, paw): age for age, label, paw in pops}
                for key, age in prev.items():
                    if key not in cur:
                        self.assertLess(self._alpha(age), limit, f"{rate}/s: keycap cut at alpha {self._alpha(age):.2f}")
                prev = cur
            # fading cap: from 5 caps on screen, the oldest must be gone within 0.1 s + one frame
            frames = list(self._type(rate))
            for k, (now, pops) in enumerate(frames):
                if len(pops) == 5 and now < frames[-1][0] - 0.15:
                    oldest = pops[0][1:]
                    later = [p for t, p in frames[k:] if t <= now + 0.1 + 2 * DT]
                    self.assertTrue(any(oldest not in [q[1:] for q in p] for p in later), f"{rate}/s")

    def test_legacy_cuts_at_four(self):
        h = Host(tuning=B.LEGACY, motion=C.LEGACY_MOTION)
        sim = Sim(h)
        for lab in "ABCDE":
            sim.tick([KEY(lab)])
            sim.tick()
        S = B.state(h, sim.now)
        self.assertEqual([l for _, l, _ in S["pops"]], list("BCDE"))


class Moves(unittest.TestCase):
    def test_moves_come_only_from_move_events(self):
        h = Host()
        sim = Sim(h)
        B.step(h, sim.now + DT, [], (950, 500))           # the cursor changed, but Input reported no move
        self.assertEqual(h.last_move, -9.0)
        self.assertEqual(h.last_mouse, (950, 500))
        B.step(h, sim.now + 2 * DT, [Ev(B.MOVE, sim.now + 2 * DT, pos=(952, 500))], (952, 500))
        self.assertEqual(h.last_move, sim.now + 2 * DT)

    def test_slow_motion_keeps_the_chase(self):
        h = Host()
        sim = Sim(h)                                       # Sim reports moves like PointerPoller (2 px anchor)
        sim.run(1.0, lambda s: ((), (900 + s.n, 500)))     # 120 px/s, 1 px per tick
        self.assertTrue(h.critter.target(sim.now)[0])

    def test_hover_petting_and_hearts(self):
        h = Host()
        sim = Sim(h)
        hx, hy = head_screen(h)
        sim.run(1.0, lambda s: ((), (hx + (3 if s.n % 2 else -3), hy)))
        self.assertEqual(sim.S["eyes"], "happy")
        self.assertGreaterEqual(len(h.hearts), 2)

    def test_no_hover_petting_while_dragging(self):
        h = Host()
        sim = Sim(h)
        hx, hy = head_screen(h)
        h.drag = (0, 0, 0, 0, True)
        sim.run(0.5, lambda s: ((), (hx + s.n % 2 * 4, hy)))
        self.assertEqual(h.hearts, [])


class Eyes(unittest.TestCase):
    def test_priority(self):
        h = Host(cfg={"nap_after": 15})
        sim = Sim(h)
        sim.tick([Ev(B.PASSWORD, on=True)], state=True)
        sim.run(0.5)
        self.assertIn(sim.S["eyes"], ("slit",))
        B.cat_clicked(h, sim.now)
        sim.tick(state=True)
        self.assertEqual(sim.S["eyes"], "happy")                   # happy beats slit
        sim.run(16.0)
        self.assertEqual(sim.S["eyes"], "closed")                  # sleep beats everything
        h.happy_until = sim.now + 1.0
        sim.tick(state=True)
        self.assertEqual(sim.S["eyes"], "closed")
        self.assertIsNone(sim.S["look"])

    def test_look_keys_while_typing(self):
        h = Host()
        sim = Sim(h)
        sim.run(2.0)
        for _ in range(20):
            sim.tick([KEY("K")])
            sim.run(0.15)
        self.assertLess(math.dist(sim.S["look"], B.LOOK_KEYS), 5)  # eased onto the keys


class Transitions(unittest.TestCase):
    LIMIT_HEAD = 2.0          # reel units per frame (follower <= 1.6 + wiggle 0.7 / bob 0.22 motion)

    def _frames(self, tuning, script, cfg=None):
        h = Host(cfg=cfg, tuning=tuning, motion=C.MOTION if tuning is B.TUNING else C.LEGACY_MOTION)
        sim = Sim(h)
        script(h, sim)
        return sim.frames

    def _nap_cycle(self, h, sim):
        sim.run(16.5)                                              # nap entry at 15 s
        sim.tick([KEY("A")])                                       # nap exit
        sim.run(2.0)

    def _pet_cycle(self, h, sim):
        sim.run(0.5)
        hx, hy = head_screen(h)
        sim.run(1.0, lambda s: ((), (hx + (3 if s.n % 2 else -3), hy)))
        sim.run(1.0)
        B.cat_clicked(h, sim.now)
        sim.run(2.0)

    def _look_switch(self, h, sim):
        sim.run(2.0)
        for _ in range(10):
            sim.tick([KEY("T")])
            sim.run(0.15)
        sim.run(2.0)                                              # typing stops -> eyes back to the mouse

    def test_head_has_no_pops(self):
        for name, script, cfg in (("nap", self._nap_cycle, {"nap_after": 15}), ("pet", self._pet_cycle, None),
                                  ("look", self._look_switch, None)):
            new = max_step(self._frames(B.TUNING, script, cfg), lambda S: S["head"])
            old = max_step(self._frames(B.LEGACY, script, cfg), lambda S: S["head"])
            self.assertLessEqual(new, self.LIMIT_HEAD, f"{name}: head jumps {new:.2f}/frame (v1.0.2 {old:.2f})")
            self.assertGreater(old, 5.0, f"{name}: scenario does not exercise the v1.0.2 pop")

    def test_tail_has_no_pops(self):
        def idle_edge(h, sim):
            sim.tick([KEY("A")])
            sim.run(9.0)                                          # crosses idle = 6 s
            sim.tick([KEY("B")])                                  # first input after idle
            sim.run(1.0)
        new = max_step(self._frames(B.TUNING, idle_edge), lambda S: S["wag"])
        old = max_step(self._frames(B.LEGACY, idle_edge), lambda S: S["wag"])
        self.assertLessEqual(new, 0.8, f"tail jumps {new:.2f}/frame (v1.0.2 {old:.2f})")

    def test_z_stagger_and_drift_out(self):
        h = Host(cfg={"nap_after": 15})
        sim = Sim(h)
        sim.run(15.0)
        first_age = {}
        for _ in range(int(2.0 / DT)):
            S = sim.tick(state=True)
            for age, i in S["zs"]:
                first_age.setdefault(i, age)
        self.assertEqual(sorted(first_age), [0, 1, 2])
        self.assertTrue(all(a < 0.05 for a in first_age.values()), first_age)   # each z starts at the bottom
        sim.tick([KEY("W")], state=True)
        alive = {i for _, i in sim.S["zs"]}
        self.assertTrue(alive)                                    # z's float on after waking ...
        after = set()
        for _ in range(int(1.5 / DT)):
            S = sim.tick(state=True)
            self.assertNotEqual(S["eyes"], "closed")
            after |= {i for _, i in S["zs"]}
        self.assertLessEqual(after, alive)                        # ... none respawns ...
        self.assertEqual(sim.S["zs"], [])                         # ... and they are gone

    def test_first_frame_after_renderer_sleep(self):
        """The renderer skips state() while asleep; the first frame after a wake-up must not jump."""
        h = Host()
        sim = Sim(h)
        sim.run(10.0)                                      # quiet; followers settled
        last = sim.S
        for _ in range(int(3.0 / DT)):
            sim.tick(state=False)                          # renderer asleep: no frame_state
        sim.tick([KEY("A")], state=True)                   # a key wakes it
        sim.tick(state=True)
        S0, S1 = sim.frames[-2][1], sim.frames[-1][1]
        self.assertLessEqual(max(abs(a - b) for a, b in zip(S0["head"], last["head"])), 0.5)
        self.assertLessEqual(abs(S1["wag"] - S0["wag"]), 0.8)

    def test_renderer_can_sleep_after_transitions(self):
        h = Host()
        sim = Sim(h)
        hx, hy = head_screen(h)
        sim.run(0.5, lambda s: ((), (hx + (3 if s.n % 2 else -3), hy)))
        quiet = False
        for _ in range(int(9 / DT)):
            sim.tick()
            if not B.animating(h, sim.now):
                quiet = True
                break
        self.assertTrue(quiet)
        self.assertFalse(h.beh.busy)


class Nap(unittest.TestCase):
    def test_boundary_and_each_input_wakes(self):
        for ev, cur in ((KEY("A"), None), (Ev(B.ACTIVITY), None), (Ev(B.BUTTON_DOWN, button=1), None),
                        (None, (950, 500))):
            h = Host(cfg={"nap_after": 15})
            sim = Sim(h)
            sim.run(14.9)
            self.assertNotEqual(sim.S["eyes"], "closed")
            sim.run(0.3)
            self.assertEqual(sim.S["eyes"], "closed")
            sim.tick([ev] if ev else [], cur, state=True)
            self.assertNotEqual(sim.S["eyes"], "closed", ev)

    def test_nap_after_change_applies_next_frame(self):
        h = Host(cfg={"nap_after": 300})
        sim = Sim(h)
        sim.run(20.0)
        self.assertNotEqual(sim.S["eyes"], "closed")
        h.cfg["nap_after"] = 15
        sim.tick(state=True)
        self.assertEqual(sim.S["eyes"], "closed")
        h.cfg["nap_after"] = 60
        sim.tick(state=True)
        self.assertNotEqual(sim.S["eyes"], "closed")

    def test_clamp_nap_after(self):
        for v, want in ((45, 45), (5, 15), (1000, 300), ("45", 45), (None, 45), (True, 45), (float("nan"), 45),
                        (29.6, 30)):
            self.assertEqual(B.clamp_nap_after(v), want, v)


class Pause(unittest.TestCase):
    def test_paused_ignores_global_input_but_naps(self):
        h = Host(cfg={"nap_after": 15})
        sim = Sim(h)
        sim.tick([KEY("A")])
        B.set_paused(h, True, sim.now, h.cursor)
        self.assertEqual(h.taps, [])                              # letters cleared at once
        t_pause = sim.now
        sim.run(5.0, lambda s: ([KEY("B"), Ev(B.BUTTON_DOWN, button=1), Ev(B.ACTIVITY)], (900 + s.n % 40, 500)))
        self.assertEqual(h.taps, [])
        self.assertEqual(h.click_t, -9.0)
        self.assertFalse(h.critter.target(sim.now)[0])            # no chase
        sim.tick([Ev(B.PASSWORD, on=True)])
        self.assertTrue(h.password)                               # privacy still tracked
        sim.run(11.0, lambda s: ([KEY("C")], None))               # typing does not keep it awake
        self.assertEqual(sim.S["eyes"], "closed")
        self.assertLess(h.last_input, t_pause + 1e-9)
        B.cat_clicked(h, sim.now)                                 # explicit pet works and wakes
        sim.tick(state=True)
        self.assertEqual(sim.S["eyes"], "happy")

    def test_resume_resyncs(self):
        calls = []

        class FakeInput:
            def resync(self, now, cursor):
                calls.append((now, tuple(cursor)))
        h = Host(input=FakeInput())
        sim = Sim(h)
        B.set_paused(h, True, sim.now, h.cursor)
        sim.run(3.0, lambda s: ((), (500, 300)))
        B.set_paused(h, False, sim.now, (500, 300))
        self.assertEqual(h.last_input, sim.now)
        self.assertEqual(h.last_mouse, (500, 300))
        sim.tick((), (500, 300))
        self.assertEqual(h.last_move, -9.0)                       # no chase from the cursor that moved meanwhile
        self.assertEqual(h.taps, [])
        self.assertEqual(calls[0][1], (500, 300))                 # the input source re-baselined too

    def test_persisted(self):
        h = Host(cfg={"paused": True})
        self.assertTrue(h.paused)
        self.assertEqual(B.persisted(h), {"paused": True, "hidden_until": None})


class Hide(unittest.TestCase):
    def test_restore_persisted_timed_hide(self):
        wall = 1_700_000_000.0
        for hu, want in ((wall + 600, wall + 600), (wall - 1, None), ("x", None), (None, None), (True, None)):
            h = Host(cfg={"hidden_until": hu})
            B.init_fields(h, 1000.0, (0, 0), wall)
            self.assertEqual(h.hidden_until, want, hu)

    def test_timed_hide_and_unhide(self):
        h = Host()
        sim = Sim(h)
        sim.run(0.5, lambda s: ([KEY("A")] if s.n == 1 else [], (300 + s.n, 300)))
        wall = 1_700_000_000.0
        B.hide_for(h, 3600, wall)
        self.assertTrue(B.is_hidden(h, wall + 10))
        self.assertFalse(B.animating(h, sim.now, wall + 10))
        self.assertEqual((h.taps, h.hearts), ([], []))
        self.assertEqual(B.persisted(h)["hidden_until"], wall + 3600)
        self.assertFalse(B.hide_expired(h, wall + 3599))
        self.assertTrue(B.hide_expired(h, wall + 3600))
        B.unhide(h, sim.now, (800, 800))                          # (h.input is None here: no source resync)
        self.assertIsNone(h.hidden_until)
        self.assertEqual((h.critter.px, h.critter.py), h.critter.home())
        self.assertEqual(h.last_input, sim.now)

    def test_wall_clock_going_back_ends_a_timed_hide(self):
        """QA F1: hide_for(3600), then the wall clock is set back a day: not hidden for 25 h."""
        h = Host()
        wall = 1_700_000_000.0
        B.hide_for(h, 3600, wall)
        self.assertTrue(B.is_hidden(h, wall + 3599))
        self.assertFalse(B.hide_expired(h, wall + 3599))
        back = wall - 86400.0                                   # fake wall clock: one day back
        self.assertFalse(B.is_hidden(h, back))
        self.assertTrue(B.hide_expired(h, back))
        self.assertTrue(B.animating(h, 1000.0, back))           # renderer not kept asleep by the stale deadline
        self.assertFalse(B.animating(h, 1000.0, wall + 10))     # a real hide still stops it
        self.assertFalse(B.is_hidden(h, wall - (B.HIDE_MAX_AHEAD - 3600) - 1))      # 1 s past the guard
        self.assertTrue(B.is_hidden(h, wall - (B.HIDE_MAX_AHEAD - 3600)))           # exactly at the guard
        B.hide_for(h, None, wall)                               # indefinite hide: no guard
        self.assertTrue(B.is_hidden(h, back))
        self.assertFalse(B.hide_expired(h, back))

    def test_hidden_ignores_input(self):
        h = Host()
        sim = Sim(h)
        B.hide_for(h, None, 1_700_000_000.0)
        sim.run(0.5, lambda s: ([KEY("A"), Ev(B.BUTTON_DOWN, button=1)], (300 + 3 * s.n, 300)))
        self.assertEqual((h.taps, h.click_t, h.last_move), ([], -9.0, -9.0))

    def test_indefinite_hide_not_persisted(self):
        h = Host()
        B.hide_for(h, None, 1_700_000_000.0)
        self.assertTrue(B.is_hidden(h, 2_000_000_000.0))
        self.assertIsNone(B.persisted(h)["hidden_until"])


if __name__ == "__main__":
    unittest.main()

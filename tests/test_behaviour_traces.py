"""v1.0.2 trace replay.

The traces (tests/fixtures/behaviour/traces_v1.0.2.json.gz) were recorded from the unchanged v1.0.2
desk_cat.pyw (commit and sha256 in the fixture's meta) by tests/fixtures/behaviour/record_traces.py:
12 scripted scenarios at 120 Hz with the per-tick inputs (cursor, keys down, last-input tick, password
focus, cat-window press/drag/release) and, at 60 Hz, the state(now) dict, the critter physics and the
behaviour fields; animating(now) on every tick.

1. LegacyReplay: the v1.0.2 polling rules as events (LegacyPoll) + behaviour LEGACY + critter
   LEGACY_MOTION reproduce every recorded value exactly (floats compared exactly).
2. PollSourceReplay: the same inputs through the real input_poll.PollInputSource (fake api) +
   behaviour.step (LEGACY tuning). Every letter press of v1.0.2 is still a tap and no new tap appears;
   only the guessed (unlabelled) ones without key evidence are gone (clicks, wheel, edge pushes); the
   cat never wakes later; slow moves register; no keycap while a password box has focus.
"""
import unittest

from deskcat import input_poll

from tests.test_behaviour_helpers import B, C, FixtureApi, Host, LegacyPoll, jsonable, load_fixture

DATA = load_fixture()


def _host(sc, tuning=B.LEGACY, motion=C.LEGACY_MOTION):
    ini = sc["init"]
    h = Host(cfg=ini["cfg"], tuning=tuning, motion=motion, x=ini["x"], y=ini["y"], cursor=tuple(ini["cursor"]),
             now=ini["t0"], vscreen=tuple(ini["vscreen"]))
    assert [h.critter.px, h.critter.py] == ini["crit"], "initial home differs"
    return h


def _act(h, f):
    if f["act"] == "press":
        h.on_press()
    elif f["act"] == "drag":
        h.on_drag()
    elif f["act"] == "release":
        h.on_release(f["t"])


def replay(sc, source="legacy"):
    """Yields (index, frame, animating, state-or-None, host) for every tick."""
    h = _host(sc)
    if source == "legacy":
        poll = LegacyPoll(sc["init"]["li"], sc["init"]["cursor"])
    else:
        api = FixtureApi(sc["init"])
        src = input_poll.PollInputSource(api=api)
        src.start(None)
    for i, f in enumerate(sc["frames"]):
        now, cur = f["t"], tuple(f["cur"])
        h.cursor = cur
        _act(h, f)
        if source == "legacy":
            evs = poll.drain(now, set(f["keys"]), f["li"], cur, f["pw"])
        else:
            api.set_frame(f)
            evs = src.drain(now, cur)
        B.step(h, now, evs, cur)
        h.critter.update(now)
        anim = bool(B.animating(h, now))
        yield i, f, anim, (jsonable(B.state(h, now)) if "S" in f else None), h


class LegacyReplay(unittest.TestCase):
    def test_fixture_meta(self):
        meta = DATA["meta"]
        self.assertEqual(meta["version"], "v1.0.2")
        self.assertEqual(meta["sha256"]["desk_cat.pyw"],
                         "a8cd41919ff82231f583925d0b3715c3ce213a72842f82fa1a554035a80e58ec")
        self.assertGreaterEqual(len(DATA["scenarios"]), 12)

    def _check(self, name):
        n = 0
        for i, f, anim, S, h in replay(DATA["scenarios"][name]):
            self.assertEqual(anim, f["anim"], f"{name} tick {i}: animating")
            if S is None:
                continue
            n += 1
            self.assertEqual(S, f["S"], f"{name} tick {i} t={f['t']}: state")
            for k, v in f["crit"].items():
                self.assertEqual(getattr(h.critter, k), v, f"{name} tick {i}: critter.{k}")
            for k, v in f["app"].items():
                if k not in ("keys_down",):                  # keys_down now lives in the input source
                    self.assertEqual(jsonable(getattr(h, k)), v, f"{name} tick {i}: {k}")
        self.assertGreater(n, 100)


for _name in DATA["scenarios"]:
    setattr(LegacyReplay, f"test_{_name}", lambda self, n=_name: self._check(n))


def _run(name, source):
    """Per state frame: (frame, state, taps snapshot, last_input, last_move)."""
    return [(f, S, list(h.taps), h.last_input, h.last_move)
            for i, f, anim, S, h in replay(DATA["scenarios"][name], source) if S is not None]


def _taps(rows, new):
    out = set()
    for f, S, taps, *_ in rows:
        out |= {(t, l) for t, p, l in (taps if new else f["app"]["taps"])}
    return out


class PollSourceReplay(unittest.TestCase):
    """The real PollInputSource (fake api) on the recorded inputs. Input differs from v1.0.2 by design:
    no guessed taps without key evidence, "activity" on every other input (e.g. key releases), moves
    measured from the last registered move, labels redacted at key time in password boxes, keys of one
    poll in VK order. So frames are compared on what must hold, not byte for byte."""

    def test_untouched_scenario_identical(self):
        for f, S, *_ in _run("far_chase_left_monitor", "source"):
            self.assertEqual(S, f["S"], f"t={f['t']}")

    def test_same_key_presses(self):
        for name in DATA["scenarios"]:
            rows = _run(name, "source")
            old, new = _taps(rows, False), _taps(rows, True)
            if name == "password":                         # same presses; letters redacted at the source
                pw_times = {f["t"] for f, *_ in rows if f["pw"]}
                self.assertEqual({t for t, l in old}, {t for t, l in new})
                for t, l in new - old:
                    self.assertIsNone(l)
                continue
            self.assertEqual({x for x in old if x[1]}, {x for x in new if x[1]}, name)   # every letter kept
            self.assertEqual(new - old, set(), name)                                   # no new taps
            self.assertTrue(all(l is None for t, l in old - new), name)                # only guesses removed

    def test_clicks_wheel_edge_never_tap(self):
        rows = _run("clicks_wheel_edge", "source")
        self.assertGreater(len(_taps(rows, False)), 0)       # v1.0.2 tapped on clicks, wheel and edge pushes
        self.assertEqual(_taps(rows, True), set())

    def test_never_wakes_later_than_v102(self):
        for name in DATA["scenarios"]:
            for f, S, taps, last_input, _ in _run(name, "source"):
                self.assertGreaterEqual(last_input, f["app"]["last_input"], f"{name} t={f['t']}")

    def test_slow_moves_register(self):
        t0 = DATA["scenarios"]["slow_mouse"]["init"]["t0"]
        rows = [r for r in _run("slow_mouse", "source") if r[0]["t"] - t0 < 2.3]   # 1 px per poll, 2 s
        self.assertTrue(all(f["app"]["last_move"] < 0 for f, *_ in rows))   # v1.0.2 never saw them
        self.assertGreater(sum(1 for *_, last_move in rows if last_move > 0), 100)

    def test_password_hides_keycaps(self):
        for f, S, *_ in _run("password", "source"):
            if f["pw"]:
                self.assertEqual(S["pops"], [], f"t={f['t']}: keycap shown while a password box has focus")


class ReplacesApplyEventsLegacy(unittest.TestCase):
    """behaviour.step (LEGACY) is a drop-in for input_poll.apply_events_legacy: the same PollInputSource
    events applied to two hosts leave every behaviour field equal on every tick."""
    FIELDS = ("taps", "next_paw", "last_input", "last_key", "last_move", "click_t", "pet_until", "happy_until",
              "hearts", "last_heart", "password", "last_pw_check", "last_mouse")

    def test_all_scenarios(self):
        for name, sc in DATA["scenarios"].items():
            a, b = _host(sc), _host(sc)
            api = FixtureApi(sc["init"])
            src = input_poll.PollInputSource(api=api)
            src.start(None)
            for f in sc["frames"]:
                now, cur = f["t"], tuple(f["cur"])
                for h in (a, b):
                    h.cursor = cur
                    _act(h, f)
                api.set_frame(f)
                evs = src.drain(now, cur)
                B.step(a, now, evs, cur)
                input_poll.apply_events_legacy(b, evs, now)
                for k in self.FIELDS:
                    self.assertEqual(getattr(a, k), getattr(b, k), f"{name} t={now}: {k}")


if __name__ == "__main__":
    unittest.main()

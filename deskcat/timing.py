"""Frame pacing constants and the timing windows shared by animation code and the scheduler.

The window constants and `in_window` are unchanged from desk_cat.pyw 198-208. Golden frames and every
animation depend on them, so their values and semantics must not change. New in Phase 3:
`IDLE_POLL` (the high-resolution sleep poll), `ANIM_WINDOWS`, `window_edge` and `next_edge`. The scheduler
uses them to wake exactly at the next animation edge while the renderer sleeps."""
FRAME = 1 / 60                 # render deadline spacing: stable 60 fps while anything animates
IDLE_POLL_MS = 16              # legacy after() polling while nothing animates (no frame timer)
IDLE_POLL = 1 / 60             # frame-timer polling while asleep (cursor is still polled)
CAT_BLINK = (4.3, 0.12)        # (period, duration) in seconds
TAIL_BURST = (7.0, 2.2)        # idle tail sway: a lazy burst every 7 s
MOUSE_BLINK, MOUSE_SNIFF, MOUSE_EAR = (3.7, 0.13), (2.6, 0.7), (5.3, 0.25)
ANIM_WINDOWS = (CAT_BLINK, TAIL_BURST, MOUSE_BLINK, MOUSE_SNIFF, MOUSE_EAR)


def in_window(now, window):
    period, duration = window
    return now % period < duration


def window_edge(now, window):
    """The first time after `now` at which `in_window(t, window)` changes value (always > now)."""
    period, duration = window
    ph = now % period
    edge = now + (duration - ph) if ph < duration else now + (period - ph)
    return edge if edge > now else now + 1e-6        # guard float round-off at exact edges


def next_edge(now, windows=ANIM_WINDOWS):
    """Earliest window edge after `now` over `windows` (a conservative wake-up time while asleep)."""
    return min(window_edge(now, w) for w in windows)

"""Frame pacing constants and the timing windows shared by animation code and the scheduler."""
FRAME = 1 / 60                 # render deadline spacing: stable 60 fps while anything animates
IDLE_POLL_MS = 16              # input polling while nothing animates (renderer asleep)
CAT_BLINK = (4.3, 0.12)        # (period, duration) in seconds
TAIL_BURST = (7.0, 2.2)        # idle tail sway: a lazy burst every 7 s
MOUSE_BLINK, MOUSE_SNIFF, MOUSE_EAR = (3.7, 0.13), (2.6, 0.7), (5.3, 0.25)


def in_window(now, window):
    period, duration = window
    return now % period < duration

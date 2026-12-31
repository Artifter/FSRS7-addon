"""Under the deck list on Anki's main screen: when today's cards come back. FSRS-7 chooses
delays like 27 minutes or 4 hours, so that isn't easy to guess (reads only)."""
import math
import time

from aqt.theme import theme_manager

from .charts import COLORS

WIDE, HIGH, RIGHT, TOP, FOOT = 420, 66, 44, 8, 20  # of the graph; room for the number, the times
STEPS = (1, 2, 5, 10, 15, 30, 60)  # minutes
MARKS = (5, 10, 15, 30, 60, 120, 180, 240, 360)


def coming_back(col, now):
    """When learning cards come back later today, in order."""
    return col.db.list("select due from cards where queue = 1 and due > ? and due < ? order by due", int(now), col.sched.day_cutoff)


def clock(t):
    """The first full minute from t on: by then it is true."""
    return time.strftime("%H:%M", time.localtime(math.ceil(t / 60) * 60))


def sentence(times):
    n, first, last = len(times), clock(times[0]), clock(times[-1])
    if first == last:
        return f"{n:,} cards come back at {last}" if n > 1 else f"1 card comes back at {last}"
    half = math.ceil(times[(n - 1) // 2] / 60) * 60
    by_then = sum(t <= half for t in times)
    middle = f"{by_then:,} by {clock(half)}, " if clock(half) not in (first, last) and by_then < n else ""
    return f"{n:,} cards come back today: the first at {first}, {middle}all by {last}"


def grid(start, end, minutes):
    """Times on the clock after `start`, up to the first one that isn't before `end`."""
    step, shift = minutes * 60, time.localtime(start).tm_gmtoff
    t = (math.floor((start + shift) / step) + 1) * step - shift
    out = [t]
    while out[-1] < end:
        out.append(out[-1] + step)
    return out


def html(col, now=None):
    """Nothing if no card comes back later today."""
    now = now or time.time()
    times = coming_back(col, now)
    if not times:
        return ""
    far = (times[-1] - now) / 60
    slots = grid(now, times[-1], next((m for m in STEPS if far / m <= 48), STEPS[-1]))
    by = [sum(t <= slot for t in times) for slot in slots]
    wide, base, n = WIDE - RIGHT, HIGH - FOOT, len(times)

    def x(t):
        return round((t - now) / (slots[-1] - now) * wide, 1)

    def y(cards):
        return round(base - cards / n * (base - TOP), 1)

    path = f"M0 {base}" + "".join(f"H{x(t)}V{y(cards)}" for t, cards in zip(slots, by))
    bands = "".join(
        f'<rect x="{x(a)}" y="0" width="{max(0.1, round(x(b) - x(a), 1))}" height="{base}" fill="transparent">'
        f"<title>by {clock(b)}: {cards:,} card{'' if cards == 1 else 's'}</title></rect>"
        for a, b, cards in zip([now] + slots, slots, by))
    minutes = next((m for m in MARKS if (slots[-1] - now) / 60 / m <= 5), MARKS[-1])
    marks = "".join(f'<text x="{x(t)}" y="{HIGH - 5}" text-anchor="middle">{clock(t)}</text>'
                    for t in grid(now, slots[-1], minutes) if 44 < x(t) <= wide)
    color = COLORS["seven"][theme_manager.night_mode]
    return (
        f'<div id="fsrs7-coming-back" style="margin: 0.6em auto 1.2em; direction: ltr;">'
        f'<div style="margin-bottom: 0.3em;">{sentence(times)}</div>'
        f'<svg viewBox="0 0 {WIDE} {HIGH}" style="width: 100%; max-width: {WIDE}px; display: block; margin: auto;" fill="currentColor" font-size="11">'
        f'<path d="{path}V{base}Z" fill="{color}" fill-opacity="0.15"/>'
        f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2" stroke-linejoin="round"/>'
        f'<path d="M0 {base}H{wide}" stroke="currentColor" stroke-opacity="0.25"/>'
        f'<text x="{wide + 6}" y="{TOP + 4}">{n:,}</text>'
        f'<g fill-opacity="0.65"><text x="0" y="{HIGH - 5}">now</text>{marks}</g>{bands}</svg></div>')

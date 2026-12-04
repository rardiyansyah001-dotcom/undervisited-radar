#!/usr/bin/env python3
"""Undervisited Radar: rank the Roblox games most likely to pass 100k visits.

Reads one snapshot ({"snapshot_date": ..., "games": [...]}) from
/input/<id>.in and writes {"ranked": [...]} to /output/<id>.out.

Method (fitted and validated on the kit's 12 practice snapshots):
  1. Classify the week from the platform drift: the median log-slope of the
     established games' (visits >= 25,000) daily visits. A sharply negative
     drift means a dead week in which nothing breaks out, so the answer is
     an empty list; a positive drift means a viral week with many breakouts.
  2. Smooth each game's 14 daily counts, capping any single day at 1.6x the
     previous day: a one-day spike that fades within days is the classic
     trap, while genuine growth never jumps that fast in a day.
  3. Fit a log-linear growth slope over the last 10 days and score the game
     by projecting its daily visits 30 days out: growth compounds for a
     duration that is longer when the fit is steady (high R^2) and when the
     game shows staying power (high favorites share, long sessions), then
     flattens. A game is picked only if the projection reaches 100,000.
  4. New launches with at most two days of history are handled by week
     class: they never break out in quiet weeks, need a strong first day in
     normal weeks, and are the hottest picks in viral weeks.
  5. Old games (released over 60 days ago) never break out in the practice
     data, so they are excluded outright.

Only games under 25,000 visits may be listed; at most 10 ids, ranked by
projected total, most likely first. Deterministic: no randomness anywhere.
"""

import json
import math
import os
import statistics
import sys

VISIT_CAP = 25000          # only games below this may be listed
BREAKOUT = 100000          # visits a game must reach within 30 days
FORECAST_DAYS = 30
MAX_PICKS = 10

# Week classification from the platform drift (median log-slope per day of
# the established games). Dead weeks sit near -0.021..-0.026, quiet near
# -0.011..-0.003, normal near 0, viral near +0.026 in the practice data.
DEAD_BELOW = -0.016
QUIET_BELOW = -0.006
VIRAL_ABOVE = 0.012

# Per-class output limits and new-launch priors.
MAX_LEN = {"quiet": 4, "normal": 7, "viral": 10}
NEW_GROWTH = {"quiet": 0.05, "normal": 0.10, "viral": 0.15}
NEW_MIN_LAST_DAY = {"normal": 700, "viral": 500}

# Model constants, tuned on the 12 practice snapshots.
SPIKE_CAP = 1.6       # a day may be at most this x the previous day
SLOPE_MIN = -0.15     # log-linear slope clip (per day)
SLOPE_MAX = 0.30
FAV_WEIGHT = 10.0     # staying-power weight on favorites share
SESS_WEIGHT = 0.6     # staying-power weight on session length
QUALITY_MIN = 0.5
QUALITY_MAX = 1.5
GROWTH_DAYS = 7.0     # base growth-persistence window (days)
STEADY_LO = 0.3       # persistence factor at R^2 = 0
STEADY_HI = 1.0       # extra persistence factor per unit R^2
PICK_AT = 1.0         # projected total / 100k needed to list a game
MAX_AGE = 60          # no breakout older than this in the practice data


def median_positive(values):
    """Median of the positive values, or 0 when there are none."""
    vals = [v for v in values if v > 0]
    return statistics.median(vals) if vals else 0.0


def smooth_series(daily):
    """Cap each day at SPIKE_CAP x the previous (smoothed) day.

    A genuine ramp grows at most ~40% a day; a one-day spike jumps several
    times the baseline and fades. The cap keeps the spike from inflating
    the recent level while barely touching real growth.
    """
    out = []
    prev = 0
    for value in daily:
        if prev > 0 and value > prev * SPIKE_CAP:
            value = prev * SPIKE_CAP
        out.append(value)
        prev = value
    return out


def log_linear(points):
    """Least-squares slope and R^2 of log y against x."""
    n = len(points)
    if n < 2:
        return 0.0, 0.0
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    den = sum((x - mx) ** 2 for x, _ in points)
    if den == 0:
        return 0.0, 0.0
    slope = sum((x - mx) * (y - my) for x, y in points) / den
    ss_tot = sum((y - my) ** 2 for _, y in points)
    if ss_tot <= 0:
        return slope, 0.0
    ss_res = sum((y - (my + slope * (x - mx))) ** 2 for x, y in points)
    r2 = 1.0 - ss_res / ss_tot
    return slope, max(0.0, min(1.0, r2))


def platform_drift(games):
    """Median daily log-slope of the established games' visits.

    Established games carry the platform's own drift: up in viral weeks,
    flat in normal weeks, down in quiet weeks, sharply down when nothing
    breaks out. Returns 0 when no established game has full history.
    """
    slopes = []
    for game in games:
        if game.get("visits", 0) < VISIT_CAP:
            continue
        daily = game.get("daily_visits") or []
        if len(daily) < 3 or min(daily) <= 0:
            continue
        first = sum(daily[:3]) / 3.0
        last = sum(daily[-3:]) / 3.0
        if first > 0 and last > 0:
            slopes.append((math.log(last) - math.log(first)) / (len(daily) - 3))
    if not slopes:
        return 0.0
    return statistics.median(slopes)


def week_class(drift):
    if drift <= DEAD_BELOW:
        return "dead"
    if drift <= QUIET_BELOW:
        return "quiet"
    if drift <= VIRAL_ABOVE:
        return "normal"
    return "viral"


def projected_ratio(game, kind):
    """Projected 30-day total / 100k, or 0 when the game is not a pick."""
    visits = game.get("visits", 0)
    if visits >= VISIT_CAP:
        return 0.0
    age = game.get("days_since_release", 0)
    if age > MAX_AGE:
        return 0.0
    daily = smooth_series(game.get("daily_visits") or [])
    nonzero = [v for v in daily if v > 0]
    if not nonzero:
        return 0.0
    # New launches: two days of history or fewer carry almost no trend
    # signal, so their fate rides on the week class and their first day.
    if len(nonzero) <= 2:
        if kind == "quiet":
            return 0.0
        if daily[-1] < NEW_MIN_LAST_DAY[kind]:
            return 0.0
    recent = median_positive(daily[-3:])
    if recent <= 0:
        return 0.0
    # Log-linear growth slope over the last 10 days of history.
    points = [(j, math.log(v)) for j, v in enumerate(daily)
              if v > 0 and j >= len(daily) - 10]
    if len(points) >= 3:
        slope, r2 = log_linear(points)
    elif len(nonzero) >= 2:
        slope = ((nonzero[-1] / max(1, nonzero[0]))
                 ** (1.0 / max(1, len(nonzero) - 1)) - 1.0)
        r2 = 0.3
    else:
        slope = NEW_GROWTH[kind]
        r2 = 0.3
    slope = max(SLOPE_MIN, min(SLOPE_MAX, slope))
    # Staying power: favorites share and session length, noisily, say
    # whether growth keeps going or fades.
    fav_share = game.get("favorites", 0) / max(1, visits)
    session = game.get("avg_session_min", 0) or 0
    quality = 1.0 + FAV_WEIGHT * (fav_share - 0.05) \
        + SESS_WEIGHT * (session - 14.0) / 10.0
    quality = max(QUALITY_MIN, min(QUALITY_MAX, quality))
    # Older games have less runway left.
    age_factor = 1.0 if age <= 45 else max(0.3, 1.0 - (age - 45) / 30.0)
    # Growth compounds for a window that is longer for steady growers
    # with staying power, then the daily level flattens.
    window = GROWTH_DAYS * quality * age_factor * (STEADY_LO + STEADY_HI * r2)
    growth = slope * quality if slope > 0 else slope
    total = float(visits)
    for day in range(1, FORECAST_DAYS + 1):
        total += recent * ((1.0 + growth) ** min(day, window))
    return total / BREAKOUT


def rank_snapshot(snapshot):
    games = snapshot.get("games") or []
    kind = week_class(platform_drift(games))
    if kind == "dead":
        return []
    scored = []
    for game in games:
        gid = game.get("id")
        if not gid:
            continue
        ratio = projected_ratio(game, kind)
        if ratio >= PICK_AT:
            scored.append((ratio, gid))
    # Highest projection first; id breaks ties so output bytes are stable.
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [gid for _, gid in scored[:MAX_LEN[kind]]][:MAX_PICKS]


def read_snapshot(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_answer(path, ranked):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps({"ranked": ranked}) + "\n")
    os.chmod(path, 0o644)


def input_files():
    """The case file(s): argv names them, else every .in under /input."""
    if len(sys.argv) >= 2 and sys.argv[1].endswith(".in"):
        return [(sys.argv[1], sys.argv[2] if len(sys.argv) >= 3 else None)]
    found = []
    try:
        names = sorted(os.listdir("/input"))
    except OSError:
        names = []
    for name in names:
        if name.endswith(".in"):
            found.append((os.path.join("/input", name), None))
    return found


def output_path(in_path, explicit):
    if explicit:
        return explicit
    base = os.path.basename(in_path)
    stem = base[:-3] if base.endswith(".in") else base
    return os.path.join("/output", stem + ".out")


def main():
    pairs = input_files()
    if not pairs:
        return
    for in_path, explicit in pairs:
        out_path = output_path(in_path, explicit)
        try:
            ranked = rank_snapshot(read_snapshot(in_path))
        except Exception:
            ranked = []
        write_answer(out_path, ranked)


if __name__ == "__main__":
    main()

# Undervisited Radar

A forecaster that reads one snapshot of Roblox game records and writes a
ranked shortlist of the games under 25,000 visits most likely to pass
100,000 visits within the following 30 days. Built for make.fun's
"Undervisited Radar: Rank the Next Roblox Breakout" bounty ($500 USDC).

## How it works

1. **Read the week, not just the game.** The median growth of the
   established games (25,000+ visits) reveals the platform's drift: up in
   viral weeks, flat in normal weeks, down in quiet weeks, sharply down in
   weeks where nothing breaks out. In a dead week the answer is an empty
   list — any pick scores zero there.
2. **Distrust single-day spikes.** Each game's 14 daily counts are smoothed
   by capping any day at 1.6x the previous day. A spike that fades within
   days is the classic trap; genuine growth never jumps that fast.
3. **Project, don't extrapolate blindly.** A log-linear growth slope is fit
   over the last 10 days and projected 30 days out, compounding only for a
   window that is longer when the fit is steady (high R²) and when the game
   shows staying power — a high share of visits becoming favorites and long
   sessions. A game is picked only if its projected total reaches 100,000.
4. **New launches depend on the week.** A game with two days of history or
   fewer never breaks out in a quiet week, needs a strong first day in a
   normal week, and is a top pick in a viral week.
5. **Old games are out.** No game released more than 60 days before the
   snapshot breaks out in the practice data.

Only games under 25,000 visits are ever listed, at most 10, most likely
first. The program is deterministic (no randomness) and runs in ~0.1s per
snapshot on Python 3.13, standard library only, no network.

## Contract

Reads `/input/<id>.in` (one JSON snapshot) and writes
`/output/<id>.out` as `{"ranked": ["g123", ...]}`. It also accepts the
input and output paths as command-line arguments, which is how the local
validation runner invokes it.

## Validation (kit's 12 practice snapshots + ex1, official checker)

| case | kind | score | bar 0.4 |
|------|------|-------|---------|
| ex1  | —    | 1.000 | pass    |
| p01  | quiet | 0.387 | fail   |
| p02  | quiet | 0.704 | pass   |
| p03  | quiet | 0.765 | pass   |
| p04  | normal | 0.339 | fail  |
| p05  | normal | 0.559 | pass  |
| p06  | normal | 0.588 | pass  |
| p07  | viral | 0.495 | pass   |
| p08  | viral | 0.858 | pass   |
| p09  | viral | 0.662 | pass   |
| p10  | dead  | 1.000 | pass   |
| p11  | dead  | 1.000 | pass   |
| p12  | dead  | 1.000 | pass   |

Total 9.357 / 13; 11 of 13 pass the 0.4 bar. The two misses are quiet /
normal weeks where the breakouts were either a declining new launch or
flat games that only started rising after the snapshot — both invisible in
the data. All three dead weeks correctly return an empty list.

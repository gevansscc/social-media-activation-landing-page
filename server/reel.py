"""
The poster reel's timeline: which poster (or a turn of the live wall) every poster screen shows, and when.

The server keeps one schedule, and every poster screen plays it by the server's clock, so the screens change
together. The schedule is a CYCLE (the posters in order, with a turn of the live wall after every few) that
repeats from an ANCHOR: cycle entry `index` starts at time `at`. Changes (skip, show a poster now, a new
order) never cut what the screens are already showing without warning: they take effect `lead` seconds
ahead, longer than the screens take to hear about them, and PRE holds what plays until then.

State (stored as JSON):
  cycle  [[kind, poster id or None, seconds(, [one poster id per screen])], ...]   kind: "poster", "video" or "wall"
         With several screens (lanes), a poster entry is a slot: each screen shows its own poster in it, for as
         long as the longest of them. A "video" entry is a tagged video every screen plays together.
  at     seconds since the epoch: when cycle[index] starts
  index  the cycle entry that starts at `at`
  pre    [segment, ...]: what plays before `at` (each {kind, id, i, start, end})
  hold   {id, i, at}: this poster stays on from `at` until released (or None)
  picks  {"<start>": [post id or None, seconds]}: the tagged video chosen for the "video" entry starting then, and
         its length (that entry lasts as long as its video; None, 0: nothing approved, so it's left out)

Segments: {"kind", "id", "i" (its cycle entry, or None), "start", "end" (None: until released)}.
"""

MIN_SECONDS = 4          # a poster shorter than this loops until it has had this long
SLIVER = 2.5             # a segment cut shorter than this, not started yet, is left out


def build_cycle(posters, per_turn, wall_seconds, lanes=1, videos=0, video_seconds=21):
    """posters: [(id, seconds)] in order. After every `per_turn` posters, `videos` tagged videos (every screen together,
    up to `video_seconds` each), then `wall_seconds` of the live wall (0: none). With `lanes` screens, the posters are
    dealt out in turn: screen 1 shows the 1st, screen 2 the 2nd at the same time, and so on."""
    per_turn, lanes = max(1, int(per_turn)), max(1, int(lanes))
    slots = []
    for k in range(0, len(posters), lanes):
        chunk = list(posters[k:k + lanes])
        while lanes > 1 and len(chunk) < lanes:        # the last slot, short of posters: from the start again
            chunk.append(posters[(k + len(chunk)) % len(posters)])
        secs = round(max(MIN_SECONDS, max(float(x[1]) for x in chunk)), 3)
        slots.append(["poster", chunk[0][0], secs] + ([[x[0] for x in chunk]] if lanes > 1 else []))
    cycle = []
    for n, slot in enumerate(slots, 1):
        cycle.append(slot)
        if n % per_turn == 0 or n == len(slots):
            cycle += [["video", None, float(video_seconds)] for _ in range(max(0, int(videos)))]
            if wall_seconds:
                cycle.append(["wall", None, float(wall_seconds)])
    return cycle


def lane_id(cycle, seg, lane):
    """The poster screen number `lane` (0: the first) shows in this segment."""
    i = seg.get("i")
    if seg["kind"] == "poster" and i is not None and i < len(cycle):
        c = cycle[i]
        if c[0] == "poster" and len(c) > 3 and (c[1] == seg["id"] or seg["id"] in c[3]):
            return c[3][lane % len(c[3])]
    return seg["id"]


def start(cycle, now, lead):
    """The reel switched on: the first poster starts `lead` seconds from now, on every screen together."""
    return {"cycle": cycle, "at": now + lead, "index": 0, "pre": [], "hold": None}


def segments(state, now, horizon=120, min_count=4):
    """What plays from now on: the segment showing now, then the next ones, covering `horizon` seconds."""
    until = now + horizon
    out = [dict(s) for s in state.get("pre") or [] if s["end"] > now]
    cycle = state.get("cycle") or []
    if cycle:
        picks = state.get("picks") or {}
        total = sum(c[2] for c in cycle)
        t, i = state["at"], state["index"] % len(cycle)
        if now - t > 2 * total and not picks:                # skip whole cycles (any rotation lasts `total`)
            t += (int((now - t) // total) - 1) * total
        while True:
            kind, pid, secs = cycle[i][:3]
            pick = picks.get(pick_key(t)) if kind == "video" else None
            if pick:
                pid, secs = pick[0], pick[1]
            end = t + secs
            if end > now and end > t:
                out.append({"kind": kind, "id": pid, "i": i, "start": t, "end": end})
            if end >= until and len(out) >= min_count:
                break
            t, i = end, (i + 1) % len(cycle)
    hold = state.get("hold")
    if hold:
        out = [dict(s, end=min(s["end"], hold["at"])) for s in out if s["start"] < hold["at"]]
        out = [s for s in out if s["end"] > now]
        out.append({"kind": "poster", "id": hold["id"], "i": hold.get("i"), "start": hold["at"], "end": None})
    return out


def pick_key(t):
    return f"{t:.3f}"


def roll(state, now):
    """Move the anchor up to the entry playing now (the timeline is unchanged): the tagged videos' lengths are
    only known for the entries the server has picked, so the schedule must not be counted from further back."""
    cycle = state.get("cycle") or []
    if not cycle or state["at"] > now:
        return state
    picks = state.get("picks") or {}
    limit = min(now, state["hold"]["at"]) if state.get("hold") else now
    t, i = state["at"], state["index"] % len(cycle)
    total = sum(c[2] for c in cycle)
    if limit - t > 2 * total and not picks:
        t += (int((limit - t) // total) - 1) * total
    for _ in range(100000):
        secs = cycle[i][2]
        if cycle[i][0] == "video" and picks.get(pick_key(t)):
            secs = picks[pick_key(t)][1]
        if t + secs > limit:
            break
        t, i = t + secs, (i + 1) % len(cycle)
    keep = {k: v for k, v in picks.items() if float(k) >= t - 0.001}
    if t == state["at"] and keep == picks:
        return state
    return dict(state, at=t, index=i, picks=keep)


def current(state, now):
    for s in segments(state, now, horizon=0, min_count=1):
        if s["start"] <= now and (s["end"] is None or now < s["end"]):
            return s
    return None


def _tidy(pre, now):
    """No flashes: drop empty segments, and fold a sliver at the end (one that hasn't started yet) into the one before
    (or drop it, when there's nothing before it)."""
    pre = [s for s in pre if s["end"] > now and s["end"] - s["start"] >= 0.1]
    while pre and pre[-1]["start"] > now and pre[-1]["end"] - pre[-1]["start"] < SLIVER:
        last = pre.pop()
        if pre:
            pre[-1] = dict(pre[-1], end=last["end"])
        # else: nothing on before it (the reel was just switched on): the screens stay on the wall until the cut
    return pre


def _cut(state, now, lead):
    """Everything that plays until now + lead, stopping there: what the screens may already be counting on."""
    cut = now + lead
    pre = [dict(s, end=cut if s["end"] is None else min(s["end"], cut))
           for s in segments(state, now, horizon=lead, min_count=1) if s["start"] < cut]
    return _tidy(pre, now), cut


def _index_of(cycle, pid):
    return next((n for n, c in enumerate(cycle) if c[0] == "poster" and (c[1] == pid or pid in (c[3] if len(c) > 3 else ()))),
                None)


def _after(old_cycle, seg, new_cycle):
    """The new cycle's entry that should follow `seg` (a segment of the old cycle)."""
    if not new_cycle:
        return 0
    if seg["kind"] == "poster":
        n = _index_of(new_cycle, seg["id"])
        if n is not None:
            return (n + 1) % len(new_cycle)
    if seg.get("i") is not None and old_cycle:      # the next poster of the old order that's still there
        for k in range(1, len(old_cycle) + 1):
            c = old_cycle[(seg["i"] + k) % len(old_cycle)]
            n = _index_of(new_cycle, c[1]) if c[0] == "poster" else None
            if n is not None:
                return n
    return 0


def skip(state, now, lead):
    """Move on from what's showing: the next segment starts `lead` seconds from now."""
    if state.get("hold"):
        return release(state, now, lead)
    pre, cut = _cut(state, now, lead)
    if not pre:
        return state
    last = pre[-1]
    nxt = ((last["i"] + 1) % len(state["cycle"])) if last.get("i") is not None and state["cycle"] else state["index"]
    return dict(state, pre=pre, at=cut, index=nxt)


def show(state, pid, now, lead):
    """Put this poster on next (in `lead` seconds); the reel carries on from it."""
    n = _index_of(state["cycle"], pid)
    if n is None:
        raise KeyError(pid)
    pre, cut = _cut(state, now, lead)
    return dict(state, pre=pre, at=cut, index=n, hold=None)


def hold(state, pid, now, lead):
    """Keep a poster on until released. The poster showing now stays without a restart; another starts in `lead` s."""
    cur = current(state, now)
    if pid is None:
        if not cur or cur["kind"] != "poster":
            raise KeyError("nothing to hold")
        pid = cur["id"]
    n = _index_of(state["cycle"], pid)
    if n is None:
        raise KeyError(pid)
    if cur and cur["kind"] == "poster" and cur["id"] == pid:
        return dict(state, pre=[], hold={"id": pid, "i": n, "at": cur["start"]})
    pre, cut = _cut(state, now, lead)
    return dict(state, pre=pre, at=cut, index=n, hold={"id": pid, "i": n, "at": cut})


def release(state, now, lead):
    """Let a held poster go: the one after it starts in `lead` seconds."""
    h = state.get("hold")
    if not h:
        return state
    pre, cut = _cut(state, now, lead)
    n = _index_of(state["cycle"], h["id"])
    nxt = (n + 1) % len(state["cycle"]) if n is not None and state["cycle"] else 0
    return dict(state, pre=pre, at=cut, index=nxt, hold=None)


def reconcile(state, cycle, now, lead):
    """The posters, their order or the turn settings changed. What's showing plays to its end (if it still
    exists), then the new cycle carries on from the poster that would have come next."""
    if state.get("cycle") == cycle:
        return state
    gone = {c[1] for c in state.get("cycle") or [] if c[0] == "poster"} - {c[1] for c in cycle if c[0] == "poster"}
    h = state.get("hold")
    if h and h["id"] not in gone:
        return dict(state, cycle=cycle, hold=dict(h, i=_index_of(cycle, h["id"])))
    if h:                                                       # the held poster was deleted: off in `lead` s
        pre = [{"kind": "poster", "id": h["id"], "i": None, "start": h["at"], "end": now + lead}]
        return {"cycle": cycle, "pre": pre, "at": now + lead, "index": 0, "hold": None}
    if not cycle:
        return dict(state, cycle=cycle, pre=[], at=now, index=0, hold=None)
    pre = []
    for s in segments(state, now, horizon=lead, min_count=1):
        if s["id"] in gone:                                      # a deleted poster comes off as soon as it can
            if s["start"] < now + lead:
                pre.append(dict(s, end=max(now, min(s["end"], now + lead))))
            break
        pre.append(s)
        if s["end"] >= now + lead:
            break
    pre = _tidy(pre, now)
    if not pre:
        return dict(state, cycle=cycle, pre=[], at=now + lead, index=0, hold=None)
    last = pre[-1]
    return dict(state, cycle=cycle, pre=pre, at=last["end"], index=_after(state.get("cycle"), last, cycle), hold=None)

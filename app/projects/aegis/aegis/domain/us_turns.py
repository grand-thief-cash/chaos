"""Daily close state machines. Sequence indexes count cash sessions, never wall time."""
from dataclasses import dataclass, field


def vote(flags, required, today=False):
    if today and flags[-1] is False:
        return False
    yes = flags.count(True)
    if yes + flags.count(None) < required:
        return False
    if yes >= required and (not today or flags[-1] is True):
        return True
    return None


def test(predicate, *values):
    return None if None in values else predicate(*values)


def streak(rows, n, predicate):
    if len(rows) < n:
        return None
    return vote([predicate(r) for r in rows[-n:]], n)


@dataclass
class Attempt:
    route: str
    line: object
    start: int
    held: int = 0
    formed: int | None = None

    def view(self, days, i):
        return dict(route=self.route, line=float(self.line), start=days[self.start],
                    held=self.held, formed=days[self.formed] if self.formed is not None else None,
                    remaining=self.formed+4-i if self.formed is not None else None)


@dataclass
class Round:
    bottom: bool
    opened: int
    anchor: object
    extreme: int
    attempts: dict = field(default_factory=dict)
    bounce: object = None
    quiet: int = 0
    peak: int = 0
    locked: int | None = None
    before: bool | None = None
    blocked: bool = False
    winner: Attempt | None = None
    ended: str | None = None

    def update(self, rows, days, opening, direct):
        i = len(rows)-1
        r = rows[i]
        x = r["close"]
        prefix = "B" if self.bottom else "T"
        target = "UP" if self.bottom else "DOWN"
        opposite = "DOWN" if self.bottom else "UP"
        gate = "plus" if self.bottom else "minus"
        events = []

        def emit(kind, **fields):
            events.append(dict(kind=kind, day=days[i], round=prefix+days[self.opened],
                               anchor=float(self.anchor), **fields))

        def end(reason):
            self.ended = reason
            emit(reason)

        def outside(k, v=x):
            return v > k if self.bottom else v < k

        def cancel(name, reason):
            attempt = self.attempts.pop(name)
            emit(reason, path=attempt.view(days, i))

        self.quiet = 0 if opening else self.quiet+1
        if self.locked is None:
            if outside(x, self.anchor):
                self.anchor, self.extreme, self.bounce = x, i, None
                for name in list(self.attempts):
                    cancel(name, "RESET")
                emit("EXTREME")
            if direct and "DIRECT" not in self.attempts:
                line = r["high10" if self.bottom else "low10"]
                self.attempts["DIRECT"] = Attempt("DIRECT", line, i)
                emit("DIRECT", line=float(line))
            if self.bottom and "RETEST" not in self.attempts:
                if self.bounce is not None and x < self.bounce and x*100 <= self.anchor*102:
                    self.attempts["RETEST"] = Attempt("RETEST", self.bounce, i)
                    emit("RETEST", line=float(self.bounce))
                    self.bounce = None
                elif x*100 >= self.anchor*103:
                    self.bounce = max(self.bounce or x, x)
            for name, attempt in list(self.attempts.items()):
                if name == "RETEST" and not attempt.held:
                    if i == attempt.start:
                        continue
                    if not outside(attempt.line):
                        if i-attempt.start >= 10:
                            cancel(name, "TIMEOUT")
                        continue
                if not outside(attempt.line):
                    cancel(name, "CANCELLED")
                    continue
                attempt.held += 1
                if attempt.held == (3 if name == "DIRECT" else 2):
                    attempt.formed = i
                    emit("STRUCTURE", path=attempt.view(days, i))
            ready = [p for p in self.attempts.values() if p.formed is not None]
            if ready and r[gate] is True:
                self.winner = min(ready, key=lambda p: p.route != "DIRECT")
                self.locked = i
                self.peak = 4
                prior = [v["medium"] for v in rows[-41:-1]]
                self.before = True if opposite in prior else (
                    False if len(prior) == 40 and "UNKNOWN" not in prior else None)
                emit(prefix+"4", previous=self.before, b50=r.get("b50"),
                     path=self.winner.view(days, i), routes=[p.route for p in ready])
                self.attempts.clear()
            else:
                for attempt in ready:
                    if i-attempt.formed == 4:
                        cancel(attempt.route, "NO_BREADTH" if r[gate] is None else "WINDOW_END")
                if self.quiet >= 20 and not self.attempts:
                    end("QUIET")
                return events

        # Frozen P*/Q* is always tested before weakness, promotion or expiry.
        if outside(x, self.anchor):
            end(prefix+"F")
            return events
        if x == self.anchor:
            emit("TOUCH")
        age = i-self.locked
        k = self.winner.line
        weak = "weak_bottom" if self.bottom else "weak_top"
        fifth = r["fifth_bottom" if self.bottom else "fifth_top"]
        fifth_ok = r["medium"] == target and fifth is True
        recent = rows[self.locked+1:]
        if self.blocked:
            if ((r[gate] and streak(recent, 2, lambda d: outside(k, d["close"])))
                    or (fifth_ok and outside(k))):
                self.blocked = False
                emit("UNBLOCKED")
        elif (streak(recent, 2, lambda d: not outside(k, d["close"]))
              or streak(recent, 3, lambda d: d[weak])):
            self.blocked = True
            emit("BLOCKED")
        if self.peak == 5 and r["medium"] == opposite:
            end("REVERSED")
            return events
        if not self.blocked:
            if self.peak == 4 and fifth_ok:
                if self.before is False:
                    end("CONTINUED")
                    return events
                if self.before:
                    self.peak = 5
                    emit(prefix+"5")
            sixth = "sixth_bottom" if self.bottom else "sixth_top"
            if (self.peak == 5 and r["medium"] == r["long"] == target
                    and streak(rows, 5, lambda d: d[sixth])):
                self.peak = 6
                end(prefix+"6")
                return events
        if (self.peak == 4 and age >= 20) or age >= 60:
            end("EXPIRED")
        return events

    def view(self, days, i):
        return dict(start=days[self.opened], anchor=float(self.anchor), extreme=days[self.extreme],
                    peak=self.peak, previous=self.before, blocked=self.blocked, ended=self.ended,
                    confirmed=days[self.locked] if self.locked is not None else None,
                    line=float(self.winner.line) if self.winner else None,
                    deadline=(20 if self.peak == 4 else 60)-(i-self.locked)
                    if self.locked is not None and not self.ended else None,
                    attempts=[p.view(days, i) for p in self.attempts.values()])

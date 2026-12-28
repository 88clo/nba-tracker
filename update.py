"""Daily NBA tracker update. Plain code does the numbers; an open model only writes the words.

  python update.py             update site/index.html and write recap.md
  python update.py --dry-run   do everything except save the page
  python update.py --dry-run --replay=2   also rewrite the opinion entry from 2 entries back, to compare
"""
import json, os, re, sys, unicodedata
from datetime import date, datetime, timedelta
import espn, writer

PAGE = "site/index.html"
MY_TEAMS = ["NYK", "PHI", "MIN", "MIA"]


def block(s, name):
    """(start, end, value) of a data block in the page's script."""
    m = re.search(r"\bconst " + name + r" = (?=[\[{])", s)
    if not m:
        sys.exit(f"STOP: cannot find {name} in the page")
    value, end = json.JSONDecoder().raw_decode(s, m.end())
    return m.end(), end, value


def load(s, name):
    return block(s, name)[2]


def store(s, name, value):
    a, b, _ = block(s, name)
    return s[:a] + json.dumps(value, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/") + s[b:]


def put_const(s, name, value):
    s, n = re.subn(r"(\b" + name + r" = ')[^']*'", lambda m: m.group(1) + value + "'", s, count=1)
    if n != 1:
        sys.exit(f"STOP: cannot find {name} in the page")
    return s


def mdy(d):
    return f"{d.month}/{d.day}/{d:%y}"


def norm(n):
    n = "".join(c for c in unicodedata.normalize("NFKD", n) if not "\u0300" <= c <= "\u036f")
    return n.lower().replace(".", "").strip()


def bare(n):
    return re.sub(r" (jr|sr|ii|iii|iv)$", "", norm(n))


def slot(sched, day, opp, away):
    """This game's entry: same date, else the nearest unplayed game with this opponent within 3 days, else new."""
    for e in sched:
        if e[0] == day and e[3] == opp:
            return e
    d = date.fromisoformat(day)
    near = [e for e in sched if e[3] == opp and not e[4] and abs((date.fromisoformat(e[0]) - d).days) <= 3]
    if near:
        e = min(near, key=lambda e: abs((date.fromisoformat(e[0]) - d).days))
        e[0], e[2] = day, away
        return e
    e = [day, "", away, opp, None, None, None, None]
    sched.append(e)
    return e


def apply_games(teams, gs):
    new = []
    for g in gs:
        for me, opp, away in ((g["home"], g["away"], 0), (g["away"], g["home"], 1)):
            if me not in teams or opp not in teams:
                continue  # e.g. an exhibition
            sc = teams[me]["sched"]
            if g["final"]:
                e = slot(sc, g["date"], opp, away)
                e[1] = g["time"]
                pts, against = (g["as"], g["hs"]) if away else (g["hs"], g["as"])
                if not away and not e[4]:
                    new.append(g)
                e[4:7] = ["W" if pts > against else "L", pts, against]
            elif g["pre"] and g["p"] is not None:
                e = next((e for e in sc if e[0] == g["date"] and e[3] == opp and not e[4]), None)
                if e:
                    e[7] = 100 - g["p"] if away else g["p"]
            sc.sort(key=lambda e: e[0])
    return new


def mismatches(teams, official):
    bad = []
    for a, t in teams.items():
        rec = tuple(sum(e[4] == r for e in t["sched"]) for r in "WL")
        if rec != official[a][:2]:
            bad.append(f"{a}: page {rec[0]}-{rec[1]}, official {official[a][0]}-{official[a][1]}")
    return bad


def main(today=None, dry=False, replay=0):
    today = today or datetime.now(espn.ET).date()
    s = original = open(PAGE, encoding="utf-8").read()
    T = load(s, "TEAMS")
    teams = {t["abbr"]: t for t in T}
    through = datetime.strptime(re.search(r"RESULTS_THROUGH = '([^']+)'", s).group(1), "%m/%d/%y").date()

    # 1. results since the last update, plus the next few days' odds
    span = lambda a, b: [g for i in range((b - a).days + 1) for g in espn.games(a + timedelta(i))]
    gs = span(min(through, today) - timedelta(2), today + timedelta(3))
    new = apply_games(teams, gs)

    # 2. every record must match the official standings, or nothing is published
    official = espn.standings()
    bad = mismatches(teams, official)
    if bad:
        print("Records differ; re-reading the last 45 days:", "; ".join(bad))
        new += apply_games(teams, span(today - timedelta(45), today))
        bad = mismatches(teams, official)
        if bad:
            sys.exit("STOP, page left unchanged. Records still differ:\n" + "\n".join(bad))
    old_rank = load(s, "CONF_RANK")
    rank = {a: v[2] for a, v in official.items()}
    s = store(s, "TEAMS", T)
    s = store(s, "CONF_RANK", rank)
    s = put_const(s, "UPDATED", mdy(today))
    last = max(e[0] for t in T for e in t["sched"] if e[4])
    s = put_const(s, "RESULTS_THROUGH", mdy(date.fromisoformat(last)))

    # 3. player averages (a failure here keeps the old numbers and does not stop the run)
    stats = load(s, "PSTATS")
    try:
        feed = {bare(n): v for n, v in espn.players(today.year + (today.month > 8)).items()}
        starters = {norm(p["name"]) for t in T for p in t["players"] if p["slot"] == "starter"}
        missing = [n for n in starters if bare(n) not in feed]
        if len(missing) > len(starters) * .2:
            raise ValueError(f"feed is missing {len(missing)} of {len(starters)} starters")
        stats.update({n: feed[bare(n)] for n in starters if bare(n) in feed})
        s = store(s, "PSTATS", stats)
        s = put_const(s, "PSTATS_ASOF", mdy(date.fromisoformat(last)))
        s = s.replace('<a href="https://www.basketball-reference.com/leagues/NBA_2027_per_game.html" target="_blank" rel="noopener">Basketball-Reference</a>',
                      '<a href="https://www.espn.com/nba/stats/player" target="_blank" rel="noopener">ESPN</a>')
        print(f"Player averages refreshed; {len(missing)} starters not in the feed: {', '.join(sorted(missing))}")
    except Exception as e:
        print("WARNING: player averages kept from last time:", e)

    # 4. words, from an open model that can only use the numbers above
    facts = writer.Facts(teams, rank, old_rank, stats, today)
    # the latest game day counts even if an earlier run already put it on the page
    latest = new + [g for g in gs if g["final"] and g["date"] == last and g not in new]
    recap, note = writer.recap(facts, latest, gs, MY_TEAMS)
    notes = [note]
    ops = load(s, "OPINIONS")
    if dry and replay:
        print("ON THE PAGE NOW:", ops[-replay]["title"])
        ops = ops[:-replay]
    for _ in range(1 if replay else 3):  # catch up at most 3 missed weeks a day
        start = date.fromisoformat(ops[-1]["end"]) + timedelta(1)
        end = start + timedelta(6)
        if end >= today:
            break
        entry, note = writer.opinion(facts, span(start, end), start, end, ops)
        notes.append(note)
        if not entry:
            break
        ops.append({"week": ops[-1]["week"] + 1, "start": str(start), "end": str(end), **entry})
        s = store(s, "OPINIONS", ops)
        print("NEW ENTRY:", json.dumps(ops[-1], ensure_ascii=False, indent=1))

    # 5. save
    recap += "\n\n---\n" + "\n".join(n for n in notes if n)
    open("recap.md", "w", encoding="utf-8").write(recap)
    if not dry and s != original:
        open(PAGE, "w", encoding="utf-8").write(s)
    print(recap)
    print(f"\nAll 30 records match. {len(new)} new results." + (" Dry run: page not saved." if dry else ""))


if __name__ == "__main__":
    main(dry="--dry-run" in sys.argv, replay=next((int(a[9:] or 0) for a in sys.argv if a.startswith("--replay=")), 0))

"""Scores, standings, odds and player averages from ESPN's public JSON feed (free, no key).
The feed is unofficial: it can change without notice. update.py refuses to publish if records stop matching."""
import json, time, urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
SITE = "https://site.api.espn.com/apis"
ABBR = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}


def ab(x):
    return ABBR.get(x, x)


def get(url):
    for i in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nba-tracker (personal)"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception:
            if i == 2:
                raise
            time.sleep(4 * (i + 1))


def _ml(x):
    x = str(x).strip().upper()
    return 100.0 if x in ("EVEN", "EV") else float(x)


def win_pct(odds):
    """Home win chance (%) from a moneyline, with the bookmaker's margin removed."""
    for o in odds or []:
        try:
            ml = o.get("moneyline")
            if ml:
                h, a = (_ml((ml[s].get("close") or ml[s]["open"])["odds"]) for s in ("home", "away"))
            else:
                h, a = _ml(o["homeTeamOdds"]["moneyLine"]), _ml(o["awayTeamOdds"]["moneyLine"])
            ph, pa = (100 / (m + 100) if m > 0 else -m / (-m + 100) for m in (h, a))
            return round(100 * ph / (ph + pa))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return None


def games(day):
    """All regular-season games on one US date."""
    out = []
    for e in get(f"{SITE}/site/v2/sports/basketball/nba/scoreboard?dates={day:%Y%m%d}").get("events", []):
        c = e["competitions"][0]
        notes = " ".join(n.get("headline", "") for n in c.get("notes") or []).lower()
        if e["season"]["type"] != 2 or ("cup" in notes and "championship" in notes):
            continue  # the NBA Cup final does not count in the standings
        side = {x["homeAway"]: x for x in c["competitors"]}
        t = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(ET)
        st = (c.get("status") or e["status"])["type"]
        g = {"date": f"{t:%Y-%m-%d}", "time": t.strftime("%I:%M%p").lstrip("0").lower()[:-1],
             "home": ab(side["home"]["team"]["abbreviation"]), "away": ab(side["away"]["team"]["abbreviation"]),
             "final": st["name"].startswith("STATUS_FINAL"), "pre": st["state"] == "pre" and st["name"] == "STATUS_SCHEDULED",
             "p": win_pct(c.get("odds")), "top": []}
        if g["final"]:
            g["hs"], g["as"] = int(side["home"]["score"]), int(side["away"]["score"])
            for s in ("home", "away"):
                for cat in side[s].get("leaders") or []:
                    if cat["name"] == "points" and cat["leaders"]:
                        l = cat["leaders"][0]
                        g["top"].append(f'{l["athlete"]["displayName"]} ({g[s]}) {int(l["value"])} points')
        out.append(g)
    return out


def standings():
    """{abbr: (wins, losses, conference rank)}"""
    out = {}
    for conf in get(f"{SITE}/v2/sports/basketball/nba/standings")["children"]:
        for e in conf["standings"]["entries"]:
            s = {x["name"]: x.get("value") for x in e["stats"]}
            out[ab(e["team"]["abbreviation"])] = (int(s["wins"]), int(s["losses"]), int(s["playoffSeed"]))
    return out


def players(season):
    """{display name: [G, MP, PTS, TRB, AST, STL, BLK, FG%, 3P%, FT%]} for the season."""
    out, page, pages = {}, 1, 1
    while page <= pages:
        d = get("https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba/statistics/byathlete"
                f"?region=us&lang=en&contentorigin=espn&isqualified=false&page={page}&limit=50"
                f"&sort=offensive.avgPoints%3Adesc&season={season}&seasontype=2")
        pages = d["pagination"]["pages"]
        for a in d["athletes"]:
            c = {x["name"]: x["values"] for x in a["categories"]}
            g, o, f = c["general"], c["offensive"], c["defensive"]
            gp = g[0]
            if not gp:
                continue
            # columns are positional, so prove they mean what we think: total / games == average
            if abs(g[9] / gp - g[11]) > .11 or abs(o[12] / gp - o[0]) > .11:
                raise ValueError("ESPN changed its player-stat columns")
            pct = lambda made, i: round(made / 100, 3) if o[i] else None
            out[a["athlete"]["displayName"]] = [int(gp), round(g[1], 1), round(o[0], 1), round(g[11], 1), round(o[10], 1),
                                                round(f[0], 1), round(f[1], 1), pct(o[3], 2), pct(o[6], 5), pct(o[9], 8)]
        page += 1
    return out

"""The two writing jobs, and the check that keeps an open model honest."""
import json, os, re
from datetime import date
import agent

env = lambda k, d: [m.strip() for m in (os.environ.get(k) or d).split(",") if m.strip()]
# first = preferred, the rest = fallbacks. IDs are OpenRouter's.
RECAP_MODELS = env("RECAP_MODELS", "qwen/qwen4-35b-a3b,z-ai/glm-5.3")
WEEKLY_MODELS = env("WEEKLY_MODELS", "z-ai/glm-5.3,qwen/qwen4-35b-a3b")
CHECK_MODELS = env("CHECK_MODELS", "z-ai/glm-5.3,qwen/qwen4-35b-a3b")

obj = lambda props, req=None: {"type": "object", "properties": props, "required": req or list(props)}
STR = {"type": "string"}


class Facts:
    """Ready-made numbers, so the model never has to do arithmetic."""

    def __init__(self, teams, rank, old_rank, stats, today):
        self.teams, self.rank, self.old_rank, self.stats, self.today = teams, rank, old_rank, stats, str(today)

    @staticmethod
    def _sum(es):
        w = sum(e[4] == "W" for e in es)
        return {"record": f"{w}-{len(es) - w}",
                "avg_margin": round(sum(e[5] - e[6] for e in es) / len(es), 1) if es else None}

    def team(self, abbr):
        t = self.teams[abbr]
        es = [e for e in t["sched"] if e[4]]
        n = 0
        for e in reversed(es):
            if e[4] != es[-1][4]:
                break
            n += 1
        g = es[-1]
        lg = f'{"beat" if g[4] == "W" else "lost to"} {self.teams[g[3]]["name"]} {max(g[5:7])}-{min(g[5:7])} {"away" if g[2] else "at home"} on {g[0]}'
        return {"team": t["name"], "abbr": abbr, "last_game": lg, "season": self._sum(es), "last_10": self._sum(es[-10:]),
                "streak": f"{'won' if es[-1][4] == 'W' else 'lost'} {n} straight" if n > 1 else "no streak",
                "close_games_5_or_less": self._sum([e for e in es if abs(e[5] - e[6]) <= 5]),
                "conference": t["conf"], "conference_rank": self.rank[abbr]}

    def player(self, name):
        from update import norm
        v = self.stats.get(norm(name))
        if not v:
            return {"error": "no season stats for that name (only starters are tracked)"}
        d = dict(zip(["games", "minutes", "points", "rebounds", "assists", "steals", "blocks"], v))
        for k, x in zip(["fg_pct", "three_pct", "ft_pct"], v[7:]):
            d[k] = None if x is None else round(x * 100, 1)
        return {"player": name, "season_averages": d}


def line(g):
    hi, lo = (("home", "hs"), ("away", "as")) if g["hs"] > g["as"] else (("away", "as"), ("home", "hs"))
    return {"date": f'{date.fromisoformat(g["date"]):%A %b} {int(g["date"][-2:])}', "result": f'{g[hi[0]]} beat {g[lo[0]]} {g[hi[1]]}-{g[lo[1]]}', "at": g["home"],
            "margin": g[hi[1]] - g[lo[1]], "top_scorers": g["top"]}


def grounded(text, seen, teams):
    """Problems with any number, score or player that the model was not given."""
    dash = lambda x: re.sub(r"[\u2010-\u2015\u2212]", "-", x)
    text, seen, bad = dash(text), dash(seen), []
    if "<" in text or "http" in text:
        bad.append("no HTML and no links")
    for a, b in set(re.findall(r"(?<![\d.])(\d+)-(\d+)(?![\d.])", text)):
        if not re.search(rf"(?<!\d)({a}-{b}|{b}-{a})(?!\d)", seen):
            bad.append(f"{a}-{b} is not a score or record in the data you were given")
    # background the data never covers: if the word is not in the data, the model is using its (outdated) memory
    for x in set(re.findall(r"(?i)\b(rookies?|sophomore|veteran|traded?|trades|injur\w+|surgery|suspen\w+|coach\w*|contract|draft\w*|"
                            r"champions?|championship|title|MVP|All-Star|playoffs?|last season|last year|history|career|"
                            r"Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\b", text)):
        if not re.search(rf"(?i)\b{re.escape(x)}\b", seen):
            bad.append(f"'{x}' is not in the data you were given; remove that claim")
    have = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", seen)}
    for x in set(re.findall(r"\d+(?:\.\d+)?", text)):
        if float(x) not in have:
            bad.append(f"the number {x} is not in the data you were given; do not calculate new numbers")
    last = lambda n: re.sub(r" (Jr\.?|Sr\.?|II|III|IV)$", "", n).split()[-1]
    for n in {last(p["name"]) for t in teams.values() for p in t["players"]}:
        if len(n) > 3 and re.search(rf"\b{re.escape(n)}\b", text) and not re.search(rf"\b{re.escape(n)}\b", seen):
            bad.append(f"{n} is not in the data you were given; look the player up or leave them out")
    return bad


VOICE = ("You write about the NBA for a smart reader who works in finance. Plain, sharp, specific sentences that a "
         "non-fan can follow. No cliches, no hype, no exclamation marks. Use ONLY facts from the data and tools you "
         "are given. Your memory of rosters, trades and injuries is out of date, so never use it. Copy numbers "
         "exactly; never calculate new ones. Never claim a reason the data does not show, and never call something the "
         "best, the first, unnoticed or a surprise unless the data says so. Check home and road before describing a "
         "trip. Call teams by name (Knicks, 76ers), not by code.")


def _plain(data):
    r = ["**Results**"] + [f'- {x["result"]}' for x in data["results"]] if data["results"] else ["No new results."]
    r += ["", "**Your teams**"] + [f'- {t["team"]}: {t["season"]["record"]}, {t["streak"]}, No. {t["conference_rank"]} in the {t["conference"]}'
                                   for t in data["my_teams"]]
    if data["today_games_for_my_teams"]:
        r += ["", "**Today**"] + [f"- {g}" for g in data["today_games_for_my_teams"]]
    return "\n".join(r)


def recap(f, new, gs, mine):
    today = [f'{g["away"]} at {g["home"]}, {g["time"]}' + (f', {g["home"]} {g["p"]}% to win' if g["p"] is not None else "")
             for g in gs if g["date"] == f.today and {g["home"], g["away"]} & set(mine)]
    data = {"results": [line(g) for g in new], "my_teams": [f.team(a) for a in mine], "today_games_for_my_teams": today,
            "rank_changes": [f"{a}: {f.old_rank[a]} to {r}" for a, r in f.rank.items() if f.old_rank.get(a) not in (None, r)]}
    fallback = _plain(data)
    if not agent.KEY:
        return fallback, "_Recap written by code: no model key set._"
    task = ("Write this morning's recap for a phone. No heading. Format: one bullet per team, in this order: "
            f"{', '.join(mine)}. Each bullet starts with the team name in bold, then its last game with the score, then its "
            "record and conference rank, then one detail worth knowing, such as a top scorer or a streak. Next, one bullet, "
            "**Elsewhere**, with the most telling other result. Last, one bullet, **Today**, with today's games for those teams "
            "and win chances, or that there are none. Under 150 words. Short, literal sentences: state what happened, do not "
            "explain why, and use no figures of speech. A margin below zero means outscored. Then call submit.\n\nDATA\n"
            + json.dumps(data, ensure_ascii=False))

    def check(a, seen):
        t = a.get("text") or ""
        return grounded(t, seen, f.teams) + ([] if 40 <= len(t.split()) <= 200 else ["keep it to 60-150 words"])
    try:
        a, st = agent.run(RECAP_MODELS, VOICE, task, {}, obj({"text": STR}), check, facts=json.dumps(data, ensure_ascii=False), max_steps=6, max_usd=0.02)
        return a["text"], cost("Recap", st)
    except agent.AgentError as e:
        return fallback, f"_Recap written by code; the model failed: {e}_"


def opinion(f, gs, start, end, past):
    if not agent.KEY:
        return None, "_Opinion log skipped: no model key set._"
    done = [g for g in gs if g["final"]]
    if not done:
        return None, ""

    # freeze everything at the end of that week, so later games cannot leak in
    f = Facts({a: {**t, "sched": [e for e in t["sched"] if not e[4] or e[0] <= str(end)]} for a, t in f.teams.items()},
              f.rank, f.old_rank, f.stats, f.today)
    fresh = (date.fromisoformat(f.today) - end).days <= 1

    def season(abbr):
        d = f.team(abbr)
        if not fresh:
            d.pop("conference_rank")  # today's rank is not that week's rank
        return d

    def week_team(abbr):
        gs = [g for g in done if abbr in (g["home"], g["away"])]
        es = [e for e in f.teams[abbr]["sched"] if e[4] and str(start) <= e[0] <= str(end)]
        return {**season(abbr), "home_this_week": f._sum([e for e in es if not e[2]]),
                "road_this_week": f._sum([e for e in es if e[2]]),
                "this_week": [{"outcome": f"{abbr} " + ("won" if (g["hs"] > g["as"]) == (g["home"] == abbr) else "LOST"), **line(g), "where": f"{abbr} at home" if g["home"] == abbr else f"{abbr} on the road"}
                              for g in gs]}

    def week_table():
        rows = []
        for a, t in f.teams.items():
            es = [e for e in t["sched"] if e[4] and str(start) <= e[0] <= str(end)]
            if es:
                rows.append({"team": a, **f._sum(es)})
        return sorted(rows, key=lambda r: -r["avg_margin"])

    code = {"type": "string", "enum": sorted(f.teams)}
    tools = {"week_table": (week_table, "Every team's record and average margin this week, best first.", obj({})),
             "team": (week_team, "One team: its games this week with top scorers, season, last 10, streak, close games, rank.", obj({"abbr": code})),
             "player": (f.player, "A starter's season averages, by full name.", obj({"name": STR}))}
    schema = obj({"title": STR, "teams": {"type": "array", "items": code},
                  "points": {"type": "array", "minItems": 3, "maxItems": 5, "items": obj(
                      {"h": STR, "t": STR, "tone": {"type": "string", "enum": ["pos", "neg", "neutral"]}})},
                  "watch": STR})
    ex = {k: past[-1][k] for k in ("title", "teams", "points", "watch")}
    task = (f"Write the opinion-log entry for {start} to {end}. Look at week_table first, then at least 4 teams, then any "
            "players you want to name. Pick what the week showed that a casual follower would have missed. Then call submit.\n"
            "- title: one arguable claim, under 70 characters\n- points: 3-5. h = a bold claim in one sentence; t = 1-2 "
            "sentences of evidence with real numbers; tone = good (pos) or bad (neg) news for the team in h, or neutral\n"
            "- teams: only the teams your points discuss\n- watch: one thing to look for when watching a game\n"
            "Recent titles, do not repeat them: " + " | ".join(o["title"] for o in past[-4:])
            + "\nSTYLE EXAMPLE from another week. Copy its style, never its facts: ")
    style = json.dumps(ex, ensure_ascii=False)

    spent = []

    def check(a, seen):
        bad = []
        if not all(isinstance(a.get(k), str) and a[k].strip() for k in ("title", "watch")) or not isinstance(a.get("points"), list):
            return ["title, teams, points and watch are all required"]
        if len(a["title"]) > 80:
            bad.append("title is too long")
        if not 3 <= len(a["points"]) <= 5 or not all(p.get("h") and p.get("t") for p in a["points"]):
            bad.append("give 3-5 points, each with h and t")
        if not a.get("teams") or set(a["teams"]) - set(f.teams):
            bad.append("teams must be a list of valid team codes")
        words = " ".join([a["title"], a["watch"]] + [f'{p.get("h")} {p.get("t")}' for p in a["points"]])
        bad += grounded(words, seen, f.teams)  # only tool results count as facts, not the example
        if not bad:
            bad, st = fact_check(a, seen)
            spent.append(st)
        return bad
    try:
        a, st = agent.run(WEEKLY_MODELS, VOICE, task + style, tools, schema, check, max_steps=20, max_usd=0.15, effort="medium")
    except agent.AgentError as e:
        return None, f"_Opinion log not updated, will retry tomorrow: {e}_"
    pts = [{"h": p["h"], "t": p["t"], **({"tone": p["tone"]} if p.get("tone") in ("pos", "neg") else {})} for p in a["points"]]
    return {"title": a["title"], "teams": a["teams"], "points": pts, "watch": a["watch"]}, cost("Opinion log", {**st, "usd": st["usd"] + sum(x["usd"] for x in spent)}) + f" _({len(spent)} fact-checks)_"


def fact_check(entry, seen):
    """A second model, starting fresh, tries to prove the draft wrong. Returns (problems, stats)."""
    task = ("Fact-check this draft against the DATA, which is complete and correct. Take every claim one at a time: each number, "
            "day, opponent, home or road, win or loss, who scored what in which game, streaks, 'only', 'every', 'all', 'other', "
            "rankings, and any stated cause. Find the exact line of DATA that proves it. List a problem for each claim that DATA "
            "contradicts or does not support, and say what DATA shows instead. The top_scorers list has only each team's leading "
            "scorer. Opinions and advice are fine if clearly opinion. Do not comment on style. If all is proven, submit an empty "
            "list.\n\nDRAFT\n" + json.dumps(entry, ensure_ascii=False) + "\n\nDATA\n" + seen)
    schema = obj({"problems": {"type": "array", "items": STR}})
    a, st = agent.run(CHECK_MODELS, "You are a strict, literal fact-checker.", task, {}, schema,
                      lambda a, _: [] if isinstance(a.get("problems"), list) else ["problems must be a list"],
                      max_steps=3, max_usd=0.05, effort="high")
    for p in a["problems"]:
        print("FACT-CHECK:", p)
    return a["problems"], st


def cost(what, st):
    return f'_{what}: {st["model"]}, {st["steps"]} steps, {st["rejected"]} drafts rejected, ${st["usd"]:.4f}_'

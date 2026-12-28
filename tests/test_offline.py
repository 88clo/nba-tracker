"""Offline test: rewinds the real page, replays the games, and uses a fake model that lies first.
Run from the project folder: python tests/test_offline.py"""
import copy, http.server, json, os, sys, threading
from datetime import date
sys.path.insert(0, os.getcwd())
LOG = []


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        m = req["messages"]; n = sum(x["role"] == "assistant" for x in m); weekly = len(req["tools"]) > 1
        res = [x["content"] for x in m if x["role"] == "tool"]
        LOG.append(res[-1] if res else "")
        if weekly:
            if n == 0: call = ("week_table", {})
            elif n == 1: call = ("team", {"abbr": "PHX"})
            else:
                t = json.loads(res[1]); g = t["this_week"][0]; w = g["result"] if n > 2 else "PHX beat DET 199-23, led by Ivica Zubac"
                call = ("submit", {"title": "Phoenix is for real.", "teams": ["PHX"], "watch": "Watch Phoenix on the road.",
                        "points": [{"h": "Claim.", "t": w + ".", "tone": "pos"}] * 3})
        elif "fact-checker" in m[0]["content"]:
            call = ("submit", {"problems": []})
        else:
            d = json.loads(m[1]["content"].split("DATA\n")[1])
            t = " ".join(x["result"] + "." for x in d["results"][:12]) + " " + "The Knicks move on to their next game in the West. " * 2
            call = ("submit", {"text": t + ("The Knicks are 77-5." if n == 0 else "")})
        body = json.dumps({"model": "fake", "usage": {"total_tokens": 10, "cost": .0001}, "choices": [{"message": {"role": "assistant", "content": None,
            "tool_calls": [{"id": "c", "type": "function", "function": {"name": call[0], "arguments": json.dumps(call[1])}}]}}]}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake); threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ.update(LLM_BASE_URL=f"http://127.0.0.1:{srv.server_port}/v1", LLM_API_KEY="x")
import espn, update, writer

real = open("site/index.html", encoding="utf-8").read()
T0 = update.load(real, "TEAMS"); NOW = {t["abbr"]: t for t in T0}
assert update.store(real, "TEAMS", T0) == real, "round trip changes the page"

def event(day, home, e, final):
    ap = {k: v for v, k in espn.ABBR.items()}
    h, ampm = e[1][:-1], e[1][-1]; hh, mm = map(int, h.split(":")); hh = hh % 12 + (12 if ampm == "p" else 0)
    from datetime import datetime, timezone
    t = datetime(*map(int, day.split("-")), hh, mm, tzinfo=espn.ET).astimezone(timezone.utc)
    side = lambda w, a, s: {"homeAway": w, "team": {"abbreviation": ap.get(a, a)}, "score": str(s or 0), "leaders": []}
    st = {"type": {"name": "STATUS_FINAL" if final else "STATUS_SCHEDULED", "state": "post" if final else "pre"}}
    odds = [{"moneyline": {"home": {"close": {"odds": "-236"}}, "away": {"close": {"odds": "+195"}}}}]
    return {"date": t.strftime("%Y-%m-%dT%H:%MZ"), "season": {"type": 2}, "status": st,
            "competitions": [{"status": st, "odds": [] if final else odds, "competitors": [side("home", home, e[5]), side("away", e[3], e[6])]}]}

BREAK = EMPTY = False
def fake_get(url):
    if "scoreboard" in url:
        d = url[-8:]; d = f"{d[:4]}-{d[4:6]}-{d[6:]}"
        return {"events": [event(d, a, e, bool(e[4])) for a, t in NOW.items() for e in t["sched"] if e[0] == d and not e[2]]}
    if "standings" in url:
        r = update.load(real, "CONF_RANK")
        ent = lambda a, t: {"team": {"abbreviation": a}, "stats": [{"name": n, "value": v} for n, v in
            (("wins", sum(e[4] == "W" for e in t["sched"]) + (BREAK and a == "NYK")), ("losses", sum(e[4] == "L" for e in t["sched"])), ("playoffSeed", r[a]))]}
        return {"children": [{"standings": {"entries": [ent(a, t) for a, t in NOW.items()]}}]}
    # Luka's real row from the feed on Dec 14, 2026; everyone else gets a copy unless EMPTY
    names = ["Luka Dončić"] + ([] if EMPTY else [p["name"] for t in T0 for p in t["players"] if p["slot"] == "starter" and "Don" not in p["name"]])
    return {"pagination": {"pages": 1}, "athletes": [{"athlete": {"displayName": n}, "categories": [
        {"name": "general", "values": [21, 36.5, 3.0, 0, 5, 0, 6, 1, 766, 142, 63, 6.76]},
        {"name": "offensive", "values": [35.86, 11.5, 25.3, 45.4, 4.6, 13.0, 35.2, 8.3, 9.7, 86.2, 7.9, 4.9, 753, 241, 531]},
        {"name": "defensive", "values": [1.9, .6, 40, 12]}]} for n in names]}
espn.get = fake_get

# rewind: remove results of Dec 26-27, drop week 9, and move one game's date to imitate a reschedule
R = copy.deepcopy(T0)
for t in R:
    for e in t["sched"]:
        if e[0] >= "2026-12-26" and e[4]: e[4:7] = [None] * 3
        if e[0] == "2026-12-27" and {t["abbr"], e[3]} == {"NYK", "BKN"}: e[0] = "2026-12-28"
ops = update.load(real, "OPINIONS")
old = update.store(update.store(real, "TEAMS", R), "OPINIONS", ops[:-1])
old = update.put_const(update.put_const(old, "RESULTS_THROUGH", "12/25/26"), "UPDATED", "12/26/26")
os.makedirs("/tmp/nbatest", exist_ok=True); update.PAGE = "/tmp/nbatest/index.html"; open(update.PAGE, "w").write(old)
os.chdir("/tmp/nbatest")

BREAK = True
try: update.main(date(2026, 12, 28)); raise SystemExit("FAIL: published with a wrong record")
except SystemExit as e: assert "NYK" in str(e), e
assert open(update.PAGE).read() == old; print("PASS wrong record stops the run and leaves the page alone\n")
BREAK = False
update.main(date(2026, 12, 28))
new = open(update.PAGE).read()
strip = lambda T: [[e[:7] for e in t["sched"]] for t in T]
assert strip(update.load(new, "TEAMS")) == strip(T0); print("\nPASS all results restored exactly, including the moved game")
assert "UPDATED = '12/28/26', RESULTS_THROUGH = '12/27/26'" in new; print("PASS dates")
tor = next(t for t in update.load(new, "TEAMS") if t["abbr"] == "TOR")
print("PASS odds: Toronto", next(e[7] for e in tor["sched"] if e[0] == "2026-12-28"), "% from -236/+195")
assert update.load(new, "PSTATS")["luka doncic"][:3] == [21, 36.5, 35.9]; print("PASS player averages, accents handled")
o = update.load(new, "OPINIONS"); assert len(o) == 9 and o[-1]["week"] == 9 and (o[-1]["start"], o[-1]["end"]) == ("2026-12-15", "2026-12-21")
print("PASS opinion entry added; week in progress not written")
rej = [x for x in LOG if x.startswith("REJECTED")]; assert len(rej) == 2; print("PASS invented facts rejected:\n", "\n".join(rej))

EMPTY = True; before = update.load(new, "PSTATS"); update.main(date(2026, 12, 28))
assert update.load(open(update.PAGE).read(), "PSTATS") == before; print("PASS near-empty player feed keeps the old averages")

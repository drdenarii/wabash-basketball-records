"""Combine the legacy Stat Crew history with imported XML games, compute the
record book, check for new records, and write the site's data files.

Run:  python tools/build.py
Writes site/data/*.json and prints any record alerts.
"""
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEG = ROOT / "data" / "legacy"
GAMES = ROOT / "data" / "games"
OUT = ROOT / "site" / "data"
TOP = 20            # entries kept in each record list
ALERT_TOP = 10      # an entry this high (or better) in any list triggers an alert

# Minimums copied from the Stat Crew record book so the lists match it.
CAREER_AVG_MIN_GP = 5
SEASON_AVG_MIN_GP = 13
SEASON_PCT_MIN = {"fg": 50, "fg3": 25, "ft": 20}
CAREER_PCT_MIN = {"fg": 200, "fg3": 75, "ft": 100}   # new lists (not in Stat Crew)

COUNT_KEYS = ["gp", "gs", "min", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb",
              "dreb", "reb", "pf", "ast", "to", "blk", "stl", "pts"]

LABELS = {"pts": "Points", "fgm": "Field goals made", "fga": "Field goals attempted",
          "fg3m": "3-point field goals made", "fg3a": "3-point field goals attempted",
          "ftm": "Free throws made", "fta": "Free throws attempted", "reb": "Rebounds",
          "ast": "Assists", "blk": "Blocked shots", "stl": "Steals",
          "gp": "Games played", "gs": "Games started", "min": "Minutes"}
AVG_LABELS = {"pts": "Scoring average", "reb": "Rebounding average", "ast": "Assists average",
              "blk": "Blocked shots average", "stl": "Steals average", "min": "Minutes average"}
PCT_LABELS = {"fg": "Field goal percentage", "fg3": "3-point FG percentage",
              "ft": "Free throw percentage"}
PCT_KEYS = {"fg": ("fgm", "fga"), "fg3": ("fg3m", "fg3a"), "ft": ("ftm", "fta")}
# Single-game list titles in the Stat Crew export -> stat key in a box score line
GAME_TITLE_KEY = {"Most points": "pts", "Field goals made": "fgm",
                  "Field goals attempted": "fga", "Field goal percentage": "fg_pct",
                  "3-point field goals made": "fg3m", "3-point field goals attempted": "fg3a",
                  "3-point FG percentage": "fg3_pct", "Free throws made": "ftm",
                  "Free throws attempted": "fta", "Free throw percentage": "ft_pct",
                  "Most rebounds": "reb", "Most assists": "ast", "Most steals": "stl",
                  "Most blocked shots": "blk"}


def load(name):
    return json.loads((LEG / f"{name}.json").read_text())


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def fmt_season_span(seasons):
    if not seasons:
        return ""
    a, b = seasons[0][:4], seasons[-1]
    return f"{a}-{b[-2:]}" if len(seasons) > 1 else seasons[0]


def rank_list(items, key, reverse=True, top=TOP):
    """items: dicts with 'value'. Adds rank with ties ('t')."""
    items = sorted(items, key=key, reverse=reverse)
    out, prev, rank = [], object(), 0
    for i, it in enumerate(items):
        v = round(it["value"], 3) if isinstance(it["value"], float) else it["value"]
        if v != prev:
            rank, prev = i + 1, v
        if rank > top:
            break
        it["rank"] = rank
        out.append(it)
    counts = defaultdict(int)
    for it in out:
        counts[it["rank"]] += 1
    for it in out:
        it["tie"] = counts[it["rank"]] > 1
    return out


# ------------------------------------------------------------------ main
def main():
    meta_leg = load("players")["meta"]
    players = load("players")["data"]
    team_seasons = {t["season"]: t for t in load("team_seasons")["data"]}
    results = load("games")["data"]
    grecs = load("game_records")["data"]
    issues = []

    legacy_seasons = {g["season"] for g in results}
    by_id = {p["id"]: p for p in players}
    for p in players:
        p["games"] = []
        p.pop("legacy_highs", None)
        lt = p.pop("legacy_total")
        if lt and lt["pts"] != sum(s["pts"] for s in p["seasons"]):
            issues.append({"type": "career_total_mismatch", "player": p["name"],
                           "detail": f"Season lines add up to {sum(s['pts'] for s in p['seasons'])} "
                                     f"points but Stat Crew's career total says {lt['pts']}. "
                                     "A season may be missing from the export."})
    for g in results:
        g["source"] = "legacy"
        if g.get("flag"):
            issues.append({"type": "date", "game": f"{g['season']} {g['opponent']}",
                           "detail": f"Old date '{g.get('raw')}' stored as {g['date']} ({g['flag']})"})
    for lst in grecs["individual"] + grecs["team"]:
        for e in lst["entries"]:
            if e.get("date_guess"):
                issues.append({"type": "record_date", "list": lst["title"],
                               "detail": f"{e['desc']}: century of '{e['date_raw']}' guessed as {e['date'][:4]}"})

    # ------------------------------------------------ imported XML games
    imported = []
    for f in sorted(GAMES.glob("*/*.json")):
        g = json.loads(f.read_text())
        if g["season"] in legacy_seasons:
            issues.append({"type": "skipped_game", "game": f.name,
                           "detail": f"{g['season']} is already in the Stat Crew history; not added twice."})
            continue
        imported.append(g)
    imported.sort(key=lambda g: g["date"])

    name_index = defaultdict(list)
    for p in players:
        name_index[p["name"].lower()].append(p)

    def find_player(name, season):
        start = int(season[:4])
        for p in name_index.get(name.lower(), []):
            last = int(p["seasons"][-1]["season"][:4]) if p["seasons"] else 0
            if start - last <= 5:
                return p
        pid = slug(name)
        while pid in by_id:
            pid += "-2"
        p = {"id": pid, "name": name, "seasons": [], "games": []}
        players.append(p)
        by_id[pid] = p
        name_index[name.lower()].append(p)
        return p

    new_team = defaultdict(lambda: {k: 0 for k in COUNT_KEYS})
    for g in imported:
        gid = f"{g['date']}-{slug(g['opponent'])}"
        results.append({"season": g["season"], "date": g["date"], "opponent": g["opponent"],
                        "loc": g["loc"], "result": g["result"], "wab": g["wab"], "opp": g["opp"],
                        "attend": g["attend"], "site": g["site"], "conference": g["conference"],
                        "notes": ("*" if g["conference"] else "") + (f" {g['ot']}OT" if g["ot"] else ""),
                        "source": "xml", "game_id": gid})
        t = new_team[g["season"]]
        for k in COUNT_KEYS:
            t[k] += g["team"].get(k, 0) if k not in ("gp", "gs") else 0
        t["gp"] += 1
        for line in g["players"]:
            p = find_player(line["name"], g["season"])
            s = next((s for s in p["seasons"] if s["season"] == g["season"]), None)
            if s is None:
                s = {k: 0 for k in COUNT_KEYS} | {"season": g["season"], "fo": 0}
                p["seasons"].append(s)
            for k in COUNT_KEYS:
                s[k] += line.get(k, 0) if k not in ("gp", "gs") else 0
            s["gp"] += 1
            s["gs"] += line.get("gs", 0)
            s["fo"] += 1 if line.get("pf", 0) >= 5 else 0
            p["games"].append({"game_id": gid, "date": g["date"], "season": g["season"],
                               "opponent": g["opponent"], "loc": g["loc"], "source": "xml",
                               **{k: line.get(k, 0) for k in COUNT_KEYS if k not in ("gp",)}})
    for season, t in new_team.items():
        t["season"] = season
        team_seasons[season] = t

    # ------------------------------------------------ HTML box scores (1999-00 on)
    def nkey(n):
        return re.sub(r"[^a-z]", "", n.lower())
    game_by_date = {(g["season"], g.get("date")): g for g in results if g.get("source") == "legacy"}
    box_games = []
    for f in sorted((ROOT / "data" / "boxscores").glob("*.json")):
        season = f.stem
        if season not in legacy_seasons:
            continue
        roster = [p for p in players if any(s["season"] == season for s in p["seasons"])]
        exact = {nkey(p["name"]): p for p in roster}
        by_last = defaultdict(list)
        for p in roster:
            by_last[nkey(p["name"].split()[-1])].append(p)
        sums = defaultdict(lambda: defaultdict(int))
        boxes = json.loads(f.read_text())
        unmatched = set()
        for b in boxes:
            if not b["players"]:
                continue
            psum = sum(l.get("pts", 0) for l in b["players"])
            if psum != b["wab"]:
                issues.append({"type": "box_bad", "game": b["date"],
                               "detail": f"Box score vs {b['opponent']} ({b.get('file','')}): player points add to {psum} but Wabash scored {b['wab']}. Player lines from this game are left out."})
                continue
            gid = f"{b['date']}-{slug(b['opponent'])}"
            res = game_by_date.get((season, b["date"]))
            if res is not None:
                res["game_id"] = gid
                res["box"] = True
            box_games.append({**b, "game_id": gid})
            for line in b["players"]:
                p = exact.get(nkey(line["name"]))
                if p is None:
                    cands = by_last.get(nkey(line["name"].split()[-1]), [])
                    p = cands[0] if len(cands) == 1 else None
                if p is None:
                    unmatched.add(line["name"])
                    continue
                for k in ("pts", "reb", "ast"):
                    sums[p["id"]][k] += line.get(k, 0)
                sums[p["id"]]["gp"] += 1
                p["games"].append({"game_id": gid, "date": b["date"], "season": season,
                                   "opponent": b["opponent"],
                                   "loc": "home" if b["wabash_home"] else "away",
                                   "source": "box",
                                   **{k: line.get(k, 0) for k in COUNT_KEYS if k != "gp"}})
        if unmatched:
            issues.append({"type": "box_name", "game": season,
                           "detail": "Box-score names not matched to a player on that season's roster: "
                                     + ", ".join(sorted(unmatched))})
        n_results = sum(1 for g in results if g["season"] == season)
        if len(boxes) != n_results:
            issues.append({"type": "box_count", "game": season,
                           "detail": f"{len(boxes)} box scores for {n_results} games; game logs for this season are incomplete."})
        for pid, t in sums.items():
            s_ = next(x for x in by_id[pid]["seasons"] if x["season"] == season)
            diffs = [f"{k} {t[k]} vs {s_[k]}" for k in ("pts", "reb", "ast") if t[k] != s_[k]]
            if diffs and len(boxes) == n_results:
                issues.append({"type": "box_total_diff", "player": by_id[pid]["name"],
                               "detail": f"{season}: box scores add up to " + ", ".join(diffs)
                                         + " (box scores vs season totals)."})
    for p in players:
        p["games"].sort(key=lambda g: g["date"])

    # ------------------------------------------------ team season W-L etc.
    wl = defaultdict(lambda: {"w": 0, "l": 0, "t": 0, "cw": 0, "cl": 0, "pf": 0, "pa": 0, "n": 0})
    for g in results:
        r = wl[g["season"]]
        r[{"W": "w", "L": "l", "T": "t"}[g["result"]]] += 1
        if g.get("conference"):
            r["cw" if g["result"] == "W" else "cl"] += 1
        if g.get("wab") is not None and g.get("opp") is not None:
            r["pf"] += g["wab"]
            r["pa"] += g["opp"]
            r["n"] += 1
    seasons = []
    for s in sorted(wl):
        r = wl[s]
        ts = team_seasons.get(s)
        seasons.append({"season": s, "w": r["w"], "l": r["l"], "t": r["t"],
                        "conf_w": r["cw"], "conf_l": r["cl"],
                        "pf": r["pf"], "pa": r["pa"], "scored_games": r["n"],
                        "stats": ts})

    # ------------------------------------------------ individual records
    def career(p):
        c = {k: sum(s.get(k, 0) for s in p["seasons"]) for k in COUNT_KEYS}
        ss = sorted(s["season"] for s in p["seasons"])
        return c, ss

    for p in players:
        p["seasons"].sort(key=lambda s: s["season"])
        p["career"], ss = career(p)
        p["span"] = fmt_season_span(ss)

    rec = {"career": [], "season": [], "game": [], "team_season": [], "team_game": []}

    def add_list(group, title, entries, key="value", reverse=True, unit=None):
        rec[group].append({"title": title, "unit": unit,
                           "entries": rank_list(entries, key=lambda e: e[key], reverse=reverse)})

    # career totals / averages / pcts
    for k in ["pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "reb", "ast", "blk", "stl", "gp", "gs"]:
        add_list("career", LABELS[k], [
            {"value": p["career"][k], "player": p["name"], "player_id": p["id"],
             "detail": f"{p['career']['gp']} games, {p['span']}"}
            for p in players if p["career"][k] > 0])
    for k in ["pts", "reb", "ast", "blk", "stl"]:
        add_list("career", f"{AVG_LABELS[k]} (min. {CAREER_AVG_MIN_GP} games)", [
            {"value": round(p["career"][k] / p["career"]["gp"], 1), "player": p["name"],
             "player_id": p["id"], "detail": f"{p['career']['gp']} games, {p['span']}"}
            for p in players if p["career"]["gp"] >= CAREER_AVG_MIN_GP and p["career"][k] > 0])
    for k, (m, a) in PCT_KEYS.items():
        add_list("career", f"{PCT_LABELS[k]} (min. {CAREER_PCT_MIN[k]} made)", [
            {"value": round(p["career"][m] / p["career"][a], 3), "player": p["name"],
             "player_id": p["id"], "detail": f"{p['career'][m]}-{p['career'][a]}, {p['span']}"}
            for p in players if p["career"][m] >= CAREER_PCT_MIN[k] and p["career"][a]], unit="pct")

    # season
    ps = [(p, s) for p in players for s in p["seasons"]]
    for k in ["pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "reb", "ast", "blk", "stl", "gp", "gs", "min"]:
        add_list("season", LABELS[k], [
            {"value": s[k], "player": p["name"], "player_id": p["id"], "season": s["season"],
             "detail": f"{s['gp']} games, {s['season']}"} for p, s in ps if s.get(k, 0) > 0])
    for k in ["pts", "reb", "ast", "blk", "stl", "min"]:
        add_list("season", f"{AVG_LABELS[k]} (min. {SEASON_AVG_MIN_GP} games)", [
            {"value": round(s[k] / s["gp"], 1), "player": p["name"], "player_id": p["id"],
             "season": s["season"], "detail": f"{s['gp']} games, {s['season']}"}
            for p, s in ps if s["gp"] >= SEASON_AVG_MIN_GP and s.get(k, 0) > 0])
    for k, (m, a) in PCT_KEYS.items():
        add_list("season", f"{PCT_LABELS[k]} (min. {SEASON_PCT_MIN[k]} made)", [
            {"value": round(s[m] / s[a], 3), "player": p["name"], "player_id": p["id"],
             "season": s["season"], "detail": f"{s[m]}-{s[a]}, {s['season']}"}
            for p, s in ps if s[m] >= SEASON_PCT_MIN[k] and s[a]], unit="pct")

    # single game: legacy list + imported box scores
    pid_by_name = {p["name"].lower(): p["id"] for p in players}
    for lst in grecs["individual"]:
        key, mins = game_key(lst["title"])
        if not key:
            continue
        def fixname(n):
            if "," in n:
                last, first = [x.strip() for x in n.split(",", 1)]
                n = f"{first} {last}"
            return n
        entries = [{"value": e["value_num"], "player": fixname(e["player"]),
                    "player_id": pid_by_name.get(fixname(e["player"]).lower()),
                    "opponent": e["opponent"], "date": e.get("date"), "detail": e.get("note", ""),
                    "source": "legacy"} for e in lst["entries"] if e["value_num"] is not None]
        have = {(e["player_id"], e["date"]) for e in entries if e.get("player_id") and e.get("date")}
        for p in players:
            for g in p["games"]:
                if (p["id"], g["date"]) in have:
                    continue  # already in the Stat Crew list
                v = game_value(g, key, mins)
                if v is not None:
                    entries.append({"value": v, "player": p["name"], "player_id": p["id"],
                                    "opponent": g["opponent"], "date": g["date"],
                                    "game_id": g["game_id"], "detail": shot_detail(g, key),
                                    "source": g.get("source", "xml")})
        add_list("game", lst["title"], entries,
                 unit="pct" if key.endswith("_pct") else None)
    for lst in grecs["team"]:
        key, mins = game_key(lst["title"])
        if not key:
            continue
        entries = [{"value": e["value_num"], "opponent": e["opponent"], "date": e.get("date"),
                    "detail": e.get("note", ""), "source": "legacy"}
                   for e in lst["entries"] if e["value_num"] is not None]
        have = {e["date"] for e in entries if e.get("date")}
        for g in box_games:
            if g["date"] in have or not g.get("team"):
                continue
            v = game_value(g["team"], key, mins)
            if v is not None:
                entries.append({"value": v, "opponent": g["opponent"], "date": g["date"],
                                "game_id": g["game_id"], "detail": shot_detail(g["team"], key),
                                "source": "box"})
        for g in imported:
            v = game_value(g["team"], key, mins)
            if v is not None:
                entries.append({"value": v, "opponent": g["opponent"], "date": g["date"],
                                "game_id": f"{g['date']}-{slug(g['opponent'])}",
                                "detail": shot_detail(g["team"], key), "source": "xml"})
        add_list("team_game", lst["title"], entries,
                 unit="pct" if key.endswith("_pct") else None)

    # team season
    tsl = [s for s in seasons if s["stats"] and s["stats"].get("gp")]
    tsl10 = [s for s in tsl if s["stats"]["gp"] >= 10]  # averages/pcts need a real season
    for k in ["pts", "fgm", "fg3m", "ftm", "reb", "ast", "blk", "stl"]:
        add_list("team_season", LABELS[k], [
            {"value": s["stats"][k], "season": s["season"], "detail": f"{s['stats']['gp']} games"}
            for s in tsl if s["stats"].get(k)])
    for k in ["pts", "reb", "ast"]:
        add_list("team_season", AVG_LABELS[k], [
            {"value": round(s["stats"][k] / s["stats"]["gp"], 1), "season": s["season"],
             "detail": f"{s['stats']['gp']} games"} for s in tsl10 if s["stats"].get(k)])
    for k, (m, a) in PCT_KEYS.items():
        add_list("team_season", PCT_LABELS[k], [
            {"value": round(s["stats"][m] / s["stats"][a], 3), "season": s["season"],
             "detail": f"{s['stats'][m]}-{s['stats'][a]}"}
            for s in tsl10 if s["stats"].get(a, 0) >= 50], unit="pct")
    full = [s for s in seasons if s["scored_games"] >= 10]
    add_list("team_season", "Wins", [
        {"value": s["w"], "season": s["season"], "detail": f"{s['w']}-{s['l']}"} for s in seasons])
    add_list("team_season", "Winning percentage (min. 10 games)", [
        {"value": round(s["w"] / (s["w"] + s["l"]), 3), "season": s["season"],
         "detail": f"{s['w']}-{s['l']}"} for s in seasons if s["w"] + s["l"] >= 10], unit="pct")
    add_list("team_season", "Scoring defense (fewest allowed per game)", [
        {"value": round(s["pa"] / s["scored_games"], 1), "season": s["season"],
         "detail": f"{s['scored_games']} games"} for s in full], reverse=False)
    add_list("team_season", "Scoring margin", [
        {"value": round((s["pf"] - s["pa"]) / s["scored_games"], 1), "season": s["season"],
         "detail": f"{s['w']}-{s['l']}"} for s in full])

    # ------------------------------------------------ alerts
    alerts = []
    latest_season = max((g["season"] for g in imported), default=None)
    latest_ids = {f"{g['date']}-{slug(g['opponent'])}" for g in imported if g["season"] == latest_season}
    if latest_season:
        latest_players = {p["id"] for p in players if any(g["season"] == latest_season for g in p["games"])}
        for group, lists in rec.items():
            for lst in lists:
                for e in lst["entries"]:
                    if e["rank"] > ALERT_TOP:
                        continue
                    hit = (e.get("game_id") in latest_ids or
                           (group == "season" and e.get("season") == latest_season and e.get("player_id") in latest_players) or
                           (group == "career" and e.get("player_id") in latest_players) or
                           (group == "team_season" and e.get("season") == latest_season))
                    if hit:
                        alerts.append({"group": group, "list": lst["title"], "rank": e["rank"],
                                       "tie": e["tie"], "value": e["value"],
                                       "who": e.get("player") or "Wabash",
                                       "detail": e.get("detail", ""), "date": e.get("date"),
                                       "opponent": e.get("opponent")})
        # milestones
        for p in players:
            if p["id"] not in latest_players:
                continue
            last_game = p["games"][-1]
            for k, steps in (("pts", 1000), ("reb", 500), ("ast", 300)):
                now = p["career"][k]
                before = now - last_game.get(k, 0)
                if now // steps > before // steps and now >= steps:
                    alerts.append({"group": "milestone", "list": f"{LABELS[k]} milestone",
                                   "rank": None, "value": now, "who": p["name"],
                                   "detail": f"passed {now // steps * steps} career {LABELS[k].lower()}",
                                   "date": last_game["date"], "opponent": last_game["opponent"]})

    # ------------------------------------------------ opponents
    # Stat Crew writes home opponents in CAPITALS; borrow the spelling used for
    # the same school in away/neutral games (e.g. DEPAUW -> DePauw).
    spell = defaultdict(lambda: defaultdict(int))
    for g in results:
        if not g["opponent"].isupper():
            spell[norm_opp(g["opponent"])][g["opponent"]] += 1
    for g in results:
        if g["opponent"].isupper():
            cands = spell.get(norm_opp(g["opponent"]))
            g["opponent"] = max(cands, key=cands.get) if cands else g["opponent"].title()

    opps = {}
    for g in results:
        key = norm_opp(g["opponent"]) or g["opponent"].lower()
        o = opps.setdefault(key, {"name": g["opponent"], "w": 0, "l": 0, "t": 0, "games": 0,
                                  "first": g["season"], "last": g["season"], "names": set()})
        o["names"].add(g["opponent"])
        o[{"W": "w", "L": "l", "T": "t"}[g["result"]]] += 1
        o["games"] += 1
        o["first"], o["last"] = min(o["first"], g["season"]), max(o["last"], g["season"])
        o["name"] = g["opponent"]  # most recent spelling wins (results are in order)
    opponents = sorted(({**o, "id": slug(k), "names": sorted(o["names"])} for k, o in opps.items()),
                       key=lambda o: -o["games"])

    # ------------------------------------------------ write
    OUT.mkdir(parents=True, exist_ok=True)
    tot_w = sum(s["w"] for s in seasons)
    tot_l = sum(s["l"] for s in seasons)
    summary = {"built": date.today().isoformat(), "legacy_export": meta_leg["export_date"],
               "first_season": seasons[0]["season"], "last_season": seasons[-1]["season"],
               "seasons": len(seasons), "games": len(results), "w": tot_w, "l": tot_l,
               "t": sum(s["t"] for s in seasons), "players": len(players),
               "imported_games": len(imported), "latest_season": latest_season,
               "last_game": results[-1] if results else None}
    files = {"summary": summary, "players": players, "seasons": seasons, "games": results,
             "records": rec, "opponents": opponents, "alerts": alerts, "issues": issues}
    for name, obj in files.items():
        (OUT / f"{name}.json").write_text(json.dumps(obj, separators=(",", ":")))
    print(f"Built: {len(seasons)} seasons, {len(results)} games, {len(players)} players, "
          f"{len(imported)} imported games, {len(issues)} data notes.")
    if alerts:
        print(f"\nRECORD ALERTS ({len(alerts)}):")
        for a in alerts:
            r = f"{'t-' if a.get('tie') else ''}{a['rank']}" if a["rank"] else "-"
            print(f"  [{a['group']}] {a['list']}: #{r} {a['who']} {a['value']} ({a['detail']})")
    return 0


def norm_opp(n):
    n = re.sub(r"\b(university|univ\.?|college|u\.)\b", "", n, flags=re.I)
    n = re.sub(r"[^a-z0-9 ]", " ", n.lower())
    return re.sub(r"\s+", " ", n).strip()


def game_key(title):
    """'Field goal percentage (8 made)' -> ('fg_pct', 8)."""
    m = re.match(r"^(.*?)\s*\((\d+) made\)$", title)
    base, mins = (m.group(1), int(m.group(2))) if m else (title, 0)
    return GAME_TITLE_KEY.get(base), mins


def game_value(g, key, mins=0):
    if key.endswith("_pct"):
        m, a = {"fg_pct": ("fgm", "fga"), "fg3_pct": ("fg3m", "fg3a"), "ft_pct": ("ftm", "fta")}[key]
        if g.get(m, 0) >= max(mins, 1) and g.get(a):
            return round(g[m] / g[a], 3)
        return None
    v = g.get(key, 0)
    return v if v else None


def shot_detail(g, key):
    pairs = {"fgm": ("fgm", "fga"), "fga": ("fgm", "fga"), "fg_pct": ("fgm", "fga"),
             "fg3m": ("fg3m", "fg3a"), "fg3a": ("fg3m", "fg3a"), "fg3_pct": ("fg3m", "fg3a"),
             "ftm": ("ftm", "fta"), "fta": ("ftm", "fta"), "ft_pct": ("ftm", "fta")}
    if key in pairs:
        m, a = pairs[key]
        return f"{g.get(m, 0)}-of-{g.get(a, 0)}"
    return ""


if __name__ == "__main__":
    sys.exit(main())

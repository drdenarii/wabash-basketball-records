"""Parse the Stat Crew "Career Historical" HTML export into clean JSON.

Inputs (data/raw/): histcarr.htm, histseas.htm, histgame.htm, histresu.htm
Outputs (data/legacy/): players.json, team_seasons.json, games.json,
                        game_records.json, legacy_lists.json

Run:  python tools/parse_legacy.py
"""
import json
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "legacy"

STAT_COLS = ["gp", "gs", "min", "min_avg", "fgm", "fga", "fg_pct", "fg3m", "fg3a",
             "fg3_pct", "ftm", "fta", "ft_pct", "oreb", "dreb", "reb", "reb_avg",
             "pf", "fo", "ast", "to", "blk", "stl", "pts", "pts_avg"]
KEEP = ["gp", "gs", "min", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb",
        "reb", "pf", "fo", "ast", "to", "blk", "stl", "pts"]
SEASON_RE = re.compile(r"^(\d{4})-(\d{2})$")


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def num(s):
    s = clean(s)
    if s in ("", "-"):
        return None
    try:
        return float(s) if "." in s else int(s)
    except ValueError:
        return None


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def section(html, anchor):
    """HTML between <a name="anchor"> and the next '<!File source' marker."""
    i = html.find(f'<a name="{anchor}"')
    if i < 0:
        raise ValueError(f"anchor {anchor} not found")
    j = html.find("<!File source", i)
    return html[i: j if j > 0 else len(html)]


def stat_row(cells):
    """cells[0]=year/TOTAL, cells[1]=gp-gs, then 23 numbers."""
    gp, _, gs = clean(cells[1]).partition("-")
    vals = [num(gp), num(gs)] + [num(c) for c in cells[2:]]
    d = dict(zip(STAT_COLS, vals))
    return {k: (d.get(k) or 0) for k in KEEP}


# ---------------------------------------------------------------- players
def parse_players(html):
    sec = section(html, "INDALL.FCA")
    # split on the grey name bars
    parts = re.split(r'<tr bgcolor="cacaca">', sec)[1:]
    players, seen = [], {}
    for part in parts:
        soup = BeautifulSoup(part, "lxml")
        a = soup.find("a", attrs={"name": True})
        if not a:
            continue
        name = clean(a.get_text())
        seasons, total = [], None
        for tr in soup.find_all("tr"):
            tds = [td.get_text() for td in tr.find_all("td")]
            if len(tds) != 25:
                continue
            label = clean(tds[0])
            if SEASON_RE.match(label):
                row = stat_row(tds)
                row["season"] = label
                seasons.append(row)
            elif label.upper() == "TOTAL":
                total = stat_row(tds)
        text = soup.get_text("\n")
        highs = []
        m = re.search(r"SINGLE-GAME HIGHS.*?:\s*(.*?)CAREER ALL-TIME RANKINGS", text, re.S)
        if m:
            highs = [clean(x) for x in m.group(1).split("\n") if clean(x)]
        pid = slug(name)
        if pid in seen:  # same name, different person
            seen[pid] += 1
            pid = f"{pid}-{seen[pid]}"
        else:
            seen[pid] = 1
        players.append({"id": pid, "name": name, "seasons": seasons,
                        "legacy_total": total, "legacy_highs": highs})
    return players


# ---------------------------------------------------------- team seasons
def parse_team_seasons(html):
    sec = section(html, "STL.FCA")
    soup = BeautifulSoup(sec, "lxml")
    out = []
    for tr in soup.find_all("tr"):
        tds = [td.get_text() for td in tr.find_all("td")]
        if len(tds) == 25 and SEASON_RE.match(clean(tds[0])):
            row = stat_row(tds)
            row["season"] = clean(tds[0])
            out.append(row)
    return out


# ------------------------------------------------------------------ games
def fix_date(raw, season):
    """Return ISO date. Handles m/d/yyyy, m/d/yy and the DOS '19xx' bug, using
    the season (e.g. 2025-26) to choose the right year."""
    raw = clean(raw)
    start = int(season[:4])
    m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", raw)
    if not m:
        m2 = re.match(r"^(\d{4})$", raw)
        if m2:
            return {"date": None, "year_only": int(m2.group(1)), "raw": raw}
        return {"date": None, "raw": raw}
    mo, dy, yr = int(m.group(1)), int(m.group(2)), m.group(3)
    year = start + 1 if mo < 7 else start  # fall months belong to start year
    yy = int(yr) % 100
    if yy != year % 100:
        return {"date": f"{year:04d}-{mo:02d}-{dy:02d}", "raw": raw, "flag": "year_mismatch"}
    out = {"date": f"{year:04d}-{mo:02d}-{dy:02d}"}
    if len(yr) == 4 and int(yr) != year:
        out.update(raw=raw, flag="fixed_century")
    return out


def parse_games(html):
    sec = section(html, "RESULTS.ALL")
    chunks = re.split(r"Results for (\d{4}-\d{2}) Season", sec)
    games = []
    for k in range(1, len(chunks), 2):
        season, body = chunks[k], chunks[k + 1]
        soup = BeautifulSoup(body, "lxml")
        for tr in soup.find_all("tr"):
            tds = [clean(td.get_text()) for td in tr.find_all("td")]
            if len(tds) != 10:
                continue
            _, date, opp, res, score, _, att, _, site, notes = tds
            if res not in ("W", "L", "T"):
                continue
            if opp.startswith("at "):
                loc, name = "away", opp[3:]
            elif opp.startswith("vs "):
                loc, name = "neutral", opp[3:]
            else:
                loc, name = "home", opp
            sm = re.match(r"(\d+)-(\d+)(?:\s*\((\d*)OT\))?", score)
            us, them = (int(sm.group(1)), int(sm.group(2))) if sm else (None, None)
            g = {"season": season, "opponent": clean(name), "loc": loc, "result": res,
                 "wab": us, "opp": them, "score_raw": score,
                 "attend": num(att), "site": site, "notes": notes,
                 "conference": "*" in notes}
            g.update(fix_date(date, season))
            games.append(g)
    return games


# ----------------------------------------------------------- record lists
def parse_list_tables(sec):
    """Generic: tables whose header row is a single title cell, then rows of
    rank / value / description."""
    soup = BeautifulSoup(sec, "lxml")
    lists = []
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if not rows:
            continue
        head = rows[0].find_all("td")
        if len(head) != 1:
            continue
        title = clean(head[0].get_text())
        entries, last_rank = [], None
        for tr in rows[1:]:
            tds = [clean(td.get_text()) for td in tr.find_all("td")]
            tds = [t for t in tds if t != ""] if len(tds) >= 3 else tds
            if len(tds) < 2:
                continue
            if re.match(r"^\d+\.$", tds[0]):
                last_rank = int(tds[0][:-1])
                value, desc = tds[1], " ".join(tds[2:])
            else:
                value, desc = tds[0], " ".join(tds[1:])
            entries.append({"rank": last_rank, "value": value, "desc": desc})
        if entries:
            lists.append({"title": title, "entries": entries})
    return lists


def parse_game_records(html, players, games):
    out = {}
    by_name = {}
    for p in players:
        by_name.setdefault(p["name"].lower(), []).append(p)
    for kind, anchor in (("individual", "IGRECS.FCA"), ("team", "TGRECS.FCA")):
        sec = section(html, anchor)
        lists = parse_list_tables(sec)
        for lst in lists:
            for e in lst["entries"]:
                parts = [clean(x) for x in e["desc"].split(";")]
                e["value_num"] = num(e["value"].rstrip("%"))
                if kind == "individual":
                    e["player"] = parts[0] if parts else ""
                    e["opponent"] = re.sub(r"^(vs|at)\s+", "", parts[1]) if len(parts) > 1 else ""
                    rest = parts[2] if len(parts) > 2 else ""
                else:
                    e["opponent"] = re.sub(r"^(vs|at)\s+", "", parts[0]) if parts else ""
                    rest = parts[1] if len(parts) > 1 else ""
                dm = re.match(r"(\d{1,2})/(\d{1,2})/(\d{2,4})\s*(.*)", rest)
                if dm:
                    e["date_raw"] = f"{dm.group(1)}/{dm.group(2)}/{dm.group(3)}"
                    note = (dm.group(4) or "").strip()
                    pm = re.match(r"^\((.*)\)$", note)
                    e["note"] = pm.group(1) if pm else note
                    e["date"] = resolve_record_date(dm, e, kind, by_name, games)
                else:
                    e["note"] = rest
        out[kind] = lists
    return out


def season_of(year, month):
    start = year if month >= 7 else year - 1
    return f"{start}-{str(start + 1)[2:]}"


def resolve_record_date(dm, e, kind, by_name, games):
    mo, dy, yr = int(dm.group(1)), int(dm.group(2)), dm.group(3)
    if len(yr) == 4:
        return f"{int(yr):04d}-{mo:02d}-{dy:02d}"
    yy = int(yr)
    cands = [1900 + yy, 2000 + yy]
    if kind == "individual":
        seasons = set()
        for p in by_name.get(e["player"].lower(), []):
            seasons |= {s["season"] for s in p["seasons"]}
        fits = [y for y in cands if season_of(y, mo) in seasons]
        if len(fits) == 1:
            return f"{fits[0]:04d}-{mo:02d}-{dy:02d}"
    # match against results
    fits = []
    for y in cands:
        d = f"{y:04d}-{mo:02d}-{dy:02d}"
        if any(g.get("date") == d for g in games):
            fits.append(d)
    if len(fits) == 1:
        return fits[0]
    # fall back: no 3-pt line before 1986, 2-digit years > current mean 1900s
    y = 2000 + yy if 2000 + yy <= 2026 else 1900 + yy
    e["date_guess"] = True
    return f"{y:04d}-{mo:02d}-{dy:02d}"


def parse_ranked_text_lists(sec):
    """ISRECS/TSRECS/ICRECS style: lines '  1. 702' followed by a description."""
    text = BeautifulSoup(sec, "lxml").get_text("\n")
    lines = [clean(x) for x in text.split("\n") if clean(x)]
    lists, cur, title = [], None, None
    i = 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r"^(\d+)?\.?\s*([\d.]+)$", ln) if re.match(r"^(\d+\.)?\s*[\d.]+$", ln) else None
        m = re.match(r"^(?:(\d+)\.)?\s*(\.?\d[\d.]*)$", ln)
        if m and cur is not None and i + 1 < len(lines):
            rank = int(m.group(1)) if m.group(1) else (cur["entries"][-1]["rank"] if cur["entries"] else None)
            desc = lines[i + 1].lstrip("- ").strip()
            cur["entries"].append({"rank": rank, "value": m.group(2), "desc": desc})
            i += 2
            continue
        if not m:
            title = ln
            cur = {"title": title, "entries": []}
            lists.append(cur)
        i += 1
    return [l for l in lists if l["entries"]]


def main():
    carr = (RAW / "histcarr.htm").read_text(encoding="latin-1")
    seas = (RAW / "histseas.htm").read_text(encoding="latin-1")
    game = (RAW / "histgame.htm").read_text(encoding="latin-1")
    resu = (RAW / "histresu.htm").read_text(encoding="latin-1")
    stamp = re.search(r"\((\w{3} \d{1,2}, \d{4})\)", carr).group(1)

    players = parse_players(carr)
    team = parse_team_seasons(seas)
    games = parse_games(resu)
    grecs = parse_game_records(game, players, games)
    legacy_lists = {
        "career": parse_ranked_text_lists(section(carr, "ICRECS.FCA")),
        "season_individual": parse_ranked_text_lists(section(seas, "ISRECS.FCA")),
        "season_team": parse_ranked_text_lists(section(seas, "TSRECS.FCA")),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"source": "Stat Crew Career Historical export", "export_date": stamp}
    for name, obj in (("players", players), ("team_seasons", team), ("games", games),
                      ("game_records", grecs), ("legacy_lists", legacy_lists)):
        (OUT / f"{name}.json").write_text(json.dumps({"meta": meta, "data": obj}, indent=1))
    print(f"export {stamp}: {len(players)} players, "
          f"{sum(len(p['seasons']) for p in players)} player-seasons, "
          f"{len(team)} team seasons, {len(games)} games, "
          f"{sum(len(l['entries']) for l in grecs['individual'])} ind game-record rows, "
          f"{sum(len(l['entries']) for l in grecs['team'])} team game-record rows")
    flags = [g for g in games if g.get("flag")]
    print("date fixes:", {f: sum(1 for g in flags if g["flag"] == f) for f in {g['flag'] for g in flags}})


if __name__ == "__main__":
    sys.exit(main())

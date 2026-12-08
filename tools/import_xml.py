"""Import one or more game XML files (Stat Crew / Genius Sports <bbgame>) into
data/games/<season>/<date>-<opponent>.json.

Usage:
  python tools/import_xml.py path/to/game.xml [more.xml ...]
  python tools/import_xml.py incoming/          # every .xml in a folder (the GitHub workflow does this)

Re-importing the same game overwrites it (no duplicates). After importing,
run tools/build.py (it is run automatically by the GitHub workflow).
"""
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAMES = ROOT / "data" / "games"
WABASH_CODES = {"747"}
WABASH_NAMES = {"wabash", "wabash college", "wabm"}
STATS = ["fgm", "fga", "fgm3", "fga3", "ftm", "fta", "tp", "blk", "stl", "ast", "min",
         "oreb", "dreb", "treb", "pf", "to"]
RENAME = {"fgm3": "fg3m", "fga3": "fg3a", "tp": "pts", "treb": "reb"}


def season_for(iso):
    y, m = int(iso[:4]), int(iso[5:7])
    start = y if m >= 7 else y - 1
    return f"{start}-{str(start + 1)[2:]}"


def stats_of(el):
    s = el.find("stats") if el is not None else None
    out = {}
    for k in STATS:
        v = s.get(k) if s is not None else None
        try:
            out[RENAME.get(k, k)] = int(v) if v not in (None, "") else 0
        except ValueError:
            out[RENAME.get(k, k)] = 0
    return out


def full_name(raw):
    raw = (raw or "").strip()
    if "," in raw:
        last, first = [x.strip() for x in raw.split(",", 1)]
        return f"{first} {last}".strip()
    return raw


def is_wabash(team):
    return (team.get("code") in WABASH_CODES or
            (team.get("name") or "").strip().lower() in WABASH_NAMES or
            (team.get("id") or "").strip().lower() in WABASH_NAMES)


def parse(path):
    root = ET.parse(path).getroot()
    if root.tag != "bbgame":
        raise ValueError(f"{path}: not a <bbgame> file (root is <{root.tag}>)")
    venue = root.find("venue")
    m, d, y = re.match(r"(\d+)/(\d+)/(\d+)", venue.get("date")).groups()
    y = int(y) + (2000 if len(y) == 2 else 0)
    iso = f"{y:04d}-{int(m):02d}-{int(d):02d}"
    teams = root.findall("team")
    wab = [t for t in teams if is_wabash(t)]
    if len(wab) != 1:
        raise ValueError(f"{path}: could not find exactly one Wabash team")
    wab = wab[0]
    opp = [t for t in teams if t is not wab][0]
    if venue.get("neutralgame") == "Y":
        loc = "neutral"
    else:
        loc = "home" if wab.get("vh") == "H" else "away"
    status = root.find("status")
    w_tot, o_tot = stats_of(wab.find("totals")), stats_of(opp.find("totals"))
    prds = len(wab.findall("linescore/lineprd"))
    rules = root.find("venue/rules")
    reg = int(rules.get("prds", 2)) if rules is not None else 2
    players = []
    for p in wab.findall("player"):
        if p.get("name", "").upper() == "TEAM" or p.get("gp", "0") in ("0", ""):
            continue
        st = stats_of(p)
        players.append({"name": full_name(p.get("name")), "uni": p.get("uni"),
                        "gs": 1 if p.get("gs") == "1" else 0, **st})
    w_pts, o_pts = w_tot["pts"], o_tot["pts"]
    game = {
        "date": iso, "season": season_for(iso),
        "opponent": (opp.get("name") or "").strip(), "loc": loc,
        "site": venue.get("location", ""), "attend": int(venue.get("attend") or 0) or None,
        "conference": venue.get("leaguegame") == "Y",
        "postseason": venue.get("postseason") == "Y",
        "result": "W" if w_pts > o_pts else ("L" if w_pts < o_pts else "T"),
        "wab": w_pts, "opp": o_pts, "ot": max(0, prds - reg),
        "complete": (status.get("complete") == "Y") if status is not None else True,
        "team": w_tot, "opp_team": o_tot, "players": players,
        "source_file": Path(path).name, "source": root.get("source", ""),
    }
    return game


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def save(game):
    out = GAMES / game["season"] / f"{game['date']}-{slug(game['opponent'])}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    existed = out.exists()
    out.write_text(json.dumps(game, indent=1))
    return out, existed


def main(argv):
    if not argv:
        print(__doc__)
        return 1
    files = []
    for a in argv:
        p = Path(a)
        files += sorted(p.glob("*.xml")) + sorted(p.glob("*.XML")) if p.is_dir() else [p]
    for f in files:
        g = parse(f)
        if not g["complete"]:
            print(f"WARNING {f.name}: game marked incomplete")
        out, existed = save(g)
        print(f"{'Updated' if existed else 'Imported'} {g['date']} "
              f"{'vs' if g['loc'] != 'away' else 'at'} {g['opponent']}: "
              f"{g['result']} {g['wab']}-{g['opp']} -> {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

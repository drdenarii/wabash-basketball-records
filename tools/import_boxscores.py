"""Parse the Stat Crew HTML box scores (one folder per season, 1999-00 on)
into data/boxscores/<season>.json.

Usage:  python tools/import_boxscores.py "path/to/Year By Year folder"

These give game-by-game lines for seasons that the legacy history only has as
season totals. build.py uses them for player game logs and the single-game
record lists, and checks them against the season totals.
"""
import json
import re
import sys
from pathlib import Path

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "boxscores"
TITLE_RE = re.compile(r"^(.*?) vs (.*?) \((\d{1,2})[/-](\d{1,2})[/-](\d{2,4})(?: at (.*))?\)\s*$")


def clean(s):
    return re.sub(r"\s+", " ", (s or "").replace("\xa0", " ")).strip()


def season_name(folder):
    """'201617' -> '2016-17', '20162017' -> '2016-17', '19992000' -> '1999-00'."""
    d = re.sub(r"\D", "", folder)
    if len(d) == 8:
        return f"{d[:4]}-{d[6:]}"
    if len(d) == 6:
        return f"{d[:4]}-{d[4:]}"
    return None


def pair(s):
    a, _, b = clean(s).partition("-")
    try:
        return int(a or 0), int(b or 0)
    except ValueError:
        return 0, 0


def to_int(s):
    try:
        return int(clean(s))
    except ValueError:
        return 0


def player_name(raw):
    raw = re.sub(r"[.\s*]+$", "", clean(raw))
    if "," in raw:
        last, first = [x.strip() for x in raw.split(",", 1)]
        return f"{first} {last}".strip()
    return raw


def parse_stat_table(t):
    players, totals = [], None
    for tr in t.find_all("tr"):
        tds = [clean(td.get_text(" ")) for td in tr.find_all(["td", "th"])]
        if len(tds) < 15 or tds[1].lower() == "player" or not re.match(r"^\d+-\d+$", tds[3] or ""):
            continue
        fgm, fga = pair(tds[3])
        fg3m, fg3a = pair(tds[4])
        ftm, fta = pair(tds[5])
        oreb, dreb = pair(tds[6])
        line = {"fgm": fgm, "fga": fga, "fg3m": fg3m, "fg3a": fg3a, "ftm": ftm, "fta": fta,
                "oreb": oreb, "dreb": dreb, "reb": to_int(tds[7]), "pf": to_int(tds[8]),
                "pts": to_int(tds[9]), "ast": to_int(tds[10]), "to": to_int(tds[11]),
                "blk": to_int(tds[12]), "stl": to_int(tds[13]), "min": to_int(tds[14])}
        who = tds[1]
        if who.lower().startswith("totals"):
            totals = line
        elif who.lower() == "team":
            continue
        else:
            line.update(name=player_name(who), uni=tds[0], gs=1 if tds[2] else 0)
            players.append(line)
    return players, totals


LINE_RE = re.compile(r"^\s*(\S{1,3})?\s+(.+?)\.*\s+([a-z*])?\s+(\d+-\d+)\s+(\d+-\d+)\s+(\d+-\d+)"
                     r"\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")


def parse_text_block(lines):
    players, totals = [], None
    for ln in lines:
        m = LINE_RE.match(ln)
        if not m:
            continue
        uni, who, pos = m.group(1), m.group(2).strip(" ."), m.group(3)
        fgm, fga = pair(m.group(4))
        fg3m, fg3a = pair(m.group(5))
        ftm, fta = pair(m.group(6))
        v = [int(m.group(i)) for i in range(7, 17)]
        line = {"fgm": fgm, "fga": fga, "fg3m": fg3m, "fg3a": fg3a, "ftm": ftm, "fta": fta,
                "oreb": v[0], "dreb": v[1], "reb": v[2], "pf": v[3], "pts": v[4], "ast": v[5],
                "to": v[6], "blk": v[7], "stl": v[8], "min": v[9]}
        if who.lower().startswith("totals"):
            totals = line
        elif who.lower() != "team":
            line.update(name=player_name(who), uni=uni or "", gs=1 if pos else 0)
            players.append(line)
    return players, totals


def parse_text_box(soup, text_all):
    """Older 'Official Basketball Box Score' pages: preformatted text."""
    pre = soup.find("pre")
    if not pre:
        return None
    txt = pre.get_text()
    end = txt.find("Score by Periods")
    vm = re.search(r"VISITORS:\s*(.+?)\s+\d+-\d+.*?\n(.*?)(?=HOME TEAM:)", txt, re.S)
    hm = re.search(r"HOME TEAM:\s*(.+?)\s+\d+-\d+.*?\n(.*?)(?=Officials:|Score by Periods)", txt, re.S)
    sm = re.search(r"Score by Periods.*?\n(.+?)\.{2,}([\d\s-]+)\n(.+?)\.{2,}([\d\s-]+)\n", txt, re.S)
    if not (vm and hm and sm):
        return None
    vis = parse_text_block(vm.group(2).splitlines())
    hom = parse_text_block(hm.group(2).splitlines())
    def score(seg):
        nums = [int(x) for x in re.findall(r"\d+", seg)]
        return nums[:-1], nums[-1]
    vper, vpts = score(sm.group(2))
    hper, hpts = score(sm.group(4))
    return [(clean(sm.group(1)), vper, vpts, vis), (clean(sm.group(3)), hper, hpts, hom)]


def parse_box(path, season):
    soup = BeautifulSoup(path.read_text(encoding="latin-1"), "lxml")
    title = clean(soup.title.get_text()) if soup.title else ""
    m = TITLE_RE.match(title)
    if not m:
        return None
    vis, home, mo, dy, yr, site = m.groups()
    tables = soup.find_all("table")
    stat_tables = [t for t in tables if "fgm-fga" in t.get_text()]
    score_tables = [t for t in tables if "Score by Periods" in t.get_text()]
    text = soup.get_text(" ")
    mo, dy = int(mo), int(dy)
    yy = int(yr) % 100
    year = (2000 + yy) if yy < 50 else (1900 + yy)
    real = f"{year if mo >= 7 else year - 1}-{str((year if mo >= 7 else year - 1) + 1)[2:]}"
    if real != season:  # a box score saved in the wrong season folder
        season = real
    att = re.search(r"Attendance:\s*([\d,]+)", text)
    base = {"season": season, "date": f"{year:04d}-{mo:02d}-{dy:02d}", "site": clean(site or ""),
            "attend": int(att.group(1).replace(",", "")) if att else None, "file": path.name}
    if len(stat_tables) < 2 or not score_tables:
        tb = parse_text_box(soup, text)
        if not tb:
            return None
        wi = 0 if "wabash" in tb[0][0].lower() else 1 if "wabash" in tb[1][0].lower() else None
        if wi is None:
            return None
        w, o = tb[wi], tb[1 - wi]
        return {**base, "opponent": o[0], "wabash_home": wi == 1, "wab": w[2], "opp": o[2],
                "periods": len(w[1]), "players": w[3][0], "team": w[3][1], "opp_team": o[3][1]}
    teams = []
    for tr in score_tables[0].find_all("tr")[1:3]:
        tds = [clean(td.get_text(" ")) for td in tr.find_all("td")]
        nums = [to_int(x) for x in tds[1:] if re.match(r"^\d+$", x)]
        teams.append({"name": tds[0], "periods": nums[:-1], "pts": nums[-1] if nums else None})
    if len(teams) != 2:
        return None
    wi = 0 if "wabash" in teams[0]["name"].lower() else 1 if "wabash" in teams[1]["name"].lower() else None
    if wi is None:
        return None
    wp, wt = parse_stat_table(stat_tables[wi])
    op, ot = parse_stat_table(stat_tables[1 - wi])
    return {**base, "opponent": teams[1 - wi]["name"], "wabash_home": wi == 1,
            "wab": teams[wi]["pts"], "opp": teams[1 - wi]["pts"],
            "periods": len(teams[wi]["periods"]), "players": wp, "team": wt, "opp_team": ot}


def main(argv):
    if not argv:
        print(__doc__)
        return 1
    base = Path(argv[0])
    OUT.mkdir(parents=True, exist_ok=True)
    by_season, moved = {}, []
    for folder in sorted(p for p in base.iterdir() if p.is_dir()):
        season = season_name(folder.name)
        if not season:
            continue
        by_season.setdefault(season, {})
        for f in sorted(folder.iterdir()):
            if f.suffix.lower() not in (".htm", ".html"):
                continue
            if re.match(r"(plyr_|team|ncac.*qtr|index)", f.name.lower()):
                continue
            try:
                g = parse_box(f, season)
            except Exception as e:  # keep going; report the file
                print(f"  skip {folder.name}/{f.name}: {e}")
                continue
            if not g:
                continue
            if g["season"] != season:  # saved in another season's folder
                moved.append(f"{folder.name}/{f.name} -> {g['season']}")
            by_season.setdefault(g["season"], {}).setdefault((g["date"], g["opponent"]), g)
    total = 0
    for season in sorted(by_season):
        games = sorted(by_season[season].values(), key=lambda g: g["date"])
        (OUT / f"{season}.json").write_text(json.dumps(games, indent=0))
        total += len(games)
        print(f"{season}: {len(games)} box scores")
    for m in moved:
        print(f"  filed under the right season: {m}")
    print(f"Total: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

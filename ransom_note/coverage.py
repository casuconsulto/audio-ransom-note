"""vocabulary coverage: what can this corpus actually say?

usage:
  python3 -m ransom_note.coverage
  python3 -m ransom_note.coverage --json
  python3 -m ransom_note.coverage --top 50 --missing

answers oz's dec 12, 2026 question ("what I need to know now is a
language coverage") from ransom.db: unique words, instance counts,
distribution, top words, per-artist unique/exclusive contribution,
and coverage against a small built-in core-english probe list.

probe-list honesty: there is no dictionary on this vm (/usr/share/dict
is empty, no wordfreq/nltk, and downloads are out of bounds), so
CORE_WORDS below is a hand-assembled list of ~330 function + everyday
words. it is a probe, not an authority — it measures "can the corpus
say ordinary sentences", not english itself. corpus-internal stats
are exact.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections import Counter
from pathlib import Path

from . import db as dbmod

ROOT = Path(__file__).resolve().parent.parent

# hand-assembled core probe: function words + everyday vocabulary.
CORE_WORDS = """i you he she it we they me him her us them my your his its our their
mine yours this that these those who what when where why how which whose whom
am is are was were be been being have has had do does did will would can could
shall should may might must and or but if then else so because as than too very
just not no yes all any some none one two three first last other another same
a an the of at by for with about into through after over between out against
during without before under around among to from up down in on off again once
here there now always never often sometimes today tomorrow yesterday morning
night day time year way thing man woman child world life hand part eye place
week case point government company system program question work play government
number night point home water room mother area money story fact month lot right
study book word business issue side kind head house service friend father power
hour game line end member law car city name team minute idea body back parent
face others level office door health person art war history party result change
morning reason research girl boy moment air teacher force education love money
good bad big small happy sad hot cold fast slow easy hard new old young long
short high low great little own right left early late far near open close
go come get make take see know think say tell give find feel become leave put
mean keep let begin seem help talk turn start show hear run move live bring
happen write sit stand lose pay meet include continue set learn change lead
understand watch follow stop create speak read allow add spend grow walk win
offer remember consider appear buy wait serve die send expect build stay fall
cut reach kill remain eat drink sleep drive sing dance laugh cry smile look
listen speak open close start stop love hate want need like wish hope try ask
answer call thank please sorry hello goodbye refrigerator kitchen bathroom
bedroom school hospital store market street bridge river mountain ocean rain
snow sun moon star fire earth wind tree flower dog cat bird fish horse food
bread cheese apple banana coffee tea beer wine breakfast lunch dinner hungry
thirsty tired sick healthy strong weak beautiful ugly funny serious quiet loud
bright dark clean dirty safe dangerous ready busy free sure true false real
photosynthesis science computer phone music song dance book movie game ball
""".split()


def coverage_stats(conn: sqlite3.Connection) -> dict:
    """exact corpus-internal vocabulary stats + core-probe coverage.

    sql-aggregated (wave 3b cap work): the row-per-instance python
    scan held ~483k rows in the api tenant heap and took 44s on
    ec2 under host serialization — past the router timeout.
    group-by returns one row per lemma / artist-lemma pair.
    insertion order = lemma order, matching the old scan's
    covering-index order, so top_words ties and artist order
    match the old Counter scan exactly."""
    counts: Counter[str] = Counter()
    confident: set[str] = set()
    for lemma, n, conf_n in conn.execute(
            """select lower(w.lemma), count(*),
                      sum(coalesce(w.confidence, 0) >= 0.5)
               from word w where w.lemma is not null
               group by 1 order by 1"""):
        counts[lemma] = n
        if conf_n:
            confident.add(lemma)
    per_artist: dict[str, dict] = {}
    lemma_artists: Counter[str] = Counter()
    for artist, lemma, n in conn.execute(
            """select a.name, lower(w.lemma), count(*)
               from word w join artist a on a.id = w.artist_id
               where w.lemma is not null group by 1, 2
               order by 2, a.id"""):
        entry = per_artist.setdefault(
            artist, {"instances": 0, "lemmas": []})
        entry["instances"] += n
        entry["lemmas"].append(lemma)
        lemma_artists[lemma] += 1
    artists = {
        artist: {
            "instances": entry["instances"],
            "unique_words": len(entry["lemmas"]),
            "exclusive_words": sum(
                1 for w in entry["lemmas"]
                if lemma_artists[w] == 1),
        }
        for artist, entry in per_artist.items()
    }
    core = sorted(set(CORE_WORDS))
    core_have = [w for w in core if w in counts]
    core_missing = [w for w in core if w not in counts]
    return {
        "total_instances": sum(counts.values()),
        "unique_words": len(counts),
        "unique_words_confident": len(confident),
        "distribution": {
            "singletons": sum(1 for n in counts.values() if n == 1),
            "2_to_4": sum(1 for n in counts.values() if 2 <= n <= 4),
            "5_plus": sum(1 for n in counts.values() if n >= 5),
            "10_plus": sum(1 for n in counts.values() if n >= 10),
            "50_plus": sum(1 for n in counts.values() if n >= 50),
        },
        "top_words": counts.most_common(50),
        "artists": artists,
        "core_probe": {
            "probe_size": len(core),
            "have": len(core_have),
            "missing": core_missing,
            "coverage_pct": round(100.0 * len(core_have) / len(core), 1),
        },
    }

def format_report(stats: dict, top: int = 30, show_missing: bool = False) -> str:
    d = stats["distribution"]
    lines = [
        "vocabulary coverage — what the corpus can say",
        f"  {stats['unique_words']} unique words, "
        f"{stats['total_instances']} instances "
        f"({stats['unique_words_confident']} unique with a conf>=0.5 instance)",
        f"  distribution: {d['singletons']} singletons, {d['2_to_4']} with 2-4, "
        f"{d['5_plus']} with 5+, {d['10_plus']} with 10+, {d['50_plus']} with 50+",
        "  per artist:",
    ]
    for artist, a in sorted(stats["artists"].items()):
        lines.append(f"    {artist}: {a['unique_words']} unique "
                     f"({a['exclusive_words']} exclusive), "
                     f"{a['instances']} instances")
    cp = stats["core_probe"]
    lines.append(f"  core-english probe ({cp['probe_size']} hand-listed "
                 f"everyday words): {cp['have']} sayable "
                 f"({cp['coverage_pct']}%), {len(cp['missing'])} missing")
    if show_missing:
        lines.append("  missing core words: " + ", ".join(cp["missing"]))
    lines.append(f"  top {top}: " + ", ".join(
        f"{w}({n})" for w, n in stats["top_words"][:top]))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="ransom_note.coverage",
        description="vocabulary coverage: what can the corpus say")
    ap.add_argument("--json", action="store_true", help="machine-readable")
    ap.add_argument("--top", type=int, default=30)
    ap.add_argument("--missing", action="store_true",
                    help="list missing core-probe words")
    ap.add_argument("--db", type=Path, default=ROOT / "ransom.db")
    args = ap.parse_args(argv)
    stats = coverage_stats(dbmod.connect(args.db))
    if args.json:
        print(json.dumps(stats, indent=2))
    else:
        print(format_report(stats, top=args.top,
                            show_missing=args.missing))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

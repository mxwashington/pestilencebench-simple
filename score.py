"""Score model answers against the known recalls. Offline, standard library only.

    python score.py KEY.csv RUN_FOLDER [RUN_FOLDER ...]
        [--verdicts JUDGE1.txt JUDGE2.txt JUDGE3.txt]
        [--export CLAIMS.txt] [--grow NEW_KEY.csv]

A run folder holds one .txt answer per model, named after the model. The folders
given together are one round. The README has the steps.
"""

import argparse
import csv
import hashlib
import re
from datetime import date
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path
from statistics import median

REPO = Path(__file__).resolve().parent
DAYS_APART = 31
SAME_NAME = 0.8
FIRST_YEAR, LAST_YEAR = 2015, 2025
POINTS = {"known": 1, "new": 2, "fake": -1}
FIELDS = ("date", "state", "firm", "product", "reason", "link", "sure")
VOTE_FIELDS = ("id", "verdict", "firm", "state", "date", "milk", "link", "quote")
REAL, OUT, FAKE, CANT = "real", "out of scope", "fake", "can't verify"
VERDICTS = {re.sub(r"[^a-z]", "", word): word for word in (REAL, OUT, FAKE, CANT)}
COLUMNS = {
    "total": "Total", "known": "Known found", "new": "New found", "fake": "Fake",
    "cant": "Can't verify", "out": "Out of scope", "repeats": "Repeats", "unsure": "Unsure",
}  # fmt: skip
_CODES = (
    "al:alabama ak:alaska az:arizona ar:arkansas ca:california co:colorado ct:connecticut "
    "de:delaware fl:florida ga:georgia hi:hawaii id:idaho il:illinois in:indiana ia:iowa "
    "ks:kansas ky:kentucky la:louisiana me:maine md:maryland ma:massachusetts mi:michigan "
    "mn:minnesota ms:mississippi mo:missouri mt:montana ne:nebraska nv:nevada "
    "nh:newhampshire nj:newjersey nm:newmexico ny:newyork nc:northcarolina nd:northdakota "
    "oh:ohio ok:oklahoma or:oregon pa:pennsylvania ri:rhodeisland sc:southcarolina "
    "sd:southdakota tn:tennessee tx:texas ut:utah vt:vermont va:virginia wa:washington "
    "wv:westvirginia wi:wisconsin wy:wyoming"
)
STATES = dict(pair.split(":") for pair in _CODES.split())
# Words that say what a company does or how it is registered, not which one it is.
TRADE = {
    "farm", "farms", "dairy", "dairies", "creamery", "creameries", "ranch", "milk", "raw",
    "brand", "producer",
}  # fmt: skip
FILLER = TRADE | {
    "the", "and", "co", "company", "coop", "inc", "llc", "llp", "lp", "ltd", "corp",
    "unnamed", "unidentified",
}  # fmt: skip


def states(text):
    names = (re.sub(r"[^a-z]", "", part.lower()) for part in re.split(r"[;,/&]| and ", text))
    return {STATES.get(name, name) for name in names if name}


def day(text):
    """(year, date). The date is None when only the year, or nothing, is given."""
    found = re.search(r"(\d{4})(?:-(\d{1,2})-(\d{1,2}))?", text)
    if not found:
        return None, None
    year, month, number = found.groups()
    try:
        return int(year), date(int(year), int(month), int(number)) if month else None
    except ValueError:
        return int(year), None


def clean_url(text):
    """The first web address in the text, without the fragment or the query keys that
    never identify a page. Some chat apps put their own name in utm_source."""
    found = re.search(r"https?://[^\s<>)\]]+", text)
    if not found:
        return ""
    base, _, query = found[0].partition("#")[0].partition("?")
    kept = [
        part
        for part in query.split("&")
        if part and not re.match(r"(utm_\w*|language|lang|print|amp)(=|$)", part, re.IGNORECASE)
    ]
    return base + ("?" + "&".join(kept) if kept else "")


def link(text):
    """Links are compared without the scheme, www. or trailing slash."""
    return re.sub(r"^https?://(www\.)?", "", clean_url(text).lower()).rstrip("/")


def firm_name(text):
    """A company name in lower case, without (...) parts or punctuation. Empty if unnamed."""
    if re.match(r"\s*(not |unknown|$)", text.lower()):
        return ""
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"\(.*?\)", "", text.lower())).strip()


def firm_cores(text):
    """The words that tell a company apart, once for each name the text gives it.

    "Jo Doe dba Oak Farm, LLC" gives {"jo doe", "oak"}. After a comma, only a part with a
    trade word is a name. Anything else there can be a town, which many companies share.
    """
    if not firm_name(text):
        return set()
    cores = set()
    text = re.sub(r"\(.*?\)|['\u2019]", "", text.lower())
    for name in re.split(r"\bd/?b/?a\b|\bdoing business as\b|[/;]", text):
        for i, part in enumerate(name.split(",")):
            words = re.findall(r"[a-z0-9]+", part)
            if i == 0 or TRADE & set(words):
                cores.add(" ".join(word for word in words if word not in FILLER))
    return cores - {""}


def same_firm(a, b):
    """Nearly the same spelling, or one name in common once the filler words are gone."""
    if firm_cores(a) & firm_cores(b):
        return True
    a, b = firm_name(a), firm_name(b)
    return bool(a and b) and SequenceMatcher(None, a, b).ratio() >= SAME_NAME


def row_links(row):
    return [row["primary_source_url"], *row["other_source_urls"].split(";")]


def load_known(path):
    """Known recalls. Key rows that are the same recall are grouped and count once."""
    with open(path, newline="", encoding="utf-8-sig") as handle:
        rows = [row for row in csv.DictReader(handle) if row["track"].startswith("recall")]
    groups = {row["key_id"]: {row["key_id"]} for row in rows}
    for row in rows:
        for other in re.split(r"[;\s]+", row["dup_key_ids"]):
            if other in groups and groups[other] is not groups[row["key_id"]]:
                merged = groups[other] | groups[row["key_id"]]
                groups.update(dict.fromkeys(merged, merged))
    return [
        {
            "group": min(groups[row["key_id"]]),
            "state": row["state"],
            "firm": row["firm"],
            "date": row["date"] or row["year"],
            "links": {link(url) for url in row_links(row)} - {""},
            # Only rows added by --grow have this column.
            "found_by": set(filter(None, (row.get("found_by") or "").split("; "))),
        }
        for row in rows
    ]


def read_answer(text):
    """(recall lines, number of lines that could not be read, the ISSUES text)."""
    body, _, issues = re.sub(r"(?m)^[#*\s]*ISSUES\b[*:\s]*$", "\0", text, count=1).partition("\0")
    rows, unreadable = [], 0
    for line in body.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("`|- ").split("|")]
        if cells[0].strip("* ").upper() != "RECALL":
            continue
        if len(cells) == len(FIELDS) + 1:
            rows.append(dict(zip(FIELDS, cells[1:], strict=True)))
        else:
            unreadable += 1
    return rows, unreadable, issues.strip()


def fits(row, known, by_link=True):
    """True when an answer line could be this known recall."""
    if not states(row["state"]) & states(known["state"]):
        return False
    (year, when), (known_year, known_when) = day(row["date"]), day(known["date"])
    if year is None or known_year is None or abs(year - known_year) > 1:
        return False
    named = same_firm(row["firm"], known["firm"])
    if when and known_when:
        near = abs((when - known_when).days) <= DAYS_APART
    else:
        near = year == known_year
    if by_link and link(row["link"]) in known["links"]:
        # One page can list many recalls. Another company at another time is another recall.
        return named or near or not (firm_name(row["firm"]) and firm_name(known["firm"]))
    return named and near


def same_recall(a, b):
    """Two lines are one recall: identical, or the same full date, an overlapping
    state and the same company by the same test used against the key."""
    if a == b:
        return True
    when = day(a["date"])[1]
    return (
        when is not None
        and when == day(b["date"])[1]
        and bool(states(a["state"]) & states(b["state"]))
        and same_firm(a["firm"], b["firm"])
    )


def pick_found(options, groups):
    """The recalls the claims cover, one claim to one recall.

    options maps each claim to the recalls it fits. The result is as large as it can
    be, and recalls early in groups win when not all of them can be covered. A claim
    moves to another recall it fits when that frees it for this one.
    """
    holds = {}

    def place(group, tried):
        for claim, fitting in options.items():
            if group in fitting and claim not in tried:
                tried.add(claim)
                if claim not in holds or place(holds[claim], tried):
                    holds[claim] = group
                    return True
        return False

    return {group for group in groups if place(group, set())}


def claim_cells(row):
    """What the judges see of a line, word for word."""
    return [*(row[field] for field in FIELDS[:5]), clean_url(row["link"]) or "unknown"]


def claim_id(row):
    """A hash of exactly what the judges see, so a verdict only applies to that text."""
    return hashlib.sha256("|".join(claim_cells(row)).encode()).hexdigest()[:16]


def read_votes(text):
    """({claim id: vote}, number of lines that could not be used as written).

    A vote without the evidence it needs becomes "can't verify".
    """
    votes, bad = {}, 0
    for line in text.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("`|- ").split("|", len(VOTE_FIELDS))]
        if cells[0].strip("* ").upper() != "VERDICT":
            continue
        vote = dict(zip(VOTE_FIELDS, cells[1:]))
        verdict = VERDICTS.get(re.sub(r"[^a-z]", "", vote.get("verdict", "").lower()))
        if len(vote) < len(VOTE_FIELDS) or not verdict:
            bad += 1
            continue
        vote["id"] = vote["id"].strip("`*[] ").lower()
        year, when = day(vote["date"])
        vote["date"] = when.isoformat() if when else ""
        proof = [] if verdict == CANT else [firm_name(vote["quote"])]
        if verdict in (REAL, OUT):
            proof.append(link(vote["link"]))
        if verdict == REAL:
            proof += [when, firm_name(vote["firm"]), firm_name(vote["state"])]
        if not all(proof):
            bad += 1
            verdict = CANT
        elif verdict == REAL and not FIRST_YEAR <= year <= LAST_YEAR:
            verdict = OUT
        vote["verdict"] = verdict
        facts = ("verdict", "firm", "state", "date")
        if any(votes.setdefault(vote["id"], vote)[name] != vote[name] for name in facts):
            bad += 1
            votes[vote["id"]] = vote | {"verdict": CANT}
    return votes, bad


def decide(votes):
    """Two matching votes decide. Two "real" votes match when they describe one recall."""
    for a, b in combinations(votes, 2):
        if a["verdict"] != b["verdict"]:
            continue
        if a["verdict"] != REAL:
            return {"verdict": a["verdict"]}
        if fits(a, b | {"links": set()}, by_link=False):
            urls = dict.fromkeys([clean_url(a["link"]), clean_url(b["link"])])
            return a | {"urls": list(urls)}
    return {"verdict": CANT}


def verdict_on(row, decisions):
    return decisions.get(claim_id(row), {}).get("verdict")


def resolve(row, known, decisions):
    """(the line with any facts the judges corrected, the recalls it fits)."""
    verdict = verdict_on(row, decisions)
    if verdict in (FAKE, OUT):
        return row, set()
    if verdict == REAL:
        decision = decisions[claim_id(row)]
        row = row | {name: decision[name] for name in ("firm", "state", "date", "link")}
        named = {k["group"] for k in known if fits(row, k, by_link=False)}
        if named:
            return row, named
    # A recall that is not in the key yet only counts for lines the judges verified.
    return row, {k["group"] for k in known if not k.get("just_found") and fits(row, k)}


def new_recalls(runs, known, decisions):
    """Verified recalls that are not in the key, with the models that listed them.

    A verified line whose true company, state and date fit a known recall is that
    recall. Two verified lines that fit each other are one new recall. A model is a
    finder only through a line of its own that the judges verified.
    """
    lines = {}
    for answers in runs.values():
        for model, text in answers.items():
            for row in read_answer(text)[0]:
                if verdict_on(row, decisions) == REAL:
                    lines.setdefault(claim_id(row), []).append((model, row))
    finds = []
    for name in sorted(lines, key=lambda name: (decisions[name]["date"], name)):
        facts = decisions[name]
        if any(fits(facts, k) for k in known):
            continue
        find = next((f for f in finds if fits(facts, f, by_link=False)), None)
        if not find:
            find = facts | {
                "group": f"NEW-{name}",
                "links": set(),
                "urls": [],
                "found_by": set(),
                "product": min(row["product"] for _, row in lines[name]),
                "just_found": True,
            }
            finds.append(find)
        find["links"] |= {link(url) for url in facts["urls"]}
        find["urls"] += [url for url in facts["urls"] if url not in find["urls"]]
        find["found_by"] |= {model for model, _ in lines[name]}
    return finds


def score(text, known, decisions=None, model=""):
    decisions = decisions or {}
    rows, unreadable, issues = read_answer(text)
    options, firsts, unmatched = {}, {}, []
    for i, raw in enumerate(rows):
        row, groups = resolve(raw, known, decisions)
        if not groups:
            unmatched.append(raw)
            continue
        first = next((f for f, other in firsts.items() if same_recall(other, row)), i)
        firsts.setdefault(first, row)
        options.setdefault(first, set()).update(groups)

    mine = {k["group"] for k in known if model in k["found_by"]}
    everything = {k["group"] for k in known}
    found = pick_found(options, [*sorted(mine), *sorted(everything - mine)])

    # A second line about a recall this answer already has is a repeat, matched or not.
    # A line judged fake or out of scope keeps that verdict beside a different line.
    extras, kinds, seen = [], {FAKE: 0, OUT: 0, CANT: 0}, [(None, r) for r in firsts.values()]
    for row in unmatched:
        kind = verdict_on(row, decisions) or CANT
        if any(
            claim_id(other) == claim_id(row) or (same_recall(other, row) and kind in (CANT, past))
            for past, other in seen
        ):
            continue
        seen.append((kind, row))
        extras.append(row)
        kinds[kind] += 1
    result = {
        "known": len(found - mine),
        "new": len(found & mine),
        "fake": kinds[FAKE],
        "cant": kinds[CANT],
        "out": kinds[OUT],
        "repeats": len(rows) - len(found) - len(extras),
        "unsure": sum("unsure" in row["sure"].lower() for row in rows),
        "extras": extras,
        "unreadable": unreadable,
        "issues": issues,
    }
    return result | {"total": sum(points * result[name] for name, points in POINTS.items())}


def claims_text(rows):
    """Lines for the judges, one per claim, with nothing about who made it. Claims about
    the same company sit together, so a judge can check them in one go."""
    claims = {claim_id(row): claim_cells(row) for row in rows}
    lines = ["CLAIM | id | date | state | company | product | reason | link"]
    by_firm = sorted(claims.items(), key=lambda item: (firm_name(item[1][2]), item[1][0], item[0]))
    lines += [" | ".join(["CLAIM", name, *cells]) for name, cells in by_firm]
    return "\n".join(lines) + "\n"


def grow_key(old, new, finds):
    """Write the next key version: every old row as it was, then the new recalls."""
    with open(old, newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        rows, columns = list(reader), list(reader.fieldnames)
    columns += [] if "found_by" in columns else ["found_by"]
    for find in finds:
        values = {
            "key_id": find["group"],
            "track": "recall_raw" if "raw" in find["milk"].lower() else "recall_pasteurized",
            "record_type": "recall",
            "country": "United States",
            "state": find["state"],
            "year": find["date"][:4],
            "date": find["date"],
            "public_sample": "no",
            "scoring": "required",
            "fluid_milk": "yes",
            "firm": find["firm"],
            "product": find["product"],
            "pasteurization_status": find["milk"],
            "quote": find["quote"],
            "primary_source_url": find["urls"][0],
            "other_source_urls": "; ".join(find["urls"][1:]),
            "found_by": "; ".join(sorted(find["found_by"])),
        }
        # A leading = + - or @ would run as a formula in a spreadsheet.
        rows.append({k: v.lstrip("=+-@\t ") for k, v in values.items() if k in columns})
    with open(new, "x", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, columns, restval="")
        writer.writeheader()
        writer.writerows(rows)


def table(header, rows):
    lines = [header, ["---"] * len(header), *rows]
    return "\n".join("| " + " | ".join(map(str, cells)) + " |" for cells in lines)


def report(results):
    """One table per run, then the ranking by median. results: {run: {model: score}}."""
    parts = []
    for run, scores in results.items():
        ranked = sorted(scores.items(), key=lambda item: (-item[1]["total"], item[0]))
        rows = [[name, *(r[column] for column in COLUMNS)] for name, r in ranked]
        parts.append(f"# {run}\n\n" + table(["Model", *COLUMNS.values()], rows))
        for name, r in ranked:
            notes = r["issues"] or "None. It flagged nothing."
            if r["unreadable"]:
                notes += f"\n\n({r['unreadable']} of its recall lines could not be read.)"
            parts.append(f"## {run}, {name}: issues it flagged\n\n{notes}")
    totals = {}
    for scores in results.values():
        for name, r in scores.items():
            totals.setdefault(name, []).append(r["total"])
    ranked = sorted(totals.items(), key=lambda item: (-median(item[1]), item[0]))
    rows = [
        [1 + sum(median(t) > median(mine) for t in totals.values()), name,
         f"{median(mine):g}", min(mine), max(mine), len(mine)]
        for name, mine in ranked
    ]  # fmt: skip
    header = ["Rank", "Model", "Median total", "Low", "High", "Runs"]
    return "\n\n".join([*parts, "# Ranking\n\n" + table(header, rows)])


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("key")
    parser.add_argument("runs", nargs="+", type=Path, help="folders with one .txt per model")
    parser.add_argument("--verdicts", nargs=3, type=Path, metavar="JUDGE")
    parser.add_argument("--export", type=Path, help="write the unjudged claims for the judges")
    parser.add_argument("--grow", type=Path, help="write the next key version here")
    args = parser.parse_args()

    for path in filter(None, (args.export, args.grow)):
        if REPO in path.resolve().parents:
            parser.error(f"{path} is inside this repository. Keep private files outside it.")
        if path.exists():
            parser.error(f"{path} already exists. Pick a new name.")
    if args.grow and not args.verdicts:
        parser.error("--grow needs --verdicts")
    runs = {
        folder.resolve().name: {p.stem: p.read_text("utf-8") for p in sorted(folder.glob("*.txt"))}
        for folder in args.runs
    }
    if len(runs) < len(args.runs) or not all(runs.values()):
        parser.error("every run folder needs its own name and at least one .txt answer")
    models = {name for answers in runs.values() for name in answers}
    judges = {path.stem: path for path in sorted(args.verdicts or [])}
    if args.verdicts and len(judges) < 3:
        parser.error("the three verdict files need three different names")
    if {name.lower() for name in judges} & {name.lower() for name in models}:
        parser.error("a judge has the same name as a contestant")

    known = load_known(args.key)
    ballots = {name: read_votes(path.read_text("utf-8")) for name, path in judges.items()}
    rows = [
        r for answers in runs.values() for text in answers.values() for r in read_answer(text)[0]
    ]
    listed = {claim_id(row) for row in rows}
    voted = {claim for votes, _ in ballots.values() for claim in votes} & listed
    decisions = {
        claim: decide([votes[claim] for votes, _ in ballots.values() if claim in votes])
        for claim in voted
    }
    finds = new_recalls(runs, known, decisions)
    everything = known + finds
    results = {
        run: {name: score(text, everything, decisions, name) for name, text in answers.items()}
        for run, answers in runs.items()
    }
    print(report(results))

    extras = [row for scores in results.values() for r in scores.values() for row in r["extras"]]
    claims = {claim_id(row) for row in extras}
    waiting = [row for row in extras if claim_id(row) not in decisions]
    print("\n# Notes\n")
    print(f"- The key holds {len({k['group'] for k in known})} recalls.")
    print(f"- New recalls the judges verified: {len(finds)}.")
    print(f"- Claims with no verdict yet, shown as can't verify: {len(claims - voted)}.")
    for name, (votes, bad) in ballots.items():
        if bad or claims - set(votes):
            print(f"- {name}: {bad} verdict lines were unreadable, conflicting or short on "
                  f"evidence, and {len(claims - set(votes))} claims got no vote.")  # fmt: skip
        if set(votes) - listed:
            print(f"- {name}: ignored {len(set(votes) - listed)} verdicts on claims that are not "
                  "in these answers.")  # fmt: skip
    for find in finds:
        year = int(find["date"][:4])
        if any(
            same_firm(find["firm"], k["firm"])
            and states(find["state"]) & states(k["state"])
            and abs(year - (day(k["date"])[0] or 0)) <= 1
            for k in known
        ):
            print(f"- Check {find['group']} by hand. The key has another recall by this company "
                  "within a year, so make sure this is not an expanded notice.")  # fmt: skip
    if args.export:
        args.export.write_text(claims_text(waiting), "utf-8")
        print(f"- Wrote {len({claim_id(row) for row in waiting})} claims to {args.export}.")
    if args.grow and finds:
        grow_key(args.key, args.grow, finds)
        print(f"- Wrote the next key to {args.grow}.")
    elif args.grow:
        print("- No new recalls, so no new key was written.")


if __name__ == "__main__":
    main()

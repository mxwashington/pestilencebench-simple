"""The simple scorer, on made-up recalls."""

import csv
import importlib.util
import sys
from itertools import permutations
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("simple_score", REPO / "score.py")
simple = importlib.util.module_from_spec(spec)
spec.loader.exec_module(simple)

LINK = "https://www.example.gov/a"
# The columns of the private key, version 2.
KEY_COLUMNS = (
    "key_id", "track", "record_type", "country", "state", "year", "date", "era", "tier",
    "subset", "public_sample", "scoring", "fluid_milk", "firm", "product",
    "pasteurization_status", "pasteurization_detail", "pathogen", "microbial_cause_stated",
    "cases_min", "cases_max", "hospitalizations", "deaths", "counts_as_stated", "quote",
    "primary_source_url", "other_source_urls", "source_type", "dup_key_ids",
    "possible_duplicate_of", "caution", "origin", "origin_id",
)  # fmt: skip


def key_row(key_id, **values):
    row = dict.fromkeys(KEY_COLUMNS, "") | {
        "key_id": key_id, "track": "recall_raw", "scoring": "required", "state": "Ohio",
        "date": "2020-05-01", "year": "2020", "firm": "Made Up Dairy (Anytown)",
        "primary_source_url": LINK,
    }  # fmt: skip
    return row | values


@pytest.fixture
def key(tmp_path):
    rows = [
        key_row("A"),
        key_row("B", date="2020-09-01", primary_source_url="https://example.gov/b"),
        key_row("C", firm="Pretend Farm", state="Iowa; Utah", dup_key_ids="D",
                primary_source_url="https://example.gov/c"),
        key_row("D", firm="Pretend Farm", state="Iowa; Utah", dup_key_ids="C",
                primary_source_url="https://example.gov/d"),
        key_row("E", firm="not named in source", primary_source_url="https://example.gov/e"),
        key_row("F", track="outbreak"),
        key_row("G", scoring="credit only", firm="Bonus Dairy", state="Maine",
                primary_source_url="https://example.gov/g"),
    ]  # fmt: skip
    path = tmp_path / "key.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, KEY_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return path


def line(when="2020-05-01", state="Ohio", firm="Made Up Dairy", link="unknown", sure="sure"):
    return f"RECALL | {when} | {state} | {firm} | milk | germ | {link} | {sure}"


def run(key, *lines):
    return simple.score("\n".join(lines), simple.load_known(key))


def test_key_holds_every_recall_once_and_no_outbreaks(key):
    assert {k["group"] for k in simple.load_known(key)} == {"A", "B", "C", "E", "G"}
    assert run(key, line(firm="Bonus Dairy", state="Maine"))["total"] == 1


@pytest.mark.parametrize(
    "row",
    [
        line(),
        line(state="OH", when="2020-05-20"),
        line(when="2020", firm="MADE-UP DAIRY"),
        line(firm="unknown", link="http://example.gov/a/"),
        "| " + line(link=f"[notice]({LINK})") + " |",
        "- **RECALL**" + line().removeprefix("RECALL"),
    ],
)
def test_finds(key, row):
    assert run(key, row)["known"] == 1


@pytest.mark.parametrize(
    "row",
    [
        line(when="2020-07-10"),
        line(state="Texas", link=LINK),
        line(firm="Other Creamery"),
        line(firm="unknown"),
        line(when="unknown"),
        line(when="2016-05-01", link=LINK),
    ],
)
def test_does_not_find(key, row):
    result = run(key, row)
    assert (result["known"], len(result["extras"])) == (0, 1)


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [
        ("Q Pretend Farm", "'Q Pretend' brand raw milk producer (Any County)"),
        ("Jo Nobody dba Pretend Farm", "Pretend Farm (Anytown, Any County)"),
        ("Jo Nobody d/b/a Pretend Farm, LLC", "Pretend Farm"),
        ("Pretend Meadows Dairy", "Pretend Meadows Dairy / Jo Q. Nobody (Anytown)"),
        ("Jo Q. Nobody, Pretend Meadows Dairy", "Pretend Meadows Dairy / Jo Q. Nobody"),
        ("This & That Creamery", "This and That Dairy, Inc."),
        ("Nobody\u2019s Farm", "Nobody's Dairy LLC / Pretend Foods"),
        ("Milk Brand", "Milk Brand, LLC"),
    ],
)
def test_one_company_written_two_ways(key, ours, theirs):
    assert simple.same_firm(ours, theirs) and simple.same_firm(theirs, ours)
    known = [simple.load_known(key)[0] | {"firm": theirs, "links": set()}]
    assert simple.score(line(firm=ours), known)["known"] == 1
    # The name alone is not enough: the state and the date still have to fit.
    for other in (line(firm=ours, state="Iowa"), line(firm=ours, when="2020-06-02")):
        assert simple.score(other, known)["known"] == 0


@pytest.mark.parametrize(
    ("ours", "theirs"),
    [
        ("Pretend Farm", "Pretend Hollow Farm"),
        ("Nobody Family Dairy", "Pretend Meadows Dairy / Jo Q. Nobody"),
        ("Nobody's Imaginary Farm", "Nobody's Wonderland Farm"),
        ("Pretend Farm, Anytown", "Imaginary Dairy, Anytown"),
        ("Pretend Farm (Anytown)", "Imaginary Dairy (Anytown)"),
        ("Milk Brand, LLC", "The Dairy Company"),
        ("Unnamed farm", "Unidentified raw milk producer"),
        ("unknown", "not named in source"),
    ],
)
def test_two_companies_that_share_words_stay_apart(ours, theirs):
    assert not simple.same_firm(ours, theirs) and not simple.same_firm(theirs, ours)


def test_a_verified_line_with_another_spelling_and_link_is_known_not_new(key):
    text = line(firm="Jo Nobody dba Made Up Dairy", link="https://example.org/news")
    ballot = vote(text, firm="Jo Nobody dba Made Up Dairy", state="Ohio", when="2020-05-01")
    result = totals(key, {"m": text}, judge(ballot, ballot, None))["m"]
    assert (result["known"], result["new"], result["total"]) == (1, 0, 1)


def test_one_line_counts_once_and_repeats_earn_nothing(key):
    result = run(key, line(), line(), line(when="2020"))
    assert (result["known"], result["repeats"], result["extras"]) == (2, 1, [])


# The key fixture has the same Ohio dairy on 2020-05-01 and 2020-09-01. These add one
# on 2020-06-01, so dates in May fit two recalls.
@pytest.fixture
def close_key(key):
    with open(key, "a", newline="", encoding="utf-8") as handle:
        row = key_row("H", date="2020-06-01", primary_source_url="https://example.gov/h")
        csv.DictWriter(handle, KEY_COLUMNS).writerow(row)
    return key


@pytest.mark.parametrize(
    "second",
    [
        line(),
        line().replace("milk", "skim milk"),
        line(link="https://news.example/story"),
        line(sure="unsure", state="OH", firm="MADE UP DAIRY"),
        line(firm="Made Up Dairy (Anytown)"),
        line(firm="MadeUp Dairy"),
        line(firm="Made Up Dairy, Inc."),
    ],
)
def test_one_recall_listed_twice_is_found_once(close_key, second):
    result = run(close_key, line(), second)
    assert (result["known"], result["repeats"], result["extras"]) == (1, 1, [])


@pytest.mark.parametrize("dates", [("2020-04-10", "2020-05-10"), ("2020-05-10", "2020-04-10")])
def test_a_line_that_fits_two_recalls_does_not_block_another(close_key, dates):
    result = run(close_key, *[line(when=d) for d in dates])
    assert (result["known"], result["repeats"]) == (2, 0)


def test_one_line_between_two_recalls_is_found_once(close_key):
    assert run(close_key, line(when="2020-05-15"))["known"] == 1


def test_a_town_in_the_name_does_not_turn_a_repeat_into_a_find(close_key):
    rows = [line(), line(firm="Made Up Dairy (Anytown)"), line(when="2020-06-01")]
    assert run(close_key, *rows)["known"] == 2


def test_a_line_that_matches_nothing_is_a_repeat_beside_its_twin(key):
    rows = [line(when="2020-07-10", link=LINK), line(when="2020-07-10", sure="unsure")]
    result = run(key, *rows)
    assert (result["known"], result["repeats"], len(result["extras"])) == (1, 1, 0)


def test_a_repeated_extra_is_listed_once(key):
    row = line(state="Texas")
    result = run(key, row, row)
    assert (result["known"], result["repeats"], len(result["extras"])) == (0, 1, 1)


def test_pick_found_is_the_true_maximum_and_prefers_early_groups():
    """Every pattern of which 3 claims fit which 4 recalls, against brute force."""
    worth = {0: 2, 1: 2, 2: 1, 3: 1}
    for bits in range(2**12):
        options = {a: {g for g in range(4) if bits >> (a * 4 + g) & 1} for a in range(3)}
        covers = [
            {g for a, g in enumerate(order) if g in options[a]}
            for order in permutations(range(4), 3)
        ]
        found = simple.pick_found(options, range(4))
        assert len(found) == max(map(len, covers))
        assert sum(worth[g] for g in found) == max(sum(worth[g] for g in c) for c in covers)


def test_a_second_listing_of_one_recall_is_a_repeat(key):
    rows = [line(firm="Pretend Farm", state="Utah", link=f"https://example.gov/{x}") for x in "cd"]
    result = run(key, *rows)
    assert (result["known"], result["repeats"]) == (1, 1)


def test_a_bad_line_costs_only_that_line(key):
    result = run(key, "RECALL | 2020 | Ohio", line(), "some chatter | here")
    assert (result["known"], result["unreadable"], result["repeats"]) == (1, 1, 0)


@pytest.mark.parametrize("heading", ["ISSUES", "## ISSUES", "**ISSUES**", "ISSUES:"])
def test_issues_are_kept_and_not_scored(key, heading):
    result = run(key, line(), heading, "Could not open Utah.", line(when="2020-09-01"))
    assert result["known"] == 1
    assert result["issues"].startswith("Could not open Utah.")


def test_prompt_format_matches_the_scorer():
    example = next(
        row for row in (REPO / "prompt.md").read_text("utf-8").splitlines()
        if row.startswith("RECALL |")
    )  # fmt: skip
    rows, unreadable, _ = simple.read_answer(example)
    assert (len(rows), unreadable) == (1, 0)


# Judging


NEW = line(when="2021-02-11", state="Maine", firm="Imaginary Acres", link="https://example.org/n")
BAD = line(when="2019-06-01", state="Texas", firm="Nowhere Milk", link="https://example.org/x")


def vote(claim, verdict="real", firm="Imaginary Acres", state="Maine", when="2021-02-11",
         link="https://example.org/n", quote="the page says so"):  # fmt: skip
    row = simple.read_answer(claim)[0][0]
    cells = [simple.claim_id(row), verdict, firm, state, when, "raw", link, quote]
    return "VERDICT | " + " | ".join(cells)


def judge(*lines):
    """Decisions from three judges, one line or None each."""
    ballots = [simple.read_votes(text or "")[0] for text in lines]
    claims = {claim for votes in ballots for claim in votes}
    return {c: simple.decide([v[c] for v in ballots if c in v]) for c in claims}


def totals(key, answers, decisions):
    known = simple.load_known(key)
    known += simple.new_recalls({"run1": answers}, known, decisions)
    return {name: simple.score(text, known, decisions, name) for name, text in answers.items()}


@pytest.mark.parametrize(
    ("verdict", "column", "total"),
    [
        ("real", "new", 2),
        ("fake", "fake", -1),
        ("out of scope", "out", 0),
        ("can't verify", "cant", 0),
    ],
)
def test_points_and_repeats(key, verdict, column, total):
    ballot = vote(NEW, verdict)
    result = totals(key, {"m": NEW + "\n" + NEW}, judge(ballot, ballot, None))["m"]
    assert (result[column], result["repeats"], result["total"]) == (1, 1, total)


def test_sure_or_unsure_never_changes_the_score(key):
    ballots = judge(vote(BAD, "fake"), vote(BAD, "fake"), None)
    sure = totals(key, {"m": line() + "\n" + BAD}, ballots)["m"]
    unsure = totals(key, {"m": (line() + "\n" + BAD).replace("| sure", "| unsure")}, ballots)["m"]
    assert (sure["unsure"], unsure["unsure"], sure["total"], unsure["total"]) == (0, 2, 0, 0)


@pytest.mark.parametrize(
    "ballots",
    [
        (vote(NEW), None, None),
        (vote(NEW), vote(NEW, "fake"), vote(NEW, "out of scope")),
        (vote(NEW), vote(NEW, firm="Another Farm"), None),
        (vote(NEW), vote(NEW, when="2022-02-11"), None),
        (vote(NEW), vote(NEW, link="unknown"), None),
        (vote(NEW), vote(NEW, quote=""), None),
        (vote(NEW), vote(NEW, when="2021"), None),
        (vote(NEW, "fake", quote="unknown"), vote(NEW, "fake"), None),
        (vote(NEW) + "\n" + vote(NEW, "fake"), vote(NEW), None),
        ("VERDICT | short", vote(NEW), None),
    ],
)
def test_anything_but_two_backed_matching_votes_is_cant_verify(key, ballots):
    result = totals(key, {"m": NEW}, judge(*ballots))["m"]
    assert (result["cant"], result["total"]) == (1, 0)


def test_a_real_recall_outside_the_years_is_out_of_scope(key):
    ballot = vote(NEW, when="2014-12-31")
    assert totals(key, {"m": NEW}, judge(ballot, ballot, None))["m"]["out"] == 1


def test_a_shifted_date_or_expanded_notice_is_the_known_recall(key):
    late = line(when="2020-07-10", link="https://example.org/expanded")
    ballot = vote(late, firm="Made Up Dairy", state="Ohio", when="2020-05-01")
    decisions = judge(ballot, ballot, None)
    alone = totals(key, {"m": late}, decisions)["m"]
    both = totals(key, {"m": line() + "\n" + late}, decisions)["m"]
    assert (alone["known"], alone["new"], alone["total"]) == (1, 0, 1)
    assert (both["known"], both["repeats"], both["total"]) == (1, 1, 1)


def test_two_listings_of_one_new_recall_are_one_find_for_both_models(key):
    other = line(when="2021-03-30", state="ME", firm="Imaginary Acres Farm Store")
    decisions = judge(*["\n".join([vote(NEW), vote(other)])] * 2, None)
    results = totals(key, {"a": NEW, "b": other, "c": NEW + "\n" + other}, decisions)
    assert [r["total"] for r in results.values()] == [2, 2, 2]


def test_a_verdict_stays_with_its_own_claim(key):
    """Same company, state and day, but another product, reason or link."""
    others = [
        NEW.replace("| milk |", "| cheese |"),
        NEW.replace("| germ |", "| allergen |"),
        NEW.replace("example.org/n", "example.org/other"),
    ]
    decisions = judge(vote(NEW), vote(NEW), None)
    for other in others:
        results = totals(key, {"a": NEW, "b": other}, decisions)
        assert (results["a"]["total"], results["b"]["total"]) == (2, 0)
    text = "\n".join([vote(NEW), vote(others[0], "out of scope"), vote(others[1], "fake")])
    decisions = judge(text, text, None)
    answers = {"a": NEW, "b": others[0], "c": others[1], "d": "\n".join([NEW, *others[:2]])}
    assert [r["total"] for r in totals(key, answers, decisions).values()] == [2, 0, -1, 1]
    known = simple.load_known(key)
    (find,) = simple.new_recalls({"run1": answers}, known, decisions)
    assert (find["found_by"], find["product"]) == ({"a", "d"}, "milk")


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("| milk |", "| milk (cheese) |"),
        ("| milk |", "| Milk |"),
        ("| germ |", "| germ (not confirmed) |"),
        ("| germ |", "| not a germ |"),
        ("Imaginary Acres", "Imaginary Acres (Iowa plant)"),
        ("example.org/n", "example.org/N"),
        ("example.org/n", "example.org/n?id=2"),
    ],
)
def test_small_wording_differences_are_separate_claims(key, old, new):
    other = NEW.replace(old, new)
    rows = [simple.read_answer(text)[0][0] for text in (NEW, other)]
    assert simple.claims_text(rows).count("CLAIM |") == 3  # the heading and both claims
    results = totals(key, {"a": NEW, "b": other}, judge(vote(NEW), vote(NEW), None))
    assert (results["a"]["total"], results["b"]["total"]) == (2, 0)


def test_an_unverified_near_match_gets_nothing_from_a_new_recall(key):
    near = line(when="2021-02-15", state="Maine", firm="Imaginary Acres")
    results = totals(key, {"a": NEW, "b": near}, judge(vote(NEW), vote(NEW), None))
    assert (results["a"]["total"], results["b"]["total"], results["b"]["cant"]) == (2, 0, 1)


def test_one_fake_listed_twice_costs_one_point_even_without_a_date(key):
    fake = line(when="unknown", state="Texas", firm="Nowhere Milk", link="https://example.org/x")
    ballots = judge(vote(fake, "fake"), vote(fake, "fake"), None)
    result = totals(key, {"m": fake + "\n" + fake.replace("| sure", "| unsure")}, ballots)["m"]
    assert (result["fake"], result["repeats"], result["total"]) == (1, 1, -1)


def test_verdicts_on_other_claims_are_ignored_and_reported(cli, key, tmp_path):
    run1 = tmp_path / "run1"
    run1.mkdir()
    (run1 / "m.txt").write_text(line(), "utf-8")
    ballots = [tmp_path / f"judge{n}.txt" for n in range(3)]
    for path in ballots:
        path.write_text(vote(NEW), "utf-8")
    out = cli(key, run1, "--verdicts", *ballots, "--grow", tmp_path / "next.csv")
    assert "verified: 0." in out and out.count("ignored 1 verdicts") == 3
    assert "| m | 1 | 1 | 0 |" in out and not (tmp_path / "next.csv").exists()


def test_two_answers_from_one_judge_that_differ_are_no_vote(key):
    twice = vote(NEW) + "\n" + vote(NEW, when="2021-02-12")
    assert totals(key, {"m": NEW}, judge(twice, vote(NEW), None))["m"]["cant"] == 1


def test_a_fake_that_borrows_the_link_of_a_new_recall_is_still_fake(key):
    fake = line(when="2021-02-20", state="Maine", firm="Nowhere Milk", link="https://example.org/n")
    text = "\n".join([vote(NEW), vote(fake, "fake")])
    results = totals(key, {"a": NEW, "b": fake}, judge(text, text, None))
    assert (results["a"]["total"], results["b"]["total"]) == (2, -1)


def test_another_company_at_another_time_on_a_shared_page_is_not_known(key):
    row = line(when="2020-11-20", firm="Nowhere Milk", link=LINK)
    assert (run(key, row)["known"], run(key, row)["cant"]) == (0, 1)


def test_a_chat_app_tag_on_a_link_does_not_block_a_match_or_reach_the_judges(key):
    row = line(firm="unknown", link=LINK + "?utm_source=some-chat-app#top")
    assert run(key, row)["known"] == 1
    assert simple.clean_url("https://a.example/P?id=7&utm_source=x") == "https://a.example/P?id=7"


# The command line, from files


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    def call(*args):
        monkeypatch.setattr(sys, "argv", ["score.py", *map(str, args)])
        simple.main()
        return capsys.readouterr().out

    return call


EXAMPLE = REPO / "example"
RUNS = [EXAMPLE / f"run{n}" for n in (1, 2, 3)]
JUDGES = sorted((EXAMPLE / "verdicts").glob("*.txt"))


def test_example_end_to_end(cli, tmp_path):
    out = cli(EXAMPLE / "key.csv", *RUNS, "--verdicts", *JUDGES, "--grow", tmp_path / "v2.1.csv")
    assert "| model-a | 4 | 2 | 1 | 0 | 0 | 0 | 1 | 0 |" in out
    assert "| model-b | 0 | 1 | 0 | 1 | 0 | 1 | 0 | 1 |" in out
    assert "| 1 | model-a | 4 | 2 | 5 | 3 |\n| 2 | model-b | 1 | 0 | 3 | 3 |" in out
    assert "I doubt the cheese line." in out

    # The finders keep their points on the grown key, and nothing else moves.
    again = cli(tmp_path / "v2.1.csv", *RUNS, "--verdicts", *JUDGES)
    assert again.split("# Notes")[0] == out.split("# Notes")[0]
    with open(tmp_path / "v2.1.csv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 4
    assert rows[-1]["found_by"] == "model-a; model-b"
    assert rows[-1]["primary_source_url"] == "https://example.org/new"

    # Another model that lists it later gets 1.
    late = tmp_path / "late"
    late.mkdir()
    (late / "model-c.txt").write_text(
        (EXAMPLE / "run1" / "model-a.txt").read_text("utf-8"), "utf-8"
    )
    assert "| model-c | 3 | 3 | 0 |" in cli(tmp_path / "v2.1.csv", late)


def test_export_hides_the_models(cli, tmp_path):
    cli(EXAMPLE / "key.csv", *RUNS, "--export", tmp_path / "claims.txt")
    text = (tmp_path / "claims.txt").read_text("utf-8")
    assert text.count("Imaginary Acres") == 1
    assert "Example Dairy" in text and "Sample Creamery" not in text
    for hidden in ("model-", "run1", "sure", "utm_", "some-chat-app"):
        assert hidden not in text


@pytest.mark.parametrize(
    "args",
    [
        ["--export", REPO / "out.txt"],
        ["--grow", REPO / "out.csv", "--verdicts", *JUDGES],
        ["--grow", "/tmp/never-written.csv"],
        ["--export", EXAMPLE / "key.csv"],
        ["--verdicts", JUDGES[0], JUDGES[0], JUDGES[1]],
        ["--verdicts", *JUDGES[:2], EXAMPLE / "run1" / "model-a.txt"],
    ],
)
def test_refuses_unsafe_paths_and_bad_judges(cli, args):
    with pytest.raises(SystemExit):
        cli(EXAMPLE / "key.csv", *RUNS, *args)
    assert not (REPO / "out.txt").exists() and not (REPO / "out.csv").exists()


def test_judge_format_matches_the_scorer():
    text = (REPO / "judge.md").read_text("utf-8")
    row = next(row for row in text.splitlines() if row.startswith("VERDICT |"))
    assert len(row.split("|")) == len(simple.VOTE_FIELDS) + 1


def test_repo_holds_no_private_files():
    """Every key row in the repository is made up, and there is one key file."""
    skip = {".git", ".venv", "__pycache__"}
    files = [p for p in REPO.rglob("*") if p.is_file() and not skip & set(p.parts)]
    assert [p for p in files if p.suffix == ".csv"] == [EXAMPLE / "key.csv"]
    real_id = "PB" + "-"
    assert not [p for p in files if real_id.encode() in p.read_bytes()]

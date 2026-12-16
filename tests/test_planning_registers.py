"""Keep each measure tied to its own issued records across clauses and turns."""

import pytest

from test_planning_groups import jobs, members, question
from test_planning_meaning import withheld
from test_planning_scopes import check_total, identifiers, ranked
from test_turnaround_questions import PACK, ask, online, online_app, site


@pytest.mark.parametrize("ask_count", [
    "how many jobs are there", "how many work requests are there", "count jobs",
    "the number of jobs", "the number of tickets",
])
@pytest.mark.parametrize("bare", ["how many exceed 1000 hours", "how many are optional"])
@pytest.mark.parametrize("extra", [True, False])
def test_mixed_counts_need_one_population_in_either_order(online, ask_count, bare, extra):
    client, calls, _ = online
    listed = ask(client, "Show the top 3 jobs by cost", **PACK)
    previous = ask(client, "How many of those are optional?", turn=listed["turn"], **PACK) if extra else listed
    for left, right in ((bare, ask_count), (ask_count, bare)):
        for live in (False, True):
            answer = ask(client, f"{left} and {right}?", turn=previous["turn"], use_live_ai=live, **PACK)
            withheld(answer)
            assert "first" in answer["limit"]
    assert not calls


@pytest.mark.parametrize("label,unit", [
    ("How many direct hours", "hours"), ("How many hours", "hours"),
    ("How many estimated hours", "hours"), ("How many planned hours", "hours"),
    ("What is the total estimated cost in USD", "cost"), ("What is the total cost in dollars", "cost"),
    ("What is the direct cost in USD", "cost"), ("What is the total estimated cost", "cost"),
])
@pytest.mark.parametrize("intro", ["Show the top 3 jobs by cost", "Show high risk jobs"])
def test_single_and_compound_measures_share_the_selected_jobs(question, site, intro, label, unit):
    rows = jobs(site)
    wanted = ranked(rows) if "top" in intro else [row for row in rows if row["rbi_tier"] == "High"]
    listed = question(intro)
    filtered = question("How many of those are optional?", listed)
    together = question(f"{intro}. {label}?")
    assert len(together["tables"]) == 2
    check_total(together["tables"][1], wanted, unit)
    for prior in (listed, filtered):
        result = question(label + "?", prior)
        assert result["tables"] == together["tables"][1:]


@pytest.mark.parametrize("source,size,measure,suffix", [
    ("work", 46, "total direct cost", "in 510-C"), ("work", 32, "total direct cost", "in 510-B"),
    ("history", 20, "actual cost", "in 2025"),
])
@pytest.mark.parametrize("number", [200, 19, 21, 45, 47])
def test_a_size_check_uses_the_named_year_or_area_before_answering(online, source, size, measure, suffix, number):
    client, calls, _ = online
    tense = "was" if source == "history" else "is"
    prompt = f"What {tense} the {measure} of all {number} jobs {suffix}?"
    for live in (False, True):
        result = ask(client, prompt, use_live_ai=live, **PACK)
        withheld(result)
        assert "does not match" in result["limit"]
    assert not calls and number != size


@pytest.mark.parametrize("area", ["510-C", "510-B", "510-A", "510-G"])
def test_correct_area_size_prices_the_same_issued_rows_after_ranking(question, site, area):
    rows = [row for row in jobs(site) if row["area"] == area]
    for prior in (None, question("Show the top 3 jobs by cost")):
        result = question(f"What is the total direct cost of all {len(rows)} jobs in {area}?", prior)
        check_total(result["tables"][0], rows)
        listed = question(f"List all {len(rows)} jobs in {area}", prior)
        assert {r[0] for r in listed["tables"][0]["rows"]} == identifiers(rows)


def test_historical_amount_belongs_to_the_2025_jobs_even_after_an_active_ranking(question):
    baseline = question("What was the actual cost of all jobs in 2025?")
    table, = baseline["tables"]
    assert len(table["records"]) == 20 and table["rows"][0][-1] == "$2,346,700"
    for prior in (None, question("Show the top 20 jobs by cost")):
        measured = question("What was the actual cost of all 20 jobs in 2025?", prior)
        assert measured["tables"] == baseline["tables"]
        wrong = question("What was the actual cost of all 200 jobs in 2025?", prior)
        withheld(wrong)


@pytest.mark.parametrize("prompt", [
    "List all 200 jobs", "List all work requests", "Show all jobs",
    "List all high risk jobs", "List all mandatory jobs", "List all 46 jobs in 510-C",
])
def test_an_explicit_full_list_includes_each_row_once(question, site, prompt):
    result = question(prompt)
    rows = jobs(site)
    if "mandatory" in prompt:
        rows = [row for row in rows if row["mandatory"]]
    if "high risk" in prompt:
        rows = [row for row in rows if row["rbi_tier"] == "High"]
    if "510-C" in prompt:
        rows = [row for row in rows if row["area"] == "510-C"]
    table, = result["tables"]
    assert len(table["rows"]) == len(rows)
    assert {row[0] for row in table["rows"]} == set(table["records"]) == identifiers(rows)


@pytest.mark.parametrize("count", [3, 9, 14, 20, 26])
def test_all_displayed_tasks_preserves_the_rank_and_the_row_count(question, count):
    ranked_tasks = question(f"Show the top {count} activities by hours")
    expected = {r[0] for r in ranked_tasks["tables"][0]["rows"]}
    assert len(expected) == count
    listed = question(f"List all {count} tasks", ranked_tasks)
    table, = listed["tables"]
    assert len(table["rows"]) == count
    assert {r[0] for r in table["rows"]} == set(table["records"]) == expected


@pytest.mark.parametrize("prompt", [
    "What is the average high-risk job count per area?",
    "What is the mean number of high risk tickets by area?",
    "How many work notifications does each area have on average?",
    "How many notifications does each area have on average?",
    "How many optional tickets are there on average per area?",
    "What is the average number of work requests by equipment?",
    "What is the average mandatory request count by area?",
    "Average high-risk jobs per area", "Average number of critical activities per area",
    "How many jobs does each area have, on average?", "On average, how many jobs does each area have?",
])
def test_an_average_of_group_counts_is_not_a_single_count(online, prompt):
    client, calls, _ = online
    answer = ask(client, prompt, use_live_ai=True, **PACK)
    withheld(answer)
    assert "counts" in answer["limit"] and not calls


@pytest.mark.parametrize("prompt", [
    "What is the average number of hours per job?", "What is the average float of tasks by area?",
    "What is the average cost per job?", "What is the average hours per task?",
])
def test_an_average_of_a_field_is_not_an_average_of_counts(question, prompt):
    answer = question(prompt)
    assert "average those counts" not in answer["limit"]
    assert answer["tables"], answer["limit"]


@pytest.mark.parametrize("prompt", [
    "What is the average number of people per task?", "What is the average people per task?",
    "How many people does each task have on average?", "What is the average number of people per activity?",
])
def test_an_average_of_people_is_not_refused_as_an_average_of_counts(question, prompt):
    # The reader has no wording for this average yet. The limit must say
    # that, not describe the people on a task as a count of records.
    answer = question(prompt)
    withheld(answer)
    assert "counts" not in answer["limit"] and "could not verify" in answer["limit"]


# Without a stated wrong size, the test uses the size of the predicate's
# subset. That number describes the answer, not the subject.
@pytest.mark.parametrize("sized,plain,wrong_size", [
    ("Which of all 200 jobs are optional?", "Which jobs are optional?", None),
    ("Of all 200 jobs, how many are optional?", "Of all jobs, how many are optional?", None),
    ("How many of all 200 jobs are optional?", "How many jobs are optional?", None),
    ("How many of all 26 tasks are critical?", "How many tasks are critical?", None),
    ("Which of all 26 tasks are critical?", "Which tasks are critical?", None),
    ("Which of all 46 jobs in 510-C are optional?", "Which jobs in 510-C are optional?", None),
    ("How many of all 46 jobs in 510-C exceed 1000 hours?", "How many jobs in 510-C exceed 1000 hours?", None),
    ("Which of all 200 jobs are in 510-C?", "Which jobs are in 510-C?", None),
    ("In 510-C, which of all 46 jobs are optional?", "Which jobs in 510-C are optional?", None),
    ("List all 9 tasks on shift 24", "List all tasks on shift 24", 26),
    ("List all 2 tasks for welders", "List all tasks for welders", 26),
    ("Which of all 200 jobs belong to 510-C?", "Which jobs belong to 510-C?", None),
    # Outside a partitive question, a relative clause is part of the stated set.
    ("List all 113 jobs that are optional", "List all jobs that are optional", 200),
    ("What is the total direct cost of all 103 jobs with high risk?",
     "What is the total direct cost of jobs with high risk?", 200),
    ("Count all 200 jobs", "Count all jobs", 199),
    ("Count all 113 optional jobs", "Count all optional jobs", 200),
    ("In 510-C, count all 46 jobs", "Count all jobs in 510-C", 200),
    ("Count all 113 jobs that are optional", "Count all jobs that are optional", 200),
])
def test_a_stated_size_counts_the_subject_before_its_predicate(question, sized, plain, wrong_size):
    expected = question(plain)
    assert expected["tables"], expected["limit"]
    result = question(sized)
    assert [t["records"] for t in result["tables"]] == [t["records"] for t in expected["tables"]], result["limit"]
    for got, want in zip(result["tables"], expected["tables"]):
        # A stated whole list may display every matching row.
        assert got["rows"][:len(want["rows"])] == want["rows"]
        assert len(got["rows"]) in (len(want["rows"]), len(got["records"]))
    stated = next(w for w in sized.split() if w.isdigit())
    wrong_size = wrong_size or len(expected["tables"][0]["records"])
    wrong = question(sized.replace(stated, str(wrong_size), 1))
    withheld(wrong)
    assert "does not match" in wrong["limit"]


@pytest.mark.parametrize("intro,shown,stated", [
    ("Show the top 3 areas by cost", "Which of those 3 areas has the most optional jobs?",
     "Which of all 3 areas has the most optional jobs?"),
    ("Show the top 3 jobs by cost", "What do those 3 cost?", "What do all 3 cost?"),
])
def test_all_with_the_displayed_number_refers_to_the_displayed_rows(question, intro, shown, stated):
    listed = question(intro)
    expected = question(shown, listed)
    assert expected["tables"], expected["limit"]
    result = question(stated, listed)
    assert result["tables"] == expected["tables"], result["limit"]
    other = question(stated.replace("all 3", "all 4"), listed)
    withheld(other)


def test_all_3_areas_after_3_jobs_is_checked_like_those_3_areas(question):
    listed = question("Show the top 3 jobs by cost")
    for words in ("those", "all"):
        answer = question(f"Which of {words} 3 areas has the most optional jobs?", listed)
        withheld(answer)


@pytest.mark.parametrize("prompt", [
    "How many jobs cost more than the average?",
    "What is the average cost per job, and how many jobs are optional?",
    "What is the average cost per job and how many jobs are there?",
])
def test_a_count_beside_an_average_is_not_an_average_of_counts(question, prompt):
    assert "average those counts" not in question(prompt)["limit"]


@pytest.mark.parametrize("prompt", [
    "What is the total cost of all 99 510-C jobs?", "List all 99 noncritical tasks",
    "List all 9 open work requests", "List all 150 scope items",
    "What is the total cost of all 150 backlog items?", "List all 1000 jobs",
    # A partitive form the reader does not list still counts the whole subject.
    "Out of all 113 jobs, how many are optional?", "Which ones of all 113 jobs are optional?",
    "How many are optional among all 113 jobs?",
    # Unlisted prepositions and "what number of" before "all N" fail closed.
    "For all 113 jobs, how many are optional?",
    "How many are optional across all 113 jobs?",
    "In all 113 jobs, how many are optional?",
    "What number of all 113 jobs are optional?",
    "Among all 113 jobs, how many are optional and how many are mandatory?",
    # A predicate placed before a command or measure head must not bypass the partitive check.
    "How many are optional on the list of all 113 jobs?",
    "How many are optional in the total of all 113 jobs?",
    "How many are optional if you count all 113 jobs?",
    "Count all 113 jobs, how many are optional?",
    "All 113 jobs, how many are optional?",
    "Take into account all 113 jobs, how many are optional?",
    "What share of all 113 jobs are optional?",
    "What amount of all 113 jobs are optional?",
    # No displayed list has this number of areas.
    "Which of all 4 areas has the most optional jobs?",
])
def test_a_stated_size_that_no_read_checks_is_refused(question, prompt):
    withheld(question(prompt))


@pytest.mark.parametrize("prompt", [
    "Out of all 200 jobs, how many are optional?",
    "How many are optional among all 200 jobs?",
    "For all 200 jobs, how many are optional?",
    "How many are optional across all 200 jobs?",
    "In all 200 jobs, how many are optional?",
    "What number of all 200 jobs are optional?",
    "Among all 200 jobs, how many are optional and how many are mandatory?",
    "How many are optional on the list of all 200 jobs?",
    "How many are optional in the total of all 200 jobs?",
    "How many are optional if you count all 200 jobs?",
    "All 200 jobs, how many are optional?",
    "Take into account all 200 jobs, how many are optional?",
    "What share of all 200 jobs are optional?",
    "What amount of all 200 jobs are optional?",
])
def test_an_unlisted_partitive_form_with_the_subject_size_is_never_answered_wrongly(question, prompt):
    # The regex reader does not grow for unlisted wording. It may refuse this
    # form, but any answer must match the plain question.
    expected = question("How many jobs are optional?")
    answer = question(prompt)
    if answer["tables"]:
        assert answer["tables"][0]["rows"] == expected["tables"][0]["rows"]
    else:
        withheld(answer)


def test_comma_joined_count_all_verifies_subject_size_and_optional_count(question):
    answer = question("Count all 200 jobs, how many are optional?")
    assert answer["tables"], answer["limit"]
    assert [t["rows"][0][-1] for t in answer["tables"]] == ["200", "113"]


def test_a_bound_on_the_subject_counts_toward_its_stated_size(question):
    shift = question("What are the total hours of all 26 tasks on shift 24?")
    withheld(shift)
    sized = question("What was the actual cost of all 20 jobs in 2025?")
    assert sized["tables"][0]["rows"][0][-1] == "$2,346,700"


@pytest.mark.parametrize("words", ["all hours", "all the hours", "total hours", "the total hours"])
@pytest.mark.parametrize("scope", ["across all areas", "in all zones", "across every area", "across all areas on shift 26"])
def test_an_area_change_preserves_the_named_trade(question, words, scope):
    previous = question("How many pipefitters work in 510-B on shift 26?")
    result = question(f"What about {words} {scope}?", previous)
    assert members(result) == members(previous)
    assert result["tables"][0]["rows"] == [["Crew shifts", "120"]]
    assert "Trade = pipefitter" in result["tables"][0]["basis"]
    assert "Area =" not in result["tables"][0]["basis"]


@pytest.mark.parametrize("tail", [
    "the number of tickets that are mandatory", "the number that exceed 1000 hours",
    "the number of notifications that are mandatory", "the number of work requests that are mandatory",
    "the count of tickets that are mandatory", "the number of optional tickets",
    "the number of submissions that are mandatory", "the number which exceed 1000 hours",
])
@pytest.mark.parametrize("break_at", ["; please tell me ", " and give me ", ". What is "])
def test_a_second_record_count_cannot_turn_into_a_predicate_or_a_brief(online, break_at, tail):
    client, calls, _ = online
    initial = ask(client, "Show the top 3 jobs by cost", **PACK)
    prompt = "Which of those jobs are optional" + break_at + tail + "?"
    for turn in ("", initial["turn"]):
        answer = ask(client, prompt, turn=turn, use_live_ai=True, **PACK)
        withheld(answer)
        assert "first" in answer["limit"] and "those" in answer["limit"]
    assert not calls

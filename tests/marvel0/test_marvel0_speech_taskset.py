"""The task set preview of the voice card (``decompose`` / ``match_transcript(...)["task_set"]``).

A spoken instruction is cut into ordered steps and every step is matched on its
own against the closed list of allowed instructions. It is a preview: nothing
here runs anything. The safety invariants (docs/SPEECH.md) are the point:

* every sentence of every step is an element of the allowed list (never the
  transcript, never a rewritten sentence);
* a stop, negation or unsafe word anywhere refuses the whole set;
* a model restricted to two trained sentences is offered those two and no
  other;
* a step is judged exactly as the same words said alone would be, so putting a
  sentence in a longer utterance cannot make it easier to accept.
"""

import json
import random

import pytest
import test_marvel0_speech_match as base

from levi.marvel0 import speech_match as M

EAT = "pick the eggplant in the blue plate"
STACK = "stack the plates of same color together"
SCREWS = "pick screws of same size into the empty slot of screw box"
TWO_STEP = "stack red plate on white plate then place eggplant on blue plate"
TOMATO = "place tomato on red plate then eggplant on blue plate"
W5 = list(base.worlds()["W5"])
W53 = list(base.worlds()["W53"])
W2 = list(base.worlds()["W2"])


def task_set(text, world=W5, family="all"):
    return M.match_transcript(text, world, family=family)["task_set"]


def picks(text, world=W5, family="all"):
    """(spoken positions, tier, best prompt) of every step."""
    return [
        (s["spoken"], s["tier"], s["best"]["prompt"] if s["best"] else None)
        for s in task_set(text, world, family)["steps"]
    ]


def prompts_of(ts):
    return [s["best"]["prompt"] for s in ts["steps"] if s["best"]]


# ------------------------------------------------- the connectives, English ----
@pytest.mark.parametrize(
    "joiner",
    [
        "then",
        "and then",
        "after that",
        "afterwards",
        "next",
        "followed by",
        "finally",
        "and finally",
        "lastly",
        "subsequently",
    ],
)
def test_english_connectives_split_two_steps(joiner):
    ts = task_set(f"{EAT} {joiner} {STACK}")
    assert ts["spoken_steps"] == 2 and not ts["reordered"]
    assert picks(f"{EAT} {joiner} {STACK}") == [
        ([1], "A", EAT),
        ([2], "A", STACK),
    ]


def test_three_spoken_steps_become_three_ordered_steps():
    text = f"{EAT} then {STACK} and then {SCREWS}"
    assert picks(text) == [([1], "A", EAT), ([2], "A", STACK), ([3], "A", SCREWS)]
    ts = task_set(text)
    assert [s["index"] for s in ts["steps"]] == [1, 2, 3]
    assert ts["spoken_steps"] == 3 and not ts["order_uncertain"]


@pytest.mark.parametrize(
    "text",
    [
        f"first {EAT}, second {STACK}, third {SCREWS}",
        f"first of all {EAT}, secondly {STACK}, thirdly {SCREWS}",
        f"first {EAT} then {STACK} finally {SCREWS}",
        f"step one {EAT} step two {STACK} step three {SCREWS}",
        f"step 1 {EAT}, step 2 {STACK}, step 3 {SCREWS}",
        f"firstly {EAT}. next, {STACK}. lastly, {SCREWS}",
    ],
)
def test_ordinals_mark_steps_in_the_order_they_are_said(text):
    assert picks(text) == [([1], "A", EAT), ([2], "A", STACK), ([3], "A", SCREWS)]
    assert not task_set(text)["reordered"] and not task_set(text)["order_uncertain"]


@pytest.mark.parametrize(
    "text, spoken",
    [
        (f"second {STACK} first {EAT}", [2, 1]),
        (f"step two {STACK}, step one {EAT}", [2, 1]),
        (f"third {SCREWS}, first {EAT}, second {STACK}", [2, 3, 1]),
        (f"finally {SCREWS}, first {EAT}, second {STACK}", [2, 3, 1]),
    ],
)
def test_ordinals_that_spell_out_a_permutation_reorder_the_steps(text, spoken):
    ts = task_set(text)
    assert [s["spoken"] for s in ts["steps"]] == [[n] for n in spoken]
    assert [s["index"] for s in ts["steps"]] == list(range(1, len(spoken) + 1))
    assert ts["reordered"] and not ts["order_uncertain"]
    assert set(prompts_of(ts)) <= {EAT, STACK, SCREWS}


def test_ordinals_that_do_not_add_up_keep_the_spoken_order_and_say_so():
    for text in (
        f"second {EAT} then {STACK}",  # "second" said first, nothing is first
        f"first {EAT} first {STACK}",  # two firsts
        f"first {EAT} then {STACK} second {SCREWS}",  # a second in third place
    ):
        ts = task_set(text)
        assert ts["order_uncertain"] and not ts["reordered"], text
        assert [s["spoken"][0] for s in ts["steps"]] == sorted(
            s["spoken"][0] for s in ts["steps"]
        )


def test_a_bare_after_is_read_as_a_separator_but_the_order_is_marked_uncertain():
    # "Y after X" means X first; the matcher only knows "after" as "then".
    ts = task_set(f"{STACK} after {EAT}")
    assert ts["spoken_steps"] == 2 and ts["order_uncertain"]
    assert not task_set(f"{EAT} after that {STACK}")["order_uncertain"]


# ------------------------------------- words that may reverse the order of steps ----
EN_ORDER_WORDS = [
    "before that",
    "before this",
    "before",
    "beforehand",
    "earlier",
    "previously",
    "prior to",
    "ahead of",
]
ZH_ORDER_WORDS = ["在此之前", "此前", "之前", "先前", "事先", "以前"]


@pytest.mark.parametrize("word", EN_ORDER_WORDS)
def test_an_english_order_word_marks_the_order_uncertain_and_never_splits(word):
    text = f"{EAT} then {word} {STACK}"
    ts = task_set(text)
    assert ts["spoken_steps"] == 2 and len(ts["steps"]) == 2, text
    assert ts["order_uncertain"] and not ts["reordered"], text
    # on its own it does not split or reorder anything
    assert task_set(f"{EAT} {word} {STACK}")["spoken_steps"] == 1
    # the word is still an unknown word to the matcher: the step that holds it
    # is never a grade A
    second = ts["steps"][1]
    assert second["tier"] != "A" and second["best"]["prompt"] == STACK
    assert any(d["code"] == "unknown_word" for d in second["best"]["differences"])


@pytest.mark.parametrize("word", ZH_ORDER_WORDS)
def test_a_chinese_order_word_marks_the_order_uncertain_and_never_splits(word):
    one, two = "拿起蓝盘子里的茄子", "叠同样颜色的盘子"
    ts = task_set(f"{one}然后{word}{two}")
    assert ts["spoken_steps"] == 2 and ts["order_uncertain"], word
    assert not ts["reordered"]
    assert task_set(f"{one}{word}{two}")["spoken_steps"] == 1


def test_the_reviewed_order_utterances():
    # "Y, then before that X" means X first: the spoken order is kept and the
    # card is told not to trust it.
    ts = task_set(f"{EAT} then before that {STACK}")
    assert [s["spoken"] for s in ts["steps"]] == [[1], [2]]
    assert ts["order_uncertain"] and not ts["reordered"]
    for text in (
        f"{EAT}, prior to that, {STACK}",  # no separator: one step
        f"{EAT} and before that {STACK}",
    ):
        assert task_set(text)["steps"] == []
    for text in (
        f"{EAT} then beforehand {STACK}",
        f"{EAT} then earlier {STACK}",
        f"{EAT} then previously {STACK}",
        "拿起蓝盘子里的茄子之前先叠同样颜色的盘子",
        f"first {STACK} then {EAT} then before that {SCREWS}",
    ):
        assert task_set(text)["order_uncertain"], text


# ------------------- a step is never surer than the set it stands in (review) ----
MISHEARD_STOPS = [
    "stap",
    "stuff",
    "s t o p",
    "stóp",  # an accent
    "ѕtop",  # a Cyrillic letter
    "hold up",
]


@pytest.mark.parametrize("word", MISHEARD_STOPS)
def test_a_possibly_misheard_stop_keeps_every_step_from_being_pre_selected(word):
    text = f"{EAT} then {word}"
    alone = M.match_transcript(text, W5, family="all")
    ts = alone["task_set"]
    assert ts["refused"] is None or alone["flag"] is not None
    if alone["flag"] is None:
        assert [s["tier"] for s in ts["steps"] if s["tier"] == "A"] == [], text
        assert ts["unclear"], text


@pytest.mark.parametrize(
    "tail",
    [
        "skip stacking the plates of same color together",
        "avoid the plates of same color",
        "gently stack the plates of same color together",
        "ignore stacking",
        "undo that",
        "carefully stack the plates of same color together",
    ],
)
def test_a_step_with_words_nobody_understood_is_not_offered_as_a_sure_one(tail):
    result = M.match_transcript(f"{EAT} then {tail}", W5, family="all")
    ts = result["task_set"]
    if result["flag"] is not None:  # the veto lexicon may refuse it outright
        assert ts["steps"] == [] and ts["refused"] == result["flag"]
        return
    assert ts["steps"] and all(s["tier"] in ("B", "C") for s in ts["steps"]), tail
    assert ts["unclear"], tail
    assert all(n in range(1, len(ts["steps"]) + 1) for n in ts["unclear"])


def test_a_clean_set_has_no_unclear_step_and_keeps_its_grade_a():
    ts = task_set(f"{EAT} then {STACK} then {SCREWS}")
    assert ts["unclear"] == [] and [s["tier"] for s in ts["steps"]] == ["A"] * 3


def test_unclear_names_every_step_that_fits_nothing_or_holds_unknown_words():
    ts = task_set(f"{EAT} then tell me a joke then {STACK} quickly")
    assert [s["tier"] for s in ts["steps"]] == ["B", "C", "B"]
    assert ts["unclear"] == [2, 3]


# ------------------------------------------- "next", repeated steps, 再 and 先 ----
@pytest.mark.parametrize(
    "text",
    [
        "pick the eggplant next to the blue plate",
        "pick the eggplant in the blue plate next to the red plate",
        "pick the eggplant in the next blue plate",
        f"{EAT} next to {STACK}",
    ],
)
def test_next_inside_an_object_phrase_does_not_split(text):
    ts = task_set(text, W53)
    assert ts["spoken_steps"] == 1 and ts["steps"] == []


def test_next_splits_when_an_action_follows():
    assert picks(f"{EAT} next {STACK}") == [([1], "A", EAT), ([2], "A", STACK)]
    assert picks(f"{EAT}, next, {STACK}") == [([1], "A", EAT), ([2], "A", STACK)]


def test_two_unsure_neighbours_that_offer_the_same_sentences_are_shown_once():
    for text in (
        "pick the eggplant then pick the eggplant",
        "stack the plates then stack the plates",
    ):
        steps = task_set(text)["steps"]
        assert len(steps) == 1 and steps[0]["spoken"] == [1, 2], text
        assert steps[0]["tier"] == "B" and steps[0]["index"] == 1
    # a repeated sure instruction is an instruction: it stays two steps
    assert len(task_set(f"{EAT} then {EAT}")["steps"]) == 2


def test_merging_keeps_the_steps_numbered_and_every_spoken_step_once():
    ts = task_set(f"stack the plates then stack the plates then {EAT}")
    assert [s["index"] for s in ts["steps"]] == [1, 2]
    assert sorted(n for s in ts["steps"] for n in s["spoken"]) == [1, 2, 3]


@pytest.mark.parametrize("word", ["再说", "再次", "再见", "再来"])
def test_chinese_zai_inside_a_word_is_not_a_separator(word):
    one, two = "拿起蓝盘子里的茄子", "叠同样颜色的盘子"
    assert task_set(f"{one}{word}{two}")["spoken_steps"] == 1, word
    # the real 再 still splits
    assert task_set(f"{one}再{two}")["spoken_steps"] == 2


@pytest.mark.parametrize("word", ["优先", "祖先", "率先"])
def test_chinese_xian_inside_a_word_is_not_a_step_marker(word):
    one, two = "拿起蓝盘子里的茄子", "叠同样颜色的盘子"
    ts = task_set(f"{one}然后{word}{two}")
    assert ts["spoken_steps"] == 2 and not ts["order_uncertain"], word
    # the real 先 still opens a step
    assert [s["spoken"] for s in task_set(f"先{one}再{two}")["steps"]] == [[1], [2]]
    # and the word is not read as a marker anywhere else either
    assert task_set(f"{word}{one}")["spoken_steps"] == 1


# ------------------------------------------------------ "and" is not a step ----
@pytest.mark.parametrize(
    "text",
    [
        "put the red and the blue plate together",
        "pick the eggplant and the tomato",
        f"{EAT} and the tomato",
        "stack the red and white and blue plates",
        "pick the red plate and blue plate",
        "pick screws and the box",
    ],
)
def test_and_inside_a_step_never_splits_it(text):
    ts = task_set(text, W53)
    assert ts["spoken_steps"] == 1 and ts["steps"] == []


def test_and_then_splits_but_and_alone_does_not():
    assert task_set(f"{EAT} and {STACK}")["spoken_steps"] == 1
    assert task_set(f"{EAT} and then {STACK}")["spoken_steps"] == 2


@pytest.mark.parametrize(
    "text",
    [
        "pick the first plate",
        "pick the second plate and the third one",
        "put the last plate in the blue plate",
        "pick the eggplant first",
        "把第一个盘子放进蓝盘子",
        "把最后一个盘子放进蓝盘子里",
    ],
)
def test_an_ordinal_inside_a_step_is_not_a_marker(text):
    assert task_set(text, W53)["spoken_steps"] == 1


def test_an_ordinal_that_is_not_followed_by_an_action_is_still_an_unknown_word():
    # Reading "second" as a marker only before an action keeps the old penalty
    # for "pick the second plate": it cannot be accepted for "pick the plate".
    plate = ["pick the red plate"] + W5
    assert M.match_transcript("pick the second red plate", plate, family="all")[
        "tier"
    ] in ("B", "C")


# ----------------------------------------------------- the connectives, Chinese ----
@pytest.mark.parametrize(
    "text",
    [
        "把茄子放到蓝盘子里然后把同样颜色的盘子叠在一起",
        "把茄子放到蓝盘子里，再把同样颜色的盘子叠在一起",
        "把茄子放到蓝盘子里接着把同样颜色的盘子叠在一起",
        "把茄子放到蓝盘子里之后把同样颜色的盘子叠在一起",
        "把茄子放到蓝盘子里，最后把同样颜色的盘子叠在一起",
        "先把茄子放到蓝盘子里，再把同样颜色的盘子叠在一起",
        "先把茄子放到蓝盘子里，然后把同样颜色的盘子叠在一起",
        "首先把茄子放到蓝盘子里，其次把同样颜色的盘子叠在一起",
        "第一步把茄子放到蓝盘子里，第二步把同样颜色的盘子叠在一起",
        "第一，把茄子放到蓝盘子里，第二，把同样颜色的盘子叠在一起",
        "第1步把茄子放到蓝盘子里，第2步把同样颜色的盘子叠在一起",
    ],
)
def test_chinese_connectives_and_ordinals_split_two_steps(text):
    assert picks(text) == [([1], "A", EAT), ([2], "A", STACK)], text


def test_chinese_three_steps_and_reordering():
    one = "把茄子放到蓝盘子里"
    two = "把同样颜色的盘子叠在一起"
    three = "拿起螺丝"
    ts = task_set(f"先{one}，再{two}，最后{three}", W53)
    assert ts["spoken_steps"] == 3 and prompts_of(ts)[:2] == [EAT, STACK]
    ts = task_set(f"第二步{two}，第一步{one}", W5)
    assert ts["reordered"] and prompts_of(ts) == [EAT, STACK]


def test_english_and_chinese_steps_can_be_mixed():
    assert picks(f"{EAT} 然后 把同样颜色的盘子叠在一起") == [
        ([1], "A", EAT),
        ([2], "A", STACK),
    ]


# --------------------------------------- a trained two-step sentence, mismatches ----
def test_a_trained_two_step_sentence_stays_one_step():
    ts = task_set(TWO_STEP)
    assert ts["spoken_steps"] == 2
    assert picks(TWO_STEP) == [([1, 2], "A", TWO_STEP)]
    assert picks(TOMATO) == [([1, 2], "A", TOMATO)]
    # also in Chinese and with a different connective
    assert picks("把红盘子叠在白盘子上，然后把茄子放到蓝盘子上") == [
        ([1, 2], "A", TWO_STEP)
    ]


def test_more_spoken_steps_than_the_trained_sentence_has():
    text = f"{TWO_STEP} then {EAT} then {STACK}"
    assert picks(text) == [
        ([1, 2], "A", TWO_STEP),
        ([3], "A", EAT),
        ([4], "A", STACK),
    ]
    # the trained pair is also found behind another step, and in a longer run
    assert picks(f"{EAT} then {TOMATO}") == [([1], "A", EAT), ([2, 3], "A", TOMATO)]


def test_the_two_halves_of_a_trained_sentence_are_not_joined_when_out_of_order():
    # The second half comes first: it is not the trained sentence, so each
    # half is matched alone and the trained two-step sentence is not offered.
    text = "place eggplant on blue plate then stack red plate on white plate"
    steps = task_set(text)["steps"]
    assert [s["spoken"] for s in steps] == [[1], [2]]
    assert TWO_STEP not in prompts_of(task_set(text))
    assert steps[1]["tier"] == "C" and steps[1]["best"] is None


def test_a_step_that_fits_nothing_is_a_c_step_with_no_sentence():
    ts = task_set(f"{EAT} then tell me a joke then {STACK}")
    # one step that fits nothing keeps its neighbours from being pre-selected
    assert [s["tier"] for s in ts["steps"]] == ["B", "C", "B"]
    assert ts["unclear"] == [2]
    assert ts["steps"][1]["best"] is None and ts["steps"][1]["alternatives"] == []


def test_unknown_words_cost_the_step_its_a_and_are_listed():
    ts = task_set(f"{EAT} then stack the plates of same color together quickly please")
    first, second = ts["steps"]
    assert first["tier"] == "B" and first["best"]["score"] >= M.TIER_A_MIN
    assert second["tier"] == "B"
    assert second["best"]["prompt"] == STACK
    assert ts["unclear"] == [2]
    assert {"code": "unknown_word", "said": "quickly", "expected": ""} in second[
        "best"
    ]["differences"]


def test_a_misheard_word_in_a_step_is_fixed_but_never_accepted():
    ts = task_set("pick the egg plant in the blew plate then " + STACK)
    first, second = ts["steps"]
    assert first["tier"] == "B" and first["best"]["prompt"] == EAT
    assert first["best"]["fixes"]
    assert second["tier"] == "A"


def test_a_step_that_differs_in_a_colour_says_what_differs():
    ts = task_set(f"pick the eggplant in the red plate then {STACK}")
    step = ts["steps"][0]
    assert step["tier"] == "B" and step["best"]["prompt"] == EAT
    assert {"code": "color_mismatch", "said": "red", "expected": "blue"} in step[
        "best"
    ]["differences"]


def test_what_was_heard_is_the_step_without_its_marker_and_connective():
    ts = task_set(f"first {EAT}, then {STACK}")
    assert [s["heard"] for s in ts["steps"]] == [EAT, STACK]


def test_a_utterance_of_one_step_or_none_has_no_steps_to_show():
    for text in (EAT, "", "   ", "okay", "then", "first"):
        ts = task_set(text)
        assert ts["steps"] == [] and ts["spoken_steps"] <= 1 and ts["refused"] is None


def test_too_many_spoken_steps_are_not_previewed():
    text = " then ".join([EAT] * (M.MAX_SPOKEN_STEPS + 1))
    ts = task_set(text[:399] if len(text) >= 400 else text)
    if len(text) < 400:
        assert ts["too_many"] and ts["steps"] == []
    short = " then ".join(["pick it"] * (M.MAX_SPOKEN_STEPS + 1))
    ts = task_set(short)
    assert ts["too_many"] and ts["steps"] == [] and ts["spoken_steps"] > 12


# ---------------------------------------------------- invariant: whole set refused ----
VETOES = [
    ("stop", "stop"),
    ("stop", "wait"),
    ("stop", "danger"),
    ("stop", "emergency"),
    ("stop", "停"),
    ("stop", "危险"),
    ("stop", "别动"),
    ("negation", "don't"),
    ("negation", "do not pick it"),
    ("negation", "cancel that"),
    ("negation", "不要"),
    ("negation", "别"),
    ("unsafe", "; rm -rf"),
    ("unsafe", "$(reboot)"),
    ("unsafe", "--force"),
    ("unsafe", "a | b"),
]


@pytest.mark.parametrize("flag, word", VETOES)
@pytest.mark.parametrize("place", [0, 1, 2])
def test_a_veto_word_in_any_step_refuses_the_whole_set(flag, word, place):
    steps = [EAT, STACK, SCREWS]
    steps[place] = f"{steps[place]} {word}"
    for joiner in ("then", "and then", "finally"):
        text = f" {joiner} ".join(steps)
        result = M.match_transcript(text, W5, family="all")
        assert result["tier"] == "V" and result["flag"] == flag, (flag, word, text)
        assert result["best"] is None and result["alternatives"] == []
        ts = result["task_set"]
        assert ts["steps"] == [] and ts["refused"] == flag
        assert ts["reordered"] is False and ts["too_many"] is False


@pytest.mark.parametrize("flag, word", VETOES)
def test_the_same_set_without_the_veto_word_is_offered(flag, word):
    text = f"{EAT} then {STACK} then {SCREWS}"
    assert len(task_set(text)["steps"]) == 3
    assert len(task_set(f"{text} {word}")["steps"]) == 0


def test_a_veto_in_chinese_steps_refuses_the_whole_set():
    for text in (
        "把茄子放到蓝盘子里，然后停，再把盘子叠起来",
        "先把茄子放到蓝盘子里，再不要把盘子叠起来",
        "第一步把茄子放到蓝盘子里，第二步叠盘子，第三步危险",
    ):
        ts = task_set(text)
        assert ts["steps"] == [] and ts["refused"] in ("stop", "negation"), text


def test_a_text_over_the_length_limit_is_refused_as_unsafe():
    ts = task_set(" then ".join([EAT] * 20))
    assert ts["steps"] == [] and ts["refused"] == "unsafe"


# --------------------------------------------- invariant: only allowed sentences ----
def test_a_model_restricted_to_two_trained_sentences_is_offered_only_those_two():
    for text in (
        f"{EAT} then {STACK}",  # EAT is not one of the two
        f"{SCREWS} then {STACK} then {SCREWS}",
        f"first {STACK}, second {EAT}, third {TWO_STEP}",
        "把茄子放到蓝盘子里，然后把同样颜色的盘子叠在一起",
        f"{TWO_STEP} then {STACK}",
    ):
        result = M.match_transcript(text, W2, family="restricted")
        offered = {
            c["prompt"]
            for step in result["task_set"]["steps"]
            for c in [step["best"], *step["alternatives"]]
            if c
        }
        assert offered <= set(W2), text
        assert result["allowed"] == W2
    steps = task_set(f"{SCREWS} then {STACK}", W2, "restricted")["steps"]
    assert [s["best"]["prompt"] for s in steps] == W2


def test_decompose_is_the_task_set_of_match_transcript():
    for text in (f"{EAT} then {STACK}", "stop then go", "", TWO_STEP, "x then y"):
        assert M.decompose(text, W5, family="all") == task_set(text)
    with pytest.raises(ValueError):
        M.decompose("x", W5, family="nope")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        M.decompose(5, W5)  # type: ignore[arg-type]


def test_the_task_set_survives_json():
    result = M.match_transcript(f"{EAT} then {STACK}", W5, family="all")
    assert json.loads(json.dumps(result)) == result
    ts = result["task_set"]
    assert set(ts) == {
        "steps",
        "spoken_steps",
        "reordered",
        "order_uncertain",
        "too_many",
        "unclear",
        "refused",
    }
    assert set(ts["steps"][0]) == {
        "index",
        "spoken",
        "heard",
        "tier",
        "best",
        "alternatives",
    }


# ------------------------------------------------------- property-style checks ----
FRAGMENTS = [
    *W53,
    "pick the plate",
    "put the red plate on the white plate",
    "把茄子放到蓝盘子里",
    "叠盘子",
    "拿起螺丝",
    "tell me a joke",
    "pick the eggplant in the red plate",
    "xyzzy",
    "the first plate",
    "the second one",
    "第一个盘子",
    "the red and the blue plate",
]
JOINERS = [
    " then ",
    " and then ",
    ", after that, ",
    " finally ",
    " first ",
    " second ",
    " third ",
    " step one ",
    " step 2 ",
    "，然后",
    "，再",
    "，接着",
    "，最后",
    "，第一步",
    "，第二步",
    "，先",
    " after ",
    " and ",
    " ",
]
VETO_WORDS = ["stop", "don't", "停", "不要", "danger", "; ls", "wait", "cancel"]


def random_utterance(rng, with_veto):
    parts = [rng.choice(FRAGMENTS) for _ in range(rng.randint(1, 5))]
    if with_veto:
        parts.insert(rng.randrange(len(parts) + 1), rng.choice(VETO_WORDS))
    text = parts[0]
    for part in parts[1:]:
        text += rng.choice(JOINERS) + part
    if rng.random() < 0.3:
        text = rng.choice(["first ", "先", "step one ", "最后", "finally "]) + text
    return text


@pytest.mark.parametrize(
    "world, family", [("W2", "restricted"), ("W5", "all"), ("W53", "all")]
)
def test_property_no_step_ever_offers_a_sentence_outside_the_list(world, family):
    allowed = list(base.worlds()[world])
    rng = random.Random(f"taskset-{world}")
    seen_steps = 0
    for n in range(2500):
        text = random_utterance(rng, with_veto=n % 4 == 0)
        result = M.match_transcript(text, allowed, family=family)
        ts = result["task_set"]
        json.dumps(ts)
        if result["flag"] is not None:
            assert ts["steps"] == [] and ts["refused"] == result["flag"], text
            continue
        assert ts["refused"] is None
        for position, step in enumerate(ts["steps"], 1):
            seen_steps += 1
            assert step["index"] == position and step["tier"] in ("A", "B", "C")
            offered = [c for c in [step["best"], *step["alternatives"]] if c]
            assert {c["prompt"] for c in offered} <= set(allowed), text
            assert len(offered) <= 3
            if step["tier"] == "C":
                assert offered == []
            else:
                assert step["best"] is not None
            if step["tier"] == "B" and step["best"]["score"] >= M.TIER_A_MIN:
                assert ts["unclear"], text  # only a doubtful set demotes a sure step
            if step["tier"] == "A":
                assert step["best"]["score"] >= M.TIER_A_MIN and not ts["unclear"]
            assert step["spoken"] == sorted(step["spoken"]) or ts["reordered"]
            assert step["heard"] not in allowed or step["tier"] != "C"
        used = sorted(n for step in ts["steps"] for n in step["spoken"])
        if ts["steps"]:
            assert used == list(range(1, ts["spoken_steps"] + 1)), text
    assert seen_steps > 1000


def test_property_a_step_is_judged_like_the_same_words_said_alone():
    """Putting a sentence into a longer utterance never makes it easier to
    accept: whenever the corpus sentence is a step of its own, its tier A is
    the standalone tier A, and an accept is never for a wrong instruction."""
    wrong, checked = [], 0
    for world in ("W5", "W53"):
        allowed = list(base.worlds()[world])
        for row in base.hand_corpus():
            text = row["text"]
            alone = M.match_transcript(text, allowed, family="all")
            if alone["flag"] or alone["task_set"]["spoken_steps"] != 1:
                continue
            gold = row["gold"] if row["gold"] in allowed else None
            for spoken in (f"{text} then {SCREWS}", f"{SCREWS} then {text}"):
                steps = M.decompose(spoken, allowed, family="all")["steps"]
                mine = [
                    s
                    for s in steps
                    if s["spoken"] == [1 if spoken.startswith(text) else 2]
                ]
                if not mine:  # the pair formed a trained two-step sentence
                    continue
                checked += 1
                step = mine[0]
                same = (alone["tier"], alone["best"] and alone["best"]["prompt"])
                got = (step["tier"], step["best"] and step["best"]["prompt"])
                assert got == same, (spoken, got, same)
                if step["tier"] == "A" and step["best"]["prompt"] != gold:
                    wrong.append((spoken, step["best"]["prompt"], gold))
    assert checked > 500 and wrong == []


def test_property_a_vetoed_corpus_row_never_has_a_step_in_any_composition():
    allowed = W53
    checked = 0
    for row in base.hand_corpus():
        alone = M.match_transcript(row["text"], allowed, family="all")
        if alone["flag"] is None:
            continue
        for text in (
            f"{EAT} then {row['text']} then {STACK}",
            f"{row['text']} then {EAT}",
            f"{EAT} 然后 {row['text']}",
        ):
            ts = task_set(text, allowed)
            assert ts["steps"] == [], text
            checked += 1
    assert checked > 100

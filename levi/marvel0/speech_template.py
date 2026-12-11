"""Generate a task instruction from the most common phrasing in the datasets.

The matcher (``speech_match``) only ever returns a sentence of the allowed
list. This module writes a new English sentence instead: it reads the action
and the objects of what was said (English or Chinese, through the same
lexicon) and puts them into the sentence frame the registered datasets use
most for that action, for example ``pick {A} into {B}``.

Rules that keep it safe to show (owner decision 2026-10-30, DECISIONS.md):

* a generated sentence is always labelled as generated, never as a known
  instruction, and only a person's click puts it into the field;
* nothing is generated for a stop, negation or unsafe text (the matcher's
  veto), nor for the restricted model family (only its two trained sentences);
* every slot is a lexicon word, an English word that was said, or a
  translation supplied by the caller; a slot that cannot be filled leaves the
  sentence out (``status`` says why) instead of guessing;
* the sentence is read back with the strict matcher reader: it must mean the
  same steps as what was heard, or it is not offered.

Standard library only; the dataset sentences are passed in by the caller.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, TypedDict

from . import speech_lexicon as lexicon
from . import speech_match as matcher

Status = Literal[
    "ok",  # a sentence is offered
    "vetoed",  # stop, negation or unsafe text: nothing is offered
    "restricted",  # the model only knows its trained sentences
    "no_task",  # no action with an object and a place was heard
    "unsupported",  # a relation (same, corresponding, from ...) a frame cannot hold
    "no_frame",  # the datasets have no frame for this action
    "untranslated",  # an object name has no English yet
    "unclear",  # a word was heard that no slot can hold (a number, another script)
]

# A step's destination preposition, as the datasets write it.
_PLACES: Final = ("into", "onto", "on", "in", "inside", "to")
_ARTICLES: Final = frozenset({"the", "a", "an"})
# Words that make a dataset step more than "verb A prep B": not a frame.
_NOT_SIMPLE: Final = frozenset(
    {"and", "of", "from", "same", "corresponding", "together", "it", "them", "all"}
)
_RESET: Final = re.compile(r"^\s*reset\s*:\s*", re.IGNORECASE)
_STEP_SPLIT: Final = re.compile(r"\s*(?:,\s*)?\b(?:and\s+)?then\b\s*")
_WORD: Final = re.compile(r"[a-z]+(?:-[a-z]+)*")
# Lexicon order of modifiers in an object phrase: size, then colour, then rest.
_SIZE_FIRST: Final = ("J:BIG", "J:SMALL")


@dataclass(frozen=True)
class Frame:
    action: str  # lexicon action concept, e.g. "A:MOVE"
    verb: str
    place: str  # the preposition before B
    the_a: bool
    the_b: bool
    episodes: int  # episodes whose instruction uses this frame
    example: str  # the most common instruction with this frame

    def pattern(self) -> str:
        a = "the {A}" if self.the_a else "{A}"
        b = "the {B}" if self.the_b else "{B}"
        return f"{self.verb} {a} {self.place} {b}"


@dataclass(frozen=True)
class Frames:
    by_action: Mapping[str, Frame]
    # The preposition the datasets use most before a destination, keyed by
    # "<action> <noun>" and by "<noun>" (lexicon concepts): "into" a bowl,
    # "on" a plate, "on" a cup that is stacked on but "into" one poured into.
    place_for: Mapping[str, str]
    # Dataset instructions exactly as written, with episodes: only task
    # instructions (no "Reset:"), and only ones the matcher reads cleanly (no
    # stop, negation, unsafe mark or unknown word). The dataset original
    # offered beside a generated sentence is one of these.
    sentences: Mapping[str, int]


class Slot(TypedDict):
    said: str
    english: str
    # "repair": the matcher guessed this word from a likely recognition
    # mistake ("pearl" -> "pear"); the page shows it as a guess.
    source: Literal["lexicon", "repair", "english", "translation"]


class Generated(TypedDict):
    status: Status
    prompt: str | None
    frames: list[str]
    episodes: int
    slots: list[Slot]
    untranslated: list[str]
    dataset_original: str | None
    repairs: list[dict[str, str]]  # {"heard", "as"}: every guessed word


# ------------------------------------------------------------------ frames ----
def instruction_text(raw: str) -> str:
    """A dataset instruction as a frame source: no ``Reset:``, lower case."""
    return re.sub(r"\s+", " ", _RESET.sub("", raw)).strip().lower()


def _action_of(verb: str) -> str | None:
    concept = lexicon.EN_CONCEPTS.get(verb)
    return concept if concept and concept.startswith("A:") else None


def _destination(step: str) -> tuple[str | None, str, str] | None:
    """(action or None, preposition, destination noun concept) of a dataset
    step "[verb] A place B"; a step without its verb ("... then peach in red
    basket") still tells which preposition goes with the destination."""
    words = _WORD.findall(step)
    if _NOT_SIMPLE.intersection(words):
        return None
    places = [i for i, w in enumerate(words) if w in _PLACES and i > 0]
    if len(places) != 1:
        return None
    for word in reversed(words[places[0] + 1 :]):
        found = (
            lexicon.EN_CONCEPTS.get(word)
            or ((matcher._lookup_english(word) or (None,))[0])
        )
        if found and found.startswith("N:"):
            return _action_of(words[0]), words[places[0]], found
    return None


def _frame_of_step(step: str) -> tuple[str, str, str, bool, bool] | None:
    words = _WORD.findall(step)
    if len(words) < 4 or _NOT_SIMPLE.intersection(words):
        return None
    action = _action_of(words[0])
    if not action:
        return None
    places = [i for i, w in enumerate(words) if w in _PLACES and i > 1]
    if len(places) != 1:
        return None
    at = places[0]
    a, b = words[1:at], words[at + 1 :]
    the_a = bool(a) and a[0] in _ARTICLES
    the_b = bool(b) and b[0] in _ARTICLES
    a = a[1:] if the_a else a
    b = b[1:] if the_b else b
    if not a or not b or _ARTICLES.intersection(a + b):
        return None
    return action, words[0], words[at], the_a, the_b


def learn_frames(counts: Mapping[str, int]) -> Frames:
    """The most common frame per action, weighted by episodes.

    ``counts`` maps a dataset instruction (as written) to its episodes. Only
    steps of the form "verb [the] A place [the] B" count; the second step of
    "X then Y" is used when it repeats its verb."""
    tally: dict[str, Counter[tuple[str, str, bool, bool]]] = defaultdict(Counter)
    examples: dict[tuple[str, str, str, bool, bool], Counter[str]] = defaultdict(
        Counter
    )
    sentences: Counter[str] = Counter()
    places: dict[str, Counter[str]] = defaultdict(Counter)
    for raw, episodes in counts.items():
        if not isinstance(raw, str) or not isinstance(episodes, int) or episodes <= 0:
            continue
        text = instruction_text(raw)
        if not text:
            continue
        if _offerable(raw):
            sentences[raw.strip()] += episodes
        previous: str | None = None
        for step in _STEP_SPLIT.split(text):
            found = _frame_of_step(step)
            if found:
                action, *rest = found
                key = tuple(rest)
                tally[action][key] += episodes  # type: ignore[index]
                examples[found][text] += episodes
            destination = _destination(step)
            if destination:
                # A step without its verb continues the previous step's action.
                verb_action, place, noun = destination
                verb_action = verb_action or previous
                places[noun][place] += episodes
                if verb_action:
                    places[f"{verb_action} {noun}"][place] += episodes
            words = _WORD.findall(step)
            previous = (_action_of(words[0]) if words else None) or previous
    by_action: dict[str, Frame] = {}
    for action, counter in tally.items():
        # The verb is chosen on its own (the preposition follows the
        # destination, so "pick A on B" and "pick A into B" both vote for
        # "pick"); then that verb's most common wording is the fallback.
        # Ties go to the alphabetically first so dictionary order never decides.
        verbs: Counter[str] = Counter()
        for key, n in counter.items():
            verbs[key[0]] += n
        verb = min(verbs.items(), key=lambda item: (-item[1], item[0]))[0]
        (_, place, the_a, the_b), _n = min(
            ((k, n) for k, n in counter.items() if k[0] == verb),
            key=lambda item: (-item[1], item[0]),
        )
        episodes = verbs[verb]
        example = min(
            examples[(action, verb, place, the_a, the_b)].items(),
            key=lambda item: (-item[1], item[0]),
        )[0]
        by_action[action] = Frame(action, verb, place, the_a, the_b, episodes, example)
    place_for = {
        noun: min(counter.items(), key=lambda item: (-item[1], item[0]))[0]
        for noun, counter in places.items()
    }
    return Frames(by_action, place_for, dict(sentences))


def _offerable(raw: str) -> bool:
    """A dataset instruction that may be offered as written: a task (not a
    "Reset:" one), and read by the strict matcher without a flag or an
    unknown word."""
    if _RESET.match(raw) or raw != raw.strip() or not raw:
        return False
    text, parsed = matcher._candidate(raw)
    return matcher._flag(text, parsed) is None and parsed.unknown_units == 0


# ---------------------------------------------------------------- reading ----
_ENGLISH_FORM: Final[dict[str, str]] = {}
for _form, _concept in lexicon.EN_CONCEPTS.items():
    _ENGLISH_FORM.setdefault(_concept, _form)  # the first spelling listed


@dataclass(frozen=True)
class _Thing:
    modifiers: frozenset[str]
    noun: str | None  # lexicon concept, or None for a word outside the lexicon
    said: str  # what was heard for the noun
    repaired: bool = False  # the noun is the matcher's guess
    placed: bool = False  # a place word ("into", "on") or a verb came before it


@dataclass(frozen=True)
class _Step:
    acts: tuple[str, ...]
    things: tuple[_Thing, ...]
    relations: frozenset[str]


class _SlotReader(matcher._Reader):
    """The matcher's reader, also keeping where an unknown word was heard and
    what it could not keep at all (a number, another script)."""

    def __init__(self, repair: bool) -> None:
        super().__init__(repair)
        self._base = 0
        self.dropped: list[str] = []

    def miss(self, text: str, units: int = 1, start: int = 0, end: int = 0) -> None:
        super().miss(text, units, start, end)
        if matcher._ENGLISH_WORD.fullmatch(text) or matcher._CJK.fullmatch(text):
            self.tokens.append(matcher._Tok("U", "unknown", text, text))
        else:
            self.dropped.append(text)

    def chinese(self, run: str, base: int = 0) -> None:
        """As the matcher's, then one name for a glued span of things.

        A Chinese compound needs no space and puts its head last, so a name
        outside the lexicon often holds a lexicon word: 蓝莓 (blueberry) reads
        as 蓝 (blue) + 莓, 卷笔刀 (pencil sharpener) as 卷 + 笔 (pen) + 刀
        (knife), 玩具车 as 玩具 (toy) + 车, 夹子 as 夹 (a verb) + 子. See
        ``_glue`` for which adjacent pieces become one name outside the lexicon
        (the translator gets it whole). A filler between two characters of an
        unknown name stays in it (擀面杖); one before or after it does not (把,
        的, and 着/啦/哈 here, 头 after 里/上: 碗里头); 儿 after a thing and 号
        after a size belong to them (碗儿, 大号); 和/跟/与/或/及 are kept as a
        conjunction (``C``) and 往/向/朝 before a known word as a destination
        marker (``D``: 往碗里放, not 向日葵), which ``generate`` checks. What
        cannot be told apart is not guessed: a one-character unknown piece
        right after 上/下/中/面/点/起/全/里/内 (上衣 would be 衣), an unknown
        piece + 夹 + another verb (文件夹放到, or 榴莲夹放到?) and a numbered
        thing (一号盘子) make the sentence ``unclear``."""
        self._base = base  # where the run starts in the text (the matcher's offsets)
        spans: list[tuple[int, int]] = []  # characters of each token of this run
        first = len(self.tokens)
        gap: list[str] = []
        held: list[str] = []  # fillers after the gap's last character
        gap_span = (0, 0)  # from the gap's first character to after its last
        at = 0
        while at < len(run):
            char = run[at]
            marker, size = None, 1
            if char in _CONJUNCTIONS_ZH:
                marker = "C"
            elif char in _TOWARDS_ZH and run[at + 1 : at + 2] in _DIRECTIONS_ZH:
                marker, size = "W", 2  # 往左, 向上: a direction, not a place
            elif char in _TOWARDS_ZH and self._known_after(run, at):
                marker = "D"  # 往碗里, 往那个碗里, 朝着碗
            elif (
                char in _BESIDE_ZH
                and not gap
                and spans
                and spans[-1][1] == at
                and self.tokens[-1].concept.startswith("N:")
            ):
                # 碗外头, 盘子旁边, 碗左边: where, not part of a name
                marker = "W"
                size = 2 if run[at + 1 : at + 2] in _SIDE_TAILS_ZH else 1
            token = None if marker else self._chinese_token(run, at)
            if token or marker:
                self._flush_at(gap, gap_span, spans, run)
                gap, held = [], []
                said = run[at : at + size]
                tok, size = token or (matcher._Tok(marker, "exact", said, said), size)
                self.tokens.append(tok)
                spans.append((at, at + size))
                at += size
            elif (
                not gap
                and spans
                and spans[-1][1] == at
                and _attaches(self.tokens[-1], char)
            ):
                spans[-1] = (spans[-1][0], at + 1)  # 碗儿, 大号
                at += 1
            elif (
                char == "号"
                and at > 0
                and run[at - 1] in _NUMERALS_ZH
                and self._known_after(run, at)
            ):
                self.dropped.append(run[at - 1 : at + 1])  # 一号盘子: which one?
                at += 1
            else:
                locative_tail = (
                    char == "头" and at > 0 and run[at - 1] in "里上外前后下"
                )
                particle = char in _PARTICLES_ZH and (
                    at + 1 == len(run)
                    or run[at + 1] in lexicon.FILLERS_ZH
                    or self._chinese_token(run, at + 1) is not None
                    or (
                        char == "着"
                        and not gap
                        and bool(spans)
                        and spans[-1][1] == at
                        and self.tokens[-1].concept.startswith("A:")
                    )
                )  # 放好啦, 拿着苹果, 拿着榴莲 (only 着 after a verb); not 哈密瓜
                if (
                    char not in lexicon.FILLERS_ZH
                    and not particle
                    and not locative_tail
                ):
                    gap_span = (gap_span[0] if gap else at, at + 1)
                    gap += [*held, char] if gap else [char]
                    held = []
                elif gap:
                    held.append(char)
                at += 1
        self._flush_at(gap, gap_span, spans, run)
        glued, unclear = _glue(self.tokens[first:], spans)
        self.tokens[first:] = glued
        self.dropped += unclear

    def _known_after(self, run: str, at: int) -> bool:
        """A lexicon word follows ``run[at]``, fillers and particles skipped."""
        j = at + 1
        while j < len(run) and (
            run[j] in lexicon.FILLERS_ZH or run[j] in _PARTICLES_ZH
        ):
            j += 1
        return j < len(run) and self._chinese_token(run, j) is not None

    def _flush_at(
        self,
        gap: list[str],
        span: tuple[int, int],
        spans: list[tuple[int, int]],
        run: str,
    ) -> None:
        before = len(self.tokens)
        if gap:
            self.miss(
                "".join(gap), len(gap), self._base + span[0], self._base + span[1]
            )
        if len(self.tokens) > before:
            spans.append(span)
            if len(gap) == 1 and span[0] > 0 and run[span[0] - 1] in _NAME_STARTS:
                # 上衣 read as 上 + 衣: the name may have lost its first character.
                self.dropped.append(run[span[0] - 1] + gap[0])


_CONJUNCTIONS_ZH: Final = frozenset("和跟与或及")
_NOUN_ENDINGS: Final = frozenset("子头儿")
# Particles, fillers for the template's reader at the end of a run or before
# a known word (拿着苹果, 放好啦), never inside a name (哈密瓜).
_PARTICLES_ZH: Final = frozenset("着啦哈咯呗嘞")
# "Towards": before a known word it marks the destination (往碗里放), before
# a direction it is one (往左).
_TOWARDS_ZH: Final = frozenset("往向朝")
_DIRECTIONS_ZH: Final = frozenset("左右前后上下")
# Right after a known thing these say where (碗外头, 盘子旁边, 碗左边).
_BESIDE_ZH: Final = frozenset("外前后旁左右边侧")
_SIDE_TAILS_ZH: Final = frozenset("头面边")
_NUMERALS_ZH: Final = frozenset("一二三四五六七八九十两0123456789")
# Matcher fillers that also start many object names (上衣, 点心, 面条, 中药).
_NAME_STARTS: Final = frozenset("上下中面点起全里内")


def _attaches(tok: matcher._Tok, char: str) -> bool:
    """儿 after a thing (碗儿) and 号 after a size (大号) belong to them."""
    return (char == "儿" and tok.concept.startswith("N:")) or (
        char == "号" and tok.concept in _SIZE_FIRST
    )


def _thing_part(tok: matcher._Tok) -> bool:
    return tok.concept == "U" or tok.concept.startswith(("N:", "J:"))


def _modifier_first(tok: matcher._Tok) -> bool:
    """A size or a colour word with 色 (红色, 大): a modifier even right
    before a new name (红色榴莲 is red + 榴莲, as with 的)."""
    return tok.concept in _SIZE_FIRST or (
        tok.concept.startswith("J:") and tok.heard.endswith("色")
    )


def _verbs_in_names(
    tokens: list[matcher._Tok], spans: list[tuple[int, int]]
) -> tuple[set[int], list[str]]:
    """Indexes of one-character verbs that are part of a name, before a lone
    noun ending (夹子, 插头), and the pieces that cannot be told apart: an
    unknown piece + 夹 + another verb is a name (文件夹放到) or a verb (榴莲夹
    放到). Other verb pairs stay verbs (叠放, 搬运); "拿金桔放到" keeps 拿."""
    found: set[int] = set()
    unclear: list[str] = []
    for i, tok in enumerate(tokens):
        if not tok.concept.startswith("A:") or len(tok.heard) != 1:
            continue
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        glued_next = nxt is not None and spans[i + 1][0] == spans[i][1]
        glued_prev = i > 0 and spans[i - 1][1] == spans[i][0]
        before_ending = glued_next and nxt.concept == "U" and nxt.heard in _NOUN_ENDINGS
        if before_ending:
            found.add(i)
        elif (
            tok.heard == "夹"
            and glued_prev
            and tokens[i - 1].concept == "U"
            and glued_next
            and nxt.concept.startswith("A:")
        ):
            unclear.append(tokens[i - 1].heard + tok.heard)
    return found, unclear


def _glue(
    tokens: list[matcher._Tok], spans: list[tuple[int, int]]
) -> tuple[list[matcher._Tok], list[str]]:
    """``tokens`` (one run's, with their character ``spans``) with every
    adjacent span of thing parts (and verbs inside a name, see
    ``_verbs_in_names``) that holds an unknown one joined into one unknown
    token, a leading size or 色 colour word left a modifier; and the pieces
    that cannot be told apart."""
    in_names, unclear = _verbs_in_names(tokens, spans)
    out: list[matcher._Tok] = []
    group: list[matcher._Tok] = []
    end = -1

    def close() -> None:
        while len(group) > 1 and _modifier_first(group[0]):
            out.append(group.pop(0))
        if len(group) > 1 and any(t.concept == "U" for t in group):
            said = "".join(t.heard for t in group)
            out.append(matcher._Tok("U", "unknown", said, said))
        else:
            out.extend(group)
        group.clear()

    for i, (tok, (start, stop)) in enumerate(zip(tokens, spans, strict=True)):
        part = _thing_part(tok) or i in in_names
        if part and group and start == end:
            group.append(tok)
        else:
            close()
            if part:
                group.append(tok)
            else:
                out.append(tok)
        end = stop
    close()
    return out, unclear


def _read(
    words: str, opaque: Sequence[str] = ()
) -> tuple[list[matcher._Tok], set[str], list[str]]:
    """Tokens (veto words left out; "P" marks a place word), the concepts
    heard, and the words no token holds. Each phrase of ``opaque`` (a
    translated name, as it stands in a generated sentence) is one unknown
    token, whatever lexicon words it holds ("pencil sharpener")."""
    reader = _SlotReader(repair=True)
    spans = [m.span() for m in matcher._TOKEN.finditer(words)]
    pieces = [words[start:end] for start, end in spans]
    names = sorted({tuple(name.split(" ")) for name in opaque}, key=len, reverse=True)
    at = 0
    while at < len(pieces):
        piece = pieces[at]
        name = next((n for n in names if tuple(pieces[at : at + len(n)]) == n), None)
        if name:
            said = " ".join(name)
            reader.tokens.append(matcher._Tok("U", "unknown", said, said))
            at += len(name)
        elif piece in _PLACES:
            reader.tokens.append(matcher._Tok("P", "exact", piece, piece))
            at += 1
        elif matcher._CJK.fullmatch(piece):
            reader.chinese(piece, spans[at][0])
            at += 1
        elif piece[0].isdigit():
            reader.miss(piece, 1, *spans[at])
            at += 1
        else:
            at = reader.english(pieces, at, spans)
    concepts = {t.concept for t in reader.tokens}
    kept = [t for t in reader.tokens if t.concept not in matcher._VETO]
    return kept, concepts, reader.dropped


def _destination_first(tokens: Sequence[matcher._Tok]) -> bool:
    """A step names its destination (往/向/朝, ``D``) before its first thing:
    the frame's order would swap the two."""
    seen_thing = False
    for tok in tokens:
        if tok.concept == "T":
            seen_thing = False
        elif tok.concept == "U" or tok.concept.startswith("N:"):
            seen_thing = True
        elif tok.concept == "D" and not seen_thing:
            return True
    return False


def _steps(tokens: Sequence[matcher._Tok]) -> list[_Step]:
    groups: list[list[matcher._Tok]] = [[]]
    for tok in tokens:
        if tok.concept == "T":
            if groups[-1]:
                groups.append([])
        else:
            groups[-1].append(tok)
    steps = []
    for group in groups:
        if not group:
            continue
        acts: list[str] = []
        relations: set[str] = set()
        things: list[_Thing] = []
        pending: set[str] = set()
        placed = False
        last = ""
        for tok in group:
            kind = tok.concept[0]
            if (
                tok.concept == "U"
                and last == "U"
                and not pending
                and matcher._ENGLISH_WORD.fullmatch(tok.heard)
                and matcher._ENGLISH_WORD.fullmatch(things[-1].said.split(" ")[-1])
            ):
                # English words next to each other name one thing: "dragon fruit".
                # Chinese pieces are never joined: 左边，旁边 is two places.
                joined = things[-1]
                things[-1] = _Thing(
                    joined.modifiers,
                    None,
                    f"{joined.said} {tok.heard}",
                    placed=joined.placed,
                )
            elif tok.concept == "U":
                things.append(
                    _Thing(frozenset(pending), None, tok.heard, placed=placed)
                )
                pending, placed = set(), False
            elif tok.concept == "P":
                placed = True
            elif kind == "A":
                acts.append(tok.concept)
                # A Chinese verb carries its place: 放到, 放进, 叠在.
                placed = placed or bool(matcher._CJK.fullmatch(tok.heard))
            elif kind == "R":
                relations.add(tok.concept)
            elif kind == "J":
                pending.add(tok.concept)
            elif kind == "N":
                things.append(
                    _Thing(
                        frozenset(pending),
                        tok.concept,
                        tok.heard,
                        repaired=tok.repaired,
                        placed=placed,
                    )
                )
                pending, placed = set(), False
            # A place word between two unknown words keeps them apart:
            # "put durian into rambutan" names two things.
            last = tok.concept
        if pending and things:
            end = things[-1]
            things[-1] = _Thing(
                end.modifiers | frozenset(pending),
                end.noun,
                end.said,
                end.repaired,
                end.placed,
            )
        steps.append(_Step(tuple(acts), tuple(things), frozenset(relations)))
    return steps


def _phrase(thing: _Thing, noun: str) -> str:
    order = [m for m in _SIZE_FIRST if m in thing.modifiers]
    order += sorted(m for m in thing.modifiers if m not in _SIZE_FIRST)
    return " ".join([_ENGLISH_FORM[m] for m in order] + [noun])


def _empty(status: Status, untranslated: Sequence[str] = ()) -> Generated:
    return {
        "status": status,
        "prompt": None,
        "frames": [],
        "episodes": 0,
        "slots": [],
        "untranslated": list(untranslated),
        "dataset_original": None,
        "repairs": [],
    }


# Words that say where or how, never what: not an object name.
_NOT_NAMES: Final = frozenset(
    """left right up down back out forward forwards backward backwards away
    here there over under front behind side top bottom middle center centre
    now again later quick slow gently carefully please thing stuff
    upward upwards downward downwards sideways leftward leftwards rightward
    rightwards across along through toward towards aside onward onwards
    elsewhere somewhere anywhere""".split()  # noqa: SIM905
)

# Chinese words that say where, never what (左边 is "the left", not an object):
# heard where a name should be, they make the request unclear before any
# translation is asked for (a translator would answer "left", and "left"
# passes a back-translation check).
_ZH_PLACE_WORDS: Final = frozenset(
    """左边 右边 左侧 右侧 左面 右面 上面 下面 上边 下边 上方 下方 里面 里边
    外面 外边 旁边 前面 后面 前边 后边 前方 后方 中间 中央 这里 那里 这边 那边
    这儿 那儿 左 右 上 下 里 外 前 后 旁 附近 角落 对面 侧面 底下 边上
    边 儿 头 侧 方 面 央 底 对""".split()  # noqa: SIM905
)
# The single characters on the last line are what is left of a place word once
# the matcher has dropped 这/那/上/里/中 as fillers (那边 -> 边, 这儿 -> 儿,
# 这头 -> 头, 下方 -> 方): heard alone, they are a place, never an object.


def _said_name(said: str) -> bool:
    """An object name said in English: one to three plain words of letters,
    none of them a direction or a manner (the words that ended up as "pick
    apple on left"); Chinese never passes here, it needs a translation."""
    words = said.split(" ")
    return (
        bool(_NAME.fullmatch(said))
        and len(words) <= 3
        and not any(w in _NOT_NAMES or w.endswith("ly") for w in words)
    )


def unknown_names(transcript: str) -> list[str]:
    """The Chinese object names outside the lexicon (what a translator gets)."""
    if not isinstance(transcript, str):
        return []
    tokens, _, _ = _read(matcher._clean(transcript).words)
    return sorted(
        {
            t.heard
            for t in tokens
            if t.concept == "U"
            and matcher._CJK.fullmatch(t.heard)
            and t.heard not in _ZH_PLACE_WORDS
        }
    )


def generate(
    transcript: str,
    frames: Frames,
    *,
    family: str,
    translate: Callable[[str], str | None] | None = None,
) -> Generated:
    """One sentence in the datasets' most common phrasing, or why there is none.

    ``translate`` turns a Chinese object name outside the lexicon into English
    (``None`` when it cannot); without it such a name leaves the sentence out
    with status ``untranslated``. Never raises on any string."""
    if not isinstance(transcript, str):
        return _empty("no_task")
    if family != "all":
        return _empty("restricted")
    text = matcher._clean(transcript)
    tokens, concepts, dropped = _read(text.words)
    if text.unsafe or {"STOP", "NEG"} & concepts:
        return _empty("vetoed")
    if dropped:
        return _empty("unclear")
    if "B:ORDER" in concepts:
        # "then before that put ...": a word that may reverse two steps. The
        # frames are joined in the spoken order, so no sentence is written.
        return _empty("no_task")
    if any(t.concept == "C" for t in tokens):
        # 红色和蓝色的积木, 苹果和香蕉: a frame holds one thing per slot.
        return _empty("unsupported")
    if _destination_first(tokens) or any(t.concept == "W" for t in tokens):
        # 往碗里放苹果: the frame would put the bowl first ("pick bowl on
        # apple"); 往左放: a direction is not a place.
        return _empty("no_task")
    steps = _steps(tokens)
    if not steps:
        return _empty("no_task")
    rendered: list[str] = []
    used: list[Frame] = []
    actions: list[str] = []
    slots: list[Slot] = []
    untranslated: list[str] = []
    action: str | None = None
    for step in steps:
        if step.relations:
            return _empty("unsupported")
        # "pick up the cup and pour it": the specific action is the task; two
        # specific ones in one step are more than a frame can say.
        specific = sorted({a for a in step.acts if a != "A:MOVE"})
        if len(specific) > 1:
            return _empty("unsupported")
        action = specific[0] if specific else (step.acts[0] if step.acts else action)
        if action is None or len(step.things) != 2:
            return _empty("no_task")
        destination = step.things[1]
        if destination.noun is None and not destination.placed:
            return _empty("no_task")  # "move the apple left": no place was said
        frame = frames.by_action.get(action)
        if frame is None:
            return _empty("no_frame")
        actions.append(action)
        nouns = []
        for thing in step.things:
            if thing.noun is not None:
                english = _ENGLISH_FORM[thing.noun]
                source = "repair" if thing.repaired else "lexicon"
            elif thing.said in _ZH_PLACE_WORDS:
                return _empty("unclear")  # "放到左边": a place, not an object
            elif matcher._CJK.fullmatch(thing.said):
                english = translate(thing.said) if translate else None
                english = _english_name(english)
                source = "translation"
                if english is None:
                    untranslated.append(thing.said)
                    continue
            elif _said_name(thing.said):
                english, source = thing.said, "english"
            else:
                return _empty("unclear")
            slots.append({"said": thing.said, "english": english, "source": source})
            nouns.append(_phrase(thing, english))
        if len(nouns) != 2:
            continue
        a = f"the {nouns[0]}" if frame.the_a else nouns[0]
        b = f"the {nouns[1]}" if frame.the_b else nouns[1]
        place = _place(frames, frame, step.things[1].noun)
        rendered.append(f"{frame.verb} {a} {place} {b}")
        used.append(Frame(**{**frame.__dict__, "place": place}))
    if untranslated:
        return _empty("untranslated", sorted(set(untranslated)))
    prompt = " then ".join(rendered)
    # A translated name as the reader sees it in the sentence ("ping-pong").
    translated = [
        matcher._clean(slot["english"]).words
        for slot in slots
        if slot["source"] == "translation"
    ]
    if not _reads_back(prompt, steps, actions, translated):
        return _empty("no_task")
    # The matcher's signature ignores a word outside the lexicon, so with one
    # in a slot a "same meaning" sentence may name another object ("pencil
    # sharpener" would match "pick pen ...").
    outside = any(slot["source"] in ("translation", "english") for slot in slots)
    original = None if outside else _dataset_original(prompt, frames)
    return {
        "status": "ok",
        "prompt": prompt,
        "frames": [f.pattern() for f in used],
        "episodes": min(f.episodes for f in used),
        "slots": slots,
        "untranslated": [],
        "dataset_original": original,
        "repairs": [{"heard": t.heard, "as": t.spelled} for t in tokens if t.repaired],
    }


def _place(frames: Frames, frame: Frame, destination: str | None) -> str:
    """The preposition before B: what the datasets use for this action and
    destination; for a move, what they use for the destination with any
    action ("into" a bowl, "on" a plate); else the action's own."""
    if destination:
        found = frames.place_for.get(f"{frame.action} {destination}")
        if found:
            return found
        if frame.action == "A:MOVE" and destination in frames.place_for:
            return frames.place_for[destination]
    return frame.place


# Words that join or place things, never part of one object's name.
_NOT_IN_NAME: Final = frozenset(
    [
        "and",
        "or",
        "with",
        "plus",
        "beside",
        "besides",
        "next",
        "near",
        "between",
        "then",
        "outside",
        "outer",
        "inner",
        "above",
        "below",
        "around",
        "edge",
        "rim",
    ]
) | frozenset(_PLACES)

# A translated name: one to three words of letters (a hyphen inside a word),
# with at most a final full stop, which translators add.
_NAME: Final = re.compile(r"[a-z]+(?:-[a-z]+)*(?: [a-z]+(?:-[a-z]+)*){0,2}")


def _english_name(value: str | None) -> str | None:
    """A translated object name, or None when it is not one to three plain
    English words (a sentence or a stray mark is never put in a slot)."""
    if not isinstance(value, str):
        return None
    text = re.sub(r"\s+", " ", value.strip().lower()).removesuffix(".")
    if len(text.split(" ")) > 3:
        return None
    words = [w for w in text.split(" ") if w not in _ARTICLES]
    name = " ".join(words)
    if not _NAME.fullmatch(name) or any(
        w in _NOT_IN_NAME or w in _NOT_NAMES for w in words
    ):
        return None  # "left", "the left side": a place or manner, not a name
    concepts = {
        matcher._lookup_english(w)[0] for w in words if matcher._lookup_english(w)
    }
    if concepts & matcher._VETO or any(
        c.startswith(("A:", "T", "R:")) for c in concepts
    ):
        return None
    parsed = matcher._parse(name, repair=False)
    if (
        parsed.stop
        or parsed.neg
        or any(
            t.concept == "T" or t.concept.startswith(("A:", "R:"))
            for t in parsed.tokens
        )
    ):
        return None  # a phrase: "hold on", "followed by", "pick up"
    return name


def _reads_back(
    prompt: str,
    steps: Sequence[_Step],
    actions: Sequence[str],
    translated: Sequence[str] = (),
) -> bool:
    """The reader must find the heard steps in the sentence: the same specific
    action (a move is the generic one), the same objects with the same
    modifiers, in order, and nothing it could not read. A ``translated`` name
    is read as the one unknown name it was heard as."""
    text = matcher._clean(prompt)
    if not prompt or text.unsafe:
        return False
    tokens, concepts, dropped = _read(text.words, translated)
    if {"STOP", "NEG"} & concepts or dropped:
        return False
    again = _steps(tokens)
    if len(again) != len(steps) or len(actions) != len(steps):
        return False
    for heard, written, action in zip(steps, again, actions, strict=True):
        if set(written.acts) - {"A:MOVE"} != {action} - {"A:MOVE"}:
            return False
        if len(heard.things) != len(written.things):
            return False
        for h, w in zip(heard.things, written.things, strict=True):
            if h.modifiers != w.modifiers or (h.noun is not None and h.noun != w.noun):
                return False
    return True


def _dataset_original(prompt: str, frames: Frames) -> str | None:
    """A dataset instruction that means the same steps, if there is one (the
    policy may know it better than the generated wording)."""
    want = matcher._signature(prompt)
    if any(not clause.things for clause in want):
        return None
    found = [
        (episodes, sentence)
        for sentence, episodes in frames.sentences.items()
        if sentence.lower() != prompt and matcher._signature(sentence) == want
    ]
    if not found:
        return None
    return min(found, key=lambda item: (-item[0], item[1]))[1]


def counts_from(rows: Iterable[tuple[str, int]]) -> dict[str, int]:
    """Sum episodes per instruction (several datasets may share one)."""
    total: Counter[str] = Counter()
    for text, episodes in rows:
        if isinstance(text, str) and isinstance(episodes, int) and episodes > 0:
            total[text] += episodes
    return dict(total)

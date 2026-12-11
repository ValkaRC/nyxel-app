"""The answer to the ask: yes, no, unclear, or nothing at all.

The ask is the guard, so the answer is read the way everything else in this app is read:
a closed vocabulary, the same Arabic folding the rest of the code uses
(`match.normalize_label`), and no guessing. A word outside the two sets is not a yes, an
answer that mixes them is not an answer, and an answer longer than a word or two is
somebody talking, not answering.
"""

from __future__ import annotations

import re

from .match import label_similarity, normalize_label

# after normalize_label: hamza forms folded to alef, taa marbuta to haa, diacritics gone
YES = frozenset({"ايوه", "ايوا", "اه", "نعم", "تمام", "ماشي"})
NO = frozenset({"لا", "بلاش", "وقف", "الغاء", "خلاص"})

# more words than this is a sentence, and a sentence is not a yes
MAX_ANSWER_WORDS = 3

# Every kind needs the echo. A bare word is never a yes, because the recogniser hears
# single words badly (a standalone «لا» comes back as «أه», which reads as a yes) and
# because a phrase is what it decodes well: «أيوة اقفل» lands, «أيوة» does not.
IRREVERSIBLE = frozenset({"send_message", "call", "close", "lock", "system", "write",
                          "delete"})

# a name heard slightly differently still confirms: the same tolerance the app matches
# screen labels with
TARGET_SIMILARITY = 0.75

_LEAD = ("ال", "ل")

_WORD = re.compile(r"[^\w\u0621-\u064A]+")


def words_of(transcript: str) -> list[str]:
    """The answer's words, folded the way the app folds Arabic everywhere."""
    folded = normalize_label(transcript or "")
    return [w for w in _WORD.split(folded) if w]


def target_heard(transcript: str, target: str) -> bool:
    """Is the target in what he said, allowing for a joined ل and a mangled name."""
    want = normalize_label(target or "")
    if not want:
        return False
    said = words_of(transcript)
    if not said:
        return False
    if want in " ".join(said):
        return True
    for w in said:
        bare = w
        for lead in _LEAD:
            if bare.startswith(lead) and len(bare) > len(lead) + 1:
                bare = bare[len(lead):]
                break
        if bare == want or label_similarity(bare, want) >= TARGET_SIMILARITY:
            return True
    return False


def read_answer(transcript: str, target: str = "", kind: str = "",
                model_yes: bool | None = None) -> str:
    """One utterance, read as one of: yes, no, unclear, silence.

    Nothing here guesses. Every word has to be on one side, the whole utterance has to be
    short, and a mix of the two sides is a question again, not a decision.
    """
    words = words_of(transcript)
    if not words:
        return "silence"
    echo = kind in IRREVERSIBLE
    if len(words) > (MAX_ANSWER_WORDS + 3 if echo else MAX_ANSWER_WORDS):
        return "unclear"
    yes = [w for w in words if w in YES]
    no = [w for w in words if w in NO]
    if yes and no:
        return "unclear"
    if yes:
        # a bare yes never confirms anything: it has to carry the word it confirms, so a
        # misheard no cannot become a yes and a stray word from the room cannot either
        return "yes" if target_heard(transcript, target) else "unclear"
    if no:
        # a no with company is still a no: refusing never acts, so it is never a guess
        return "no"
    # No closed word was heard. The small model may supply the yes token, but only when
    # the echo rule has already found the word the answer is acting on: the model never
    # supplies the target, never overrides a no, and never decides on its own.
    if model_yes and target_heard(transcript, target):
        return "yes"
    return "unclear"


def sentence_for(verdict: str) -> str:
    """What the window says after an answer, in his language."""
    if verdict == "yes":
        return "تمام، هعملها."
    if verdict == "no":
        return "خلاص، مش هعملها."
    if verdict == "silence":
        return "مسمعتش رد، فمعملتش حاجة."
    return "مش فاهم. أيوة ولا لأ؟"


def _option_words(option: str) -> list[str]:
    """The words that can identify one option, folded like everything else."""
    return [w for w in words_of(option) if len(w) > 1]


def _hits(transcript_words: list[str], option: str, shared=()) -> int:
    """How many of the option's own words he said. Words both options hold say nothing.

    «اقفل المفكرة» against «افتح المفكرة» shares the program and differs in the verb, so
    only the verb can tell the two apart. Counting the shared word would make every full
    sentence look ambiguous, which is the opposite of what it is.
    """
    hits = 0
    for want in _option_words(option):
        if want in shared:
            continue
        for said in transcript_words:
            if said == want or label_similarity(said, want) >= TARGET_SIMILARITY:
                hits += 1
                break
    return hits


def read_choice(transcript: str, options) -> object:
    """Which of two options he picked: the index, "unclear", or "silence".

    The question the app asks when the verb was not in the audio ("open it, or close
    it?") is the question his closes actually land on, so it gets the same treatment as
    the yes/no answer: a closed set of words, no guessing, and doubt asks again. It picks
    only when the words point at exactly one option and at nothing in the other.
    """
    words = words_of(transcript)
    if not words:
        return "silence"
    if len(words) > MAX_ANSWER_WORDS + 3:
        return "unclear"
    own = [_option_words(o) for o in options]
    shared = set()
    if len(own) == 2:
        shared = {w for w in own[0] if w in own[1]}
    # the whole phrase, verb and program, and not one word of the other option. A bare
    # verb is not a choice: on this checkpoint «اقفل» is heard as «افتح», and an answer
    # taken at face value would open the thing he meant to close, with nothing downstream
    # to catch it.
    whole = [_hits(words, o) == len(_option_words(o)) for o in options]
    scores = [_hits(words, o, shared) for o in options]
    winners = [i for i in range(len(options)) if whole[i] and scores[i] > 0]
    if len(winners) != 1:
        return "unclear"
    pick = winners[0]
    for i in range(len(options)):
        if i != pick and scores[i] > 0:
            return "unclear"
    return pick

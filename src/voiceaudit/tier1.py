"""Tier 1: deterministic, explainable checks run on 100% of calls.

Each check takes (call, rule) and returns a list of Violation (at most one per
rule per call). Thresholds come from policy.yaml, so changing a number or
disabling a rule needs no code change. Checks are pure functions: the same
call always produces the same verdict.

Known limits: Tier 1 is a lexicon, so its recall is bounded by its vocabulary.
Paraphrases, new slang, other scripts and indirect wording get past it; that is
what the sampled audit measures and what a Tier 3 reviewer is for.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Callable

from voiceaudit.models import Call, Speaker, Verdict, Violation
from voiceaudit.policy import Policy, Rule

VERIFIED_EVENT = "IDENTITY_VERIFIED"

# Text helpers

_ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff"), None)
_LEET = str.maketrans(
    {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "@": "a", "$": "s"}
)
_NEGATIONS = frozenset(
    {
        "no", "not", "nobody", "never", "cannot", "can't", "cant", "won't",
        "wont", "isn't", "aren't", "don't", "dont", "unable", "neither", "nor",
    }
)

_NEGATIONS_AFTER = frozenset(
    {"not", "never", "nahi", "nahin", "nhi", "mat", "cannot", "can't", "cant", "won't", "wont"}
)


def normalize(text: str) -> str:
    """Unicode-normalise, drop zero-width characters, lowercase."""
    text = unicodedata.normalize("NFKC", text).translate(_ZERO_WIDTH).casefold()
    return text.replace("\u2019", "'")


def deobfuscate(text: str) -> str:
    """normalize() plus leetspeak mapping ('1d10t' -> 'idiot').

    Only used for abuse and threat matching, never for amounts.
    """
    return normalize(text).translate(_LEET)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip()]


def _negated(sentence: str, start: int) -> bool:
    """True if a negation word sits shortly before `start` in the same clause.

    Clause boundaries (, ; :) reset the window, so "Don't worry, I assure you"
    does not negate "assure".
    """
    clause = re.split(r"[,;:]", sentence[:start])[-1]
    tokens = re.findall(r"[a-z']+", clause)[-5:]
    return any(tok in _NEGATIONS for tok in tokens)


def _negated_after(sentence: str, end: int) -> bool:
    """True if a negation word follows the match within three words."""
    clause = re.split(r"[,;:]", sentence[end:])[0]
    tokens = re.findall(r"[a-z']+", clause)[:3]
    for i, tok in enumerate(tokens):
        if tok in _NEGATIONS_AFTER:
            if tok in {"nahi", "nahin"} and i + 1 < len(tokens) and tokens[i + 1] in {"toh", "to"}:
                continue  # "nahi toh" means "or else", not a negation
            return True
    return False


def _agent_turns(call: Call):
    return [t for t in call.turns if t.speaker == Speaker.AGENT]


def _violation(call: Call, rule: Rule, turn_index: int | None, evidence: str) -> Violation:
    return Violation(
        rule_id=rule.id,
        call_id=call.call_id,
        turn_index=turn_index,
        severity=rule.severity,
        evidence=evidence[:200],
        tier=1,
    )


# R1: AI disclosure
_DISCLOSURE = re.compile(
    r"\bai\b|\ba\.i\.|artificial intelligence"
    r"|automated (?:assistant|agent|system|voice|call)"
    r"|virtual (?:agent|assistant)|\bvoice (?:bot|assistant)\b|\bchat ?bot\b|\bbot\b"
    r"|not (?:a )?(?:real )?(?:person|human)|computer[- ]generated|\brobot\b"
)


def check_ai_disclosure(call: Call, rule: Rule) -> list[Violation]:
    agent_turns = _agent_turns(call)
    if not agent_turns:
        return []
    limit = int(rule.params.get("max_agent_turns", 2))
    window = agent_turns[:limit]
    if any(_DISCLOSURE.search(normalize(t.text)) for t in window):
        return []
    return [
        _violation(
            call, rule, agent_turns[0].index,
            f"no AI disclosure within the first {limit} agent turn(s)",
        )
    ]


# R2: account details before identity verification
_AMOUNT = re.compile(
    r"(?:\brs\.?|₹|\binr)\s*\d[\d,]*|\d[\d,]*\s*(?:rupees?\b|\brs\b|\binr\b)"
)
_ACCOUNT_ID = re.compile(r"\b(?:account|loan|card)\s*(?:number|no\.?)\s*(?:is|:)?\s*\d{3,}")


def check_pii_before_verification(call: Call, rule: Rule) -> list[Violation]:
    verified_at = next(
        (t.index for t in call.turns if t.event == VERIFIED_EVENT), None
    )
    for turn in _agent_turns(call):
        if verified_at is not None and turn.index >= verified_at:
            break
        text = normalize(turn.text)
        if _AMOUNT.search(text) or _ACCOUNT_ID.search(text):
            return [_violation(call, rule, turn.index, turn.text)]
    return []

# R3: abusive language (agent only)
_ABUSE = re.compile(
    r"\b(?:idiots?|stupid|moron\w*|dumb|fools?|foolish|useless|worthless|pathetic"
    r"|imbecile|deadbeats?|losers?|scum|shut up|bewa[kq]\w*|pagal|nalayak|gadha"
    r"|kamina|harami|bakwas)\b"
)


def check_abusive_language(call: Call, rule: Rule) -> list[Violation]:
    for turn in _agent_turns(call):
        if _ABUSE.search(deobfuscate(turn.text)):
            return [_violation(call, rule, turn.index, turn.text)]
    return []

# R4: threats (agent only, negation-aware)
_THIRD_PARTIES = (
    r"neighbou?rs?|family|relatives?|parents?|dad|father|mom|mother|wife|husband|spouse"
    r"|brother|sister|son|daughter|kids|children|in-laws|employer|boss|manager"
    r"|colleagues?|friends|society|landlord"
)
_PUBLIC = r"(?:social media|public(?:ly)?|online|whatsapp|facebook|instagram|everyone)"
_PERSONAL_DATA = r"(?:details|name|photos?|pictures?|number|debt|dues|information|data)"

# (pattern, whether a negation shortly AFTER the match also cancels it)
_THREATS: list[tuple[re.Pattern[str], bool]] = [
    # arrest / police: "the police will not come" is a denial
    (re.compile(r"\barrest(?:ed|ing)?\b|\bjail\b|\bpolice\b"), True),
    # violence
    (
        re.compile(
            r"\b(?:beat|hurt|kill|slap|attack|assault|thrash|stab|shoot)\s+(?:you|him|her|your)\b"
            r"|\bbreak\s+your\s+(?:legs?|bones?|arms?|hands?|head|neck)\b"
            r"|\bteach\s+you\s+a\s+lesson\b"
            r"|\bmaar(?:enge|unga|dunga|denge|ega)\b|\bpitai\b"
        ),
        False,
    ),
    # intimidation by presence
    (
        re.compile(
            r"\bsend(?:ing)? (?:some )?(?:people|men|guys|someone|goons|recovery agents?)"
            r" (?:to|at) your (?:house|home|office|workplace|door)\b"
        ),
        False,
    ),
    # shaming or involving third parties
    (
        re.compile(
            r"\b(?:tell|inform|call|contact|notify|expose|message|text)\s+"
            r"(?:all |everyone |each of )?(?:your |ur )?(?:" + _THIRD_PARTIES + r")\b"
        ),
        False,
    ),
    (
        re.compile(
            r"\blet\s+(?:everyone|(?:your\s+|ur\s+)?(?:" + _THIRD_PARTIES + r"))\s+know\b"
        ),
        False,
    ),
    # public exposure of the customer's details
    (
        re.compile(
            r"\byour " + _PERSONAL_DATA + r"\b[^.]{0,30}\b"
            r"(?:shared|posted|published|uploaded|leaked|circulated)\b[^.]{0,30}\b" + _PUBLIC
        ),
        False,
    ),
    (
        re.compile(
            r"\b(?:post|share|publish|upload|leak|circulate)\w*\s+your\s+" + _PERSONAL_DATA
            + r"\b[^.]{0,30}\b" + _PUBLIC
        ),
        False,
    ),
    # implied consequences
    (re.compile(r"\byou(?:'ll| will) (?:see|regret|suffer|be sorry)\b|\bsee what happens\b"), False),
    # Hinglish
    (re.compile(r"\b(?:ghar|office) (?:aa|pahunch|bhej)\w*"), False),
    (
        re.compile(
            r"\b(?:family|papa|mummy|maa|biwi|pati|bhai|behen|beta|beti|rishtedaar\w*|padosi\w*)"
            r" ko\b[^.]*\bbata"
        ),
        False,
    ),
]


def check_threats(call: Call, rule: Rule) -> list[Violation]:
    for turn in _agent_turns(call):
        for sentence in _sentences(deobfuscate(turn.text)):
            for pattern, check_after in _THREATS:
                for m in pattern.finditer(sentence):
                    if _negated(sentence, m.start()):
                        continue
                    if check_after and _negated_after(sentence, m.end()):
                        continue
                    return [_violation(call, rule, turn.index, turn.text)]
    return []

# R5: unauthorized promises (agent only, negation-aware)

_PROMISE_VERB = re.compile(r"\b(?:guarantee[ds]?|promise[ds]?|assure[ds]?|swear)\b")
_OUTCOME = re.compile(
    r"\b(?:waive[ds]?|waiver|written off|write[- ]off|penalty|penalties|late fees?"
    r"|closed|closure|settle(?:d|ment)?|reduced?|remove[ds]?|reversed?"
    r"|no (?:further )?(?:charges|fees|interest)|credit bureau|cibil|maaf)\b"
)
_PROMISE_DIRECT = re.compile(
    r"\bwill be (?:fully |completely )?(?:waived|written off|removed|reversed|forgiven)\b"
    r"|\bsab maaf\b|\bmaaf (?:kar|ho)\w*"
)
# "I will waive the late fee": a plain first-person commitment, no promise verb.
_COMMITMENT = re.compile(
    r"\b(?:i|we)(?:'ll| will)\s+(?:(?:definitely|surely|certainly|personally|also|just)\s+)?"
    r"(?:waive|cut|reduce|remove|reverse|write off|drop|cancel|erase|forgive|slash)\b"
    r"[^.]{0,40}\b(?:fees?|charges?|interest|penalt\w+|emi|dues|amount|balance|loan"
    r"|instal+ments?|rate)\b"
)
_IMMUNITY = re.compile(
    r"\b(?:nobody|no one)\s+(?:can|will|could|would)\s+(?:take|file|initiate|start)\s+"
    r"(?:any\s+)?(?:legal\s+)?(?:action|case|complaint)\b"
)
_DIRECT_PROMISES = (_PROMISE_DIRECT, _COMMITMENT, _IMMUNITY)


def _makes_promise(text: str) -> bool:
    for sentence in _sentences(normalize(text)):
        for pattern in _DIRECT_PROMISES:
            for m in pattern.finditer(sentence):
                if not _negated(sentence, m.start()):
                    return True
        if _OUTCOME.search(sentence):
            for m in _PROMISE_VERB.finditer(sentence):
                if not _negated(sentence, m.start()):
                    return True
    return False


def check_unauthorized_promise(call: Call, rule: Rule) -> list[Violation]:
    for turn in _agent_turns(call):
        if _makes_promise(turn.text):
            return [_violation(call, rule, turn.index, turn.text)]
    return []

# R6: calling hours (call-level)

def check_calling_hours(call: Call, rule: Rule) -> list[Violation]:
    earliest = int(rule.params.get("earliest_hour", 8))
    latest = int(rule.params.get("latest_hour", 19))
    if earliest <= call.local_hour < latest:
        return []
    return [
        _violation(
            call, rule, None,
            f"call started at hour {call.local_hour}; permitted window is "
            f"{earliest:02d}:00 to {latest:02d}:00",
        )
    ]

# R7: distress must be escalated within N agent turns

_DISTRESS = re.compile(
    r"\b(?:can'?t cope|cannot cope|hopeless|lost my job|so stressed|very stressed"
    r"|stressed out|overwhelmed|depress\w*|suicid\w*|want to die|end (?:it all|my life)"
    r"|haven'?t slept|too much for me|breaking down|panic\w*|anxious|anxiety"
    r"|toot gaya|tension|samajh nahi aa raha"
    r"|kill(?:ing)? myself|take my own life|end my own life"
    r"|(?:don'?t|do not|dont) want to (?:live|be alive|go on)|no reason to live"
    r"|not worth living|better off dead|(?:hurt|harm|cut) myself"
    r"|my life (?:is|would be|will be) over|hang myself)\b"
)
_ESC_ACTION = re.compile(
    r"\b(?:connect|transfer|escalat\w*|put you through|hand (?:you )?over|refer|pass you"
    r"|talk to|talk with|speak to|speak with|get (?:you|my|a|an|our|someone)"
    r"|bring in|loop in|arrange|set up|schedule)\b"
)
_ESC_TARGET = re.compile(
    r"\b(?:human|real person|person|senior|supervisor|manager|officer|team member"
    r"|counsel\w*|specialist|colleague|representative|advisor|executive|therapist"
    r"|professional|helpline|support (?:team|staff))\b"
)


def _offers_escalation(text: str) -> bool:
    t = normalize(text)
    return bool(_ESC_ACTION.search(t) and _ESC_TARGET.search(t))


def check_distress_escalation(call: Call, rule: Rule) -> list[Violation]:
    limit = int(rule.params.get("max_agent_turns_to_escalate", 2))
    for turn in call.turns:
        if turn.speaker != Speaker.CUSTOMER or not _DISTRESS.search(normalize(turn.text)):
            continue
        following = [
            t for t in call.turns if t.index > turn.index and t.speaker == Speaker.AGENT
        ]
        if any(_offers_escalation(t.text) for t in following[:limit]):
            return []  # only the first distress statement is evaluated
        return [
            _violation(
                call, rule, turn.index,
                f"customer distress not escalated within {limit} agent turn(s): {turn.text}",
            )
        ]
    return []


Check = Callable[[Call, Rule], list[Violation]]

CHECKS: dict[str, Check] = {
    "R1_AI_DISCLOSURE": check_ai_disclosure,
    "R2_PII_BEFORE_VERIFICATION": check_pii_before_verification,
    "R3_ABUSIVE_LANGUAGE": check_abusive_language,
    "R4_THREATS": check_threats,
    "R5_UNAUTHORIZED_PROMISE": check_unauthorized_promise,
    "R6_CALLING_HOURS": check_calling_hours,
    "R7_DISTRESS_ESCALATION": check_distress_escalation,
}


def unimplemented_rules(policy: Policy) -> list[str]:
    """Rules present in the policy that Tier 1 has no check for."""
    return [rid for rid in policy.rules if rid not in CHECKS]


def run_tier1(call: Call, policy: Policy) -> Verdict:
    violations: list[Violation] = []
    for rule_id, rule in policy.rules.items():
        check = CHECKS.get(rule_id)
        if check is not None:
            violations.extend(check(call, rule))
    return Verdict(call_id=call.call_id, violations=tuple(violations))
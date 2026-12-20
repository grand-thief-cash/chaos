"""Classify review leads in public exhibits without copying their text."""
import hashlib
import re
from bs4 import BeautifulSoup

VERSION = "sec-leads-v1"
TOPICS = {
    "GUIDANCE": r"guidance|outlook|forecast",
    "ORDERS": r"orders?|backlog|bookings|demand",
    "MARGIN": r"(?:gross|operating|profit) margins?",
    "CAPEX": r"capital expenditures?|capex",
    "FINANCING": r"financing|refinancing|access to credit|access to capital",
    "REVENUE": r"revenues?|net sales",
}
PATTERNS = {k: re.compile(r"\b(?:"+p+r")\b", re.I) for k, p in TOPICS.items()}


def classify(sentence):
    s = sentence.lower()
    if re.search(r"\b(no|not|never|without|cannot|neither|unlikely)\b|n't\b", s):
        return "NEGATED"
    if re.search(r"\b(if|may|might|could|unless|would|subject to|assuming|potentially)\b", s):
        return "CONDITIONAL"
    if re.search(r"\b(withdraw\w*|withdrew|suspend\w*|rescind\w*)\b", s):
        return "WITHDRAWAL"
    if re.search(r"\b(expect\w*|projected|will|anticipat\w*)\b", s):
        return "OUTLOOK"
    if re.search(r"\b(delay\w*|defer\w*|postpon\w*)\b", s):
        return "DELAY"
    up = re.search(r"\b(grew|growth|increas\w*|higher|improv\w*|rais\w*|expanded|up)\b", s)
    down = re.search(r"\b(fell|declin\w*|lower\w*|decreas\w*|weak\w*|down|contracted)\b", s)
    if up and down:
        return "MIXED"
    return "UP" if up else "DOWN" if down else "MENTION"


def signals(body):
    soup = BeautifulSoup(body, "html.parser")
    for node in soup.select("script,style,noscript,template,[hidden],[aria-hidden=true]"):
        node.decompose()
    result, seen = [], set()
    for i, node in enumerate(soup.select("p,li,div"), 1):
        if node.find(["p", "li", "div"]) or node.find_parent("table"):
            continue
        paragraph = " ".join(node.stripped_strings)
        for j, sentence in enumerate(re.split(r"(?<=[.!?])\s+", paragraph), 1):
            if not 18 <= len(sentence) <= 550 or re.search(
                    r"forward.looking statements?|safe harbor|ignore (?:all |previous )?instructions", sentence, re.I):
                continue
            topics = [key for key, pattern in PATTERNS.items() if pattern.search(sentence)]
            if not topics:
                continue
            cue = classify(sentence)
            if len(topics) > 1:
                cue = "MIXED"
            elif topics == ["FINANCING"] and cue in ("MENTION", "DOWN", "DELAY"):
                if re.search(r"\b(difficult(?:y|ies)?|unavailable|unable|restricted|constrained|delayed)\b", sentence, re.I):
                    cue = "DIFFICULTY"
            for topic in topics:
                key = (topic, cue)
                if key in seen:
                    continue
                seen.add(key)
                result.append(dict(topic=key[0], cue=cue, locator=f"block {i}, sentence {j}",
                                   evidence=hashlib.sha256(sentence.encode()).hexdigest()))
    return result


def shortlist(result):
    # Keep the existing research prompt vocabulary and budget independent of coverage.
    result = [v for v in result if v["topic"] != "FINANCING"]
    priority = ("WITHDRAWAL", "DELAY", "NEGATED", "CONDITIONAL", "MIXED", "DOWN", "UP", "OUTLOOK", "MENTION")
    return sorted(result, key=lambda v: priority.index(v["cue"]))[:8]


def extract(body):
    return shortlist(signals(body))

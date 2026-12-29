# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Pure text-matching helpers for invoice intake (docs/22).

No Frappe imports here, so the matching rules can be unit-tested without a
site. The rules are deliberately conservative:

* a store number is ``Solrise <n>`` (the Customer name);
* a vendor/provider name may be shortened by a ``dba`` tail or a legal suffix;
* an account number is compared as alphanumerics only;
* an address must carry the street number before it scores at all.
"""

import re
import unicodedata

#: Tokens that do not change a party's identity. Removed from a name variant
#: unless they sit inside a phrase we are matching as printed.
LEGAL_SUFFIXES = {
    "inc",
    "incorporated",
    "llc",
    "ltd",
    "limited",
    "corp",
    "corporation",
    "co",
    "company",
    "plc",
    "lp",
    "llp",
    "pc",
    "pa",
}

#: Tokens dropped for the most aggressive name variant.
STOP_WORDS = {"the", "of", "and", "a", "an", "dba", "aka", "fka"}

#: Common street abbreviations, expanded in both the address and the document.
ADDRESS_ABBREVIATIONS = {
    "rd": "road",
    "st": "street",
    "ave": "avenue",
    "av": "avenue",
    "blvd": "boulevard",
    "dr": "drive",
    "ln": "lane",
    "ct": "court",
    "hwy": "highway",
    "pkwy": "parkway",
    "cir": "circle",
    "pl": "place",
    "sq": "square",
    "ter": "terrace",
    "trl": "trail",
    "n": "north",
    "s": "south",
    "e": "east",
    "w": "west",
    "ne": "northeast",
    "nw": "northwest",
    "se": "southeast",
    "sw": "southwest",
    "apt": "apartment",
    "ste": "suite",
    "bldg": "building",
    "mt": "mount",
    "ft": "fort",
}

_STORE_RE = re.compile(r"\bsolrise\s+(?:stores?\s+)?(?:#\s*)?0*(\d{1,2})\b", re.IGNORECASE)


def fold(value):
    """Lower-case ASCII with single spaces and ``&`` spelled out.

    ``"SOLRISE 25"`` -> ``"solrise 25"``; ``"A&I Distributors"`` ->
    ``"a and i distributors"``.
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def name_variants(name):
    """Name spellings that should match the same party.

    Includes the full folded name, the name without legal suffixes, without
    stop words, and ``dba`` / ``aka`` tails (so ``Cedar Ice Inc. dba Altitude
    Ice`` also matches ``Altitude Ice``).
    """
    norm = fold(name)
    tokens = norm.split()
    variants = set()
    if not tokens:
        return variants

    variants.add(" ".join(tokens))
    core = [t for t in tokens if t not in LEGAL_SUFFIXES]
    if core:
        variants.add(" ".join(core))
    no_stop = [t for t in core if t not in STOP_WORDS]
    if no_stop:
        variants.add(" ".join(no_stop))

    padded = " " + norm + " "
    for marker in (" dba ", " aka ", " fka "):
        if marker in padded:
            tail = padded.split(marker, 1)[1].split()
            tail_core = [t for t in tail if t not in LEGAL_SUFFIXES and t not in ("dba", "aka", "fka")]
            if tail_core:
                variants.add(" ".join(tail_core))
                variants.add(" ".join(tail_core[:2]))
                variants.add(" ".join(tail_core[:3]))
            break

    return {variant for variant in variants if _usable_variant(variant)}


def _significant_tokens(tokens):
    """Tokens that carry a party's identity (no stop words, suffixes or 1-char noise)."""
    return [
        token
        for token in tokens
        if token not in STOP_WORDS and token not in LEGAL_SUFFIXES and len(token) >= 2
    ]


def _usable_variant(variant):
    tokens = variant.split()
    significant = _significant_tokens(tokens)
    if not significant:
        return False
    if len(tokens) == 1:
        # A single short token such as `ice` (from `The Ice Company`) matches
        # ordinary invoice prose; only a distinctive single word may match.
        return len(variant) >= 5
    return True


def party_score(text_folded, party_name):
    """How strongly ``party_name`` appears in already-folded ``text_folded``.

    1.0 for an exact phrase, up to ~0.95 when at least 85% of a multi-token
    variant appears (OCR noise), 0.0 when there is no convincing match.
    """
    if not text_folded or not party_name:
        return 0.0
    padded = " " + text_folded + " "
    best = 0.0
    for variant in name_variants(party_name):
        tokens = variant.split()
        if (" " + variant + " ") in padded:
            score = 1.0
            if len(tokens) == 1 and len(variant) < 5:
                score = 0.7
            best = max(best, score)
            continue
        significant = _significant_tokens(tokens)
        if len(significant) >= 2:
            hits = sum(
                1
                for token in significant
                if re.search(r"\b" + re.escape(token) + r"\b", text_folded)
            )
            ratio = hits / float(len(significant))
            if hits >= 2 and ratio >= 0.85:
                best = max(best, min(0.95, 0.6 + 0.35 * ratio))
    return round(best, 3)


def store_numbers_in(text):
    """Unique ``Solrise NN`` store numbers found in ``text``, in order."""
    if not text:
        return []
    numbers = []
    for match in _STORE_RE.finditer(fold(text)):
        number = int(match.group(1))
        if number and number not in numbers:
            numbers.append(number)
    return numbers


def normalize_account(value):
    """Account number reduced to lower-case alphanumerics (``"330 1263975"`` ->
    ``"3301263975"``)."""
    return re.sub(r"[^a-z0-9]+", "", fold(value))


def _address_tokens(value, expand=True):
    tokens = fold(value).split()
    if not expand:
        return tokens
    return [ADDRESS_ABBREVIATIONS.get(token, token) for token in tokens]


def address_match_score(text, street="", city="", state="", pincode=""):
    """Score how well a store address appears in ``text`` (0.0 to 1.0).

    The street number is mandatory. Street-token coverage is the main weight;
    a matching ZIP adds more than a matching city; state is a small bonus. A
    different street number scores 0 immediately, so a neighbouring store is
    not picked by accident.
    """
    if not text:
        return 0.0
    text_tokens = set(_address_tokens(text))
    text_compact = re.sub(r"[^a-z0-9]+", "", fold(text))
    street_tokens = _address_tokens(street)
    if not street_tokens:
        return 0.0

    numbers = [token for token in street_tokens if token.isdigit()]
    if numbers and not any(number in text_tokens for number in numbers):
        return 0.0

    significant = [token for token in street_tokens if not token.isdigit()]
    if not significant:
        return 0.0
    hits = sum(1 for token in significant if token in text_tokens)
    coverage = hits / float(len(significant))
    if coverage < 0.5:
        return 0.0

    score = 0.6 * coverage
    zip_digits = re.sub(r"[^a-z0-9]+", "", fold(pincode))
    if zip_digits and len(zip_digits) >= 5 and zip_digits in text_compact:
        score += 0.25
    else:
        city_tokens = _address_tokens(city)
        if city_tokens and all(token in text_tokens for token in city_tokens):
            score += 0.15
    state_tokens = _address_tokens(state)
    if state_tokens and all(token in text_tokens for token in state_tokens):
        score += 0.05
    return round(min(1.0, score), 3)

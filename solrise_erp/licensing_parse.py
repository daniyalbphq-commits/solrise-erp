# Copyright (c) 2026, Solrise and contributors
# For license information, please see license.txt
"""Pure text parsing for scanned store licenses (docs/24).

No Frappe imports here so the rules can be unit-tested without a site. The
scanner text is messy: dates are printed in several US formats and a license
may name its type only in the heading. The parsers are deliberately
conservative - a missing field is better than a wrong one.
"""

import datetime
import re

LICENSE_TYPES = (
	"Sales Tax",
	"Payroll Tax",
	"Business License",
	"Liquor License",
	"Health Permit",
	"Fire Permit",
	"Sign Permit",
	"Tobacco License",
	"Weights & Measures",
	"Other",
)

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_DATE_RE = re.compile(
	r"\b(?:\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}-\d{1,2}-\d{2,4}|\d{4}-\d{1,2}-\d{1,2}|"
	r"(?:" + _MONTHS + r")[a-z]*\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{2,4}|"
	r"\d{1,2}(?:st|nd|rd|th)?\s+(?:" + _MONTHS + r")[a-z]*\.?,?\s+\d{2,4})\b",
	re.IGNORECASE,
)

_TYPE_RULES = (
	("Payroll Tax", r"\bpayroll\b|\bwithholding\b|\bunemploy\w*\b|\bemployer\s+tax\b"),
	(
		"Sales Tax",
		r"\bsales\s+tax\b|\bseller'?s?\s+permit\b|\bstate\s+tax\s+license\b|"
		r"\btax\s+registration\b|\bsales\s+tax\s+(?:permit|license|registration)\b",
	),
	("Liquor License", r"\bliquor\b|\balcohol(?:ic)?\b|\bbeer\s+(?:license|permit)\b"),
	(
		"Health Permit",
		r"\bhealth\s+(?:permit|license|department)\b|"
		r"\bfood\s*(?:service|handler|establishment)?\s*(?:permit|license)\b",
	),
	("Fire Permit", r"\bfire\s+(?:permit|license|marshal)\b"),
	("Tobacco License", r"\btobacco\b|\bcigarette\b|\bvape\b|\bsmoke\s+shop\b"),
	("Weights & Measures", r"\bweights?\s*(?:and|&)\s*measures?\b|\bscales?\s+license\b"),
	("Sign Permit", r"\bsign\s+(?:permit|license)\b"),
	(
		"Business License",
		r"\bbusiness\s+(?:license|permit|registration)\b|\bprivilege\s+(?:license|tax)\b|"
		r"\bgeneral\s+business\b|\boccupational\s+license\b",
	),
)

_STATES = {
	"alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
	"california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
	"florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
	"illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
	"kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
	"massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
	"mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
	"nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
	"new mexico": "NM", "new york": "NY", "north carolina": "NC",
	"north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
	"pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
	"south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
	"vermont": "VT", "virginia": "VA", "washington": "WA",
	"west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
	"district of columbia": "DC",
}
_STATE_CODES = set(_STATES.values())

_NUMBER_RE = re.compile(
	r"(?:license|licence|permit|registration|certificate|tax\s+id)[ \t]*"
	r"(?:(?:number|no\.?|num\.?|#)[ \t]*)?[:\-#]?[ \t]*"
	r"(?=[A-Z0-9\-]*\d)([A-Z0-9][A-Z0-9\-]{2,})",
	re.IGNORECASE,
)

_EXPIRY_KEYWORDS = re.compile(
	r"\b(?:expir(?:ation|es|y|ing)?(?:\s+date)?|valid\s+(?:through|thru|until|to)|"
	r"renew(?:al)?\s+date|expires?\s+on)\b",
	re.IGNORECASE,
)
_ISSUE_KEYWORDS = re.compile(
	r"\b(?:issue[ds]?\s*(?:date|on)?|effective\s+date|date\s+of\s+issue|valid\s+from|"
	r"beginning\s+date|start\s+date|valid\s+beginning)\b",
	re.IGNORECASE,
)

_AUTHORITY_RE = re.compile(
	r"(?im)^\s*([A-Z][A-Za-z&.,'\-]*(?:\s+[A-Z][A-Za-z&.,'\-]*){0,5}"
	r"\s+(?:Department|Division|Commission|Office|Treasurer|Comptroller|Board|"
	r"Authority|Bureau|Secretary\s+of\s+State|Tax\s+Commission)[^\n]{0,80})\s*$"
)


def _parse_date_token(token, today):
	token = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", token, flags=re.IGNORECASE)
	token = re.sub(r"\s+", " ", token.replace(",", " ")).strip()
	token = re.sub(r"\bsept\b", "Sep", token, flags=re.IGNORECASE).title()
	formats = (
		"%m/%d/%Y", "%m/%d/%y", "%m-%d-%Y", "%m-%d-%y", "%Y-%m-%d",
		"%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y",
	)
	max_year = (today.year + 4) if today else 2100
	for fmt in formats:
		try:
			parsed = datetime.datetime.strptime(token, fmt).date()
		except ValueError:
			continue
		if 1990 <= parsed.year <= max_year:
			return parsed.isoformat()
	return None


def _date_after(text, keywords, today):
	if not text:
		return None
	for match in keywords.finditer(text):
		window = text[match.end() : match.end() + 120]
		found = _DATE_RE.search(window)
		if not found:
			continue
		parsed = _parse_date_token(found.group(0), today)
		if parsed:
			return parsed
	return None


def parse_license_type(text):
	"""Best matching license type, or Other when nothing is recognised."""
	haystack = str(text or "")
	for name, pattern in _TYPE_RULES:
		if re.search(pattern, haystack, re.IGNORECASE):
			return name
	return "Other"


def parse_license_number(text):
	"""The printed license/permit number, or None."""
	if not text:
		return None
	for match in _NUMBER_RE.finditer(text):
		value = match.group(1).strip(" -,.;:")
		cleaned = value
		if len(cleaned) >= 3 and any(ch.isdigit() for ch in cleaned) and re.search(
			r"[A-Za-z0-9]", cleaned
		):
			return cleaned.upper()
	return None


def parse_dates(text, today=None):
	"""(issue_date, expiry_date) as ISO strings or None."""
	today = today or datetime.date.today()
	expiry = _date_after(text, _EXPIRY_KEYWORDS, today)
	issue = _date_after(text, _ISSUE_KEYWORDS, today)
	return issue, expiry


def parse_state(text):
	"""Two-letter US state from a state name / State of ...; else None."""
	if not text:
		return None
	match = re.search(r"\b(?:State|Commonwealth)\s+of\s+([A-Za-z]+(?:\s+[A-Za-z]+)?)", text, re.IGNORECASE)
	if match:
		value = match.group(1).strip().lower()
		if value in _STATES:
			return _STATES[value]
		if value.upper() in _STATE_CODES:
			return value.upper()
	lowered = text.lower()
	best = None
	for name, code in _STATES.items():
		pos = re.search(r"\b" + re.escape(name) + r"\b", lowered)
		if pos and (best is None or pos.start() < best[0]):
			best = (pos.start(), code)
	if best:
		return best[1]
	return None


def parse_issuing_authority(text):
	"""The first authority line (Department / Commission / Comptroller ...)."""
	if not text:
		return None
	extra = re.compile(
		r"\b(?:Department|Division|Commission|Office|Treasurer|Comptroller|"
		r"Board|Authority|Bureau|Secretary\s+of\s+State)\b",
		re.IGNORECASE,
	)
	noise = re.compile(r"\b(?:license|permit|number|no\.?|date|expir|issue|valid)\b", re.IGNORECASE)
	for line in text.splitlines():
		line = re.sub(r"\s+", " ", line).strip(" -,.;:")
		if 5 <= len(line) <= 120 and extra.search(line) and not noise.search(line):
			return line
	match = _AUTHORITY_RE.search(text)
	if match:
		value = re.sub(r"\s+", " ", match.group(1)).strip(" -,.;:")
		return value[:120] or None
	return None


def parse_license(text, filename="", today=None):
	"""Structured fields from a scanned license's text."""
	issue_date, expiry_date = parse_dates(text, today=today)
	return {
		"license_type": parse_license_type(text),
		"license_number": parse_license_number(text),
		"issuing_authority": parse_issuing_authority(text),
		"state": parse_state(text),
		"issue_date": issue_date,
		"expiry_date": expiry_date,
	}

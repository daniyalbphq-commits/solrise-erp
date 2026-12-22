"""Parse the operator's Utilities workbook into vendor-side fixtures (docs/20).

Source: ``/mnt/c/Users/pc/Downloads/Utilities.xlsx`` (Sheet1). It is the utility
payment log: one row per payment, naming the **Vendor / Payee**, the **Store /
Entity**, the account number with that payee, and (in the "Unpaid" block) the
payee's phone/e-mail. It is messy on purpose - store names are sometimes
``Solrise NN``, sometimes a street address, sometimes a nickname.

Outputs:

* ``fixtures/solrise_erp/utility_providers.csv``        - the master list
* ``fixtures/solrise_erp/store_utility_providers.csv``  - one row per store x provider

Store resolution: an explicit ``Solrise NN`` wins; otherwise a known street or
nickname phrase maps to the store; anything ambiguous is left **out** of the link
file and reported, rather than guessed.

Run:

    python3 scripts/parse_utilities.py [path/to/Utilities.xlsx]
"""

import csv
import os
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURES = os.path.join(ROOT, "fixtures", "solrise_erp")
PROVIDERS_CSV = os.path.join(FIXTURES, "utility_providers.csv")
LINKS_CSV = os.path.join(FIXTURES, "store_utility_providers.csv")

DEFAULT_XLSX = "/mnt/c/Users/pc/Downloads/Utilities.xlsx"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
COLRE = re.compile(r"([A-Z]+)")

#: Misspelt / inconsistently cased payees, keyed by normalised name -> canonical.
PROVIDER_ALIASES = {
	"montana dakota utilities": "Montana Dakota Utilities",
	"city of bismarck": "City of Bismarck",
	"city of bismarck utility": "City of Bismarck",
	"verendrye electr": "Verendrye Electric Cooperative",
	"verendrye electric cooperative": "Verendrye Electric Cooperative",
	"air controls": "Air Controls",
	"a i r controls": "Air Controls",
	"cbe inc owl services": "CBE, Inc. (OWL Services)",
	"city of mandan water": "City of Mandan Water",
}

#: Payee rows that are not a utility provider.
NON_PROVIDER = {"", "unpaid", "none", "total"}

#: Phrases that identify a store when the row has no ``Solrise NN``. Checked in
#: order; the first substring hit wins. Only unambiguous phrases are listed.
STORE_PHRASES = (
	("5550 us highway 312", "55"),
	("5-corners", "55"),
	("2816 old hardin", "52"),
	("2007 blue creek", "51"),
	("3443 central ave", "53"),
	("old hardin", "52"),
	("1105 s broadway", "27"),
	("7141 highway 2", "29"),
	("2005 n broadway", "28"),
	("2625 n broadway", "30"),
	("260 s green spring", "49"),
	("green springs", "49"),
	("10022 n 4800 w", "26"),
	("cedar hills", "26"),
	("1944 n main st", "17"),
	("1590 us", "16"),
	("heber", "16"),
	("st george", "50"),
	("1304 interchange", "45"),
	("2901 n 19th", "43"),
	("1323 border", "42"),
	("2347 main street", "54"),
	("memorial hwy", "41"),
	("memorial highway", "41"),
	("collins", "36"),
	("toads", "27"),
	("shell", "28"),
	("dawn to dusk", "29"),
	("superpumper 7", "27"),
)


def _col_index(ref):
	n = 0
	for ch in COLRE.match(ref).group(1):
		n = n * 26 + (ord(ch) - 64)
	return n - 1


def load(path):
	with zipfile.ZipFile(path) as zf:
		shared = []
		if "xl/sharedStrings.xml" in zf.namelist():
			root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
			shared = [
				"".join(t.text or "" for t in si.iter(f"{NS}t"))
				for si in root.findall(f"{NS}si")
			]
		root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
	sd = root.find(f"{NS}sheetData")
	grid = []
	for row in list(sd):
		cells = {}
		for cell in row.findall(f"{NS}c"):
			v = cell.find(f"{NS}v")
			t = cell.get("t")
			inline = cell.find(f"{NS}is")
			if t == "inlineStr" and inline is not None:
				val = "".join(x.text or "" for x in inline.iter(f"{NS}t"))
			elif v is None:
				val = None
			elif t == "s":
				val = shared[int(v.text)]
			else:
				val = v.text
			cells[_col_index(cell.get("r") or "A")] = val
		grid.append([cells.get(i) for i in range(max(cells) + 1)] if cells else [])
	return grid


def cell(row, index):
	return (str(row[index]).strip() if index < len(row) and row[index] is not None else "")


def norm(text):
	return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def provider_name(raw):
	key = norm(raw)
	if key in NON_PROVIDER:
		return None
	if key in PROVIDER_ALIASES:
		return PROVIDER_ALIASES[key]
	return re.sub(r"\s+", " ", raw).strip()


def store_for(store_text, extra_text):
	"""Resolve a row's store to a Solrise number, or None when ambiguous."""
	text = " ".join((store_text or "", extra_text or ""))
	# An explicit "Solrise NN" beats everything; "Solrise II ..." does not match.
	m = re.search(r"solrise\s+(?:store\s+)?(\d{1,2})\b", text, re.IGNORECASE)
	if m:
		return m.group(1)
	low = norm(text)
	for phrase, number in STORE_PHRASES:
		if phrase in low:
			return number
	return None


def main():
	path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_XLSX
	if not os.path.isfile(path):
		raise SystemExit("workbook not found: %s" % path)
	grid = load(path)

	# Find the two blocks: the main log (header row 1) and the "Unpaid" block.
	header_row = next(
		(i for i, r in enumerate(grid) if r and norm(cell(r, 0)) == "vendor payee"), None
	)
	unpaid_row = next(
		(i for i, r in enumerate(grid) if r and norm(cell(r, 0)) == "unpaid"), None
	)
	if header_row is None:
		raise SystemExit("no header row found")

	providers = {}
	links = defaultdict(lambda: {"account": "", "terms": ""})
	unresolved = defaultdict(int)

	def remember_provider(name):
		rec = providers.setdefault(name, {
			"provider_name": name,
			"provider_category": "",
			"default_terms": "",
			"payment_method": "",
			"contact_person": "",
			"phone": "",
			"email": "",
			"address": "",
			"account_number": "",
			"notes": "",
		})
		return rec

	def add_row(raw_provider, store_text, account, extra_text, phone="", email="", web=""):
		name = provider_name(raw_provider)
		if not name:
			return
		rec = remember_provider(name)
		if phone and not rec["phone"] and re.search(r"\d{3}", phone):
			rec["phone"] = phone
		if email and not rec["email"] and "@" in email:
			rec["email"] = email.strip().strip("*")
		if web and not rec["notes"] and web.startswith("http"):
			rec["notes"] = web
		number = store_for(store_text, extra_text)
		account = account.strip()
		# Some cells hold a note ("3 months"); only a value with a digit and no
		# word like "month" is an account number.
		if account and (not re.search(r"\d", account) or "month" in account.lower()):
			account = ""
		if not number:
			if store_text or account:
				unresolved[store_text or "(blank store)"] += 1
			return
		store = "Solrise %s" % number
		key = (store, name)
		info = links.setdefault(key, {"account": "", "terms": ""})
		if account and not info["account"]:
			info["account"] = account

	end_main = unpaid_row if unpaid_row is not None else len(grid)
	for i in range(header_row + 1, end_main):
		row = grid[i]
		add_row(
			cell(row, 0),
			cell(row, 2),
			cell(row, 3),
			cell(row, 13),
		)

	if unpaid_row is not None:
		for i in range(unpaid_row + 1, len(grid)):
			row = grid[i]
			if norm(cell(row, 2)) == "total":
				break
			add_row(
				cell(row, 0),
				cell(row, 1),
				cell(row, 2),
				"",
				phone=cell(row, 4),
				email=cell(row, 5),
				web=cell(row, 8),
			)

	os.makedirs(FIXTURES, exist_ok=True)
	fields = ["provider_name", "provider_category", "default_terms", "payment_method",
	          "contact_person", "phone", "email", "address", "account_number", "notes"]
	with open(PROVIDERS_CSV, "w", newline="", encoding="utf-8") as fh:
		w = csv.DictWriter(fh, fieldnames=fields)
		w.writeheader()
		w.writerows(sorted(providers.values(), key=lambda r: r["provider_name"].lower()))

	with open(LINKS_CSV, "w", newline="", encoding="utf-8") as fh:
		w = csv.DictWriter(fh, fieldnames=["store", "utility_provider", "account_number", "terms"])
		w.writeheader()
		for (store, name), info in sorted(
			links.items(), key=lambda kv: (int(kv[0][0].split()[1]), kv[0][1].lower())
		):
			w.writerow({
				"store": store,
				"utility_provider": name,
				"account_number": info["account"],
				"terms": info["terms"],
			})

	print("write : %s (%d providers)" % (PROVIDERS_CSV, len(providers)))
	print("write : %s (%d links)" % (LINKS_CSV, len(links)))
	print("stores: %d" % len({k[0] for k in links}))
	if unresolved:
		print("\n!! rows whose store could not be resolved (not linked):")
		for text, count in sorted(unresolved.items(), key=lambda kv: -kv[1]):
			print("   %3d  %s" % (count, text))


if __name__ == "__main__":
	main()

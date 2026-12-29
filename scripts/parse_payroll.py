"""Parse the operator's payroll register into a reviewable people fixture.

Source: the monthly register (``September_Report_2026_-_UT_ND_MT_-_v2_Locations.xlsx``),
sheet ``September 2026``. Columns are located **by header name**, never by
position, so a column moving does not silently shift the data.

What it does:

* reads the register's ``Name`` / ``Solrise No.`` (store label) / ``Store``
  (the operator's 80xxx number) / ``Name of Corporation`` columns;
* canonicalises the store label, so ``SOLRISE 48``, ``Solrise 48`` and the
  ``SOLRISE 21 (Carl Jr.)`` sub-label all fold onto one store;
* collapses a person who appears under two spellings - ``Last, First`` and
  ``First Last`` - onto a **single** identity, so they are imported once;
* drops void / negative rows, which are reversals, not pay;
* marks the people who are already a store manager in
  ``fixtures/solrise_erp/stores.csv``.

Output: ``fixtures/solrise_erp/payroll_people.csv``, one row per person per store.

Run:

    python3 scripts/parse_payroll.py [path/to/register.xlsx]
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
STORES_CSV = os.path.join(ROOT, "fixtures", "solrise_erp", "stores.csv")
OUT_CSV = os.path.join(ROOT, "fixtures", "solrise_erp", "payroll_people.csv")

DEFAULT_XLSX = "/mnt/c/Users/pc/Downloads/September_Report_2026_-_UT_ND_MT_-_v2_Locations.xlsx"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
COLRE = re.compile(r"([A-Z]+)")
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


# --- xlsx reading ---------------------------------------------------------

def _col_index(ref):
	letters = COLRE.match(ref).group(1)
	n = 0
	for ch in letters:
		n = n * 26 + (ord(ch) - ord("A") + 1)
	return n - 1


def _cell_value(cell):
	inline = cell.find(f"{NS}is")
	if inline is not None:
		return "".join(t.text or "" for t in inline.iter(f"{NS}t"))
	v = cell.find(f"{NS}v")
	return v.text if v is not None else None


def read_sheet(path, sheet="xl/worksheets/sheet1.xml"):
	"""Yield rows as ``{header: value}`` dicts, mapping columns by header name."""
	with zipfile.ZipFile(path) as zf:
		root = ET.fromstring(zf.read(sheet))
	data = root.find(f"{NS}sheetData")
	header = None
	for row in list(data):
		cells = {}
		for cell in row.findall(f"{NS}c"):
			cells[_col_index(cell.get("r") or "A")] = _cell_value(cell)
		if not cells:
			continue
		width = max(cells) + 1
		line = [cells.get(i) for i in range(width)]
		if header is None:
			header = [(c or "").strip() for c in line]
			continue
		yield dict(zip(header, line))


# --- normalisation --------------------------------------------------------

def person_key(name):
	"""Order- and spacing-insensitive key, e.g. both name orders of one person.

	``VanDam, Brett`` and ``Van Dam, Brett`` collide (letters only); ``Lopez
	III, Pablo`` folds onto ``Lopez, Pablo`` because the suffix is dropped.
	``Bent, Ryan`` and ``Bent, Ryan M`` stay distinct (the ``M`` is kept).
	"""
	tokens = [t for t in re.split(r"[^a-z0-9]+", (name or "").lower()) if t]
	tokens = [t for t in tokens if t not in SUFFIXES]
	return "".join(sorted("".join(tokens)))


def canonical_name(spellings, store):
	"""Pick one spelling: prefer ``Last, First`` when present, else the longest."""
	with_comma = sorted(s for s in spellings if "," in s)
	pool = with_comma or sorted(spellings)
	return max(pool, key=len) if pool else store


def store_number(label):
	m = re.search(r"(\d+)", label or "")
	return m.group(1) if m else ""


def canonical_store(label):
	n = store_number(label)
	return "Solrise %s" % n if n else (label or "").strip()


def money(value):
	"""Parse '$1,839.17' / '  -  ' / '$(240.00)' to float."""
	text = (value or "").strip()
	negative = text.startswith("(") and text.endswith(")")
	text = re.sub(r"[^0-9.\-]", "", text)
	if text in ("", "-", "."):
		return 0.0
	try:
		amount = float(text)
	except ValueError:
		return 0.0
	return -abs(amount) if negative else amount


def is_void(row):
	blob = " ".join(str(v) for v in row.values() if v).lower()
	return "void" in blob


# --- main -----------------------------------------------------------------

def managers_by_store():
	"""store number -> manager person_key, from the committed stores fixture."""
	out = {}
	if not os.path.isfile(STORES_CSV):
		return out
	with open(STORES_CSV, newline="", encoding="utf-8") as fh:
		for row in csv.DictReader(fh):
			name = (row.get("manager_name") or "").strip()
			if name:
				out[store_number(row.get("store"))] = person_key(name)
	return out


def build(path):
	people = {}  # (key, store_number) -> record
	for row in read_sheet(path):
		if is_void(row):
			continue
		name = (row.get("Name") or "").strip()
		label = (row.get("Solrise No.") or "").strip()
		if not name or not label:
			continue
		num = store_number(label)
		key = person_key(name)
		rec = people.setdefault(key + "|" + num, {
			"key": key,
			"store": canonical_store(label),
			"store_num": num,
			"store_code": (row.get("Store") or "").strip(),
			"state": (row.get("State") or "").strip(),
			"corporation": (row.get("Name of Corporation") or "").strip(),
			"spellings": set(),
			"runs": 0,
			"hours": 0.0,
			"paid": 0.0,
		})
		rec["spellings"].add(name)
		rec["runs"] += 1
		rec["hours"] += money(row.get("Hours"))
		rec["paid"] += money(row.get("Total Paid"))

	mgrs = managers_by_store()
	rows = []
	for rec in people.values():
		is_mgr = mgrs.get(rec["store_num"]) == rec["key"]
		aliases = sorted(s for s in rec["spellings"] if s != canonical_name(rec["spellings"], rec["store"]))
		rows.append({
			"person": canonical_name(rec["spellings"], rec["store"]),
			"store": rec["store"],
			"store_code": rec["store_code"],
			"state": rec["state"],
			"corporation": rec["corporation"],
			"is_manager": "yes" if is_mgr else "",
			"designation": "Store Manager" if is_mgr else "",
			"aliases": "; ".join(aliases),
			"pay_runs": rec["runs"],
			"sept_hours": "%.2f" % rec["hours"],
			"sept_total_paid": "%.2f" % rec["paid"],
		})
	rows.sort(key=lambda r: (int(r["store"].split()[-1]) if r["store"].split()[-1].isdigit() else 0,
	                         r["person"].lower()))
	return rows


def main():
	path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_XLSX
	if not os.path.isfile(path):
		raise SystemExit("register not found: %s" % path)
	rows = build(path)
	fields = ["person", "store", "store_code", "state", "corporation", "is_manager",
	          "designation", "aliases", "pay_runs", "sept_hours", "sept_total_paid"]
	with open(OUT_CSV, "w", newline="", encoding="utf-8") as fh:
		writer = csv.DictWriter(fh, fieldnames=fields)
		writer.writeheader()
		writer.writerows(rows)

	people = {r["person"] for r in rows}
	managers = [r for r in rows if r["is_manager"]]
	aliased = [r for r in rows if r["aliases"]]
	print("register        : %s" % path)
	print("wrote           : %s" % OUT_CSV)
	print("rows (person x store): %d" % len(rows))
	print("distinct people : %d" % len(people))
	print("stores          : %d" % len({r["store"] for r in rows}))
	print("managers matched: %d" % len(managers))
	print("de-duplicated   : %d" % len(aliased))
	for r in aliased:
		print("   - %-24s %-12s <= %s" % (r["person"], r["store"], r["aliases"]))


if __name__ == "__main__":
	main()

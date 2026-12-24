"""Rebuild price_guide.yaml from the "Vintage gear price guide" Claude Sheet.

    python tools/sheet_to_guide.py cells.json           # check the sheet and list what changed
    python tools/sheet_to_guide.py cells.json --write   # also rewrite price_guide.yaml

cells.json is the saved result of a readCells call on the whole "Price guide" tab.
Columns are found by their header, so they can be moved. Any bad row stops the write.
"""
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from dealfinder.scoring import load_guide  # noqa: E402

GUIDE = ROOT / "price_guide.yaml"
TYPES = {"speaker", "receiver", "amp", "preamp", "turntable", "tape", "tuner", "other"}
COLUMNS = {"brand": "Brand", "model": "Model", "low": "Low $", "high": "High $",
           "keeper": "Keeper (1-10)", "rare": "Rare", "type": "Type", "bulky": "Bulky",
           "first": "First year", "last": "Last year", "aliases": "Brand also called"}
HEADER = """\
# Vintage audio price guide used to score listings.
# GENERATED from the "Vintage gear price guide" Claude Sheet by tools/sheet_to_guide.py.
# Change prices in the sheet, not here: edits made here are lost at the next sync.
#
# Values are for working, clean units (speakers = per pair). They started as rough
# Dec 2026 estimates, NOT verified sold comps.
#
#   years:    [first, last] production years. Models outside config.yaml "era" are ignored
#             (they stay listed so e.g. an 80s "1000ZXL" isn't mistaken for a 70s "1000").
#   models:   "SX-1250" also matches "SX1250", "SX 1250". A trailing dash ("L-") matches any
#             model number starting that way.
#   low/high: typical sold range in USD (working, decent cosmetics)
#   keeper:   1-10, how much you'd want it for yourself
#   rare:     true = alert even near market price
#   bulky:    true = expensive to ship
"""


def plain(cell):
    """The bare value of a cell as readCells gives it."""
    if isinstance(cell, dict):
        for key in ("value", "number", "markdown"):
            if key in cell:
                return plain(cell[key])
        return cell
    if isinstance(cell, str):
        return cell.removeprefix("'").strip() or None
    return cell


def name(value):
    """A model typed as a bare number (2270) reads back as 2270.0."""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def parse(rows):
    """Return (guide entries, problems) for a readCells `rows` mapping."""
    numbers = sorted(int(n) for n in rows)
    header = [plain(c) for c in rows[str(numbers[0])]]
    missing = [h for h in COLUMNS.values() if h not in header]
    if missing:
        return [], [f"missing column(s): {', '.join(missing)}"]
    at = {key: header.index(h) for key, h in COLUMNS.items()}

    entries, problems = [], []
    for n in numbers[1:]:
        cells = [plain(c) for c in rows[str(n)]]
        r = {key: cells[i] if i < len(cells) else None for key, i in at.items()}
        if not any(v not in (None, False) for v in r.values()):
            continue
        where = f"row {n} ({r['brand']} {name(r['model'])})"
        bad = [COLUMNS[k] for k in ("brand", "model", "low", "high") if r[k] is None]
        if bad:
            problems.append(f"{where}: fill in {', '.join(bad)}")
            continue
        first, last = r["first"] or 1900, r["last"] or 2100
        keeper = 5 if r["keeper"] is None else r["keeper"]
        kind = str(r["type"] or "other").lower()
        figures = {"Low $": r["low"], "High $": r["high"], "Keeper (1-10)": keeper,
                   "First year": first, "Last year": last}
        wrong = [h for h, v in figures.items() if isinstance(v, bool) or not isinstance(v, (int, float))]
        if wrong:
            problems.append(f"{where}: not a number: {', '.join(wrong)}")
            continue
        if not 0 < r["low"] <= r["high"]:
            problems.append(f"{where}: Low $ must be above 0 and no more than High $")
        if not 1 <= keeper <= 10:
            problems.append(f"{where}: Keeper must be 1 to 10")
        if first > last:
            problems.append(f"{where}: First year is after Last year")
        if kind not in TYPES:
            problems.append(f"{where}: unknown type {kind}")
        if "=" in name(r["model"]):
            problems.append(f"{where}: a model name can't contain =")
        e = {"brand": name(r["brand"]), "models": [name(r["model"])], "type": kind,
             "low": int(round(r["low"])), "high": int(round(r["high"])), "keeper": int(round(keeper))}
        if r["aliases"]:
            e["aliases"] = [a.strip() for a in str(r["aliases"]).split(",") if a.strip()]
        for flag in ("bulky", "rare"):
            if r[flag] is True:
                e[flag] = True
        e["years"] = [int(first), int(last)]
        entries.append((where, e))

    seen = {}
    for where, e in entries:
        key = (e["brand"].lower(), load_guide([e])[0]._model_res[0][1].pattern.lower())
        if key in seen:
            problems.append(f"{where}: same model as {seen[key]}")
        seen.setdefault(key, where)
    return [e for _, e in entries], problems


def by_model(raw):
    """{(brand, model): settings}, keeping the first of any repeats, as the scanner does."""
    out = {}
    for e in load_guide(raw):
        for m, _ in e._model_res:
            out.setdefault((e.brand, m), {
                "low": e.low, "high": e.high, "keeper": e.keeper, "rare": e.rare, "type": e.type,
                "bulky": e.bulky, "years": list(e.years), "aliases": list(e.aliases or [])})
    return out


def main(argv):
    result = json.loads(Path(argv[0]).read_text())
    entries, problems = parse(result.get("value", result)["rows"])
    if problems or not entries:
        print("Nothing written. Fix these in the sheet:")
        print("\n".join(f"  {p}" for p in problems) or "  the sheet has no models")
        return 1

    old, new = by_model(yaml.safe_load(GUIDE.read_text())), by_model(entries)
    print(f"{len(new)} models in the sheet, {len(old)} in price_guide.yaml")
    for k in sorted(new.keys() - old.keys()):
        print(f"  added    {' '.join(k)}")
    for k in sorted(old.keys() - new.keys()):
        print(f"  removed  {' '.join(k)}")
    for k in sorted(new.keys() & old.keys()):
        diff = [f"{f} {old[k][f]} -> {new[k][f]}" for f in new[k] if old[k][f] != new[k][f]]
        if diff:
            print(f"  changed  {' '.join(k)}: {', '.join(diff)}")

    if "--write" in argv:
        lines = [yaml.safe_dump(e, default_flow_style=True, sort_keys=False, width=10**6).strip()
                 for e in entries]
        GUIDE.write_text(HEADER + "\n" + "\n".join(f"- {line}" for line in lines) + "\n")
        print("price_guide.yaml written")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

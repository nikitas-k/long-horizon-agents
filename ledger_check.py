#!/usr/bin/env python3
"""Deterministic gates for a claim ledger (reference implementation).

Executed on the toy data in ./examples only. It was NOT used in the run
described in README.md.

    python ledger_check.py --run examples                   # check, write audit.md
    python ledger_check.py --run examples --write-manifest  # (re)hash sources

Exit code 1 means at least one claim failed a gate (expected on the toy data).
Requires: jsonschema.
"""
import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from jsonschema import Draft202012Validator

MIN_BYTES = 500  # smaller snapshots are treated as failed fetches (login walls, JS shells)
REVIEW_TYPES = {"attribution", "date"}  # high-impact claim types always go to a human
NUMBER = re.compile(r"(?<![A-Za-z0-9.])\d+(?:\.\d+)?(?![A-Za-z0-9])")  # skips tokens like "Q3"
HERE = Path(__file__).parent


def norm(text):
    for a, b in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u2013", "-"), ("\u2014", "-")):
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text).strip().lower()


def date_forms(iso):
    d = date.fromisoformat(iso)
    month = d.strftime("%B")
    forms = {iso, f"{month} {d.day}, {d.year}", f"{d.day} {month} {d.year}", f"{month} {d.day} {d.year}"}
    return {norm(f) for f in forms}


def load(run):
    rows = [json.loads(line) for line in (run / "ledger.jsonl").read_text().splitlines() if line.strip()]
    manifest_path = run / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    return rows, manifest


def write_manifest(run):
    manifest = {}
    for path in sorted((run / "sources").glob("*.txt")):
        data = path.read_bytes()
        manifest[path.stem] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    (run / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


def gate_claim(row, run, manifest):
    """Gates G1-G4 for one row. Returns {gate: (ok, note)}."""
    out = {}
    if row["label"] != "VERIFIED":
        return out
    sid = row["source"]["id"]
    snap = run / "sources" / f"{sid}.txt"
    if not snap.exists():
        out["G1"] = (False, "no snapshot stored")
        return out
    data = snap.read_bytes()
    pinned = manifest.get(sid, {}).get("sha256")
    if len(data) < MIN_BYTES:
        out["G1"] = (False, f"snapshot only {len(data)} bytes (failed fetch?)")
    elif pinned and pinned != hashlib.sha256(data).hexdigest():
        out["G1"] = (False, "snapshot hash differs from manifest")
    elif not pinned:
        out["G1"] = (False, "snapshot not pinned in manifest")
    else:
        out["G1"] = (True, "")
    text = norm(data.decode("utf-8", "replace"))
    quote = norm(row["quote"])
    out["G2"] = (quote in text, "" if quote in text else "quote not found verbatim")
    claim = row["claim"].replace(row.get("event_date", "\0"), "")
    allowed = set(NUMBER.findall(quote)) | set(row.get("derived_numbers", []))
    missing = [n for n in NUMBER.findall(claim) if n not in allowed]
    out["G3"] = (not missing, "" if not missing else f"numbers not in quote: {missing}")
    if "event_date" in row:
        found = any(form in text for form in date_forms(row["event_date"]))
        out["G4"] = (found, "" if found else f"{row['event_date']} not present in source")
    return out


def run_gates(run):
    schema = json.loads((HERE / "ledger.schema.json").read_text())
    validator = Draft202012Validator(schema)
    rows, manifest = load(run)
    results = {}
    for row in rows:
        errors = sorted(validator.iter_errors(row), key=lambda e: list(e.path))
        gates = {"G0": (not errors, "; ".join(e.message for e in errors)[:120])}
        if not errors:
            gates.update(gate_claim(row, run, manifest))
        results[row.get("id", "?")] = (row, gates)

    def passes_core(cid):
        return all(ok for g, (ok, _) in results[cid][1].items() if g in {"G0", "G1", "G2", "G3", "G4"})

    # G5: same key, different value. A single claim that passes the core gates wins.
    groups = defaultdict(list)
    for cid, (row, _) in results.items():
        if "key" in row and "value" in row:
            groups[row["key"]].append(cid)
    conflicts = []
    for key, ids in groups.items():
        if len({results[c][0]["value"] for c in ids}) > 1:
            survivors = [c for c in ids if passes_core(c)]
            resolved = len(survivors) == 1
            conflicts.append((key, ids, survivors[0] if resolved else None))
            for c in ids:
                ok = resolved and c == survivors[0]
                results[c][1]["G5"] = (ok, "" if ok else f"conflicts on {key}")

    # G6: an inference must rest on claims that are themselves VERIFIED after gating.
    for cid, (row, gates) in results.items():
        if row.get("label") == "INFERENCE" and gates["G0"][0]:
            bad = [b for b in row["basis"] if b not in results or results[b][0]["label"] != "VERIFIED" or not passes_core(b)]
            gates["G6"] = (not bad, "" if not bad else f"basis not verified: {bad}")
    return results, conflicts


def effective(row, gates):
    failed = {g for g, (ok, _) in gates.items() if not ok}
    if not failed:
        return row["label"]
    return "DISPUTED" if failed == {"G5"} else "UNVERIFIED"


def render(results, conflicts):
    cols = ["G0", "G1", "G2", "G3", "G4", "G5", "G6"]
    lines = ["# Audit log", "", "| id | agent | type | declared | effective | review | " + " | ".join(cols) + " | notes |",
             "|---|---|---|---|---|---|" + "---|" * len(cols) + "---|"]
    failures = 0
    for cid, (row, gates) in results.items():
        eff = effective(row, gates)
        review = "human" if row.get("type") in REVIEW_TYPES else ""
        cells = [("pass" if gates[g][0] else "FAIL") if g in gates else "-" for g in cols]
        notes = "; ".join(f"{g}: {n}" for g, (ok, n) in gates.items() if not ok and n)
        lines.append(f"| {cid} | {row.get('agent', '?')} | {row.get('type', '?')} | {row.get('label', '?')} | {eff} | {review} | "
                     + " | ".join(cells) + f" | {notes} |")
        failures += eff != row.get("label")
    lines += ["", "## Conflicts", ""]
    lines += [f"- `{k}`: {', '.join(ids)} -> " + (f"resolved by gates in favour of {w}" if w else "UNRESOLVED, needs a human")
              for k, ids, w in conflicts] or ["- none"]
    lines += ["", f"Claims downgraded by gates: {failures}", ""]
    return "\n".join(lines), failures


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--write-manifest", action="store_true")
    args = parser.parse_args()
    if args.write_manifest:
        write_manifest(args.run)
        print(f"wrote {args.run / 'manifest.json'}")
        return 0
    results, conflicts = run_gates(args.run)
    report, failures = render(results, conflicts)
    (args.run / "audit.md").write_text(report)
    print(report)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

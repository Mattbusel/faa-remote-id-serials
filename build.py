#!/usr/bin/env python3
"""Build the FAA Remote ID serial feed: every Remote ID Declaration of Compliance (DOC) the FAA lists,
with the serial numbers and serial ranges each one covers, as JSON, CSV and SQLite.

Standard library only. Usage:
    python build.py OUT_DIR [--previous PREVIOUS_docs.json]

Source: the FAA UAS Declaration of Compliance public listing (uasdoc.faa.gov), public data.
"""
from __future__ import annotations

import concurrent.futures
import csv
import datetime as dt
import gzip
import hashlib
import json
import re
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

DOC_API = "https://uasdoc.faa.gov/api/v1/publicDOCRev"
SERIAL_API = "https://uasdoc.faa.gov/api/v1/serialNumbers"
HEADERS = {
    "Accept": "application/json",
    "client": "external",
    "User-Agent": "faa-remote-id-serials (+https://github.com/Mattbusel/faa-remote-id-serials)",
}
REPO = "https://github.com/Mattbusel/faa-remote-id-serials"
PREMIUM = {
    "what": "Live Remote ID analysis: receiver fusion across sites, spoofing detection (serials, positions and "
    "signal geometry that do not add up), FAA airspace and TFR checks on every track, alerts and flight history",
    "url": "https://uas.tensorust.com/?channel=faa-remote-id-serials&utm_source=faa-remote-id-serials",
}
SERIAL_RE = re.compile(r"^([0-9A-HJ-NP-Z]{4})([1-9A-F])([0-9A-HJ-NP-Z]{1,15})$")


def get(url: str, params: dict, tries: int = 5) -> dict:
    q = url + "?" + urllib.parse.urlencode(params)
    last: Exception | None = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(q, headers=HEADERS), timeout=120) as r:
                return json.loads(r.read())
        except Exception as e:
            last = e
            time.sleep(3 * (i + 1))
    raise RuntimeError(f"{q}: {last}")


def all_docs() -> list[dict]:
    out, page = [], 0
    while True:
        d = get(DOC_API, {"itemsPerPage": "100", "pageIndex": str(page), "orderBy[0][0]": "updatedAt",
                          "orderBy[0][1]": "DESC", "docType": "rid"})
        items = d.get("data", {}).get("items", [])
        out += items
        total = int(d.get("data", {}).get("totalItems") or 0)
        if not items or len(out) >= total:
            return out
        page += 1
        time.sleep(0.5)


def serials(tracking: str) -> list[dict]:
    time.sleep(0.25)
    d = get(SERIAL_API, {"snapshot": "true", "isPublic": "true", "findBy": "docTrackingNumber",
                         "docTrackingNumber": tracking, "limit": "-1"})
    return d.get("data", {}).get("items", []) or []


def split_serial(s: str) -> dict:
    """ANSI/CTA-2063-A: 4-char manufacturer code, 1 hex length char, then that many characters."""
    m = SERIAL_RE.match(s or "")
    if not m or int(m.group(2), 16) != len(m.group(3)):
        return {"mfr_code": None}
    return {"mfr_code": m.group(1)}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    out = Path(argv[0])
    out.mkdir(parents=True, exist_ok=True)
    previous = None
    if "--previous" in argv:
        p = Path(argv[argv.index("--previous") + 1])
        if p.exists():
            try:
                previous = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                previous = None
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    docs_raw = all_docs()
    # The listing has one row per DOC revision: keep the newest revision of each DOC.
    newest: dict[str, dict] = {}
    for d in docs_raw:
        k = d.get("trackingNumber")
        rev = lambda x: (int(x.get("revNumber") or 0) if str(x.get("revNumber") or "0").isdigit() else 0, x.get("updatedAt") or "")
        if k and (k not in newest or rev(d) > rev(newest[k])):
            newest[k] = d
    docs_raw = list(newest.values())
    if len(docs_raw) < 50:
        print(f"only {len(docs_raw)} DOCs returned; refusing to publish", file=sys.stderr)
        return 1

    def one(d: dict) -> dict:
        tn = d.get("trackingNumber")
        try:
            items, ok = serials(tn), True
        except Exception:
            items, ok = [], False
        exact, ranges = [], []
        for s in items:
            v = (s.get("value") or "").strip().upper()
            if not v:
                continue
            if s.get("type") == "RANGE" or "-" in v:
                a, _, b = v.partition("-")
                ranges.append([a.strip(), b.strip()])
            else:
                exact.append(v)
        return {
            "tracking_number": tn,
            "make": (d.get("makeName") or "").strip(),
            "model": (d.get("modelName") or "").strip(),
            "series": (d.get("series") or "").strip() or None,
            "status": d.get("status"),
            "kind": (d.get("certificationType") or {}).get("name") or d.get("categoryDeclarationFor"),
            "revision": d.get("revNumber"),
            "updated_utc": d.get("updatedAt"),
            "serials_ok": ok,
            "serial_ranges": sorted(ranges),
            "serials": sorted(set(exact)),
        }

    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        docs = list(ex.map(one, docs_raw))
    docs.sort(key=lambda d: d["tracking_number"])
    failed = [d["tracking_number"] for d in docs if not d["serials_ok"]]
    if len(failed) > len(docs) // 10:
        print(f"serial lookups failed for {len(failed)} DOCs; refusing to publish", file=sys.stderr)
        return 1

    # Manufacturer codes seen in serials -> makes.
    codes: dict[str, set] = {}
    for d in docs:
        for s in d["serials"] + [r[0] for r in d["serial_ranges"]]:
            c = split_serial(s)["mfr_code"]
            if c:
                codes.setdefault(c, set()).add(d["make"])
    mfr_codes = {c: sorted(m) for c, m in sorted(codes.items())}

    summary = [{k: v for k, v in d.items() if k not in ("serials", "serial_ranges", "serials_ok")}
               | {"serial_count": len(d["serials"]), "range_count": len(d["serial_ranges"])} for d in docs]
    (out / "docs.json").write_text(json.dumps({"generated_utc": now, "docs": summary}, indent=0), encoding="utf-8")
    with open(out / "docs.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(summary[0].keys()))
        w.writeheader()
        w.writerows(summary)
    full = json.dumps({"generated_utc": now, "docs": docs}, separators=(",", ":")).encode()
    (out / "serials.json.gz").write_bytes(gzip.compress(full, mtime=0))
    (out / "mfr-codes.json").write_text(json.dumps({"generated_utc": now, "codes": mfr_codes}, indent=0), encoding="utf-8")

    db = out / "remote-id.sqlite"
    if db.exists():
        db.unlink()
    con = sqlite3.connect(db)
    con.executescript(
        """
        CREATE TABLE docs (tracking_number TEXT PRIMARY KEY, make TEXT, model TEXT, series TEXT, status TEXT,
                           kind TEXT, revision TEXT, updated_utc TEXT);
        CREATE TABLE serials (serial TEXT NOT NULL, tracking_number TEXT NOT NULL);
        CREATE TABLE serial_ranges (first TEXT NOT NULL, last TEXT NOT NULL, tracking_number TEXT NOT NULL);
        """
    )
    con.executemany("INSERT INTO docs VALUES (?,?,?,?,?,?,?,?)",
                    [(d["tracking_number"], d["make"], d["model"], d["series"], d["status"], d["kind"],
                      d["revision"], d["updated_utc"]) for d in docs])
    con.executemany("INSERT INTO serials VALUES (?,?)", [(s, d["tracking_number"]) for d in docs for s in d["serials"]])
    con.executemany("INSERT INTO serial_ranges VALUES (?,?,?)",
                    [(a, b, d["tracking_number"]) for d in docs for a, b in d["serial_ranges"]])
    con.executescript(
        """
        CREATE INDEX serials_serial ON serials(serial);
        CREATE INDEX ranges_first ON serial_ranges(first);
        CREATE VIEW lookup_help AS SELECT 'SELECT d.* FROM docs d JOIN serials s USING (tracking_number) WHERE s.serial = :sn '
          || 'UNION SELECT d.* FROM docs d JOIN serial_ranges r USING (tracking_number) '
          || 'WHERE :sn BETWEEN r.first AND r.last AND length(:sn) = length(r.first)' AS query;
        """
    )
    con.commit()
    con.execute("VACUUM")
    con.close()

    prev = {d["tracking_number"]: d for d in (previous or {}).get("docs", [])}
    cur = {d["tracking_number"]: d for d in summary}
    changes = {
        "generated_utc": now,
        "previous_generated_utc": (previous or {}).get("generated_utc"),
        "added": [cur[k] for k in sorted(set(cur) - set(prev))] if previous else [],
        "removed": [prev[k] for k in sorted(set(prev) - set(cur))] if previous else [],
        "status_changed": [{"tracking_number": k, "from": prev[k].get("status"), "to": cur[k]["status"]}
                           for k in sorted(set(cur) & set(prev)) if prev[k].get("status") != cur[k]["status"]],
    }
    (out / "changes.json").write_text(json.dumps(changes, indent=1), encoding="utf-8")

    manifest = {
        "name": "faa-remote-id-serials",
        "generated_utc": now,
        # Freshness contract: rebuilt daily; a watchdog re-runs the build if no run succeeded in 25 hours.
        # Treat the feed as stale once the clock passes stale_after_utc.
        "refresh_interval_minutes": 1440,
        "stale_after_utc": (dt.datetime.fromisoformat(now.replace("Z", "+00:00")) + dt.timedelta(hours=48))
        .isoformat().replace("+00:00", "Z"),
        "docs": len(docs),
        "by_status": {s: sum(1 for d in docs if d["status"] == s) for s in sorted({str(d["status"]) for d in docs})},
        "by_kind": {s: sum(1 for d in docs if d["kind"] == s) for s in sorted({str(d["kind"]) for d in docs})},
        "serials": sum(len(d["serials"]) for d in docs),
        "serial_ranges": sum(len(d["serial_ranges"]) for d in docs),
        "manufacturer_codes": len(mfr_codes),
        "serial_lookup_failed": failed,
        "files": {},
        "source": "FAA UAS Declaration of Compliance public listing (uasdoc.faa.gov); not an official FAA product",
        "license": "CC BY 4.0 for the compilation; FAA source data is public domain",
        "repository": REPO,
        "latest": REPO + "/releases/latest/download/",
        "premium": PREMIUM,
    }
    with open(db, "rb") as f, gzip.open(out / "remote-id.sqlite.gz", "wb", compresslevel=6) as g:
        while chunk := f.read(1 << 20):
            g.write(chunk)
    db.unlink()
    for name in ("docs.json", "docs.csv", "serials.json.gz", "mfr-codes.json", "remote-id.sqlite.gz", "changes.json"):
        b = (out / name).read_bytes()
        manifest["files"][name] = {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("docs", "by_status", "by_kind", "serials", "serial_ranges",
                                               "manufacturer_codes")}))
    print(f"changes: +{len(changes['added'])} -{len(changes['removed'])} status {len(changes['status_changed'])}; "
          f"serial lookups failed: {len(failed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

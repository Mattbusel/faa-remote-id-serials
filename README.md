# faa-remote-id-serials: which drone is that Remote ID serial number?

Every Remote ID Declaration of Compliance (DOC) the FAA lists, with the serial numbers and serial ranges each one covers, rebuilt daily into one SQLite file, JSON and CSV. A Remote ID receiver can turn a broadcast serial number into make and model with one local lookup, instead of crawling the FAA listing (hundreds of requests) or calling it once per drone it hears.

```
https://github.com/Mattbusel/faa-remote-id-serials/releases/latest/download/remote-id.sqlite.gz
```

| file | what is in it |
|---|---|
| `remote-id.sqlite.gz` | Tables `docs` (tracking number, make, model, series, status, kind, revision, updated), `serials` (exact serial numbers) and `serial_ranges` (first, last), indexed for lookups |
| `docs.json`, `docs.csv` | One row per DOC with its serial and range counts |
| `serials.json.gz` | Every DOC with its full serial list and ranges |
| `mfr-codes.json` | ANSI/CTA-2063-A manufacturer codes seen in the serials, mapped to makes |
| `changes.json` | DOCs added or removed and status changes since the previous build (an operator flying a drone whose DOC is rescinded is no longer compliant) |
| `manifest.json` | Counts, sha256 of every file |

## Look up a serial

```sh
curl -sL https://github.com/Mattbusel/faa-remote-id-serials/releases/latest/download/remote-id.sqlite.gz | gunzip > remote-id.sqlite
sqlite3 remote-id.sqlite "
  SELECT d.make, d.model, d.status FROM docs d JOIN serials s USING (tracking_number) WHERE s.serial = '1581A1234567890'
  UNION
  SELECT d.make, d.model, d.status FROM docs d JOIN serial_ranges r USING (tracking_number)
  WHERE '1581A1234567890' BETWEEN r.first AND r.last AND length(r.first) = length('1581A1234567890');"
```

Python (standard library):

```python
import gzip, sqlite3, urllib.request
url = "https://github.com/Mattbusel/faa-remote-id-serials/releases/latest/download/remote-id.sqlite.gz"
open("remote-id.sqlite", "wb").write(gzip.decompress(urllib.request.urlopen(url).read()))
db = sqlite3.connect("remote-id.sqlite")
def lookup(sn):
    return db.execute("""SELECT d.make, d.model, d.status FROM docs d JOIN serials s USING (tracking_number) WHERE s.serial = ?
                         UNION SELECT d.make, d.model, d.status FROM docs d JOIN serial_ranges r USING (tracking_number)
                         WHERE ? BETWEEN r.first AND r.last AND length(r.first) = length(?)""", (sn, sn, sn)).fetchall()
```

The manufacturer-code table alone (`mfr-codes.json`, a few KB) is on the `data` branch for browsers and microcontrollers: `https://raw.githubusercontent.com/Mattbusel/faa-remote-id-serials/data/mfr-codes.json`.

Packages that read this feed: Python `pip install remoteid` then `from remoteid import faa` (`faa.DocDb().lookup(serial)`, `faa.parse_serial(serial).makes`); JavaScript/TypeScript [`@tensorust/remote-id-serial`](https://jsr.io/@tensorust/remote-id-serial) on JSR; Rust [`remote-id-serial`](https://crates.io/crates/remote-id-serial).

In Rust, the [`remoteid`](https://crates.io/crates/remoteid) crate decodes the broadcasts (ASTM F3411 over Bluetooth and Wi-Fi) that carry these serial numbers.

## Beyond a lookup

A serial in the FAA list proves the model was declared compliant, not that the broadcast is honest. [UAS Pro](https://uas.tensorust.com/?channel=faa-remote-id-serials&utm_source=faa-remote-id-serials) joins every receiver you run, flags spoofed Remote ID (serials, positions and signal geometry that do not add up), checks each track against live FAA airspace and TFRs, and keeps the flight history with alerts.

## Source and licence

Built from the FAA UAS Declaration of Compliance public listing (uasdoc.faa.gov). Not an official FAA product. Code: MIT. Compiled data: CC BY 4.0 (attribute "faa-remote-id-serials"); the FAA source data is public domain.

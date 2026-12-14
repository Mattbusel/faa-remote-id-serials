"""Archive a directory of files as a new version of this repo's Zenodo record.

Usage: python .github/zenodo_snapshot.py <dir> <version>
Env:   ZENODO_TOKEN   personal access token (deposit:write, deposit:actions)
       ZENODO_RECORD  id of any published version of the record; empty creates a new record
Metadata comes from .zenodo.json at the repo root, with version and publication_date set here.
Standard library only. Safe to rerun: exits 0 if the latest version already has this version string,
and reuses a leftover draft from a failed run.
"""
import datetime
import json
import os
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request

API = "https://zenodo.org/api"


def call(method, url, body=None, data=None, ctype="application/json", length=None):
    if not url.startswith("http"):
        url = API + url
    headers = {"Authorization": "Bearer " + os.environ["ZENODO_TOKEN"], "Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode()
    if data is not None:
        headers["Content-Type"] = ctype
    if length is not None:
        headers["Content-Length"] = str(length)
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")


def must(result, what):
    status, payload = result
    if status >= 300:
        sys.exit(f"{what} failed: HTTP {status}: {str(payload)[:500]}")
    return payload


def main():
    folder, version = pathlib.Path(sys.argv[1]), sys.argv[2]
    files = sorted(p for p in folder.iterdir() if p.is_file())
    if not files:
        sys.exit(f"no files in {folder}")
    meta = json.loads(pathlib.Path(".zenodo.json").read_text(encoding="utf-8"))
    meta["version"] = version
    meta["publication_date"] = datetime.date.today().isoformat()

    record = os.environ.get("ZENODO_RECORD", "").strip()
    if record:
        latest = must(call("GET", f"/records/{record}/versions/latest"), "latest version")
        if latest.get("metadata", {}).get("version") == version:
            print(f"version {version} already published: https://doi.org/{latest['doi']}")
            return
        status, dep = call("POST", f"/deposit/depositions/{latest['id']}/actions/newversion")
        if status >= 300:  # usually a leftover draft from an earlier failed run
            dep = must(call("GET", f"/deposit/depositions/{latest['id']}"), "deposition")
        draft = must(call("GET", dep["links"]["latest_draft"]), "draft")
        for f in draft.get("files", []):
            must(call("DELETE", f"/deposit/depositions/{draft['id']}/files/{f['id']}"), "delete old file")
    else:
        draft = must(call("POST", "/deposit/depositions", body={}), "create record")

    bucket = draft["links"]["bucket"]
    for p in files:
        with open(p, "rb") as fh:
            must(call("PUT", f"{bucket}/{urllib.parse.quote(p.name)}", data=fh, ctype="application/octet-stream", length=p.stat().st_size), f"upload {p.name}")
        print(f"uploaded {p.name} ({p.stat().st_size} bytes)")
    must(call("PUT", f"/deposit/depositions/{draft['id']}", body={"metadata": meta}), "metadata")
    pub = must(call("POST", f"/deposit/depositions/{draft['id']}/actions/publish"), "publish")
    print(f"published version {version}: https://doi.org/{pub['doi']} (concept https://doi.org/{pub['conceptdoi']}, record id {pub['id']})")
    out = os.environ.get("GITHUB_STEP_SUMMARY")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write(f"Zenodo version {version}: https://doi.org/{pub['doi']} (concept https://doi.org/{pub['conceptdoi']})\n")


if __name__ == "__main__":
    main()

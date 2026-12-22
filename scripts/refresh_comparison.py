"""Generate a dated website comparison from one verified, published release.

The CLI only edits the requested comparison file. It never writes a dataset,
changes a release, pushes a branch or merges a pull request.
Run with: python -m scripts.refresh_comparison FAMILY
"""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from html import escape, unescape
import json
import lzma
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

import atomic_slim
import slim
import slim_json
from scripts import atomic_release_plan, audit_atomic_source, audit_json_field_selection
from scripts import json_release_plan, release_plan

REPO = "Dreadpool-87/MTGJSON-slim"
RELEASES = f"https://github.com/{REPO}/releases"
DOCS = Path(__file__).resolve().parents[1] / "docs"
# Prefix, manifest, official source, comparison filename.
FAMILIES = {
    "sqlite": ("slim-", "manifest.json", slim.UPSTREAM, "compare-allprintings-sqlite.html"),
    "json": ("json-slim-", "json-manifest.json", slim_json.SOURCE_URL, "compare-allprintings-json.html"),
    "atomic": ("atomic-slim-", "atomic-manifest.json", atomic_slim.SOURCE_URL, "compare-atomiccards.html"),
}
ROOT = "$.data.{setCode}"
UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.I)
ROW = re.compile(r'<tr><th scope="row"><code>(.*?)</code></th><td>✓ Included</td><td class="(kept|removed)">[^<]*</td></tr>')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def paths(path, value, found):
    """Match the existing AllPrintings inventory's grouped field notation."""
    if isinstance(value, dict):
        for key, child in value.items():
            if path == ROOT + ".booster":
                part = ".{boosterType}"
            elif path in (ROOT + ".booster.{boosterType}.sheets",
                          ROOT + ".booster.{boosterType}.boosters[].contents"):
                part = ".{sheet}"
            elif UUID.fullmatch(key):
                part = ".{uuid}"
            elif re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", key):
                part = "." + key
            else:
                part = "[" + json.dumps(key, ensure_ascii=False) + "]"
            found.add(path + part)
            paths(path + part, child, found)
    elif isinstance(value, list):
        for child in value:
            paths(path + "[]", child, found)


def scan_json(family, archive, raw, manifest, work):
    atomic = family == "atomic"
    if atomic:
        # The independent auditor accepts an unverified local package as input.
        # Supply a private copy; never edit the published manifest.
        local = dict(manifest, verified=False, independent_audit="PENDING")
        (work / "atomic-manifest.json").write_text(json.dumps(local))
        sidecar = work / "atomic-source.sha256"
        sidecar.write_text(manifest["upstream"]["sha256_xz"])
        audit_atomic_source.audit(archive, sidecar, raw, work, work / "atomic-audit.json")
    else:
        audit = audit_json_field_selection.audit(archive, raw, work / "json-audit.json")
        require(audit["status"] == "PASS" and audit["counts"] == manifest["counts"],
                "Independent JSON retention audit failed")
    meta = slim_json.read_meta(archive)
    with raw.open("rb") as stream:
        require(next(slim_json.streaming_parser().items(stream, "meta", use_float=True)) == meta,
                "Slim meta mismatch")
    for key in ("version", "date"):
        require(meta[key] == manifest["upstream"][key], "Source metadata mismatch")
    if atomic:
        before, after = {"$.data": "object"}, {"$.data": "object"}
        atomic_slim.walk("$.meta", meta, before)
        atomic_slim.walk("$.meta", meta, after)
        for _, records in atomic_slim.groups(archive, compressed=True):
            atomic_slim.walk("$.data.{name}", records, before)
        for _, records in atomic_slim.groups(raw):
            atomic_slim.walk("$.data.{name}", records, after)
        require(before == atomic_slim.load_contract()["expected_paths"], "Unexpected Atomic schema")
    else:
        before, after = {"$.data", "$.meta"}, {"$.data", "$.meta"}
        for found, groups in ((before, slim_json.source_sets(archive)), (after, slim_json.output_sets(raw))):
            paths("$.meta", meta, found)
            for _, group in groups:
                paths(ROOT, group, found)
    return set(before), set(after), {}


def columns(path):
    with closing(slim.connect(path)) as db:
        return {f"{table}.{field}" for table, in db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'")
            for field, in db.execute("SELECT name FROM pragma_table_xinfo(?)", (table,))}


def scan_sqlite(archive, raw, manifest, work):
    source = work / "source.sqlite"
    with lzma.open(archive, "rb") as src, source.open("xb") as dest:
        shutil.copyfileobj(src, dest)
    slim.verify(source, manifest["upstream"]["sqlite_sha256"])
    profile = json.loads(slim.DEFAULT_PROFILE_PATH.read_text())
    validation = slim.validate(raw, profile, source=source)
    require(slim.release_content(validation) == manifest["content"], "SQLite fingerprint mismatch")
    with closing(slim.connect(raw)) as db:
        meta = db.execute("SELECT date, version FROM meta").fetchall()
        require(meta == [(manifest["upstream"]["date"], manifest["upstream"]["version"])],
                "SQLite metadata mismatch")
        indexes = db.execute("SELECT count(*) FROM sqlite_schema WHERE type='index' AND sql IS NOT NULL").fetchone()[0]
    return columns(source), columns(raw), {"indexes": indexes}


def check_manifest(family, tag, manifest):
    upstream = manifest["upstream"]
    require(upstream["url"] == FAMILIES[family][2], "Wrong official source")
    day = date.fromisoformat(upstream["date"])
    version = upstream["version"]
    require(re.fullmatch(r"[0-9]+(?:[.][0-9]+)+[+]" + day.strftime("%Y%m%d"), version),
            "Unexpected snapshot version")
    if family == "sqlite":
        slim.verify(slim.DEFAULT_PROFILE_PATH, manifest["profile_sha256"])
        profile = json.loads(slim.DEFAULT_PROFILE_PATH.read_text())["version"]
        require(manifest["profile_version"] == profile, "SQLite profile mismatch")
        identity = release_plan._validated_content(manifest)["fingerprint"]
        expected = f"slim-{day}-{identity[:16]}"
        filename = f"AllPrintings-slim-{version}-profile-{profile}.sqlite"
    elif family == "atomic":
        expected = atomic_release_plan.release_tag(manifest)
        slim.verify(atomic_slim.CONTRACT, manifest["contract_sha256"])
        filename = f"AtomicCards-slim-{version}-{atomic_slim.PROFILE}.json"
    else:
        json_release_plan.validate_manifest(manifest)
        expected = f"json-slim-{day}-{manifest['data_sha256'][:16]}"
        filename = f"AllPrintings-slim-{version}-{slim_json.PROFILE}.json"
    require(tag == expected, "Manifest belongs to another release")
    asset = manifest["output"]["sqlite" if family == "sqlite" else "json"]
    require(asset["name"] == filename and type(asset["size_bytes"]) is int and asset["size_bytes"] > 0
            and re.fullmatch(r"[a-f0-9]{64}", asset["sha256"]), "Invalid raw asset")
    return asset


def asset_index(release):
    tag = release["tag_name"]
    assets = {}
    for asset in release["assets"]:
        name = asset["name"]
        require(name not in assets and re.fullmatch(r"[A-Za-z0-9+._-]+", name)
                and ".." not in name, "Unsafe or duplicate asset")
        require(asset["browser_download_url"] == f"{RELEASES}/download/{tag}/{quote(name, safe='')}"
                and asset["state"] == "uploaded" and type(asset["size"]) is int and asset["size"] > 0,
                "Invalid published asset")
        assets[name] = asset
    return assets


def choose_release(family, releases):
    prefix, manifest_name, _, _ = FAMILIES[family]
    candidates = []
    for r in releases:
        if not r["tag_name"].startswith(prefix) or r["draft"] is not False or r["prerelease"] is not False:
            continue
        tag = r["tag_name"]
        require(re.fullmatch(re.escape(prefix) + r"\d{4}-\d{2}-\d{2}-[a-f0-9]{16}", tag)
                and r["html_url"] == f"{RELEASES}/tag/{tag}", "Invalid release identity")
        published = datetime.strptime(r["published_at"], "%Y-%m-%dT%H:%M:%SZ")
        assets = asset_index(r)
        stems = [name for name in assets if name.endswith(".sqlite" if family == "sqlite" else ".json")
                 and name != manifest_name]
        if len(stems) != 1 or manifest_name not in assets:
            continue
        stem = stems[0]
        if all(stem + suffix + checksum in assets for suffix in ("", ".xz", ".zst", ".zip")
               for checksum in ("", ".sha256")):
            candidates.append((published, tag, r))
    require(candidates, f"No complete published {family} release")
    return max(candidates, key=lambda x: (x[0], x[1]))[2]


def list_releases():
    releases = []
    for page in range(1, 6):
        result = json.loads(subprocess.check_output(
            ["gh", "api", f"repos/{REPO}/releases?per_page=100&page={page}"], timeout=45))
        require(isinstance(result, list) and len(result) <= 100, "Invalid release listing")
        releases.extend(result)
        if len(result) < 100:
            return releases
    raise ValueError("Release listing exceeded five pages")


def fetch(url, dest):
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--proto", "=https", "--proto-redir", "=https",
                    "--max-time", "180", "--retry", "2", "--output", str(dest), url], check=True)


def get_asset(assets, name, dest):
    asset = assets[name]
    fetch(asset["browser_download_url"], dest)
    require(dest.stat().st_size == asset["size"], "Published asset size mismatch")
    digest = asset.get("digest", "")
    require(isinstance(digest, str) and digest.startswith("sha256:"), "Missing GitHub asset digest")
    slim.verify(dest, digest.removeprefix("sha256:"))


def source_hash(family, manifest):
    return manifest["upstream"]["archive_sha256" if family == "sqlite" else "sha256_xz"]


def read_checksum(path, filename, allow_bare=False):
    parts = path.read_text(encoding="ascii").strip().split()
    require(len(parts) in ((1, 2) if allow_bare else (2,)) and re.fullmatch(r"[a-fA-F0-9]{64}", parts[0])
            and (len(parts) == 1 or parts[1].lstrip("*") == filename), "Invalid checksum sidecar")
    return parts[0].lower()


def replace_once(text, pattern, value):
    result, count = re.subn(pattern, lambda _: value, text, flags=re.S)
    require(count == 1, "Comparison template changed: " + pattern)
    return result


def group(family, path, after):
    if family == "sqlite":
        table = path.split(".", 1)[0]
        return table + ("" if any(p.startswith(table + ".") for p in after) else " (table removed)")
    if family == "atomic":
        return "Card records" if path.startswith("$.data.{name}[].") else "Metadata and structure"
    if path.startswith(ROOT + ".cards[]."):
        return "Card"
    if path.startswith(ROOT + ".tokens[]."):
        return "Token"
    return "Set" if path.startswith(ROOT + ".") else "Metadata and root"


def render(family, page, manifest, tag, before, after, extras):
    require(before and after and after <= before, "Empty or unexpected retained inventory")
    old = dict((unescape(p), s == "kept") for p, s in ROW.findall(page))
    require(old, "Missing existing inventory")
    new = {p: p in after for p in before}
    # Summary copy is manually curated. A removed or reclassified field requires
    # a human review of the proposed summary; the workflow only opens a draft.
    diffs = {"added": sorted(new.keys() - old.keys()),
             "removed": sorted(old.keys() - new.keys()),
             "changed": sorted(p for p in new.keys() & old.keys() if new[p] != old[p])}
    day = date.fromisoformat(manifest["upstream"]["date"])
    version = manifest["upstream"]["version"]
    profile = manifest["profile_version"] if family == "sqlite" else manifest["profile"]
    stamp = f'<p>Source data from <time datetime="{day}">{day.day} {day:%B %Y}</time></p>'
    page = replace_once(page, r'<p>Source data from <time.*?</time></p>', stamp)
    page = replace_once(page, r'<summary>Technical (?:column|field) inventory \(\d+\)</summary>',
                        f'<summary>Technical {"column" if family == "sqlite" else "field"} inventory ({len(before)})</summary>')
    info = f"Source snapshot {escape(version)} · Slim profile {escape(str(profile))}."
    if family == "sqlite":
        tables, kept_tables = ({p.split(".", 1)[0] for p in values} for values in (before, after))
        info += (f" The Slim database keeps {len(after)} columns across {len(kept_tables)} of {len(tables)} tables"
                 f" and contains {extras['indexes']} explicit indexes. Columns of omitted tables are marked removed.")
    elif family == "atomic":
        info += " {name} groups dynamic card names. [] denotes an array item."
    page = replace_once(page, r'<p>Source snapshot .*?</p>', f"<p>{info}</p>")
    if family == "json":
        page = replace_once(page, r'<p>The inventory includes .*?</p>',
            '<p>Fields were observed anywhere in this snapshot. Optional fields may appear in only some records. '
            '<code>{setCode}</code>, <code>{uuid}</code>, <code>{boosterType}</code> and <code>{sheet}</code> '
            'group data-dependent object keys. <code>[]</code> denotes an array item.</p>') if '<p>The inventory includes ' in page else page
    grouped = defaultdict(list)
    for path in sorted(before):
        grouped[group(family, path, after)].append(path)
    order = {"json": ["Metadata and root", "Set", "Card", "Token"],
             "atomic": ["Card records", "Metadata and structure"]}.get(family, sorted(grouped))
    sections = []
    column = "Column" if family == "sqlite" else "Field"
    for title in order:
        if title not in grouped:
            continue
        lines = [f'<section><h3>{escape(title)}</h3>',
                 f'<table><thead><tr><th scope="col">{column}</th><th scope="col">Official</th>'
                 '<th scope="col">Slim</th></tr></thead><tbody>']
        for path in grouped[title]:
            status, label = ("kept", "✓ Kept") if path in after else ("removed", "✗ Removed")
            lines.append(f'<tr><th scope="row"><code>{escape(path)}</code></th><td>✓ Included</td>'
                         f'<td class="{status}">{label}</td></tr>')
        lines.append("</tbody></table></section>")
        sections.append("\n".join(lines))
    page = replace_once(page, r'<section><h3>.*?</tbody></table>\s*</section>(?=\s*</details>)', "\n".join(sections))
    require(dict((unescape(p), s == "kept") for p, s in ROW.findall(page)) == new,
            "Rendered inventory differs from scanned data")
    page = replace_once(page, r'(<p style="overflow-wrap:anywhere"><code>)[a-f0-9]{64}</code></p>',
                        f'<p style="overflow-wrap:anywhere"><code>{source_hash(family, manifest)}</code></p>')
    proof = (f'<p>The official source and published Slim file were checked against their release provenance. '
             'The full field inventory and retained data were verified against that source. '
             f'<a href="{RELEASES}/tag/{tag}">Compared Slim release</a>.</p>')
    page = replace_once(page,
        r'<p>(?:The profile validation checked|Inventory scanned|The independent audit compared|The official source and published Slim file).*?</p>',
        proof)
    return page, diffs


def generate(family, release, manifest, archive, raw, page, work):
    tag = release["tag_name"]
    asset = check_manifest(family, tag, manifest)
    assets = asset_index(release)
    require(assets[asset["name"]]["size"] == asset["size_bytes"] and
            assets[asset["name"]]["digest"] == "sha256:" + asset["sha256"], "Manifest/raw asset mismatch")
    slim.verify(archive, source_hash(family, manifest))
    require(raw.stat().st_size == asset["size_bytes"], "Raw size mismatch")
    slim.verify(raw, asset["sha256"])
    before, after, extras = (scan_sqlite(archive, raw, manifest, work) if family == "sqlite"
                            else scan_json(family, archive, raw, manifest, work))
    new, diff = render(family, page, manifest, tag, before, after, extras)
    return new, {"tag": tag, "official": len(before), "kept": len(after), **diff}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("family", choices=FAMILIES)
    parser.add_argument("--report", type=Path, help="Write the successful inventory report")
    parser.add_argument("--force", action="store_true", help="Recheck even if the page already identifies the release")
    args = parser.parse_args()
    family = args.family
    _, manifest_name, official, filename = FAMILIES[family]
    path = DOCS / filename
    page = path.read_text(encoding="utf-8")
    release = choose_release(family, list_releases())
    tag = release["tag_name"]
    old_tag, = re.findall(re.escape(RELEASES) + r'/tag/([a-z0-9-]+)"', page)
    require(old_tag.startswith(FAMILIES[family][0]), "Existing comparison has wrong release family")
    require(tag.removeprefix(FAMILIES[family][0])[:10] >=
            old_tag.removeprefix(FAMILIES[family][0])[:10], "Refusing an older source snapshot")
    if not args.force and tag == old_tag:
        print(f"SKIP: {filename} already compares {tag}")
        return
    with TemporaryDirectory() as folder:
        work = Path(folder)
        assets = asset_index(release)
        manifest_path = work / manifest_name
        get_asset(assets, manifest_name, manifest_path)
        manifest = json.loads(manifest_path.read_text())
        asset = check_manifest(family, tag, manifest)
        archive = work / official.rsplit("/", 1)[-1]
        checksum = work / (archive.name + ".sha256")
        fetch(official + ".sha256", checksum)
        require(read_checksum(checksum, archive.name, allow_bare=True) == source_hash(family, manifest),
                "Official snapshot no longer matches the published release; retain existing comparison")
        fetch(official, archive)
        slim.verify(archive, source_hash(family, manifest))
        raw = work / asset["name"]
        # Download the compact published XZ and verify the actual expanded raw digest.
        xz_entry = manifest["output"]["archive" if family == "sqlite" else "xz"]
        require(xz_entry["name"] == raw.name + ".xz", "Unexpected XZ asset name")
        xz = work / xz_entry["name"]
        get_asset(assets, xz.name, xz)
        slim.verify(xz, xz_entry["sha256"])
        require(xz.stat().st_size == xz_entry["size_bytes"], "XZ manifest size mismatch")
        for name, expected in ((raw.name, asset["sha256"]), (xz.name, xz_entry["sha256"])):
            sidecar = work / (name + ".sha256")
            get_asset(assets, sidecar.name, sidecar)
            require(read_checksum(sidecar, name) == expected, "Published checksum mismatch")
        with lzma.open(xz, "rb") as src, raw.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        new, report = generate(family, release, manifest, archive, raw, page, work)
        require(choose_release(family, list_releases())["tag_name"] == tag, "Release changed during audit")
        path.write_text(new, encoding="utf-8")
        if args.report:
            args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

"""Regression cases for automatic, read-only comparison generation."""
import hashlib
import json
import re
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import quote

from scripts import refresh_comparison as c


def release(family="json", day="2026-12-29", complete=True):
    prefix, manifest_name, _, _ = c.FAMILIES[family]
    tag = prefix + day + "-" + "a" * 16
    stem = "AllPrintings-slim-5.3.0+" + day.replace("-", "") + "-json-deckbuilding-1.0.json"
    if family == "sqlite":
        stem = stem.replace("-json-deckbuilding-1.0.json", "-profile-2.5.sqlite")
    if family == "atomic":
        stem = stem.replace("AllPrintings", "AtomicCards").replace("json-deckbuilding-1.0", "atomic-b1")
    names = [manifest_name, "MTGJSON_LICENSE.txt"] + [
        stem + ext + sidecar for ext in ("", ".xz", ".zip", ".zst") for sidecar in ("", ".sha256")]
    if not complete:
        names.pop()
    return dict(tag_name=tag, published_at=day + "T12:00:00Z", draft=False, prerelease=False,
                html_url=c.RELEASES + "/tag/" + tag,
                assets=[dict(name=n, size=1, state="uploaded", digest="sha256:" + "a" * 64,
                             browser_download_url=f"{c.RELEASES}/download/{tag}/{quote(n, safe='')}")
                        for n in names])


def json_manifest(r):
    asset = next(a for a in r["assets"] if a["name"].endswith("-json-deckbuilding-1.0.json"))
    day = r["tag_name"].removeprefix("json-slim-")[:10]
    return {"format": "AllPrintings-slim.json", "verified": True, "profile": "json-deckbuilding-1.0",
            "data_sha256": "a" * 64, "counts": {"sets": 1, "cards": 1, "tokens": 1},
            "upstream": {"date": day, "version": "5.3.0+" + day.replace("-", ""),
                         "url": c.FAMILIES["json"][2], "sha256_xz": "b" * 64},
            "output": {key: {"name": asset["name"] + ext, "size_bytes": 1, "sha256": "a" * 64}
                       for key, ext in (("json", ""), ("xz", ".xz"))}}


class ReleaseTests(unittest.TestCase):
    def test_select_latest_complete_same_family(self):
        older = release(day="2026-12-22")
        newer_incomplete = release(complete=False)
        draft = dict(release(day="2026-12-30"), draft=True)
        preview = dict(release(day="2026-12-31"), prerelease=True)
        self.assertIs(c.choose_release("json", [newer_incomplete, older, draft, preview, release("sqlite")]), older)

    def test_no_complete_release(self):
        with self.assertRaisesRegex(ValueError, "No complete"):
            c.choose_release("json", [release(complete=False)])

    def test_duplicate_and_external_assets_rejected(self):
        for change in ("duplicate", "redirect"):
            r = release()
            if change == "duplicate":
                r["assets"].append(r["assets"][0])
            else:
                r["assets"][0]["browser_download_url"] = "https://example.com/manifest.json"
            with self.subTest(change=change), self.assertRaises(ValueError):
                c.choose_release("json", [r])

    def test_manifest_tag_date_profile_and_filename(self):
        r = release()
        m = json_manifest(r)
        self.assertTrue(c.check_manifest("json", r["tag_name"], m)["name"].endswith(".json"))
        with self.assertRaisesRegex(ValueError, "another release"):
            c.check_manifest("json", release(day="2026-12-22")["tag_name"], m)
        for key, value in (("profile", "unknown"), ("verified", False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                c.check_manifest("json", r["tag_name"], dict(m, **{key: value}))

    def test_download_digest_is_checked(self):
        r = release()
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "manifest"
            with patch.object(c, "fetch", side_effect=lambda url, path: path.write_bytes(b"x")):
                with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                    c.get_asset(c.asset_index(r), "json-manifest.json", raw)

    def test_source_mismatch_fails_before_scan(self):
        r = release()
        m = json_manifest(r)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            archive, raw = work / "source.xz", work / "raw.json"
            archive.write_bytes(b"new source")
            raw.write_bytes(b"x")
            with patch.object(c, "scan_json") as scan, self.assertRaisesRegex(ValueError, "checksum mismatch"):
                c.generate("json", r, m, archive, raw, "", work)
            scan.assert_not_called()

    def test_corrupt_raw_fails_before_scan(self):
        r = release()
        m = json_manifest(r)
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            archive, raw = work / "source.xz", work / "raw.json"
            archive.write_bytes(b"source")
            m["upstream"]["sha256_xz"] = hashlib.sha256(b"source").hexdigest()
            raw.write_bytes(b"x")
            with patch.object(c, "scan_json") as scan, self.assertRaisesRegex(ValueError, "checksum mismatch"):
                c.generate("json", r, m, archive, raw, "", work)
            scan.assert_not_called()

    def test_upstream_advanced_keeps_existing_page(self):
        r = release(day="2099-12-29")
        manifest = json_manifest(r)
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp)
            filename = c.FAMILIES["json"][3]
            page = docs / filename
            old = (c.DOCS / filename).read_text()
            page.write_text(old)
            report = docs / "report.json"
            with patch.object(c, "DOCS", docs), patch.object(c, "list_releases", return_value=[r]), \
                    patch.object(c, "get_asset", side_effect=lambda assets, name, dest: dest.write_text(json.dumps(manifest))), \
                    patch.object(c, "fetch", side_effect=lambda url, dest: dest.write_text("0" * 64)) as fetch, \
                    patch("sys.argv", ["refresh_comparison", "json", "--force", "--report", str(report)]):
                with self.assertRaisesRegex(ValueError, "Official snapshot no longer matches"):
                    c.main()
                self.assertEqual(fetch.call_count, 1)
            self.assertEqual(page.read_text(), old)
            self.assertFalse(report.exists())

    def test_checksum_sidecar_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            check = Path(tmp) / "sidecar"
            check.write_text("a" * 64 + "  wrong.json")
            with self.assertRaises(ValueError):
                c.read_checksum(check, "right.json")
            check.write_text("a" * 64)
            self.assertEqual(c.read_checksum(check, "right.json", allow_bare=True), "a" * 64)


class InventoryTests(unittest.TestCase):
    def test_grouped_paths(self):
        found = set()
        c.paths(c.ROOT, {"booster": {"draft": {"sheets": {"rare": {
            "cards": {"12345678-1234-1234-1234-123456789abc": 1}}}}},
            "cards": [{"gameChangerCategory": "mana", "odd<key": "value"}]}, found)
        self.assertIn(c.ROOT + ".booster.{boosterType}.sheets.{sheet}.cards.{uuid}", found)
        self.assertIn(c.ROOT + ".cards[].gameChangerCategory", found)
        self.assertIn(c.ROOT + '.cards[]["odd<key"]', found)

    def test_render_add_remove_and_reclassify(self):
        page = (c.DOCS / c.FAMILIES["json"][3]).read_text()
        from html import unescape
        old = {unescape(p): status == "kept" for p, status in c.ROW.findall(page)}
        before = set(old)
        after = {p for p, flag in old.items() if flag}
        gone, changed = sorted(p for p, flag in old.items() if not flag)[:2]
        new = c.ROOT + '.cards[].new<&"field'
        before.remove(gone)
        before.add(new)
        after.add(new)
        after.add(changed)
        r = release()
        m = json_manifest(r)
        result, diff = c.render("json", page, m, r["tag_name"], before, after, {})
        self.assertEqual(diff, {"added": [new], "removed": [gone], "changed": [changed]})
        self.assertIn("29 December 2026", result)
        self.assertIn(c.RELEASES + "/tag/" + r["tag_name"], result)
        self.assertIn("new&lt;&amp;&quot;field", result)
        self.assertNotIn("<code>" + new + "</code>", result)
        again, diff = c.render("json", result, m, r["tag_name"], before, after, {})
        self.assertEqual(result, again)
        self.assertFalse(any(diff.values()))

    def test_unexpected_slim_field_or_broken_template(self):
        r = release()
        m = json_manifest(r)
        page = (c.DOCS / c.FAMILIES["json"][3]).read_text()
        with self.assertRaisesRegex(ValueError, "unexpected retained"):
            c.render("json", page, m, r["tag_name"], {"$.meta"}, {"$.meta", "$.bogus"}, {})
        with self.assertRaises(ValueError):
            c.render("json", page.replace("Source data from", "Edited template"), m, r["tag_name"],
                     {"$.meta"}, {"$.meta"}, {})

    def test_main_skips_current_and_refuses_rollback(self):
        page = (c.DOCS / c.FAMILIES["json"][3]).read_text()
        old_tag, = re.findall(c.RELEASES + r'/tag/([a-z0-9-]+)"', page)
        r = release(day="2026-12-22")
        r["tag_name"] = old_tag
        with patch.object(c, "list_releases", return_value=[r]), patch.object(c, "choose_release", return_value=r), \
                patch.object(c, "fetch") as fetch, patch("sys.argv", ["refresh_comparison", "json"]):
            c.main()
            fetch.assert_not_called()
        r["tag_name"] = release(day="2026-12-21")["tag_name"]
        with patch.object(c, "list_releases", return_value=[r]), patch.object(c, "choose_release", return_value=r), \
                patch.object(c, "fetch") as fetch, patch("sys.argv", ["refresh_comparison", "json"]):
            with self.assertRaisesRegex(ValueError, "older source"):
                c.main()
            fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()

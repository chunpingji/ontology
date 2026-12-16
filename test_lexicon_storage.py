"""Regression tests for dictionary bootstrap, upgrade and isolated activation."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend import lexicon_seed, standards, vocabulary
from backend.api import app
from backend.documents import digest
from backend.store import database, initialize, pack


class LexiconStorageTests(unittest.TestCase):
    root = "/api/libraries/research/lexicons"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        env = patch.dict(os.environ, WORKBENCH_DB=str(self.directory / "test.db"))
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def item(self, key, lib="research"):
        items = self.client.get(f"/api/libraries/{lib}/lexicons").json()["items"]
        return next(item for item in items if item["id"] == key)

    def test_restart_reads_only_database_and_preserves_original_evidence(self):
        initialize()
        with database() as con:
            pinned = vocabulary.pin(con, "vet", "research")
            self.assertEqual(
                con.execute("SELECT count(*) FROM lexicon_sources").fetchone()[0], 6
            )
            self.assertEqual(
                dict(con.execute("SELECT lexicon,entry_count FROM lexicon_editions")),
                {
                    "thu-med": 18749,
                    "pharma": 375,
                    "human": 67,
                    "veterinary": 157,
                    "pk": 6,
                    "mesh-pk": 58,
                },
            )
        raw = (lexicon_seed.SOURCE_DIR / "pk-aliases-zh.txt").read_bytes()
        with patch.object(lexicon_seed, "install", side_effect=AssertionError):
            initialize()
            self.assertEqual(self.client.get("/api/assets/glossary").content, raw)
            item = self.item("pk")
            self.assertEqual(item["versions"][0]["source_digest"], digest(raw))
            url = self.root + "/pk/editions/" + item["edition"] + "/source"
            self.assertEqual(self.client.get(url).content, raw)
            self.assertEqual(
                self.client.get(url.replace("/pk/", "/pharma/")).status_code, 404
            )
            with database() as con:
                self.assertEqual(vocabulary.pin(con, "vet", "research"), pinned)
                codes = {}
                forms, _ = vocabulary.resolve(con, pinned, [], codes)
                self.assertEqual(dict(forms)["药动学"], "NOUN")
                self.assertEqual(
                    codes["bioavailability"][0][1:3],
                    ("D001682", "Biological Availability"),
                )

    def test_renamed_source_round_trip_uses_stored_parser(self):
        initialize()
        with patch.object(lexicon_seed, "MANIFEST", self.directory / "absent.json"):
            for item in self.client.get(self.root).json()["items"]:
                with self.subTest(key=item["id"]):
                    raw = self.client.get(
                        f"{self.root}/{item['id']}/editions/{item['edition']}/source"
                    ).content
                    ext = Path(item["versions"][0]["source_name"]).suffix
                    response = self.client.post(
                        self.root + "/platform",
                        data={"key": item["id"], "source": "重传"},
                        files={"file": ("改名" + ext, raw)},
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["existing"], 1)

    def test_legacy_upgrade_missing_and_changed_files_no_version_drift(self):
        initialize()
        with database(True) as con:
            con.execute("DELETE FROM migrations WHERE name='lexicon-sources-v1'")
            con.execute("DROP TABLE lexicon_defaults")
            con.execute("DROP TABLE lexicon_sources")
            rows = pack([["新写法", "", "", "", ""]])
            later = vocabulary.save_edition(
                con, "pharma", 1, rows, digest(rows.encode()), {}
            )
            con.execute("""INSERT INTO lexicon_settings
                SELECT 'vet',lexicon,id,0,1,7 FROM lexicon_editions
                WHERE lexicon='pharma' AND number=1""")
            before = con.execute(
                "SELECT * FROM lexicon_editions ORDER BY id"
            ).fetchall()
        (self.directory / "pk-aliases-zh.txt").write_bytes(b"altered")
        with patch.object(lexicon_seed, "SOURCE_DIR", self.directory):
            with self.assertLogs(lexicon_seed.log, level="WARNING"):
                initialize()
        self.assertEqual(self.client.get("/api/assets/glossary").status_code, 404)
        for _ in range(2):
            initialize(install_lexicons=True)
            initialize()
        with database() as con:
            self.assertEqual(
                con.execute("SELECT * FROM lexicon_editions ORDER BY id").fetchall(),
                before,
            )
            self.assertEqual(
                con.execute("SELECT count(*) FROM lexicon_sources").fetchone()[0], 6
            )
        item = self.item("pharma")
        self.assertEqual(
            (item["number"], item["enabled"], item["suppress"], item["revision"]),
            (1, False, True, 7),
        )
        self.assertEqual(self.item("pharma", "quality")["edition"], later)
        self.assertTrue(self.item("veterinary")["enabled"])
        self.assertIsNone(item["versions"][0]["source_digest"])
        self.assertTrue(item["versions"][1]["source_digest"])

    def test_empty_bootstrap_and_explicit_recovery(self):
        with patch.object(lexicon_seed, "SOURCE_DIR", self.directory):
            with self.assertLogs(lexicon_seed.log, level="WARNING"):
                initialize()
        initialize()
        self.assertEqual(self.client.get(self.root).json()["items"], [])
        initialize(install_lexicons=True)
        self.assertEqual(len(self.client.get(self.root).json()["items"]), 6)

    def test_automatic_reference_install_is_not_repeated(self):
        initialize()
        with patch.object(standards, "manifest", return_value=[]) as manifest:
            standards.install_references(once=True)
            standards.install_references(once=True)
            manifest.assert_called_once()
            standards.install_references()
            self.assertEqual(manifest.call_count, 2)

    def test_platform_upload_and_activation_are_separate(self):
        initialize()

        def upload(text, key="", token=""):
            return self.client.post(
                self.root + "/platform",
                data=dict(title="风机术语", source="设备手册", key=key, token=token),
                files={"file": ("设备.tsv", text.encode())},
            )

        first, second = "蓝环风阀\t设备", "双环风阀\t设备"
        token = upload(first).json()["token"]
        self.assertEqual(upload(second, token=token).status_code, 409)
        self.assertEqual(len(self.client.get(self.root).json()["items"]), 6)
        saved = upload(first, token=token).json()
        key, v1 = saved["key"], saved["edition"]
        self.assertFalse(self.item(key)["enabled"])
        url = self.root + "/" + key
        setting = dict(edition=v1, enabled=True, suppress=False, revision=0)
        self.assertEqual(
            self.client.post(url + "/settings", json=setting).status_code, 200
        )
        with database() as con:
            old = vocabulary.pin(con, "vet", "research")
        preview = upload(second, key).json()
        v2 = upload(second, key, preview["token"]).json()["edition"]
        self.assertEqual(upload(second, key, preview["token"]).status_code, 409)
        self.assertEqual(upload(second, key).json()["existing"], 2)
        self.assertEqual(self.item(key)["edition"], v1)
        self.assertFalse(self.item(key, "quality")["enabled"])
        self.assertEqual(
            self.client.get(f"{url}/editions/{v1}/source").content, first.encode()
        )
        self.assertEqual(
            self.client.get(f"{url}/editions/{v2}/source").content, second.encode()
        )
        setting.update(edition=v2, revision=1)
        self.assertEqual(
            self.client.post(url + "/settings", json=setting).status_code, 200
        )
        with database() as con:
            new = vocabulary.pin(con, "vet", "research")
            self.assertIn(("蓝环风阀", ""), vocabulary.resolve(con, old, [])[0])
            self.assertIn(("双环风阀", ""), vocabulary.resolve(con, new, [])[0])
        before = self.item("pharma")["edition"]
        upload(
            second, "pharma", upload(second, "pharma").json()["token"]
        ).raise_for_status()
        self.assertEqual(self.item("pharma")["edition"], before)
        self.assertEqual(self.item("pharma", "quality")["edition"], before)

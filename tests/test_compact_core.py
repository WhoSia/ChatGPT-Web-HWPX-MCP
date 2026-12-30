"""Contract and round-trip tests for the compact surface's shared helpers.

``hwpx_mcp.interfaces.compact_core`` is the app object the eighteen
``HWPX_SURFACE=compact`` tools call. These tests pin the helper names the
compact tools look up by attribute, the legacy revision default, the digest
refresh, and one create → inline edit → restore → delivery round trip against
an in-memory revision store and a real HWPX package.
"""
from __future__ import annotations

import ast
import copy
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import server as core
from hwpx_mcp.interfaces import compact_core

APP_CONTRACT = (
    "core",
    "_owned_document",
    "_refresh_metadata",
    "_delivery_after_commit",
    "apply_edits",
    "apply_inline_edits",
    "apply_table_edits",
    "apply_annotation_apparatus",
    "apply_advanced_table_edits",
    "restore_document_revision",
    "create_document_from_plan",
    "create_rich_document_and_deliver",
    "build_document_map",
    "build_formatting_map",
    "build_inline_map",
    "build_table_map",
    "build_object_map",
    "build_equation_map",
)


class MemoryRevisions:
    """Test double only; production continues to use encrypted Postgres custody."""

    mode = "test-memory"

    def __init__(self):
        self.rows = {}

    def put_revision(self, **kwargs):
        doc_id, revision = kwargs["document_id"], kwargs["revision"]
        current = self.load_current(doc_id)
        if current and revision == current["revision"] and hashlib.sha256(kwargs["data"]).hexdigest() == current["sha256"]:
            return {"revision": revision, "idempotent_replay": True}
        if kwargs["expected_revision"] != (current["revision"] if current else 0):
            raise RuntimeError("Revision CAS conflict")
        self.rows[(doc_id, revision)] = {
            "document_id": doc_id, "revision": revision, "metadata": copy.deepcopy(kwargs["metadata"]),
            "bytes": kwargs["data"], "sha256": hashlib.sha256(kwargs["data"]).hexdigest(),
            "owner_subject": kwargs["owner_subject"], "expires_at_epoch": kwargs["expires_at_epoch"],
        }
        return {"revision": revision}

    def load_current(self, doc_id, **kwargs):
        rows = [v for (key, _), v in self.rows.items() if key == doc_id]
        return copy.deepcopy(max(rows, key=lambda r: r["revision"])) if rows else None

    def load_revision(self, doc_id, revision):
        return copy.deepcopy(self.rows.get((doc_id, revision)))

    def cleanup_expired(self):
        return 0

    def delete_document(self, doc_id):
        keys = [k for k in self.rows if k[0] == doc_id]
        for key in keys:
            del self.rows[key]
        return bool(keys)


class AppContractTest(unittest.TestCase):
    def test_every_helper_the_compact_tools_look_up_exists(self):
        missing = [name for name in APP_CONTRACT if not hasattr(compact_core, name)]
        self.assertEqual(missing, [])

    def test_compact_modules_do_not_import_the_legacy_server(self):
        root = Path(__file__).resolve().parents[1] / "hwpx_mcp" / "interfaces"
        for name in ("compact_core.py", "compact_server.py", "p418_host_review.py"):
            tree = ast.parse((root / name).read_text(encoding="utf-8"))
            imported = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
            self.assertNotIn("server_p2", imported, name)


class MetadataTest(unittest.TestCase):
    def test_update_metadata_digests_records_validation_and_map_digests(self):
        metadata = {}
        compact_core._update_metadata_digests(
            metadata,
            {"sha256": "a", "bytes": 3},
            {"semantic_sha256": "s", "structure_sha256": "t"},
            {"formatting_sha256": "f"},
            {"inline_text_sha256": "i", "inline_structure_sha256": "j"},
            {"table_structure_sha256": "ts", "table_format_sha256": "tf", "table_object_sha256": "to"},
            {"object_structure_sha256": "os", "object_geometry_sha256": "og", "media_custody_sha256": "mc"},
            {"equation_structure_sha256": "es", "equation_geometry_sha256": "eg",
             "equation_script_custody_sha256": "ec"},
        )
        self.assertEqual(metadata["sha256"], "a")
        self.assertEqual(metadata["bytes"], 3)
        self.assertEqual(metadata["semantic_sha256"], "s")
        self.assertEqual(metadata["structure_sha256"], "t")
        self.assertEqual(metadata["formatting_sha256"], "f")
        self.assertEqual(metadata["inline_structure_sha256"], "j")
        self.assertEqual(metadata["table_object_sha256"], "to")
        self.assertEqual(metadata["media_custody_sha256"], "mc")
        self.assertEqual(metadata["equation_script_custody_sha256"], "ec")

    def test_owned_document_starts_legacy_metadata_at_revision_one(self):
        writes = []
        metadata = {"owner_subject": "owner"}
        with patch.object(core, "_load_metadata", return_value=metadata), \
             patch.object(core, "_require_owner", return_value="owner"), \
             patch.object(core, "_paths", return_value=(Path("/tmp/x.hwpx"), Path("/tmp/x.json"))), \
             patch.object(core, "_write_metadata", side_effect=lambda doc_id, data: writes.append(dict(data))):
            loaded, path = compact_core._owned_document("doc_legacy")
        self.assertEqual(loaded["revision"], 1)
        self.assertEqual(writes, [{"owner_subject": "owner", "revision": 1}])
        self.assertEqual(path, Path("/tmp/x.hwpx"))


class RoundTripTest(unittest.TestCase):
    plan = {"preset": "school-report", "blocks": [
        {"id": "title", "type": "title", "text": "앱 계약 검증"},
        {"id": "body", "type": "paragraph", "text": "첫 번째 본문"},
    ]}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = MemoryRevisions()
        for name, value in {
            "OBJECT_DIR": Path(self.tmp.name), "DOCUMENT_STORE": self.store,
            "DOWNLOAD_SECRET": "test-only-secret-not-production",
            "_caller_subject": lambda: "owner",
        }.items():
            patcher = patch.object(core, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_create_inline_edit_restore_and_deliver(self):
        created = compact_core.create_document_from_plan(self.plan, "계약.hwpx")
        document_id = created["document_id"]
        path, _ = core._paths(document_id)
        paragraph = next(p for p in compact_core.build_inline_map(path)["paragraphs"]
                         if "첫 번째" in p["inline_text"])
        start = paragraph["inline_text"].index("첫 번째")

        edited = compact_core.apply_inline_edits(document_id, 1, [{
            "op": "replace_inline_text", "target": paragraph["locator"],
            "start": start, "end": start + 4, "text": "수정한", "expected_text": "첫 번째",
        }])
        self.assertEqual((edited["revision_before"], edited["revision_after"]), (1, 2))
        self.assertIn("수정한 본문",
                      [p["inline_text"] for p in compact_core.build_inline_map(path)["paragraphs"]])
        self.assertEqual(self.store.load_current(document_id)["revision"], 2)

        restored = compact_core.restore_document_revision(document_id, 1, 2)
        self.assertEqual(restored["recovered_from_revision"], 1)
        self.assertEqual(restored["revision_after"], 3)
        self.assertIn("첫 번째 본문",
                      [p["inline_text"] for p in compact_core.build_inline_map(path)["paragraphs"]])

        delivered = compact_core._delivery_after_commit(document_id, 3, 900, "contract-test")
        self.assertFalse(delivered.is_error)
        self.assertEqual(delivered.structured_content["transaction"], "COMMITTED")
        self.assertEqual(delivered.structured_content["workflow"], "contract-test")

    def test_delivery_failure_keeps_the_commit_and_reports_retry(self):
        created = compact_core.create_document_from_plan(self.plan, "계약.hwpx")
        document_id = created["document_id"]
        with patch.object(compact_core, "export_revision", side_effect=RuntimeError("temporary")):
            result = compact_core._delivery_after_commit(document_id, 1, 900, "contract-test")
        self.assertTrue(result.is_error)
        self.assertEqual(result.structured_content["transaction"], "COMMITTED")
        self.assertEqual(result.structured_content["delivery_status"], "RETRY_DELIVERY_ONLY")
        self.assertEqual(self.store.load_current(document_id)["revision"], 1)


if __name__ == "__main__":
    unittest.main()

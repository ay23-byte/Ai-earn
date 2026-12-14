"""T044–T047: artifact storage, real content, and cross-owner isolation."""
from __future__ import annotations

import hashlib
import unittest

from tests import private_temp_directory

from ai_earn.generation.artifacts import (
    MAX_READ_BYTES,
    GeneratedArtifactStoreError,
    GeneratedArtifacts,
)
from ai_earn.generation.inspection import (
    GenerationNotFound,
    diff_generations,
    generation_row,
    history,
    reader_for,
)
from ai_earn.storage.artifact_store import LocalArtifactStore

_OWNER = "a" * 32
_OTHER = "c" * 32
_GEN = "b" * 32
_GEN2 = "d" * 32


def _project() -> dict[str, bytes]:
    """A project with real, identifiable content (not placeholders)."""
    return {
        "app.py": b'def calculate_portfolio_value(holdings):\n    return sum(h["value"] for h in holdings)\n',
        "app/api.py": b"def list_products():\n    return [{'id': 1, 'name': 'Course'}]\n",
        "app/static/styles.css": b"body { margin: 0; }\n",
        "tests/test_generated_application.py": b"import unittest\n\nclass T(unittest.TestCase):\n    pass\n",
        "README.md": b"# Portfolio Tracker\n",
    }


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.root = private_temp_directory(self)
        self.store = LocalArtifactStore(base_dir=self.root / "artifacts")
        self.artifacts = GeneratedArtifacts(self.store)
        self.manifest = self.artifacts.store_generation(
            owner_id=_OWNER, generation_id=_GEN, files=_project()
        )


class StorageTests(_Base):
    """T044: generation-scoped storage with stable, content-derived hashes."""

    def test_manifest_hashes_match_the_bytes_actually_stored(self) -> None:
        for record in self.manifest.records:
            content, digest = self.artifacts.read_file(
                owner_id=_OWNER, generation_id=_GEN, path=record.path
            )
            self.assertEqual(hashlib.sha256(content).hexdigest(), record.sha256)
            self.assertEqual(digest, record.sha256)

    def test_refs_agree_with_the_store_and_survive_a_reload(self) -> None:
        """A ref must come from the store, not be reconstructed by us.

        Refs differ per backend (absolute path, ``mem://`` key, ``s3://`` URI), so
        a generation that rebuilt them itself would work on one backend and fail
        on the others. Reading the manifest back must also yield the same refs.
        """
        stored = self.manifest.refs["app/api.py"]
        expected = self.store.ref_for(
            _OWNER, GeneratedArtifacts.namespace(_OWNER, _GEN), "app_Uapi.py"
        )
        self.assertEqual(stored, expected)
        reloaded = self.artifacts.manifest(owner_id=_OWNER, generation_id=_GEN)
        self.assertEqual(reloaded.refs, self.manifest.refs)

    def test_modified_file_diff_uses_real_stored_content(self) -> None:
        """The diff must show the authored change, read back from storage.

        ``reader_for`` is the wiring between storage and the diff; going through it
        (rather than a stub reader) is what proves the text a reviewer sees is the
        text that was actually stored.
        """
        before = b"def total(rows):\n    return 0\n"
        after = b"def total(rows):\n    return sum(rows)\n"
        first = self.artifacts.store_generation(
            owner_id=_OWNER, generation_id=_GEN, files={"app.py": before}
        )
        second = self.artifacts.store_generation(
            owner_id=_OWNER, generation_id=_GEN2, files={"app.py": after}
        )
        result = diff_generations(
            left=first,
            right=second,
            read_left=reader_for(self.artifacts, _OWNER, _GEN),
            read_right=reader_for(self.artifacts, _OWNER, _GEN2),
        )
        entry = next(e for e in result["files"] if e["path"] == "app.py")
        self.assertEqual(entry["status"], "modified")
        self.assertIn("+    return sum(rows)", entry["diff"])
        self.assertIn("-    return 0", entry["diff"])

    def test_identical_content_produces_identical_hashes(self) -> None:
        """Two generations of the same content must diff as ``unchanged``."""
        again = self.artifacts.store_generation(
            owner_id=_OWNER, generation_id=_GEN2, files=_project()
        )
        left = self.manifest
        right = again
        result = diff_generations(
            left=left, right=right, read_left=lambda p: b"", read_right=lambda p: b""
        )
        statuses = {entry["path"]: entry["status"] for entry in result["files"]}
        self.assertTrue(statuses, "the diff must report the files")
        self.assertEqual(set(statuses.values()), {"unchanged"})
        self.assertEqual(result["summary"]["unchanged"], len(_project()))

    def test_a_generation_is_scoped_under_its_owner(self) -> None:
        """The stored ref must live under the owner's own directory."""
        ref = self.manifest.refs["app.py"]
        owner_root = str(self.store.root_dir() / _OWNER)
        self.assertTrue(ref.startswith(owner_root), ref)
        self.assertIn(_GEN, ref)

    def test_empty_project_is_refused(self) -> None:
        with self.assertRaises(GeneratedArtifactStoreError):
            self.artifacts.store_generation(owner_id=_OWNER, generation_id="e" * 32, files={})

    def test_manifest_is_written_last_so_a_partial_generation_is_invisible(self) -> None:
        """No manifest means not inspectable, rather than a partial file listing."""
        orphan = "f" * 32
        self.store.put_bytes(_OWNER, self.artifacts.namespace(_OWNER, orphan), "app.py", b"x")
        with self.assertRaises(GeneratedArtifactStoreError):
            self.artifacts.manifest(owner_id=_OWNER, generation_id=orphan)


class ContentHonestyTests(_Base):
    """T045: the file route returns real authored source, not placeholders."""

    def test_authored_function_name_round_trips_byte_for_byte(self) -> None:
        content, _ = self.artifacts.read_file(
            owner_id=_OWNER, generation_id=_GEN, path="app.py"
        )
        self.assertIn(b"calculate_portfolio_value", content)
        self.assertEqual(content, _project()["app.py"])

    def test_nested_paths_round_trip(self) -> None:
        content, _ = self.artifacts.read_file(
            owner_id=_OWNER, generation_id=_GEN, path="app/static/styles.css"
        )
        self.assertEqual(content, _project()["app/static/styles.css"])

    def test_unknown_file_is_refused(self) -> None:
        with self.assertRaises(GeneratedArtifactStoreError):
            self.artifacts.read_file(owner_id=_OWNER, generation_id=_GEN, path="app/secret.py")

    def test_tampered_file_is_refused_rather_than_served(self) -> None:
        """A file whose bytes no longer match its manifest hash must not be served."""
        self.store.put_bytes(
            _OWNER, self.artifacts.namespace(_OWNER, _GEN), "app.py", b"tampered"
        )
        with self.assertRaises(GeneratedArtifactStoreError) as ctx:
            self.artifacts.read_file(owner_id=_OWNER, generation_id=_GEN, path="app.py")
        self.assertIn("manifest", str(ctx.exception).lower())

    def test_read_cap_is_enforced(self) -> None:
        big = b"x" * (MAX_READ_BYTES + 10)
        self.artifacts.store_generation(
            owner_id=_OWNER, generation_id=_GEN2, files={"big.py": big}
        )
        # The cap is on the record size, so the file is refused without being read.
        with self.assertRaises(GeneratedArtifactStoreError) as ctx:
            self.artifacts.read_file(owner_id=_OWNER, generation_id=_GEN2, path="big.py")
        self.assertIn("read cap", str(ctx.exception))


class PathConfinementTests(_Base):
    """T044/T047: traversal and absolute paths are refused at the store."""

    def test_traversal_paths_are_refused_on_write(self) -> None:
        for bad in ("../escape.py", "app/../../escape.py", "/etc/passwd", "C:\\x", "app//x.py"):
            with self.subTest(path=bad):
                with self.assertRaises(Exception):
                    self.artifacts.store_generation(
                        owner_id=_OWNER, generation_id="9" * 32, files={bad: b"x"}
                    )

    def test_traversal_paths_are_refused_on_read(self) -> None:
        for bad in ("../../etc/passwd", "/etc/passwd", "app/../../../x"):
            with self.subTest(path=bad):
                with self.assertRaises(Exception):
                    self.artifacts.read_file(owner_id=_OWNER, generation_id=_GEN, path=bad)

    def test_owner_identifier_cannot_escape_the_namespace(self) -> None:
        for bad_owner in ("../other", "a/b", "..", ""):
            with self.subTest(owner=bad_owner):
                with self.assertRaises(GeneratedArtifactStoreError):
                    self.artifacts.namespace(bad_owner, _GEN)


class CrossOwnerIsolationTests(_Base):
    """T047: a second owner sees nothing, and cannot tell it apart from absent."""

    def test_other_owner_cannot_read_the_manifest(self) -> None:
        with self.assertRaises(GeneratedArtifactStoreError):
            self.artifacts.manifest(owner_id=_OTHER, generation_id=_GEN)

    def test_other_owner_cannot_read_a_file(self) -> None:
        with self.assertRaises(GeneratedArtifactStoreError):
            self.artifacts.read_file(owner_id=_OTHER, generation_id=_GEN, path="app.py")

    def test_absent_and_not_owned_are_indistinguishable(self) -> None:
        not_owned = None
        absent = None
        try:
            self.artifacts.manifest(owner_id=_OTHER, generation_id=_GEN)
        except GeneratedArtifactStoreError as exc:
            not_owned = str(exc)
        try:
            self.artifacts.manifest(owner_id=_OTHER, generation_id="7" * 32)
        except GeneratedArtifactStoreError as exc:
            absent = str(exc)
        self.assertEqual(not_owned, absent)


class InspectionScopeTests(unittest.TestCase):
    """T047: the SQL scope, not a Python filter, decides what is visible."""

    def setUp(self) -> None:
        from tests.test_generation_durability import _Store, _request

        self.store = _Store(private_temp_directory(self))
        from ai_earn.generation.jobs import accept_generation

        self.accepted = accept_generation(self.store.state, self.store.jobs, _request())

    def test_owner_reads_their_own_generation(self) -> None:
        with self.store.state.transaction() as conn:
            row = generation_row(conn, "a" * 32, self.accepted.generation_id)
        self.assertEqual(row["generation_id"], self.accepted.generation_id)

    def test_another_owner_gets_not_found_not_forbidden(self) -> None:
        with self.store.state.transaction() as conn:
            with self.assertRaises(GenerationNotFound):
                generation_row(conn, _OTHER, self.accepted.generation_id)

    def test_history_is_owner_scoped(self) -> None:
        spec_id = self.store_spec_id()
        with self.store.state.transaction() as conn:
            mine = history(conn, "a" * 32, spec_id)
        with self.store.state.transaction() as conn:
            theirs = history(conn, _OTHER, spec_id)
        self.assertEqual(len(mine), 1)
        self.assertEqual(theirs, [])

    def store_spec_id(self) -> str:
        with self.store.state.transaction() as conn:
            row = conn.execute(
                "SELECT specification_id FROM product_generations WHERE id=?",
                (self.accepted.generation_id,),
            ).fetchone()
        return str(row[0])


if __name__ == "__main__":
    unittest.main()

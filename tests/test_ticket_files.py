"""Regression checks for local worker evidence. All inputs are synthetic."""

import hashlib
import json

import pytest

from paper2trial import _ticket_files
from paper2trial import tickets
from paper2trial.tickets import (
    StaleEvidenceError,
    StaleLeaseError,
    TicketStore,
    ValidationError,
    evidence_digest,
    file_revision,
)


def ticket():
    return dict(
        id="T1",
        line="toy",
        question="Does the parser accept a basic line?",
        priority=1,
        deliverable="Source and numeric example",
        evidence_paths=["src/模型.py", "case.json"],
        depends_on=[],
    )


def source(root):
    folder = root / "src"
    folder.mkdir()
    (folder / "模型.py").write_text("raise AssertionError('never run')\n", encoding="utf8")
    (root / "case.json").write_text('{"x":[1,2]}', encoding="utf8")


def claim(store, role):
    return store.claim(role, role + "r", authorized=True, remaining_percent=87)


def submit(store, lease, root):
    return store.complete_files(
        lease["id"],
        lease["role"],
        lease["worker"],
        lease["lease_token"],
        root=root,
        evidence="checked",
        target_revision=lease["execution_revision"],
        target_digest=lease["execution_digest"],
    )


def test_stable_bytes_and_no_execution(tmp_path):
    source(tmp_path)
    paths = ticket()["evidence_paths"]
    manifest = b""
    for name in sorted(paths):
        fingerprint = hashlib.sha256((tmp_path / name).read_bytes()).hexdigest()
        manifest += json.dumps([name, fingerprint], ensure_ascii=False).encode("utf8")
    value = file_revision(tmp_path, paths)
    assert value == hashlib.sha256(manifest).hexdigest()
    assert value == file_revision(tmp_path, reversed(paths))
    assert not list(tmp_path.rglob("*.pyc"))
    (tmp_path / "case.json").write_bytes(b'{"x":[1,2]}\n')
    assert value != file_revision(tmp_path, paths)


@pytest.mark.parametrize(
    "name,content",
    [
        ("module.py", b"def SECRET(:\n pass"),
        ("t.pyi", b"return 'SECRET'"),
        ("data.json", b'{"x":1,"x":{"SECRET":2}}'),
        ("data.json", b'{"x":{"y":1,"y":1}}'),
        ("data.json", b"[1e999]"),
        ("data.json", b"[NaN]"),
        ("data.json", b"[Infinity]"),
        ("data.jsonl", b'{"x":1}\n\n{"y":2}'),
        ("data.jsonl", b"1\n[1,"),
        ("readme.md", b"\xffSECRET"),
        ("readme.md", b"\xef\xbb\xbf\n"),
        ("empty.bin", b""),
    ],
)
def test_broken_files_do_not_echo_contents(tmp_path, name, content):
    (tmp_path / name).write_bytes(content)
    with pytest.raises(ValidationError) as exc:
        file_revision(tmp_path, [name])
    assert "SECRET" not in str(exc.value)
    assert name in str(exc.value)


def test_jsonl_honors_unicode_and_blank_records(tmp_path):
    (tmp_path / "a.jsonl").write_bytes('\ufeff{"x":"é\u2028y"}\r\nnull\r\n'.encode())
    (tmp_path / "b.dat").write_bytes(b"\0\2")
    assert len(file_revision(tmp_path, ["a.jsonl", "b.dat"])) == 64


@pytest.mark.parametrize(
    "paths",
    [
        [],
        ["absent"],
        ["a", "a"],
        ["."],
        ["../b"],
        ["/a"],
        "abc",
        ["a//b"],
        ["a\\b"],
        ["a:b"],
        [f"p{i}" for i in range(21)],
    ],
)
def test_paths(tmp_path, paths):
    with pytest.raises(ValidationError):
        file_revision(tmp_path, paths)


def test_moving_inputs_are_not_accepted(tmp_path, monkeypatch):
    source(tmp_path)
    checked = _ticket_files._check

    def change(name, raw):
        checked(name, raw)
        if name.endswith(".py"):
            (tmp_path / "case.json").write_bytes(b"[]")

    monkeypatch.setattr(_ticket_files, "_check", change)
    with pytest.raises(ValidationError, match="changed"):
        file_revision(tmp_path, ticket()["evidence_paths"])


def test_bounded_and_regular(tmp_path, monkeypatch):
    (tmp_path / "e").mkdir()
    with pytest.raises(ValidationError):
        file_revision(tmp_path, ["e"])
    (tmp_path / "a").write_bytes(b"abc")
    (tmp_path / "b").write_bytes(b"def")
    monkeypatch.setattr(_ticket_files, "_BATCH_LIMIT", 5)
    with pytest.raises(ValidationError, match="limit"):
        file_revision(tmp_path, ["a", "b"])
    monkeypatch.setattr(_ticket_files, "_FILE_LIMIT", 2)
    with pytest.raises(ValidationError, match="limit"):
        file_revision(tmp_path, ["a"])


def test_indirection(tmp_path):
    source(tmp_path)
    try:
        (tmp_path / "alias").symlink_to(tmp_path / "src", target_is_directory=True)
        (tmp_path / "linked").symlink_to(tmp_path / "case.json")
    except (OSError, NotImplementedError):
        pytest.skip("Local platform does not permit symlinks")
    for path in ("alias/模型.py", "linked"):
        with pytest.raises(ValidationError):
            file_revision(tmp_path, [path])


def test_handoff_fix_recheck_and_validation(tmp_path):
    source(tmp_path)
    with TicketStore(tmp_path / "tickets.db") as store:
        store.register([ticket()])
        lease = claim(store, "execute")
        (tmp_path / "case.json").write_text("invalid", encoding="utf8")
        with pytest.raises(ValidationError):
            submit(store, lease, tmp_path)
        assert store.get("T1")["state"] == "executing"
        (tmp_path / "case.json").write_bytes(b"{}")
        assigned = submit(store, lease, tmp_path)
        assert assigned["state"] == "ready_test"
        revision = file_revision(tmp_path, ticket()["evidence_paths"])
        assert assigned["execution_revision"] == revision
        assert assigned["execution_digest"] == evidence_digest(revision, "checked")
        tester = claim(store, "test")
        (tmp_path / "case.json").write_bytes(b'{"unexpected":1}')
        with pytest.raises(StaleEvidenceError):
            submit(store, tester, tmp_path)
        assert store.get("T1")["state"] == "testing"
        (tmp_path / "case.json").write_bytes(b"{}")
        with pytest.raises(StaleEvidenceError):
            submit(store, {**tester, "execution_digest": "0" * 64}, tmp_path)
        assert submit(store, tester, tmp_path)["state"] == "ready_review"
        reviewer = claim(store, "review")
        (tmp_path / "case.json").unlink()
        with pytest.raises(ValidationError):
            submit(store, reviewer, tmp_path)
        (tmp_path / "case.json").write_bytes(b"{}")
        assert submit(store, reviewer, tmp_path)["state"] == "done"
        events = [event for event in store.history("T1") if event["kind"] == "completed"]
        assert len(events) == 3
        assert {e["revision"] for e in events} == {revision}
        assert all(e["target_revision"] == revision for e in events[1:])


def test_expiry_between_read_and_commit(tmp_path, monkeypatch):
    source(tmp_path)
    now = [1_000.0]
    with TicketStore(tmp_path / "tickets.db", lease_seconds=10, clock=lambda: now[0]) as store:
        store.register([ticket()])
        lease = claim(store, "execute")
        real = tickets.file_revision

        def slow(root, paths):
            now[0] += 11
            return real(root, paths)

        monkeypatch.setattr(tickets, "file_revision", slow)
        with pytest.raises(StaleLeaseError):
            submit(store, lease, tmp_path)
        assert store.get("T1")["execution_revision"] is None


def test_checked_cli(tmp_path, capsys):
    source(tmp_path)
    db = tmp_path / "worker.db"
    with TicketStore(db) as store:
        store.register([ticket()])
        lease = claim(store, "execute")
    argv = [
        "--db",
        str(db),
        "complete-files",
        "T1",
        "execute",
        lease["worker"],
        lease["lease_token"],
        "--root",
        str(tmp_path),
        "--evidence",
        "local example",
    ]
    assert tickets.main(argv) == 0
    r = json.loads(capsys.readouterr().out)
    assert r["state"] == "ready_test"
    assert r["execution_revision"] == file_revision(tmp_path, ticket()["evidence_paths"])
    assert "lease_token" not in r

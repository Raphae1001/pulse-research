import gzip
from datetime import UTC, datetime
from unittest.mock import MagicMock, patch

import pytest

from pulse.backup import db_backup


def test_pg_dump_url_strips_the_sqlalchemy_driver_suffix():
    url = db_backup._pg_dump_url("postgresql+psycopg://pulse:pw@localhost:55432/pulse")
    assert url == "postgresql://pulse:pw@localhost:55432/pulse"


def test_encrypt_decrypt_roundtrip():
    data = b"not a real pg_dump, just some bytes"
    encrypted = db_backup.encrypt_bytes(data, "correct horse battery staple")
    assert encrypted != data
    assert db_backup.decrypt_bytes(encrypted, "correct horse battery staple") == data


def test_encrypt_uses_a_fresh_salt_each_time():
    data = b"same plaintext"
    a = db_backup.encrypt_bytes(data, "passphrase")
    b = db_backup.encrypt_bytes(data, "passphrase")
    assert a != b  # different salt (and Fernet's own nonce) each call


def test_decrypt_with_the_wrong_passphrase_raises():
    encrypted = db_backup.encrypt_bytes(b"secret data", "the real passphrase")
    with pytest.raises(ValueError, match="wrong passphrase"):
        db_backup.decrypt_bytes(encrypted, "a guess")


def test_backup_filename_is_dated():
    now = datetime(2026, 11, 12, 13, 5, 30, tzinfo=UTC)
    assert db_backup.backup_filename(now) == "pulse-20261112T130530Z.pgdump.gz.enc"


def test_dump_database_runs_pg_dump_with_the_converted_url():
    fake_result = MagicMock(stdout=b"fake dump bytes")
    with patch.object(db_backup.subprocess, "run", return_value=fake_result) as mock_run:
        result = db_backup.dump_database("postgresql+psycopg://u:p@h:5432/d")

    assert result == b"fake dump bytes"
    args = mock_run.call_args.args[0]
    assert args[0] == "pg_dump"
    assert "postgresql://u:p@h:5432/d" in args


def test_restore_database_feeds_the_dump_to_pg_restore():
    with patch.object(db_backup.subprocess, "run") as mock_run:
        db_backup.restore_database(b"dump bytes", "postgresql+psycopg://u:p@h:5432/d")

    args, kwargs = mock_run.call_args
    assert args[0][0] == "pg_restore"
    assert "postgresql://u:p@h:5432/d" in args[0]
    assert kwargs["input"] == b"dump bytes"


def test_write_backup_to_disk_creates_the_directory_and_writes_the_file(tmp_path):
    backup_dir = tmp_path / "nested" / "PulseBackups"
    now = datetime(2026, 11, 12, 13, 5, 30, tzinfo=UTC)

    path = db_backup.write_backup_to_disk(b"encrypted blob", backup_dir=backup_dir, now=now)

    assert path == backup_dir / "pulse-20261112T130530Z.pgdump.gz.enc"
    assert path.read_bytes() == b"encrypted blob"


def test_prune_old_backups_deletes_only_files_past_retention(tmp_path):
    now = datetime(2026, 11, 15, 0, 0, 0, tzinfo=UTC)
    old = tmp_path / "pulse-20261001T000000Z.pgdump.gz.enc"  # 45 days old
    recent = tmp_path / "pulse-20261114T000000Z.pgdump.gz.enc"  # 1 day old
    unrelated = tmp_path / "not-ours.txt"
    for f in (old, recent, unrelated):
        f.write_bytes(b"x")

    deleted = db_backup.prune_old_backups(tmp_path, now=now, retention_days=14)

    assert deleted == [old]
    assert not old.exists()
    assert recent.exists()
    assert unrelated.exists()  # never touches files outside our naming pattern


def test_restore_backup_decrypts_and_decompresses(tmp_path):
    raw = b"a fake pg_dump payload"
    encrypted = db_backup.encrypt_bytes(gzip.compress(raw), "the passphrase")
    path = tmp_path / "pulse-20261112T130530Z.pgdump.gz.enc"
    path.write_bytes(encrypted)

    assert db_backup.restore_backup(path, "the passphrase") == raw


def test_create_daily_backup_runs_the_full_pipeline_and_prunes(tmp_path):
    stale = tmp_path / "pulse-20260101T000000Z.pgdump.gz.enc"
    stale.write_bytes(b"old")

    with patch.object(db_backup, "dump_database", return_value=b"raw dump") as mock_dump:
        path = db_backup.create_daily_backup(
            database_url="postgresql+psycopg://u:p@h:5432/d",
            backup_dir=tmp_path, passphrase="test-passphrase",
        )

    mock_dump.assert_called_once_with("postgresql+psycopg://u:p@h:5432/d")
    assert path.parent == tmp_path
    assert path.exists()
    assert not stale.exists()  # pruned as part of the same run

    decompressed = gzip.decompress(db_backup.decrypt_bytes(path.read_bytes(), "test-passphrase"))
    assert decompressed == b"raw dump"

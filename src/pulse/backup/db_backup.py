"""Daily encrypted database backup, off this Mac's live disk.

Backups go to a local, encrypted file in the folder named by
`PULSE_BACKUP_DIR`, bind-mounted into the worker container (see
docker-compose.yml). Pointing it at a synced folder, such as iCloud
Drive, gives off-machine redundancy without any paid service.

Pipeline: `pg_dump --format=custom` (a real, restorable Postgres dump,
not a logical row export) -> gzip -> encrypt (Fernet, key derived from
`PULSE_BACKUP_PASSPHRASE` via PBKDF2, salt stored alongside the
ciphertext so any machine with just the passphrase can decrypt) ->
write to `PULSE_BACKUP_DIR` under a dated filename.

Retention (14 days) is enforced in code: every successful backup run also
deletes any backup file in the same directory older than
`RETENTION_DAYS`, based on the timestamp encoded in its own filename
(never the filesystem mtime, which a sync tool can rewrite).

No `pg_dump`/encryption credentials ever appear in a backup's filename
or logs; only the dated filename is recorded.
"""

import base64
import gzip
import logging
import os
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from pulse.timeutil import utcnow

log = logging.getLogger("pulse.backup")

RETENTION_DAYS = 14
PBKDF2_ITERATIONS = 480_000
SALT_LENGTH = 16
FILENAME_PATTERN = re.compile(r"^pulse-(\d{8}T\d{6}Z)\.pgdump\.gz\.enc$")


def _pg_dump_url(database_url: str) -> str:
    """pg_dump needs a plain `postgresql://` URL; SQLAlchemy's is
    `postgresql+psycopg://...`."""
    parsed = urlparse(database_url)
    return urlunparse(parsed._replace(scheme="postgresql"))


def dump_database(database_url: str) -> bytes:
    result = subprocess.run(
        ["pg_dump", "--format=custom", _pg_dump_url(database_url)],
        capture_output=True, check=True,
    )
    return result.stdout


def restore_database(dump: bytes, database_url: str) -> None:
    """Feeds a `pg_dump --format=custom` blob to `pg_restore` against
    `database_url`. Used to test a restore by hand and by the tests --
    never called from the backup job itself."""
    subprocess.run(
        ["pg_restore", "--clean", "--if-exists", "--no-owner",
         "-d", _pg_dump_url(database_url)],
        input=dump, capture_output=True, check=True,
    )


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITERATIONS
    )
    return base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8")))


def encrypt_bytes(data: bytes, passphrase: str) -> bytes:
    salt = os.urandom(SALT_LENGTH)
    token = Fernet(_derive_key(passphrase, salt)).encrypt(data)
    return salt + token


def decrypt_bytes(encrypted: bytes, passphrase: str) -> bytes:
    salt, token = encrypted[:SALT_LENGTH], encrypted[SALT_LENGTH:]
    try:
        return Fernet(_derive_key(passphrase, salt)).decrypt(token)
    except InvalidToken as exc:
        raise ValueError("wrong passphrase, or the backup is corrupted") from exc


def backup_filename(now: datetime) -> str:
    return f"pulse-{now.strftime('%Y%m%dT%H%M%SZ')}.pgdump.gz.enc"


def write_backup_to_disk(encrypted_data: bytes, *, backup_dir: Path, now: datetime) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / backup_filename(now)
    path.write_bytes(encrypted_data)
    return path


def _backup_timestamp(path: Path) -> datetime | None:
    match = FILENAME_PATTERN.match(path.name)
    if not match:
        return None
    return datetime.strptime(match.group(1), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def prune_old_backups(
    backup_dir: Path, *, now: datetime, retention_days: int = RETENTION_DAYS
) -> list[Path]:
    """Deletes (and returns) every backup file of ours in `backup_dir`
    whose OWN filename timestamp is older than `retention_days`.
    Ignores files that don't match our naming pattern -- this
    directory is not assumed to be exclusively ours."""
    cutoff = now - timedelta(days=retention_days)
    deleted = []
    for path in backup_dir.glob("pulse-*.pgdump.gz.enc"):
        timestamp = _backup_timestamp(path)
        if timestamp is not None and timestamp < cutoff:
            path.unlink()
            deleted.append(path)
    return deleted


def restore_backup(encrypted_path: Path, passphrase: str) -> bytes:
    """Decrypts and decompresses a backup file, returning the raw
    `pg_dump --format=custom` bytes."""
    return gzip.decompress(decrypt_bytes(encrypted_path.read_bytes(), passphrase))


def create_daily_backup(*, database_url: str, backup_dir: Path, passphrase: str) -> Path:
    """Runs the full dump -> compress -> encrypt -> write pipeline,
    prunes backups older than `RETENTION_DAYS`, and returns the path
    the new backup was written to."""
    now = utcnow()
    dump = dump_database(database_url)
    compressed = gzip.compress(dump)
    encrypted = encrypt_bytes(compressed, passphrase)

    path = write_backup_to_disk(encrypted, backup_dir=backup_dir, now=now)
    deleted = prune_old_backups(backup_dir, now=now)

    log.info(
        "backup written: %s (%d bytes); pruned %d backup(s) older than %d day(s)",
        path, len(encrypted), len(deleted), RETENTION_DAYS,
    )
    return path

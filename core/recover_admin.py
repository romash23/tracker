"""Offline, password-authenticated recovery of an existing active administrator."""
import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

import argparse
from contextlib import closing
from datetime import datetime, timezone
import getpass
import json
from pathlib import Path
import sqlite3
import sys
import time
import uuid
import warnings

from auth import verify_kody


class RecoveryError(Exception):
    """An operator-safe recovery failure; never includes database/credential contents."""


def _eligible(conn, username, password):
    required = {
        'users': {'id', 'username', 'role', 'is_active'},
        'audit_log': {'ts', 'user_id', 'username', 'kind', 'entity', 'entity_id', 'details'},
    }
    columns = {}
    for table, fields in required.items():
        if not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            raise RecoveryError('Required users/audit_log schema is missing; no migrations were run.')
        columns[table] = {row[1] for row in conn.execute('PRAGMA table_info(' + table + ')')}
        if not fields <= columns[table]:
            raise RecoveryError('Required users/audit_log columns are missing; no migrations were run.')
    if not {'password_hash', 'kody_hash'} & columns['users']:
        raise RecoveryError('The existing password-hash column is missing.')
    if conn.execute(
            "SELECT COUNT(*) FROM users WHERE is_active=1 AND role IN ('admin','superadmin')"
    ).fetchone()[0]:
        raise RecoveryError('An active admin/superadmin exists. Use Settings instead.')
    rows = conn.execute('SELECT * FROM users WHERE username=?', (username,)).fetchall()
    if len(rows) != 1:
        raise RecoveryError('An existing, unique account is required.')
    user = dict(rows[0])
    if user['is_active'] != 1:
        raise RecoveryError('The target account must already be active.')
    if user['role'] not in ('guest', 'user'):
        raise RecoveryError('Only a guest/user account can be restored to admin.')
    stored_hash = user.get('password_hash') or user.get('kody_hash') or ''
    if not stored_hash or not verify_kody(stored_hash, password):
        raise RecoveryError('Existing account password verification failed.')
    return user


def _make_backup(conn, source):
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup = source.with_name(
        source.stem + '.before_admin_recovery_' + stamp + '_' + uuid.uuid4().hex + '.db')
    fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    try:
        deadline = time.monotonic() + 15

        def progress(status, remaining, total):
            if time.monotonic() > deadline:
                raise RecoveryError('Backup timed out; stop all tracker processes and retry.')

        with closing(sqlite3.connect(backup.as_uri() + '?mode=rw', uri=True)) as dest:
            conn.backup(dest, pages=256, progress=progress, sleep=0.05)
        return backup
    except BaseException:
        backup.unlink(missing_ok=True)
        raise


def restore_admin(dbpath, username, password, confirmed=False):
    """Return the completed backup Path; change only role and append one audit row.

    Caller must stop every tracker process first and explicitly confirm the login.
    Completed backups are retained even when the later transaction is rejected.
    """
    if confirmed is not True:
        raise RecoveryError('Explicit confirmation is required; no changes made.')
    if not isinstance(username, str) or not username:
        raise RecoveryError('An existing username is required.')
    if not isinstance(password, str) or not password:
        raise RecoveryError('The existing account password is required.')
    try:
        source = Path(dbpath).expanduser().resolve(strict=True)
        if not source.is_file():
            raise RecoveryError('Database path must be an existing regular file.')
        with closing(sqlite3.connect(source.as_uri() + '?mode=rw', uri=True,
                                     isolation_level=None, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            try:
                conn.execute('BEGIN')
                _eligible(conn, username, password)
                backup = _make_backup(conn, source)
                conn.rollback()
                conn.execute('BEGIN IMMEDIATE')
                user = _eligible(conn, username, password)
                changed = conn.execute("UPDATE users SET role='admin' WHERE id=?", (user['id'],))
                if changed.rowcount != 1:
                    raise RecoveryError('The target changed; recovery was rolled back.')
                details = json.dumps({
                    'reason': 'offline_admin_recovery',
                    'before_role': user['role'],
                    'after_role': 'admin',
                    'backup_filename': backup.name,
                    'password_verified': True,
                }, ensure_ascii=False)
                inserted = conn.execute(
                    'INSERT INTO audit_log (ts,user_id,username,kind,entity,entity_id,details) '
                    'VALUES (?,?,?,?,?,?,?)',
                    (datetime.now(timezone.utc).isoformat(), user['id'], user['username'],
                     'update', 'user', str(user['id']), details))
                if inserted.rowcount != 1:
                    raise RecoveryError('Audit insertion failed; recovery was rolled back.')
                conn.commit()
                return backup
            except BaseException:
                conn.rollback()
                raise
    except (OSError, ValueError, TypeError):
        raise RecoveryError('Cannot access the existing database or create its backup; no recovery committed.') from None
    except sqlite3.Error:
        raise RecoveryError('SQLite recovery failed (schema, lock, backup or audit); no recovery committed.') from None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description='OFFLINE recovery: STOP ALL tracker processes first, including other clients. '
                    'Requires the existing account password; never creates users or superadmins.')
    parser.add_argument('--db', required=True, help='Path to an existing SQLite database')
    parser.add_argument('--username', required=True, help='Existing active guest/user login')
    args = parser.parse_args(argv)
    print('STOP ALL tracker processes and clients before continuing. Do not restart until this exits.')
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            password = getpass.getpass('Existing account password (hidden): ')
        typed = input('To confirm offline recovery to admin, type the target login exactly: ')
        if typed != args.username:
            raise RecoveryError('Confirmation did not match; no changes made.')
        backup = restore_admin(args.db, args.username, password, confirmed=True)
    except RecoveryError as exc:
        print('Recovery refused: ' + str(exc), file=sys.stderr)
        return 1
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print('Recovery cancelled: secure password input and explicit confirmation are required.', file=sys.stderr)
        return 1
    except Exception:
        print('Recovery failed; inspect the database and any retained backup before retrying.', file=sys.stderr)
        return 1
    print('Account restored to admin. Backup: ' + str(backup))
    return 0


if __name__ == '__main__':
    sys.exit(main())

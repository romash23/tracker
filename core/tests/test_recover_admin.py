import os
os.environ['OPENBLAS_NUM_THREADS'] = '1'

from contextlib import closing
import json
from pathlib import Path
import sqlite3

import pytest

import recover_admin as recovery
from auth import effective_permissions, hash_kody, verify_kody

PASSWORD = 'test-only-existing-password'


@pytest.fixture
def database(tmp_path):
    path = tmp_path / 'fixture.db'
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((Path(__file__).resolve().parents[1] / 'schema.sql').read_text())
        conn.execute(
            'INSERT INTO users (username,kody_hash,role,display_name,employee_id,created_at,last_login) '
            'VALUES (?,?,?,?,?,?,?)',
            ('owner', hash_kody(PASSWORD), 'guest', 'Owner', 'employee-test', 'created', 'last'))
        conn.execute("INSERT INTO user_permissions VALUES (1,'tab.settings',0)")
        conn.execute("INSERT INTO settings VALUES ('untouched','value')")
        conn.execute("INSERT INTO tasks (id,name,created_at) VALUES ('task','Keep me','created')")
        conn.commit()
    return path


def execute(path, sql, params=()):
    with closing(sqlite3.connect(path)) as conn:
        result = conn.execute(sql, params).fetchall()
        conn.commit()
        return result


def snapshot(path):
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {t: [dict(row) for row in conn.execute('SELECT * FROM "' + t + '" ORDER BY rowid')]
                for t in tables}


def backups(path):
    return list(path.parent.glob('*.before_admin_recovery_*.db'))


@pytest.mark.parametrize('role', ['guest', 'user'])
def test_restore_preserves_all_data_and_audits(database, role):
    execute(database, 'UPDATE users SET role=?', (role,))
    before = snapshot(database)
    backup = recovery.restore_admin(database, 'owner', PASSWORD, confirmed=True)
    assert backup.parent == database.parent
    assert '.before_admin_recovery_' in backup.name and backup.suffix == '.db'
    assert snapshot(backup) == before
    if os.name != 'nt':
        assert backup.stat().st_mode & 0o077 == 0
    after = snapshot(database)
    user = after['users'][0]
    assert user == dict(before['users'][0], role='admin')
    assert verify_kody(user['kody_hash'], PASSWORD)
    assert user['role'] != 'superadmin'
    for table in before:
        if table not in ('users', 'audit_log', 'sqlite_sequence'):
            assert after[table] == before[table]
    assert len(after['users']) == 1
    assert len(after['audit_log']) == 1
    audit = after['audit_log'][0]
    assert (audit['kind'], audit['entity'], audit['entity_id']) == ('update', 'user', '1')
    assert (audit['user_id'], audit['username']) == (1, 'owner')
    assert json.loads(audit['details']) == {
        'reason': 'offline_admin_recovery', 'before_role': role, 'after_role': 'admin',
        'backup_filename': backup.name, 'password_verified': True}
    assert PASSWORD not in json.dumps(audit) and user['kody_hash'] not in json.dumps(audit)
    permissions = effective_permissions(None, user)
    assert permissions['tab.settings'] is True
    assert permissions['action.rating.approve'] is False


@pytest.mark.parametrize('username,password,confirmed', [
    ('owner', 'wrong-password', True), ('missing', PASSWORD, True),
    ('owner', PASSWORD, False), ('owner', PASSWORD, 1), ('owner', '', True)])
def test_invalid_request_does_not_touch_data(database, username, password, confirmed):
    before = snapshot(database)
    with pytest.raises(recovery.RecoveryError):
        recovery.restore_admin(database, username, password, confirmed)
    assert snapshot(database) == before
    assert backups(database) == []


def test_missing_database_not_created(tmp_path):
    path = tmp_path / 'absent.db'
    with pytest.raises(recovery.RecoveryError):
        recovery.restore_admin(path, 'owner', PASSWORD, True)
    assert not path.exists()
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('role', ['admin', 'superadmin'])
def test_active_admin_rejected(database, role):
    execute(database, 'INSERT INTO users (username,kody_hash,role,created_at) VALUES (?,?,?,?)',
            ('other', hash_kody('other-password'), role, 'created'))
    before = snapshot(database)
    with pytest.raises(recovery.RecoveryError, match='Settings'):
        recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert snapshot(database) == before
    assert backups(database) == []


@pytest.mark.parametrize('role', ['admin', 'superadmin'])
def test_inactive_other_admin_does_not_block(database, role):
    execute(database, 'INSERT INTO users (username,kody_hash,role,is_active,created_at) VALUES (?,?,?,?,?)',
            ('inactive', hash_kody('other-password'), role, 0, 'created'))
    recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert execute(database, "SELECT role,is_active FROM users WHERE username='inactive'") == [(role, 0)]


@pytest.mark.parametrize('role,active', [('guest', 0), ('user', 0), ('superadmin', 0),
                                        ('admin', 0), ('unknown', 1)])
def test_target_must_be_active_guest_or_user(database, role, active):
    execute(database, 'UPDATE users SET role=?,is_active=?', (role, active))
    before = snapshot(database)
    with pytest.raises(recovery.RecoveryError):
        recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert snapshot(database) == before
    assert backups(database) == []


@pytest.mark.parametrize('change', [
    'DROP TABLE audit_log', 'ALTER TABLE audit_log RENAME COLUMN details TO broken'])
def test_missing_audit_schema_refused(database, change):
    execute(database, change)
    before = snapshot(database)
    with pytest.raises(recovery.RecoveryError, match='schema|columns'):
        recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert snapshot(database) == before
    assert backups(database) == []


@pytest.mark.parametrize('trigger_action', ["RAISE(ABORT, 'private-error')", 'RAISE(IGNORE)'])
def test_audit_failure_rolls_back_role(database, trigger_action):
    execute(database, 'CREATE TRIGGER reject_audit BEFORE INSERT ON audit_log BEGIN SELECT '
            + trigger_action + '; END')
    before = snapshot(database)
    with pytest.raises(recovery.RecoveryError) as error:
        recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert 'private-error' not in str(error.value)
    assert snapshot(database) == before
    assert len(backups(database)) == 1
    assert snapshot(backups(database)[0]) == before


@pytest.mark.parametrize('column', ['password_hash', 'both'])
def test_established_password_hash_priority(database, column):
    if column == 'password_hash':
        execute(database, 'ALTER TABLE users RENAME COLUMN kody_hash TO password_hash')
    else:
        execute(database, 'ALTER TABLE users ADD COLUMN password_hash TEXT')
        execute(database, 'UPDATE users SET password_hash=?, kody_hash=?',
                (hash_kody(PASSWORD), hash_kody('not-the-current-password')))
        with pytest.raises(recovery.RecoveryError):
            recovery.restore_admin(database, 'owner', 'not-the-current-password', True)
    recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert execute(database, 'SELECT role FROM users') == [('admin',)]


@pytest.mark.parametrize('change', [
    "UPDATE users SET role='unknown'", 'UPDATE users SET is_active=0',
    "UPDATE users SET kody_hash='unusable'", 'DELETE FROM users',
    "INSERT INTO users (username,kody_hash,role,created_at) VALUES ('new-admin','unused','admin','created')",
    'DROP TABLE audit_log'])
def test_rechecks_under_write_lock_after_backup(database, monkeypatch, change):
    original = recovery._make_backup
    changed_state = []

    def backup_and_change(conn, source):
        result = original(conn, source)
        conn.rollback()
        execute(source, change)
        changed_state.append(snapshot(source))
        return result

    monkeypatch.setattr(recovery, '_make_backup', backup_and_change)
    with pytest.raises(recovery.RecoveryError):
        recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert snapshot(database) == changed_state[0]
    assert len(backups(database)) == 1
    assert snapshot(backups(database)[0])['users'][0]['role'] == 'guest'


def test_backup_failure_no_mutation(database, monkeypatch):
    before = snapshot(database)

    def fail(*args):
        raise OSError('private-path')

    monkeypatch.setattr(recovery, '_make_backup', fail)
    with pytest.raises(recovery.RecoveryError) as error:
        recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert 'private-path' not in str(error.value)
    assert snapshot(database) == before


def test_unique_backups(database):
    first = recovery.restore_admin(database, 'owner', PASSWORD, True)
    execute(database, "UPDATE users SET role='guest'")
    second = recovery.restore_admin(database, 'owner', PASSWORD, True)
    assert first != second and first.exists() and second.exists()


@pytest.mark.parametrize('confirmation,expected', [('owner', 0), ('wrong-login', 1)])
def test_cli_confirmation(database, monkeypatch, capsys, confirmation, expected):
    monkeypatch.setattr(recovery.getpass, 'getpass', lambda prompt: PASSWORD)
    monkeypatch.setattr('builtins.input', lambda prompt: confirmation)
    assert recovery.main(['--db', str(database), '--username', 'owner']) == expected
    captured = capsys.readouterr()
    assert 'STOP ALL' in captured.out
    assert PASSWORD not in captured.out + captured.err
    assert 'Traceback' not in captured.err
    assert execute(database, 'SELECT role FROM users') == [('admin' if expected == 0 else 'guest',)]


def test_cli_refuses_insecure_password_input(database, monkeypatch, capsys):
    import warnings

    def insecure(prompt):
        warnings.warn('echo fallback', recovery.getpass.GetPassWarning)
        raise AssertionError('must not reach password read')

    monkeypatch.setattr(recovery.getpass, 'getpass', insecure)
    assert recovery.main(['--db', str(database), '--username', 'owner']) == 1
    assert 'secure password input' in capsys.readouterr().err
    assert not backups(database)


def test_backup_contains_committed_wal_data(database):
    with closing(sqlite3.connect(database)) as writer:
        assert writer.execute('PRAGMA journal_mode=WAL').fetchone()[0] == 'wal'
        writer.execute('PRAGMA wal_autocheckpoint=0')
        writer.execute("INSERT INTO settings VALUES ('wal-only','committed')")
        writer.commit()
        assert Path(str(database) + '-wal').stat().st_size > 0
        before = snapshot(database)
        backup = recovery.restore_admin(database, 'owner', PASSWORD, True)
        assert snapshot(backup) == before
        assert execute(backup, "SELECT value FROM settings WHERE key='wal-only'") == [('committed',)]

"""Bulk approval of rating score records («Согласовать все») and the pending summary."""
import json
import time
import pytest
from test_rating_dates import db
from plugins import rating

ADMIN = {'id': 'owner', 'username': 'owner', 'role': 'admin'}
ADMIN2 = {'id': 'owner2', 'username': 'owner2', 'role': 'admin'}
SUPER = {'id': 'head', 'username': 'head', 'role': 'superadmin'}


def view(db):
    return rating._guest_view(db, rating._read_db(db, rating._state(db)))


def make_pending(db, n, actor=ADMIN, prefix='BULK'):
    rows = [{'0': '%s_%03d' % (prefix, i), '1': 'Зима 2027', '2': 1 + i % 5} for i in range(n)]
    rating._apply_projects([], rows, actor=actor)(db)
    db.conn.commit()


def pending_ids(db):
    return [r['id'] for r in db.query("SELECT id FROM rating_approvals WHERE status='pending' ORDER BY id")]


def decide_all(db, decision='approve', reason='', version=None):
    ids = pending_ids(db)
    body = {'version': version or str(rating._state(db)['version']), 'ids': ids, 'decision': decision, 'reason': reason}
    return ids, rating._decide_project_approvals(db, SUPER, body)


def notices(db, uid, kind):
    return [r['message'] for r in db.query('SELECT message FROM notifications WHERE to_user_id=? AND kind=? ORDER BY id', (uid, kind))]


def test_bulk_approve_215_publishes_every_record_one_notice_per_author(db):
    make_pending(db, 215)
    make_pending(db, 3, actor=ADMIN2, prefix='OTHER')
    assert len(pending_ids(db)) == 218
    started = time.perf_counter()
    ids, result = decide_all(db)
    elapsed = time.perf_counter() - started
    assert result['success'] and result['count'] == 218 and result['done'] == ids
    assert not pending_ids(db)
    public = view(db)
    names = {row[0] for row in public['projects']['rows']}
    assert len(public['projects']['rows']) == 218
    assert {'BULK_000', 'BULK_214', 'OTHER_002'} <= names
    expected_points = sum(1 + i % 5 for i in range(215)) + sum(1 + i % 5 for i in range(3))
    assert public['points']['зима 2027']['banks']['ББ'] == pytest.approx(expected_points)
    own = notices(db, 'owner', 'rating_approved')
    other = notices(db, 'owner2', 'rating_approved')
    assert len(own) == 1 and own[0].startswith('Согласовано ваших записей: 215 (BULK_000, BULK_001, BULK_002 и ещё 212)')
    assert other == ['Согласовано ваших записей: 3 (OTHER_000, OTHER_001, OTHER_002)']
    audit = db.query("SELECT details_json FROM rating_approval_audit WHERE action='approve'")
    assert len(audit) == 1 and json.loads(audit[0]['details_json'])['ids'] == ids
    assert elapsed < 15, elapsed


def test_bulk_notice_lists_records_in_table_order_regardless_of_client_order(db):
    # The UI queue is newest-first, so the client sends ids in reverse order.
    make_pending(db, 5)
    ids = list(reversed(pending_ids(db)))
    body = {'version': str(rating._state(db)['version']), 'ids': ids, 'decision': 'approve', 'reason': ''}
    result = rating._decide_project_approvals(db, SUPER, body)
    assert result['done'] == ids
    assert notices(db, 'owner', 'rating_approved') == ['Согласовано ваших записей: 5 (BULK_000, BULK_001, BULK_002 и ещё 2)']


def test_single_decision_keeps_per_record_message(db):
    make_pending(db, 1)
    decide_all(db)
    assert notices(db, 'owner', 'rating_approved') == ['Ваша запись согласована: BULK_000']


def test_bulk_reject_one_notice_with_reason_and_drafts_kept(db):
    make_pending(db, 4)
    decide_all(db, 'reject', 'дубли')
    assert notices(db, 'owner', 'rating_rejected') == ['Отклонено ваших записей: 4. Причина: дубли (BULK_000, BULK_001, BULK_002 и ещё 1)']
    assert not view(db)['projects']['rows']
    assert len(rating._approvals_payload(db, ADMIN)['rejected']) == 4


def test_stale_bulk_is_all_or_nothing(db):
    make_pending(db, 5)
    stale = str(rating._state(db)['version'])
    # Another admin saves through the regular edit path, which bumps the shared version.
    rating._edit(db, ADMIN2, stale, rating._apply_projects([], [{'0': 'LATE_000', '1': 'Зима 2027', '2': 1}], actor=ADMIN2))
    assert str(rating._state(db)['version']) != stale
    with pytest.raises(rating.EditConflict):
        decide_all(db, version=stale)
    assert len(pending_ids(db)) == 6
    assert not db.query('SELECT * FROM rating_project_published')
    assert not notices(db, 'owner', 'rating_approved')


def test_admin_queue_read_only_superadmin_can_approve(db):
    make_pending(db, 2)
    admin = rating._approvals_payload(db, ADMIN)
    head = rating._approvals_payload(db, SUPER)
    assert admin['count'] == head['count'] == 2
    assert len(admin['pending']) == 2 and admin['can_approve'] is False
    assert len(head['pending']) == 2 and head['can_approve'] is True

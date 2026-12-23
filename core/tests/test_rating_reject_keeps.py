"""v1.23: a rejected record stays in the projects table with status «Не согласовано».
The author edits or deletes it; an edit goes back to approval. Scores and the public (user/guest)
view keep the last approved version (or no row, if it was never approved)."""
import json
import pytest
from test_rating_dates import db
from plugins import rating

ADMIN = {'id': 'owner', 'username': 'owner', 'role': 'admin'}
OTHER = {'id': 'other', 'username': 'other', 'role': 'admin'}
SUPER = {'id': 'head', 'username': 'head', 'role': 'superadmin'}
Q = 'Зима 2027'


def add(db, name='тест', score=5, actor=ADMIN):
    rating._apply_projects([], [{'0': name, '1': Q, '2': score}], actor=actor)(db)
    db.conn.commit()
    return db.query_one("SELECT * FROM rating_approvals WHERE status='pending' ORDER BY id DESC LIMIT 1")


def decide(db, rec, decision='approve'):
    version = rating._state(db)['version']
    return rating._decide_project_approvals(db, SUPER, dict(version=str(version), ids=[rec['id']],
                                                            decision=decision, reason='не тот квартал'))


def admin_data(db):
    return rating._read_db(db, rating._state(db))


def guest(db):
    return rating._guest_view(db, admin_data(db))


def bb_points(data):
    return ((data['points'].get(rating._norm(Q)) or {}).get('banks') or {}).get('ББ', 0)


def rows_named(data, name):
    return [r for r in data['projects']['rows'] if r and r[0] == name]


def pending_count(db):
    return db.query_one("SELECT COUNT(*) n FROM rating_approvals WHERE status='pending'")['n']


def test_rejected_new_record_stays_for_author_out_of_rating_and_public(db):
    rec = add(db)
    assert bb_points(admin_data(db)) == 5  # pending: counted for admins as before
    decide(db, rec, 'reject')
    rp = rec['row_pos']
    assert rating._project_row_values(db, rp)['0'] == 'тест'
    assert rows_named(admin_data(db), 'тест')
    assert bb_points(admin_data(db)) == 0
    assert not rows_named(guest(db), 'тест') and bb_points(guest(db)) == 0
    qi = admin_data(db)['quarters'].index(Q)
    assert all(not r['values'][qi] for r in admin_data(db)['rows'])
    mine = rating._approvals_payload(db, ADMIN)
    st = mine['by_row'][str(rp)]
    assert st['status'] == 'rejected' and st['own'] and st['reason'] == 'не тот квартал'
    assert [x['in_table'] for x in mine['rejected']] == [True]
    other = rating._approvals_payload(db, OTHER)
    assert other['by_row'][str(rp)]['status'] == 'rejected' and not other['by_row'][str(rp)]['own']
    assert other['rejected'] == []


def test_edit_of_rejected_record_goes_back_to_approval(db, monkeypatch):
    rec = add(db)
    decide(db, rec, 'reject')
    rp = rec['row_pos']
    sent = []
    monkeypatch.setattr(rating, '_notify_approval', lambda tx, ids, actor, kind, text, *a, **k: sent.append(kind))
    rating._apply_projects([{'row': rp, 'col': 2, 'value': 7}], actor=ADMIN)(db)
    db.conn.commit()
    assert db.query_one('SELECT status FROM rating_approvals WHERE id=?', (rec['id'],))['status'] == 'resubmitted'
    new = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    assert new['row_pos'] == rp and new['action'] == 'add' and json.loads(new['after_json'])['2'] == 7
    assert rating._approvals_payload(db, ADMIN)['by_row'][str(rp)]['status'] == 'pending'
    assert sent == ['rating_pending']  # superadmins are told the record is back for approval
    assert bb_points(admin_data(db)) == 7
    decide(db, new)
    assert rows_named(guest(db), 'тест') and bb_points(guest(db)) == 7


def test_delete_of_rejected_new_record_needs_no_approval(db):
    rec = add(db)
    decide(db, rec, 'reject')
    rp = rec['row_pos']
    rating._apply_projects([], [], deleted=[rp], actor=ADMIN)(db)
    db.conn.commit()
    assert rating._project_row_values(db, rp) == {}
    assert pending_count(db) == 0
    assert db.query_one('SELECT status FROM rating_approvals WHERE id=?', (rec['id'],))['status'] == 'resubmitted'
    assert rating._approvals_payload(db, ADMIN)['rejected'] == []


def test_rejected_edit_of_published_row_keeps_draft_scores_stay_approved(db):
    rec = add(db, score=5)
    decide(db, rec)
    rp = rec['row_pos']
    rating._apply_projects([{'row': rp, 'col': 2, 'value': 9}], actor=ADMIN)(db)
    db.conn.commit()
    edit = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    assert edit['action'] == 'edit'
    decide(db, edit, 'reject')
    assert rating._project_row_values(db, rp)['2'] == 9
    assert bb_points(admin_data(db)) == 5 and bb_points(guest(db)) == 5
    assert guest(db)['projects']['rows'][0][2] == 5
    # resubmit without changes («↻») sends the same draft back
    rating._resubmit_project_approval(db, ADMIN, {'id': edit['id'], 'version': str(rating._state(db)['version'])})
    again = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    assert again['row_pos'] == rp and json.loads(again['after_json'])['2'] == 9
    decide(db, again)
    assert bb_points(guest(db)) == 9


def test_rejected_delete_restores_published_row(db):
    rec = add(db)
    decide(db, rec)
    rp = rec['row_pos']
    rating._apply_projects([], [], deleted=[rp], actor=ADMIN)(db)
    db.conn.commit()
    dl = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    assert dl['action'] == 'delete'
    decide(db, dl, 'reject')
    assert rating._project_row_values(db, rp)['0'] == 'тест'
    assert bb_points(admin_data(db)) == 5 and bb_points(guest(db)) == 5
    assert rating._approvals_payload(db, ADMIN)['by_row'][str(rp)]['action'] == 'delete'


def test_legacy_rejection_without_row_keeps_draft_button(db):
    """Rejected before v1.23: the draft was taken out of the table; «✎ Черновик» still resubmits it."""
    rec = add(db)
    decide(db, rec, 'reject')
    rp = rec['row_pos']
    with db.transaction() as tx:  # state left by the old reject
        rating._replace_project_row(tx, rp, None)
    mine = rating._approvals_payload(db, ADMIN)
    assert [x['in_table'] for x in mine['rejected']] == [False]
    rating._resubmit_project_approval(db, ADMIN, {'id': rec['id'], 'version': str(rating._state(db)['version'])})
    assert rating._project_row_values(db, rp)['0'] == 'тест'
    assert pending_count(db) == 1


def test_guest_and_direction_views_ignore_rejected_drafts(db):
    base = {d: rating._direction_view(admin_data(db), d)['dir_rows'] for d in ('corp', 'retail')}
    rec = add(db, name='черновик', score=4)
    assert rating._direction_view(admin_data(db), 'corp')['dir_rows'] != base['corp']  # pending counts for admins
    decide(db, rec, 'reject')
    qi = admin_data(db)['quarters'].index(Q)
    for d in ('corp', 'retail'):
        for view_ in (admin_data(db), guest(db)):
            rows = rating._direction_view(view_, d)['dir_rows']
            assert all(not r['values'][qi] for r in rows)  # the rejected draft adds no score
        other = [[v for i, v in enumerate(r['values']) if i != qi] for r in rating._direction_view(admin_data(db), d)['dir_rows']]
        assert other == [[v for i, v in enumerate(r['values']) if i != qi] for r in base[d]]

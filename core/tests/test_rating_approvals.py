import json
import pytest
from test_rating_dates import db
from plugins import rating

ADMIN = {'id': 'owner', 'username': 'owner', 'role': 'admin'}
SUPER = {'id': 'head', 'username': 'head', 'role': 'superadmin'}

def pending(db, actor=ADMIN):
    changes = rating._apply_projects([], [{'0': 'secret', '1': 'Зима 2027', '2': 5}], actor=actor)(db)
    db.conn.commit()
    return db.query_one("SELECT * FROM rating_approvals WHERE status='pending' ORDER BY id DESC LIMIT 1")

def decide(db, rec, decision='approve', **body):
    version = rating._state(db)['version']
    return rating._decide_project_approvals(db, SUPER, dict(version=str(version), ids=[rec['id']], decision=decision, reason='fix', **body))

def view(db):
    return rating._guest_view(db, rating._read_db(db, rating._state(db)))

def test_no_legacy_or_draft_leaks(db):
    assert not view(db)['projects']['rows']
    assert all(v == 0 for r in view(db)['rows'] for v in r['values'])
    pending(db)
    assert not view(db)['projects']['rows']

def test_approve_snapshot_edit_reject_and_resubmit_same_id(db):
    rec = pending(db)
    decide(db, rec)
    rp = rec['row_pos']
    assert view(db)['projects']['row_pos'] == [rp]
    rating._apply_projects([{'row':rp,'col':0,'value':'draft'}], actor=SUPER)(db)
    db.conn.commit()
    edit = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    assert view(db)['projects']['rows'][0][0] == 'secret'
    decide(db, edit, 'reject')
    # v1.23: the rejected draft stays in the table («Не согласовано»); the public view keeps the approved one
    assert rating._project_row_values(db, rp)['0'] == 'draft'
    assert view(db)['projects']['rows'][0][0] == 'secret'
    assert json.loads(db.query_one('SELECT after_json FROM rating_approvals WHERE id=?',(edit['id'],))['after_json'])['0'] == 'draft'
    with pytest.raises(PermissionError):
        rating._resubmit_project_approval(db, ADMIN, {'id':edit['id'],'version':str(rating._state(db)['version'])})
    rating._resubmit_project_approval(db, SUPER, {'id':edit['id'],'version':str(rating._state(db)['version']), 'after':json.loads(edit['after_json'])})
    new = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    assert new['row_pos'] == rp
    assert new['id'] != edit['id']
    assert view(db)['projects']['rows'][0][0] == 'secret'

def test_atomic_all_ids_version_and_supersession(db):
    rec = pending(db)
    rp = rec['row_pos']
    rating._apply_projects([{'row':rp,'col':0,'value':'new'}], actor=ADMIN)(db)
    db.conn.commit()
    new = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    assert new['action'] == 'add'
    assert new['id'] != rec['id']
    version = str(rating._state(db)['version'])
    for body in [{'version':version,'ids':[new['id'],rec['id']]}, {'ids':[new['id']]}, {'version':'-1','ids':[new['id']]}]:
        with pytest.raises(rating.EditConflict):
            rating._decide_project_approvals(db,SUPER,dict(body,decision='approve'))
    assert not db.query('SELECT * FROM rating_project_published')
    assert db.query_one('SELECT status FROM rating_approvals WHERE id=?',(new['id'],))['status'] == 'pending'

def test_delete_snapshot_and_incompatible_schema(db):
    rec = pending(db)
    decide(db,rec)
    db.exec("UPDATE rating_project_columns SET name='changed' WHERE pos=0")
    db.conn.commit()
    assert not view(db)['projects']['rows']
    db.exec("UPDATE rating_project_columns SET name='Название проекта' WHERE pos=0")
    rating._apply_projects([], deleted=[rec['row_pos']], actor=ADMIN)(db)
    db.conn.commit()
    assert view(db)['projects']['rows']
    deletion = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    decide(db,deletion)
    assert not view(db)['projects']['rows']

def test_notify_failure_rolls_back_decision(db, monkeypatch):
    rec = pending(db)
    def fail(*args, **kwargs):
        raise RuntimeError('notify unavailable')
    monkeypatch.setattr(rating,'_notify_approval',fail)
    with pytest.raises(RuntimeError):
        decide(db,rec)
    assert not db.query('SELECT * FROM rating_project_published')
    assert db.query_one('SELECT status FROM rating_approvals WHERE id=?',(rec['id'],))['status'] == 'pending'

def test_payload_unbounded_and_approved(db):
    rec = pending(db)
    decide(db,rec)
    payload = rating._approvals_payload(db,ADMIN)
    assert payload['by_row'][str(rec['row_pos'])]['status'] == 'approved'
    assert payload['by_row'][str(rec['row_pos'])]['after']
    for i in range(505):
        db.exec("INSERT INTO rating_approvals(ts,row_pos,status,author_id) VALUES ('now',?,'pending','owner')",(1000+i,))
    db.conn.commit()
    assert rating._approvals_payload(db,ADMIN)['count'] == 505


def test_common_audit_failure_rolls_back(db, monkeypatch):
    rec = pending(db)
    original = db.exec
    def fail(sql, args=()):
        if sql.startswith('INSERT INTO audit_log'):
            raise RuntimeError('audit failed')
        return original(sql, args)
    monkeypatch.setattr(db, 'exec', fail)
    with pytest.raises(RuntimeError):
        decide(db, rec)
    assert not db.query('SELECT * FROM rating_project_published')
    assert db.query_one('SELECT status FROM rating_approvals WHERE id=?', (rec['id'],))['status'] == 'pending'


def test_only_published_choices_and_scores(db):
    rec = pending(db)
    rp = rec['row_pos']
    db.exec('INSERT INTO rating_project_columns(pos,name) VALUES (6,?)', ('Карман',))
    rating._apply_projects([{'row':rp,'col':6,'value':'SECRET_DRAFT_POCKET'}], actor=ADMIN)(db)
    db.conn.commit()
    public = view(db)
    assert 'SECRET_DRAFT_POCKET' not in json.dumps(public, ensure_ascii=False)
    assert all(v == 0 for r in public['rows'] for v in r['values'])


def test_import_pending_and_public_unchanged(db):
    rec = pending(db)
    decide(db, rec)
    cols = [r['name'] for r in db.query('SELECT name FROM rating_project_columns ORDER BY pos')]
    rating._write_data(db, {'projects': {'columns': cols, 'rows': [['IMPORTED_SECRET','Зима 2027',23,None,None,None]], 'total':1, 'sheet':'Проекты'}}, actor=ADMIN)
    db.conn.commit()
    assert view(db)['projects']['rows'][0][0] == 'secret'
    assert 'IMPORTED_SECRET' not in json.dumps(view(db), ensure_ascii=False)
    records = db.query("SELECT * FROM rating_approvals WHERE status='pending'")
    assert len(records) == 2  # old published deletion + new imported row
    rating._decide_project_approvals(db, SUPER, {'version':str(rating._state(db)['version']), 'ids':[r['id'] for r in records], 'decision':'approve'})
    assert view(db)['projects']['rows'][0][0] == 'IMPORTED_SECRET'


def test_fail_closed_missing_snapshots(db):
    pending(db)
    db.exec('DROP TABLE rating_project_published')
    with pytest.raises(Exception):
        view(db)


def test_historical_ids_not_reused(db):
    db.exec("INSERT INTO rating_approvals(ts,row_pos,status) VALUES ('old',900,'rejected')")
    assert rating._next_project_row(db, 1) > 900


def test_legacy_records_enrolled_not_published(db):
    rec = pending(db)
    db.exec("DELETE FROM settings WHERE key='rating.row_approval_enrolled.v1'")
    db.exec('DELETE FROM rating_approvals')
    db.conn.commit()
    rating._migrate_published(db)
    assert rating._approvals_payload(db,SUPER)['count'] == 1
    assert view(db)['projects']['rows'] == []
    rating._migrate_published(db)
    assert rating._approvals_payload(db,SUPER)['count'] == 1


def test_schema_changing_import_rejected_before_writes(db):
    rec = pending(db)
    decide(db, rec)
    before = view(db)
    columns = [r['name'] for r in db.query('SELECT name FROM rating_project_columns ORDER BY pos')]
    columns[0] = 'Renamed header'
    with pytest.raises(ValueError, match='структуру'):
        with db.transaction() as tx:
            rating._write_data(tx, {'projects': {'columns': columns, 'rows': [['UNAPPROVED']] }}, actor=ADMIN)
    assert view(db) == before
    rating._apply_projects([{'row':rec['row_pos'],'col':0,'value':'edit after blocked import'}],actor=ADMIN)(db)
    db.conn.commit()
    edit = db.query_one("SELECT * FROM rating_approvals WHERE status='pending'")
    decide(db,edit,'reject')
    assert view(db)['projects']['rows'] == before['projects']['rows']


def test_fifty_five_records_approved_individually_and_exact_scores(db):
    import math
    additions = [{'0': 'row '+str(i), '1': 'Зима 2027', '2': i+1} for i in range(55)]
    rating._apply_projects([], additions, actor=ADMIN)(db)
    db.conn.commit()
    entries = db.query("SELECT * FROM rating_approvals WHERE status='pending' ORDER BY id")
    assert len(entries) == 55
    assert not view(db)['projects']['rows']
    decide(db, entries[10])
    public = view(db)
    qi = public['quarters'].index('Зима 2027')
    assert len(public['projects']['rows']) == 1
    assert public['points'][rating._norm('Зима 2027')]['banks']['ББ'] == 11
    assert public['rows'][0]['values'][qi] == pytest.approx(11/math.e)
    # One approved record does not publish the quarter's other 54 records.
    assert rating._approvals_payload(db,SUPER)['count'] == 54
    decide(db, entries[11], 'reject')
    assert rating._approvals_payload(db,SUPER)['count'] == 53
    assert view(db)['rows'][0]['values'][qi] == pytest.approx(11/math.e)

import json
import sqlite3
from contextlib import closing

from eval_platform.campaign_records import read_campaign


def test_read_only_records(tmp_path):
    path = tmp_path / 'runs.sqlite'
    titles = {'review': '历史实测'}
    assert read_campaign(tmp_path, titles) == []
    assert not path.exists()
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE harness_experiments(id, name, created, batch_ids, plan);
            CREATE TABLE evaluation_batches(id, created, snapshot);
            CREATE TABLE evaluation_runs(batch_id, task_id, trial, status, result);
            CREATE TABLE task_versions(id, name, task_key);
            INSERT INTO harness_experiments VALUES('e','review','stamp','["b"]','{"factor":"context"}');
            INSERT INTO harness_experiments VALUES('other','unlisted','stamp','["b"]','{}');
            INSERT INTO evaluation_batches VALUES('b','stamp','{"model_name":"A","harness":{"label":"test"},"config":"private"}');
            INSERT INTO task_versions VALUES('t','Title','T1');
        """)
        for index, (state, passed) in enumerate([
            ('completed', True), ('completed', False), ('execution_error', False),
            ('grading_error', False), ('queued', None),
        ]):
            result = json.dumps(dict(passed=passed, task_score=int(bool(passed)), trace='private'))
            conn.execute("INSERT INTO evaluation_runs VALUES('b','t',?,?,?)", (index, state, result))
        conn.commit()
    before = path.read_bytes()
    (tmp_path / 'STOP').touch()
    records = read_campaign(tmp_path, titles)
    assert len(records) == 1
    batch = records[0]['cells'][0]
    assert batch['status'] == 'paused' and 'tasks' not in batch
    assert (batch['valid'], batch['total'], batch['pass_rate'], batch['errors']) == (2, 5, .5, 2)
    detail = read_campaign(tmp_path, titles, 'b')
    assert 'private' not in json.dumps(detail)
    assert [r['passed'] for r in detail[0]['cells'][0]['tasks']] == [True, False, None, None, None]
    assert read_campaign(tmp_path, titles, 'unknown') == []
    assert path.read_bytes() == before

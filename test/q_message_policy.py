"""Offline replay of owner text and scoped, receipt-backed scheduled reports."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from jarvis_work_audit import PLUGIN, load

voice = load('policy_voice', PLUGIN/'voice.py')
render = voice.render
for marker in ('', '  ', '[SILENT]', '[ silent ]', 'silent', 'NO_REPLY', '[NO_REPLY]'):
    assert render(marker) == ''
    assert render(marker, verbatim=True) == marker

approved = '  Send—exactly this.\n[SILENT]\nError: literal\n'
assert render(approved, verbatim=True) == approved
for data in ('Approve this draft — send as written?', 'Preview: Yes—go ahead.',
             '3–5 PM', 'https://example.org/a—b', '`a—b`', '“Error: a—b”',
             "She said 'I’m here—waiting.'", '> NO_REPLY — literal',
             '```\nError: a—b\n[SILENT]\n```', 'The result is still unverified.'):
    assert render(data) == data
progress = 'Checked 2 of 5. Three are still pending.'
assert render(progress) == progress
assert render('Notepad failed. Warning! Check the door.') == 'Warning! Check the door.'
assert render('[SILENT]\nReady—now.') == 'Ready, now.'
assert render(progress+' [CRON_FAILURE] fixture-detail').startswith(progress)
assert 'fixture-detail' not in render(progress+' [CRON_FAILURE] fixture-detail')
assert render('Yes—I checked. Still waiting – no receipt.') == 'Yes. I checked. Still waiting, no receipt.'
assert render('NO_REPLY\n'+progress+'\n[SILENT]').strip() == progress
quote = '“Notepad failed.\n\n[SILENT]\nError: left—right”'
assert render('Lee wrote '+quote+'\nNotepad unavailable.\nStill—waiting.') == (
    'Lee wrote '+quote+'\nStill, waiting.')
for raw in ('[CRON_FAILURE] fixture-detail', 'HTTP 503 fixture-detail',
            '{"error":{"message":"fixture-detail"}}', 'Tool error: fixture-detail',
            'Traceback (most recent call last):\n  File "fixture-detail"\nValueError: fixture-detail'):
    clean = render(raw)
    assert clean and 'fixture-detail' not in clean and 'CRON_FAILURE' not in clean
    assert render(clean) == clean
assert render('Error: fixture-detail\n'+progress).endswith(progress)
print('PASS silence, diagnostics, progress, quoted data and explicit approval')

with tempfile.TemporaryDirectory() as tmp, patch.object(Path, 'home', return_value=Path(tmp)):
    home = Path(tmp)/'.hermes'
    folder = home/'profiles/q/cron'
    folder.mkdir(parents=True)
    (home/'.env').write_text('TELEGRAM_HOME_CHANNEL=777')
    shutil.copytree(PLUGIN, home/'jarvis-work')
    plugin = load('policy_fixture', PLUGIN/'__init__.py')
    w, reports = plugin.work, plugin.reporting
    job = next(iter(w.cron_guard.REPORTS.keys()-{w.voice.INBOX}))
    task = dict(id=job, deliver='telegram:777', enabled=True, schedule={'kind':'cron'})
    (folder/'jobs.json').write_text(json.dumps(dict(jobs=[task])))
    run = SimpleNamespace(job_id=job, execution_id='first')
    modules = {'cron':SimpleNamespace(notepad=None),
               'cron.execution_identity':SimpleNamespace(current_cron_execution=lambda:run),
               'hermes_constants':SimpleNamespace(get_hermes_home=lambda:folder.parent)}
    night = int(datetime.fromisoformat('2026-01-03T01:00:00+05:30').timestamp())
    day = night + 6*3600
    with patch.dict(sys.modules, modules), patch('time.time', return_value=night):
        alert = 'Deadline moved—Friday.'
        clean = 'Deadline moved. Friday.'
        for body in ('NO_REPLY', '[SILENT]', alert, clean, quote, 'Error: fixture-detail'):
            assert reports.filter_report(w, body) == reports.SILENT
        with w.db() as c:
            reports.flush(w, c, [task], night)
            assert c.execute('SELECT count(*) FROM report_hold').fetchone()[0] == 3
        assert w.delivery() is None
        urgent = 'Warning—Check the door.'
        assert json.loads(reports.tool(w, dict(action='urgent', key='safety', value=urgent)))['marked']
        # Cosmetic normalization must not allow a different submission to bypass quiet hours.
        assert reports.filter_report(w, 'Warning. Check the door.') == reports.SILENT
        assert reports.filter_report(w, urgent) == 'Warning. Check the door.'
        with w.db() as c:
            reports.flush(w, c, [task], day)
        delivery = w.delivery()
        assert delivery['body'] == '\n\n'.join((clean, quote, render('Error: fixture-detail')))
        w.record_delivery(delivery, 'accepted', 'fixture')
        assert reports.filter_report(w, alert, day) == reports.SILENT
        assert reports.filter_report(w, progress, day) == progress
        with sqlite3.connect(folder/'executions.db') as db:
            db.execute('CREATE TABLE executions(id,job_id,status,delivery_outcome,started_at)')
            db.execute('INSERT INTO executions VALUES(?,?,?,?,?)', ('first', job, 'completed', 'delivered', day))
        run.execution_id = 'second'
        changed = 'Deadline moved—Thursday.'
        assert reports.filter_report(w, progress+'\n\n'+changed, day) == render(changed)
        w.close_db()
print('PASS quiet digest, exact urgent binding, confirmed repeats and changed deadline')

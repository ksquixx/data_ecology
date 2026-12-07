"""Isolated integration suite. Never reads/writes the working inventory/archive."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sandbox=tempfile.TemporaryDirectory()
root=Path(sandbox.name)
os.environ['ECOLOGY_DB']=str(root/'test.db')
os.environ['ECOLOGY_ARCHIVE']=str(root/'archive')
os.environ['ECOLOGY_STATE']=str(root/'state')
os.environ['ECOLOGY_MONGO']='mongodb://127.0.0.1:1'
from app import app
from database.db import Session, FileRecord
from database.models import User, Analysis
from werkzeug.security import generate_password_hash
import ecology as eco

class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.config.update(TESTING=True)
        cls.client=app.test_client()
        cls.client.get('/setup')
        cls.post('/setup',{'username':'administrator','password':'correct-password'})
        with Session() as s:
            for name,role in [('owner1','owner'),('owner2','owner'),('auditor','auditor'),('steward','steward')]:
                s.add(User(username=name,password=generate_password_hash('correct-password'),role=role))
            s.commit()
        (eco.ROOT/'a.txt').write_text('identical contents')
        (eco.ROOT/'b.txt').write_text('identical contents')
        (eco.ROOT/'empty.tmp').write_bytes(b'')

    @classmethod
    def tearDownClass(cls):
        import logging
        from database.db import engine
        engine.dispose(); logging.shutdown()

    @classmethod
    def post(cls,path,data=None):
        with cls.client.session_transaction() as sess: csrf=sess.get('csrf','')
        values=dict(data or {}); values['csrf']=csrf
        return cls.client.post(path,data=values,follow_redirects=True)

    def login(self,name):
        self.post('/logout'); self.client.get('/login')
        r=self.post('/login',dict(username=name,password='correct-password')); self.assertEqual(r.status_code,200)

    def test_01_scan_and_analysis(self):
        self.login('administrator')
        self.assertEqual(self.post('/scan').status_code,200)
        with patch('ecology.mongo_save',return_value=False): r=self.post('/analysis')
        self.assertEqual(r.status_code,200,r.data.decode())
        with Session() as s:
            result=json.loads(s.query(Analysis).first().payload)
            self.assertEqual(result['total_files'],3)
            self.assertEqual(result['duplicate_bytes'],len(b'identical contents'))
            self.assertEqual(result['candidate_bytes'],len(b'identical contents'))
            self.assertEqual(len(result['duplicates']),1)
            s.query(FileRecord).filter_by(name='a.txt').first().owner='owner1'; s.commit()
        for url in ['/','/archive','/analysis','/history','/settings','/users','/audit','/backups','/about','/report.csv']:
            self.assertEqual(self.client.get(url).status_code,200,url)

    def test_02_roles_and_csrf(self):
        self.login('owner1')
        self.assertNotIn(b'b.txt',self.client.get('/archive').data)
        self.assertEqual(self.client.get('/users').status_code,403)
        self.assertEqual(self.post('/scan').status_code,403)
        self.assertEqual(self.client.post('/files/1/request-delete').status_code,400)
        self.login('auditor')
        self.assertEqual(self.post('/analysis').status_code,403)
        self.assertEqual(self.client.get('/files/new').status_code,403)
        self.assertEqual(self.client.get('/audit').status_code,200)
        self.login('administrator')

    def test_03_incremental_restore_tamper(self):
        first=eco.backup('full')
        (eco.ROOT/'a.txt').write_text('new version')
        (eco.ROOT/'b.txt').unlink()
        second=eco.backup('incremental')
        m=eco.verify_backup(second)
        raw=(eco.STATE/'backups'/second/'files/a.txt').read_bytes()
        self.assertTrue(raw.startswith(eco.SNAPSHOT_MAGIC))
        self.assertNotIn(b'new version',raw)
        self.assertNotIn('b.txt',m['files'])
        self.assertEqual(m['files']['empty.tmp']['source'],first)
        restored=eco.restore_backup(second)
        self.assertEqual((restored/'archive/a.txt').read_text(),'new version')
        self.assertFalse((restored/'archive/b.txt').exists())
        (eco.STATE/'backups'/first/'files/empty.tmp').write_text('corruption')
        with self.assertRaises(ValueError): eco.verify_backup(second)

    def test_04_crud_and_validation(self):
        self.login('owner1')
        r=self.post('/files/new',{'file':(io.BytesIO(b'uploaded'),'new.txt')})
        self.assertEqual(r.status_code,200)
        with Session() as s: rid=s.query(FileRecord).filter_by(name='new.txt').one().id
        self.assertEqual(self.post(f'/files/{rid}/edit',{'category':'general','last_access':'2026-01-01T00:00'}).status_code,200)
        self.assertEqual(self.post(f'/files/{rid}/request-delete').status_code,200)
        self.login('owner2')
        self.assertEqual(self.client.get(f'/files/{rid}/edit').status_code,403)
        self.login('administrator')
        self.assertEqual(self.post(f'/files/{rid}/delete',{'confirm':'wrong'}).status_code,400)
        self.assertEqual(self.post(f'/files/{rid}/delete',{'confirm':'DELETE'}).status_code,200)
        with Session() as s: self.assertEqual(s.get(FileRecord,rid).status,'deleted')
        with self.assertRaises(ValueError): eco.safe_path('../escape')
        with self.assertRaises(ValueError): eco.safe_path('C:/escape')


    def test_05_retention_missing_and_quality(self):
        from datetime import datetime, timedelta
        self.login('administrator')
        with Session() as s:
            eco.scan(s)
            r=s.query(FileRecord).filter_by(name='a.txt').one()
            r.modified=datetime.now()-timedelta(days=4000)
            s.commit()
        self.assertEqual(self.post('/lifecycle').status_code,200)
        self.assertTrue((eco.STATE/'archived/a.txt').exists())
        self.assertFalse((eco.ROOT/'a.txt').exists())
        with Session() as s:
            eco.scan(s); s.commit()
            self.assertEqual(s.query(FileRecord).filter_by(name='a.txt').one().status,'archived')
            result=eco.analyze(s)
            self.assertGreaterEqual(result['index'],0)
            self.assertLessEqual(result['index'],100)
        restored=eco.restore_backup(eco.backup('full'))
        self.assertTrue((restored/'archive/__archived__/a.txt').exists())

    def test_06_invalid_settings_and_last_admin(self):
        self.login('administrator')
        with Session() as s: uid=s.query(User).filter_by(username='administrator').one().id
        self.assertEqual(self.post('/users',dict(id=str(uid),role='owner')).status_code,400)
        data=dict(outdated_days='730',dark_days='365',cost_per_gib_month='nan',kwh_per_gib_month='0.01',weights='0.15,0.35,0.3,0.2',retention='{"general": 3650}')
        self.assertEqual(self.post('/settings',data).status_code,400)
        data['cost_per_gib_month']='2'; data['weights']='1,1,1,1'
        self.assertEqual(self.post('/settings',data).status_code,400)
        data['weights']='0.15,0.35,0.3,0.2'
        self.assertEqual(self.post('/settings',data).status_code,200)

    def test_07_browser_idle_connection(self):
        import socket
        import threading
        import urllib.request
        from werkzeug.serving import make_server
        server=make_server('127.0.0.1',0,app,threaded=True)
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        idle=socket.create_connection(('127.0.0.1',server.server_port),timeout=2)
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{server.server_port}/login',timeout=3) as response:
                self.assertEqual(response.status,200)
                self.assertIn('Вход'.encode(),response.read())
        finally:
            idle.close(); server.shutdown(); server.server_close(); worker.join(timeout=3)

    def test_08_preview_and_access(self):
        self.login('owner1')
        content='Привет <script>alert(1)</script>'
        self.assertEqual(self.post('/files/new',{'file':(io.BytesIO(content.encode()),'preview-safe.txt')}).status_code,200)
        with Session() as s:
            r=s.query(FileRecord).filter_by(name='preview-safe.txt').one(); rid=r.id; accessed=r.last_access
        response=self.client.get(f'/files/{rid}/view')
        self.assertEqual(response.status_code,200)
        self.assertIn('Привет &lt;script&gt;'.encode(),response.data)
        self.assertNotIn(b'<script>alert(1)</script>',response.data)
        self.assertIn(f'/files/{rid}/view'.encode(),self.client.get('/archive').data)
        with self.client.get(f'/files/{rid}/content') as download:
            self.assertEqual(download.data,content.encode())
            self.assertIn('attachment',download.headers['Content-Disposition'])
            self.assertEqual(download.headers['X-Content-Type-Options'],'nosniff')
        with Session() as s: self.assertEqual(s.get(FileRecord,rid).last_access,accessed)
        self.login('owner2')
        self.assertEqual(self.client.get(f'/files/{rid}/view').status_code,403)
        self.assertEqual(self.client.get(f'/files/{rid}/content').status_code,403)
        self.login('auditor')
        self.assertEqual(self.client.get(f'/files/{rid}/view').status_code,200)
        self.login('administrator')
        with Session() as s:
            archived=s.query(FileRecord).filter_by(name='a.txt').one().id
            deleted=s.query(FileRecord).filter_by(name='new.txt').one().id
        self.assertIn(b'new version',self.client.get(f'/files/{archived}/view').data)
        self.assertIn('Содержимое недоступно'.encode(),self.client.get(f'/files/{deleted}/view').data)
        self.assertEqual(self.client.get(f'/files/{deleted}/content').status_code,404)

    def test_09_pending_filter_and_rejection(self):
        from database.models import Audit
        self.login('owner1')
        with Session() as s:
            rid=s.query(FileRecord).filter_by(name='preview-safe.txt').one().id
            before=(eco.ROOT/s.get(FileRecord,rid).path).read_bytes()
        self.assertEqual(self.post(f'/files/{rid}/request-delete').status_code,200)
        self.assertEqual(self.post(f'/files/{rid}/request-delete').status_code,400)
        self.assertEqual(self.post(f'/files/{rid}/reject-delete').status_code,403)
        self.login('owner2')
        self.assertNotIn(b'preview-safe.txt',self.client.get('/archive?status=pending_deletion').data)
        self.login('administrator')
        queue=self.client.get('/archive?status=pending_deletion').data
        self.assertIn(b'preview-safe.txt',queue)
        self.assertNotIn(b'>a.txt</a>',queue)
        self.assertIn('Отклонить удаление'.encode(),queue)
        self.assertEqual(self.client.post(f'/files/{rid}/reject-delete').status_code,400)
        response=self.post(f'/files/{rid}/reject-delete')
        self.assertEqual(response.status_code,200)
        self.assertNotIn(b'preview-safe.txt',response.data)
        with Session() as s:
            r=s.get(FileRecord,rid)
            self.assertIsNone(r.deletion_requested)
            self.assertEqual(r.status,'active')
            self.assertEqual((eco.ROOT/r.path).read_bytes(),before)
            self.assertTrue(s.query(Audit).filter_by(action='Отклонение запроса удаления').count())
        self.assertEqual(self.post(f'/files/{rid}/reject-delete').status_code,400)
        self.assertEqual(self.post(f'/files/{rid}/delete',{'confirm':'DELETE'}).status_code,400)

    def test_10_preview_formats_and_limits(self):
        import zipfile
        self.login('owner1')
        doc=io.BytesIO()
        with zipfile.ZipFile(doc,'w') as z:
            z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Текст Word</w:t></w:r></w:p></w:body></w:document>')
        cases=[('word.docx',doc.getvalue(),'Текст Word'),('russian.txt','Кириллица'.encode('cp1251'),'Кириллица'),('long.txt',b'x'*(1024*1024+10),'Показан только'),('binary.bin',b'\x00\xff','встроенный просмотр недоступен'),('unsafe.html',b'<script>alert(1)</script>','&lt;script&gt;')]
        for name,raw,expected in cases:
            self.assertEqual(self.post('/files/new',{'file':(io.BytesIO(raw),name)}).status_code,200)
            with Session() as s: rid=s.query(FileRecord).filter_by(name=name).one().id
            response=self.client.get(f'/files/{rid}/view')
            self.assertEqual(response.status_code,200,name)
            self.assertIn(expected.encode(),response.data,name)
            if name=='unsafe.html':
                with self.client.get(f'/files/{rid}/content?inline=1') as download:
                    self.assertIn('attachment',download.headers['Content-Disposition'])
        for name,raw,mime in [('sample.pdf',b'%PDF-1.4\n','application/pdf'),('sample.png',b'\x89PNG\r\n\x1a\n','image/png')]:
            self.assertEqual(self.post('/files/new',{'file':(io.BytesIO(raw),name)}).status_code,200)
            with Session() as s: rid=s.query(FileRecord).filter_by(name=name).one().id
            self.assertEqual(self.client.get(f'/files/{rid}/view').status_code,200)
            with self.client.get(f'/files/{rid}/content?inline=1') as response:
                self.assertEqual(response.mimetype,mime)
                self.assertIn('inline',response.headers['Content-Disposition'])
                self.assertEqual(response.data,raw)
        self.assertEqual(self.client.get('/files/999999/view').status_code,404)

    def test_11_archive_pagination_preserves_filters(self):
        self.login('owner1')
        with Session() as s:
            for n in range(23):
                s.add(FileRecord(name=f'paginated_{n:02}.txt',path=f'pagination/{n}.txt',size=10,extension='.txt',owner='owner1',category='general',status='active',deletion_requested='owner1'))
            s.commit()
        first=self.client.get('/archive?q=paginated_&status=pending_deletion&category=general&per_page=10')
        self.assertEqual(first.status_code,200)
        self.assertEqual(first.data.count(b'rel="noopener"'),10)
        self.assertIn(b'paginated_00.txt',first.data)
        self.assertNotIn(b'paginated_10.txt',first.data)
        self.assertIn(b'page=2',first.data)
        self.assertIn(b'status=pending_deletion',first.data)
        second=self.client.get('/archive?q=paginated_&status=pending_deletion&category=general&per_page=10&page=2')
        self.assertIn(b'paginated_10.txt',second.data)
        self.assertNotIn(b'paginated_00.txt',second.data)
        last=self.client.get('/archive?q=paginated_&per_page=10&page=999')
        self.assertEqual(last.data.count(b'rel="noopener"'),3)
        self.assertIn('Основные документы'.encode(),first.data)
        self.login('owner2')
        self.assertNotIn(b'paginated_00.txt',self.client.get('/archive?q=paginated_').data)

    def test_12_settings_separate_forms(self):
        self.login('administrator')
        data=dict(section='author',author_name='Тестовый автор',author_group='ИТ-21',author_contact='test@example.org',author_experience='Python',started='2026-11-16',finished='')
        self.assertEqual(self.post('/settings',data).status_code,200)
        work=dict(section='work',outdated_days='731',dark_days='366',cost_per_gib_month='2',kwh_per_gib_month='0.01',weight_0='15',weight_1='35',weight_2='30',weight_3='20',retention__general='3650')
        self.assertEqual(self.post('/settings',work).status_code,200)
        with Session() as s:
            cfg=eco.settings(s)
            self.assertEqual(cfg['author_name'],'Тестовый автор')
            self.assertEqual(cfg['weights'],[.15,.35,.3,.2])
            self.assertEqual(cfg['outdated_days'],731)
        work['weight_3']='21'
        self.assertEqual(self.post('/settings',work).status_code,400)
        with Session() as s: self.assertEqual(eco.settings(s)['weights'],[.15,.35,.3,.2])
        page=self.client.get('/settings').data
        self.assertNotIn(b'name="weights"',page)
        self.assertNotIn(b'name="retention"',page)
        self.assertIn(b'name="weight_3"',page)
        self.assertIn(b'name="retention__general"',page)


    def test_13_bulk_deletion_respects_roles_and_preserves_filters(self):
        names = ('bulk_first.txt', 'bulk_second.txt', 'bulk_other_owner.txt')
        with Session.begin() as s:
            records = []
            for name, owner in zip(names, ('owner1', 'owner1', 'owner2')):
                (eco.ROOT / name).write_text(name, encoding='utf-8')
                records.append(FileRecord(name=name, path=name, extension='.txt',
                                          owner=owner, status='active'))
            s.add_all(records)
            s.flush()
            first, second, other = (r.id for r in records)

        self.login('owner1')
        form = {'file_ids': [first, other], 'archive_query': 'status=active&q=bulk_&per_page=10'}
        self.assertEqual(self.post('/files/request-delete', form).status_code, 403)
        with Session() as s:
            self.assertIsNone(s.get(FileRecord, first).deletion_requested)
        form['file_ids'] = [first, second]
        response = self.post('/files/request-delete', form)
        self.assertEqual(response.status_code, 200)
        redirect = response.history[0].headers['Location']
        self.assertIn('status=active', redirect)
        self.assertIn('q=bulk_', redirect)
        self.assertIn('per_page=10', redirect)
        self.assertTrue(redirect.endswith('#archive-results'))
        self.assertEqual(self.post('/files/delete', {**form, 'confirm': 'DELETE'}).status_code, 403)

        self.login('administrator')
        form['archive_query'] = 'status=pending_deletion&q=bulk_'
        with patch('ecology.backup', wraps=eco.backup) as backup:
            self.assertEqual(self.post('/files/delete', {**form, 'confirm': 'wrong'}).status_code, 400)
            self.assertEqual(self.post('/files/delete', {'file_ids': [first, other],
                                                         'confirm': 'DELETE'}).status_code, 400)
            backup.assert_not_called()
            self.assertEqual(self.post('/files/delete', {**form, 'confirm': 'DELETE'}).status_code, 200)
            backup.assert_called_once_with('full')
        with Session() as s:
            self.assertEqual([s.get(FileRecord, rid).status for rid in (first, second, other)],
                             ['deleted', 'deleted', 'active'])
        self.assertEqual([(eco.ROOT / name).is_file() for name in names], [False, False, True])

        archive = self.client.get('/archive?q=bulk_').data
        self.assertIn(b'bulk_other_owner.txt', archive)
        self.assertNotIn(b'bulk_first.txt', archive)
        self.assertNotIn(b'bulk_second.txt', archive)
        self.assertNotIn(b'value="deleted"', archive)
        self.assertNotIn(b'bulk_first.txt', self.client.get('/archive?status=deleted').data)
        self.assertIn(b'bulk_first.txt', self.client.get('/audit').data)


    def test_14_selective_archive_moves_only_selected_working_files(self):
        names = ('selective_one.txt', 'selective_two.txt', 'selective_other.txt')
        with Session.begin() as s:
            records = []
            for name in names:
                (eco.ROOT / name).write_text(name, encoding='utf-8')
                records.append(FileRecord(name=name, path=name, extension='.txt',
                                          owner='owner1', status='active'))
            s.add_all(records)
            s.flush()
            ids = [r.id for r in records]

        data = {'file_ids': ids[:2], 'archive_query': 'status=active&q=selective_'}
        self.login('owner1')
        self.assertNotIn(b'formaction="/files/archive"', self.client.get('/archive?q=selective_').data)
        self.assertEqual(self.post('/files/archive', data).status_code, 403)

        self.login('administrator')
        self.assertIn(b'formaction="/files/archive"', self.client.get('/archive?q=selective_').data)
        with patch('sqlalchemy.orm.Session.commit', side_effect=RuntimeError('test commit failure')):
            self.assertEqual(self.post('/files/archive', data).status_code, 500)
        self.assertTrue(all((eco.ROOT / name).is_file() for name in names))

        response = self.post('/files/archive', data)
        self.assertEqual(response.status_code, 200)
        self.assertIn('status=active', response.history[0].headers['Location'])
        self.assertNotIn(names[0].encode(), response.data)
        self.assertIn(names[2].encode(), response.data)
        self.assertEqual(self.post('/files/archive', {'file_ids': [ids[0], ids[2]]}).status_code, 400)
        for rid, name in zip(ids[:2], names[:2]):
            self.assertFalse((eco.ROOT / name).exists())
            self.assertEqual((eco.STATE / 'archived' / name).read_text(encoding='utf-8'), name)
            self.assertIn(name.encode(), self.client.get(f'/files/{rid}/view').data)
        self.assertTrue((eco.ROOT / names[2]).is_file())
        with Session() as s:
            self.assertEqual([s.get(FileRecord, rid).status for rid in ids], ['archived', 'archived', 'active'])


    def test_15_user_deletion_revokes_access_and_preserves_owned_files(self):
        username = 'owner-to-delete'
        path = 'preserved-owner-file.txt'
        with Session.begin() as s:
            account = User(username=username, password=generate_password_hash('correct-password'),
                           role='owner')
            record = FileRecord(name=path, path=path, owner=username, status='active')
            (eco.ROOT / path).write_text('preserved content', encoding='utf-8')
            s.add_all([account, record])
            s.flush()
            uid, file_id = account.id, record.id

        old_session = app.test_client()
        old_session.get('/login')
        with old_session.session_transaction() as state:
            csrf = state['csrf']
        credentials = {'username': username, 'password': 'correct-password', 'csrf': csrf}
        self.assertEqual(old_session.post('/login', data=credentials).status_code, 302)
        self.assertEqual(old_session.get(f'/files/{file_id}/view').status_code, 200)

        self.login('owner1')
        action = f'/users/{uid}/delete'
        confirmation = {'confirmed': 'yes'}
        self.assertEqual(self.post(action, confirmation).status_code, 403)

        self.login('administrator')
        with Session() as s:
            own_id = s.query(User).filter_by(username='administrator').one().id
        own_action = f'/users/{own_id}/delete'
        self.assertNotIn(own_action.encode(), self.client.get('/users').data)
        self.assertEqual(self.post(own_action, confirmation).status_code, 403)
        self.assertEqual(self.client.post(action, data=confirmation).status_code, 400)
        self.assertEqual(self.post(action).status_code, 400)
        self.assertIn(action.encode(), self.client.get('/users').data)
        self.assertEqual(self.post(action, confirmation).status_code, 200)
        self.assertNotIn(action.encode(), self.client.get('/users').data)
        self.assertEqual(self.post(action, confirmation).status_code, 404)
        self.assertEqual(self.post('/users', {'id': uid, 'role': 'auditor'}).status_code, 404)
        self.assertIn(username.encode(), self.client.get('/audit').data)

        revoked = old_session.get(f'/files/{file_id}/view')
        self.assertEqual(revoked.status_code, 302)
        self.assertTrue(revoked.location.endswith('/login'))
        with old_session.session_transaction() as state:
            credentials['csrf'] = state['csrf']
        self.assertEqual(old_session.post('/login', data=credentials).status_code, 400)
        self.assertEqual(old_session.post('/register', data=credentials).status_code, 400)
        self.assertIn(b'preserved content', self.client.get(f'/files/{file_id}/view').data)

if __name__=='__main__': unittest.main(verbosity=2)

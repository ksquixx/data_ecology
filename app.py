"""Local Flask application. Run app.py and open http://127.0.0.1:5002."""
import csv
import codecs
import io
import json
import logging
import math
import os
import secrets
import shutil
import zipfile
import xml.etree.ElementTree as ET
from threading import RLock
from datetime import datetime
from functools import wraps
from pathlib import Path
from urllib.parse import parse_qsl
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for, Response, send_file
from sqlalchemy import or_
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from database.db import Session, FileRecord
from database.models import User, Setting, Audit, Analysis
import ecology as eco

# HTTP connections may overlap; serialize changes to the filesystem/inventory.
mutation_lock = RLock()


def create_app(test_config=None):
    app=Flask(__name__)
    eco.initialize()
    key=eco.STATE/'session.key'
    if not key.exists(): key.write_text(secrets.token_hex(32),encoding='ascii')
    app.config.update(SECRET_KEY=key.read_text(encoding='ascii'), MAX_CONTENT_LENGTH=20*1024*1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax')
    if test_config: app.config.update(test_config)
    logging.basicConfig(filename=str(eco.STATE/'application.log'),level=logging.INFO,encoding='utf-8')

    def active_users():
        return g.db.query(User).filter(User.deleted_at.is_(None))

    @app.before_request
    def before():
        if request.method == 'POST':
            mutation_lock.acquire()
            g.mutation_locked = True
        g.db = Session()
        uid = session.get('uid')
        g.user = active_users().filter_by(id=uid).first() if uid else None
        if uid and g.user is None:
            session.pop('uid', None)
        if request.method=='POST' and (not session.get('csrf') or not secrets.compare_digest(session['csrf'],request.form.get('csrf',''))):
            abort(400,description='Форма устарела. Обновите страницу.')
        if not active_users().count() and request.endpoint not in ('setup','static'):
            return redirect(url_for('setup'))
        if request.endpoint not in ('setup','login','register','static') and not g.user:
            return redirect(url_for('login'))

    @app.teardown_request
    def close(error):
        try:
            if hasattr(g,'db'): g.db.rollback(); g.db.close()
        finally:
            if getattr(g, 'mutation_locked', False):
                g.mutation_locked = False
                mutation_lock.release()

    @app.context_processor
    def context():
        if 'csrf' not in session: session['csrf']=secrets.token_hex(32)
        return dict(csrf=session['csrf'],user=getattr(g,'user',None),roles=eco.ROLES,category_labels={'general':'Основные документы','temporary':'Временные файлы','backups':'Резервные копии'},status_labels={'active':'Рабочий','archived':'В архиве','missing':'Нет на диске','deleted':'Удалён'})

    @app.template_filter('megabytes')
    def megabytes(size):
        if 0 < size < 10_000:
            return '< 0,01'
        return f'{size / 1_000_000:,.2f}'.replace(',', '\u202f').replace('.', ',')

    def allowed(*roles):
        def decorate(fn):
            @wraps(fn)
            def wrapped(*a,**kw):
                if not g.user or g.user.role not in roles: abort(403)
                return fn(*a,**kw)
            return wrapped
        return decorate

    def commit(action,detail=''):
        eco.audit(g.db,g.user.username if g.user else 'setup',action,detail); g.db.commit()

    def page(title,**kw): return render_template('portal.html', title=title, **kw)

    def own(record):
        if g.user.role=='owner' and record.owner!=g.user.username: abort(403)
        return record

    def record(rid): return own(g.db.get(FileRecord,rid) or abort(404))

    @app.route('/setup',methods=['GET','POST'])
    def setup():
        if active_users().count(): return redirect(url_for('login'))
        if request.method=='POST':
            name=request.form.get('username','').strip(); pwd=request.form.get('password','')
            if len(name)<3 or len(pwd)<10: raise ValueError('Имя от 3 символов, пароль от 10 символов.')
            u=User(username=name,password=generate_password_hash(pwd),role='admin'); g.db.add(u)
            commit('Создан первый администратор',name)
            session['uid']=u.id
            return redirect(url_for('index'))
        return page('Первый запуск',view='auth',auth='setup')

    @app.route('/register',methods=['GET','POST'])
    def register():
        if request.method=='POST':
            name=request.form.get('username','').strip(); pwd=request.form.get('password','')
            if len(name)<3 or len(name)>80 or len(pwd)<10: raise ValueError('Имя 3–80 символов, пароль от 10 символов.')
            if g.db.query(User).filter_by(username=name).first(): raise ValueError('Такое имя уже занято.')
            g.db.add(User(username=name,password=generate_password_hash(pwd),role='owner')); commit('Регистрация',name)
            flash('Регистрация выполнена. Войдите в систему.'); return redirect(url_for('login'))
        return page('Регистрация владельца',view='auth',auth='register')

    @app.route('/login',methods=['GET','POST'])
    def login():
        if request.method=='POST':
            u=active_users().filter_by(username=request.form.get('username','')).first()
            if not u or not check_password_hash(u.password,request.form.get('password','')):
                eco.audit(g.db,'anonymous','Неудачный вход'); g.db.commit()
                raise ValueError('Неверное имя или пароль.')
            session.clear(); session['uid']=u.id; session['csrf']=secrets.token_hex(32)
            eco.audit(g.db,u.username,'Вход'); g.db.commit(); return redirect(url_for('index'))
        return page('Вход',view='auth',auth='login')

    @app.post('/logout')
    def logout():
        commit('Выход'); session.clear(); return redirect(url_for('login'))

    def catalog_files():
        return g.db.query(FileRecord).filter(FileRecord.status.is_distinct_from('deleted'))

    @app.get('/')
    def index():
        latest=g.db.query(Analysis).order_by(Analysis.id.desc()).first() if g.user.role!='owner' else None
        return page('Обзор',view='dashboard',result=eco.analyze(g.db,owner=g.user.username) if g.user.role=='owner' else json.loads(latest.payload) if latest else None,users=active_users().count(),objects=catalog_files().count())

    @app.post('/scan')
    @allowed('admin','steward')
    def scan():
        n=eco.scan(g.db)
        if eco.settings(g.db).get('auto_archive'):
            moved=eco.apply_retention(g.db); eco.audit(g.db,g.user.username,'Автоматическое архивирование после сканирования',moved)
        commit('Сканирование',n)
        flash(f'Сканирование завершено: {n} файлов. CSV сохранён без изменений.'); return redirect(url_for('archive'))

    @app.route('/archive')
    def archive():
        catalog = catalog_files()
        if g.user.role == 'owner':
            catalog = catalog.filter(FileRecord.owner == g.user.username)
        query = catalog
        q=request.args.get('q','').strip()
        if q: query=query.filter(or_(*[col.contains(q,autoescape=True) for col in (FileRecord.name,FileRecord.path,FileRecord.owner)]))
        status=request.args.get('status','')
        if status=='pending_deletion':
            query=query.filter(FileRecord.deletion_requested.isnot(None), FileRecord.deletion_requested!='')
        elif status:
            query=query.filter(FileRecord.status==status)
        for field in ('extension','category'):
            if request.args.get(field): query=query.filter(getattr(FileRecord,field)==request.args[field])
        for key,col,op in [('min_size',FileRecord.size,'min'),('max_size',FileRecord.size,'max')]:
            if request.args.get(key):
                value=int(request.args[key]); query=query.filter(col>=value if op=='min' else col<=value)
        if request.args.get('access_before'): query=query.filter(FileRecord.last_access<datetime.fromisoformat(request.args['access_before']))
        sorts={'name':FileRecord.name.asc(),'size':FileRecord.size.desc(),'modified':FileRecord.modified.desc(),'access':FileRecord.last_access.asc()}
        total=query.count()
        per_page=request.args.get('per_page',20,type=int)
        if per_page not in (10,20,50): per_page=20
        pages=max(1,math.ceil(total/per_page))
        current_page=min(pages,max(1,request.args.get('page',1,type=int)))
        rows=query.order_by(sorts.get(request.args.get('sort'),FileRecord.name.asc()),FileRecord.id.asc()).offset((current_page-1)*per_page).limit(per_page).all()
        category_query = catalog.with_entities(FileRecord.category).distinct()
        categories=sorted(set(eco.settings(g.db)['retention'])|{r[0] for r in category_query if r[0]})
        args=request.args.to_dict(); args.pop('page',None)
        links={n:url_for('archive',**dict(args,page=n)) for n in range(1,pages+1)}
        return page('Архив файлов',view='archive',rows=rows,total=total,current_page=current_page,pages=pages,per_page=per_page,page_links=links,categories=categories)

    @app.route('/files/new',methods=['GET','POST'])
    @allowed('admin','steward','owner')
    def upload():
        if request.method=='POST':
            f=request.files.get('file')
            if not f or not f.filename: raise ValueError('Выберите файл.')
            name=secure_filename(f.filename)
            if not name: name='document.bin'
            rel='uploads/'+secrets.token_hex(8)+'/'+name; p=eco.safe_path(rel); p.parent.mkdir(parents=True); f.save(p)
            now=datetime.now()
            r=FileRecord(name=name,path=rel,extension=p.suffix.lower(),size=p.stat().st_size,sha256=eco.digest(p),created=now,modified=now,last_access=now,owner=g.user.username,category='general',status='active')
            g.db.add(r); commit('Загрузка файла',rel); return redirect(url_for('archive'))
        return page('Загрузка документа',view='upload')

    def file_location(r):
        if r.status not in ('active','archived'): return None
        root=eco.STATE/'archived' if r.status=='archived' else eco.ROOT
        path=eco.safe_path(r.path,root)
        return path if path.is_file() else None

    @app.get('/files/<int:rid>/view')
    def file_view(rid):
        r=record(rid); path=file_location(r)
        content=None; message=None; kind='download'; truncated=False
        if path is None:
            message='Файл удалён или отсутствует в хранилище. Содержимое недоступно.'
            kind='unavailable'
        else:
            extension=path.suffix.lower()
            if extension in {'.txt','.csv','.tsv','.ics','.json','.log','.tmp','.md','.xml','.yaml','.yml','.ini','.cfg','.py','.html','.css','.js'}:
                kind='text'
                with path.open('rb') as source: raw=source.read(1024*1024+1)
                truncated=len(raw)>1024*1024; raw=raw[:1024*1024]
                encoding='utf-16' if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else 'utf-8-sig'
                try: content=codecs.getincrementaldecoder(encoding)().decode(raw,final=not truncated)
                except UnicodeDecodeError: content=raw.decode('cp1251',errors='replace')
            elif extension=='.docx':
                kind='text'
                try:
                    with zipfile.ZipFile(path) as document:
                        entry=document.getinfo('word/document.xml')
                        if entry.file_size>16*1024*1024: raise ValueError('Документ слишком большой для встроенного просмотра. Скачайте его.')
                        xml=ET.fromstring(document.read(entry))
                    ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
                    content='\n'.join(''.join(p.itertext()) for p in xml.findall('.//w:p',ns))
                    truncated=len(content)>1024*1024; content=content[:1024*1024]
                    message='Текст Word без исходного оформления. Для полного документа используйте скачивание.'
                except (zipfile.BadZipFile,KeyError,ET.ParseError):
                    kind='download'; message='Не удалось прочитать Word-документ. Его можно скачать.'
            elif extension=='.pdf': kind='pdf'
            elif extension in {'.png','.jpg','.jpeg','.gif','.webp','.bmp'}: kind='image'
            else: message='Для этого формата встроенный просмотр недоступен. Скачайте файл и откройте его в подходящей программе.'
        return page(r.name,view='file_view',file=r,kind=kind,content=content,message=message,truncated=truncated)

    @app.get('/files/<int:rid>/content')
    def file_content(rid):
        r=record(rid); path=file_location(r)
        if path is None: abort(404)
        inline_types={'.pdf':'application/pdf','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.gif':'image/gif','.webp':'image/webp','.bmp':'image/bmp'}
        mime=inline_types.get(path.suffix.lower())
        inline=request.args.get('inline')=='1' and mime is not None
        response=send_file(path,as_attachment=not inline,download_name=r.name,mimetype=mime if inline else 'application/octet-stream',conditional=True)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Cache-Control']='private, no-store'
        response.headers['Content-Security-Policy']="default-src 'none'; frame-ancestors 'self'" if inline else "sandbox; default-src 'none'"
        return response

    @app.route('/files/<int:rid>/edit',methods=['GET','POST'])
    @allowed('admin','steward','owner')
    def edit(rid):
        r=record(rid)
        if request.method=='POST':
            if g.user.role!='owner': r.owner=request.form.get('owner','').strip() or None
            category=request.form.get('category','general')
            if category not in eco.settings(g.db)['retention']: raise ValueError('Неизвестная категория.')
            r.category=category
            raw=request.form.get('last_access',''); r.last_access=datetime.fromisoformat(raw) if raw else None
            if r.last_access and r.last_access>datetime.now(): raise ValueError('Дата обращения не может быть в будущем.')
            commit('Изменение метаданных',r.path); return redirect(url_for('archive'))
        return page('Метаданные файла',view='edit',file=r,categories=eco.settings(g.db)['retention'])

    def return_to_archive(default_status=None):
        archive_query = request.form.get('archive_query')
        if archive_query is None:
            return redirect(url_for('archive', status=default_status))
        fields = {'q', 'status', 'category', 'extension', 'min_size', 'max_size',
                  'access_before', 'sort', 'per_page', 'page'}
        filters = {key: value for key, value in parse_qsl(archive_query) if key in fields}
        return redirect(url_for('archive', _anchor='archive-results', **filters))

    def selected_files():
        values = request.form.getlist('file_ids')
        if not 1 <= len(values) <= 50:
            raise ValueError('Выберите от 1 до 50 файлов на текущей странице.')
        ids = dict.fromkeys(int(value) for value in values)
        return [record(rid) for rid in ids]

    def register_deletion_requests(files):
        if any(f.status == 'deleted' for f in files):
            raise ValueError('Файл уже удалён.')
        if any(f.deletion_requested for f in files):
            raise ValueError('Запрос удаления уже зарегистрирован.')
        for f in files:
            f.deletion_requested = g.user.username
            eco.audit(g.db, g.user.username, 'Запрос удаления', f.path)
        g.db.commit()

    @app.post('/files/<int:rid>/request-delete')
    @allowed('admin','steward','owner')
    def request_delete(rid):
        register_deletion_requests([record(rid)])
        flash('Запрос зарегистрирован. Удаление подтверждает администратор.')
        return return_to_archive()

    @app.post('/files/request-delete')
    @allowed('admin','steward','owner')
    def request_bulk_delete():
        files = selected_files()
        register_deletion_requests(files)
        flash(f'Запрошено удаление файлов: {len(files)}. Удаление подтверждает администратор.')
        return return_to_archive()

    @app.post('/files/<int:rid>/reject-delete')
    @allowed('admin')
    def reject_delete(rid):
        r=record(rid)
        if not r.deletion_requested or r.status=='deleted': raise ValueError('Активного запроса удаления нет.')
        requester=r.deletion_requested
        r.deletion_requested=None
        commit('Отклонение запроса удаления',f'{r.path}; инициатор: {requester}')
        flash('Запрос удаления отклонён. Файл сохранён.')
        return return_to_archive(default_status='pending_deletion')

    def confirm_deletion(files):
        if request.form.get('confirm') != 'DELETE' or any(not f.deletion_requested for f in files):
            raise ValueError('Нужен запрос и подтверждение словом DELETE.')
        if any(f.status == 'deleted' for f in files):
            raise ValueError('Файл уже удалён.')
        paths = [eco.safe_path(f.path, eco.STATE / 'archived' if f.status == 'archived' else eco.ROOT)
                 for f in files]
        eco.backup('full')
        failed = 0
        for f, path in zip(files, paths):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                app.logger.exception('Failed to remove %s', f.path)
                failed += 1
                continue
            f.status = 'deleted'
            f.deletion_requested = None
            commit('Подтверждённое удаление', f.path)
        if failed:
            flash(f'Удалено файлов: {len(files) - failed}. Не удалось удалить: {failed}. Запросы этих файлов сохранены.')
        else:
            flash(f'Удалено файлов: {len(files)}.')

    @app.post('/files/<int:rid>/delete')
    @allowed('admin')
    def delete(rid):
        confirm_deletion([record(rid)])
        return return_to_archive()

    @app.post('/files/delete')
    @allowed('admin')
    def bulk_delete():
        confirm_deletion(selected_files())
        return return_to_archive(default_status='pending_deletion')

    @app.post('/files/archive')
    @allowed('admin')
    def bulk_archive_files():
        files = selected_files()
        if any(f.deletion_requested for f in files):
            raise ValueError('Сначала обработайте запросы на удаление выбранных файлов.')
        with eco.archive_files(g.db, files) as moved:
            for f in files:
                eco.audit(g.db, g.user.username, 'Архивирование файла', f.path)
            g.db.commit()
        flash(f'Переведено в архив файлов: {moved}.')
        return return_to_archive()

    @app.post('/lifecycle')
    @allowed('admin')
    def lifecycle():
        moved=eco.apply_retention(g.db)
        commit('Применение правил архивирования',moved); flash(f'Переведено в архив: {moved}. Удаление требует отдельного подтверждения.')
        return redirect(url_for('archive'))

    @app.route('/analysis',methods=['GET','POST'])
    @allowed('admin','steward','auditor')
    def analysis():
        if request.method=='POST':
            if g.user.role=='auditor': abort(403)
            result=eco.analyze(g.db)
            a=Analysis(payload=json.dumps(result,ensure_ascii=False)); g.db.add(a); g.db.flush()
            result['local_id']=a.id; ok=eco.mongo_save(result)
            a.payload=json.dumps(result,ensure_ascii=False); a.mongo_status='saved' if ok else 'pending'
            commit('Анализ',f'MongoDB: {ok}')
            flash('Анализ сохранён.' if ok else 'Анализ сохранён локально. MongoDB недоступна; можно повторить синхронизацию из истории.')
            return redirect(url_for('index') if request.form.get('return_to')=='dashboard' else url_for('analysis',id=a.id))
        a=g.db.get(Analysis,int(request.args['id'])) if request.args.get('id') else g.db.query(Analysis).order_by(Analysis.id.desc()).first()
        return page('Анализ и рекомендации',view='analysis',result=json.loads(a.payload) if a else None)

    @app.post('/analyze')
    @allowed('admin','steward')
    def analyze(): return analysis()

    @app.get('/history')
    @allowed('admin','steward','auditor')
    def history():
        records=g.db.query(Analysis).order_by(Analysis.id.desc()).all()
        legacy,error=eco.legacy_history()
        return page('История анализа',view='history',legacy=legacy,mongo_error=error,records=[dict(id=a.id,created=a.created,mongo=a.mongo_status,result=json.loads(a.payload)) for a in records])

    @app.post('/history/sync')
    @allowed('admin','steward')
    def sync():
        count=0
        for a in g.db.query(Analysis).filter_by(mongo_status='pending'):
            if eco.mongo_save(json.loads(a.payload)): a.mongo_status='saved'; count+=1
            else: break
        commit('Синхронизация MongoDB',count); flash(f'Отправлено: {count}.'); return redirect(url_for('history'))

    @app.get('/report.csv')
    @allowed('admin','steward','auditor')
    def report():
        a=g.db.query(Analysis).order_by(Analysis.id.desc()).first()
        if not a: raise ValueError('Сначала выполните анализ.')
        result=json.loads(a.payload); output=io.StringIO(); w=csv.writer(output)
        w.writerow(['Путь','Байт','Причины'])
        for r in result['candidates']:
            values=[r['path'],r['size'],'; '.join(r['reasons'])]
            w.writerow(["'"+str(v) if str(v).startswith(('=','+','-','@')) else v for v in values])
        commit('Экспорт отчёта',a.id)
        return Response('\ufeff'+output.getvalue(),content_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename=analysis.csv'})

    @app.route('/settings',methods=['GET','POST'])
    @allowed('admin','steward')
    def settings():
        cfg=eco.settings(g.db)
        if request.method=='POST':
            form_section=request.form.get('section','all')
            if form_section not in ('work','author','all'): raise ValueError('Неизвестный раздел настроек.')
            values={}
            if form_section in ('work','all'):
                values['auto_archive']=request.form.get('auto_archive')=='on'
                for key in ('outdated_days','dark_days'):
                    v=int(request.form[key])
                    if not 1<=v<=36500: raise ValueError('Порог: от 1 до 36500 дней.')
                    values[key]=v
                for key in ('cost_per_gib_month','kwh_per_gib_month'):
                    v=float(request.form[key])
                    if not math.isfinite(v) or v<0: raise ValueError('Тариф должен быть конечным неотрицательным числом.')
                    values[key]=v
                if 'weight_0' in request.form:
                    weights=[float(request.form[f'weight_{i}'])/100 for i in range(4)]
                else: weights=[float(x.strip()) for x in request.form['weights'].split(',')]
                if len(weights)!=4 or any(not math.isfinite(x) or x<0 or x>1 for x in weights) or abs(sum(weights)-1)>1e-8: raise ValueError('Сумма четырёх весов должна быть равна 100%.')
                values['weights']=weights
                if 'retention' in request.form: retention=json.loads(request.form['retention'])
                else: retention={key:int(request.form['retention__'+key]) for key in cfg['retention']}
                if not isinstance(retention,dict) or 'general' not in retention or any(not isinstance(k,str) or not isinstance(v,int) or isinstance(v,bool) or not 1<=v<=36500 for k,v in retention.items()): raise ValueError('Срок хранения: целое число от 1 до 36500 дней для каждой категории.')
                values['retention']=retention
            if form_section in ('author','all'):
                for key in ('author_name','author_group','author_contact','author_experience','started','finished'):
                    values[key]=request.form.get(key,cfg[key]).strip()
                for key in ('started','finished'):
                    if values[key]: datetime.fromisoformat(values[key])
                if values['started'] and values['finished'] and values['finished']<values['started']: raise ValueError('Завершение не может быть раньше начала работ.')
            for key,value in values.items():
                r=g.db.get(Setting,key) or Setting(key=key); r.value=json.dumps(value,ensure_ascii=False); g.db.add(r)
            commit('Изменение настроек',form_section); flash('Настройки сохранены.'); return redirect(url_for('settings'))
        return page('Правила и настройки',view='settings',cfg=cfg)

    @app.route('/users',methods=['GET','POST'])
    @allowed('admin')
    def users():
        if request.method=='POST':
            u = active_users().filter_by(id=int(request.form['id'])).first() or abort(404)
            role = request.form['role']
            if role not in eco.ROLES: raise ValueError('Недопустимая роль.')
            if u.role=='admin' and role!='admin' and active_users().filter_by(role='admin').count()==1: raise ValueError('Нельзя убрать последнего администратора.')
            u.role=role; commit('Изменение роли',u.username+': '+role); return redirect(url_for('users'))
        return page('Пользователи', view='users', rows=active_users().order_by(User.id).all())

    @app.post('/users/<int:uid>/delete')
    @allowed('admin')
    def delete_user(uid):
        if uid == g.user.id:
            abort(403)
        if request.form.get('confirmed') != 'yes':
            raise ValueError('Подтвердите удаление учётной записи.')
        target = active_users().filter_by(id=uid).first() or abort(404)
        target.deleted_at = datetime.now()
        target.password = ''
        commit('Удаление пользователя', target.username)
        flash(f'Учётная запись «{target.username}» удалена.')
        return redirect(url_for('users'))

    @app.get('/audit')
    @allowed('admin','auditor')
    def audit(): return page('Журнал действий',view='audit',rows=g.db.query(Audit).order_by(Audit.id.desc()).limit(1000).all())

    @app.route('/backups',methods=['GET','POST'])
    @allowed('admin')
    def backups():
        if request.method=='POST':
            action=request.form.get('action'); name=request.form.get('name','')
            if action=='create':
                kind=request.form.get('kind')
                if kind not in ('full','incremental'): raise ValueError('Неизвестный вид копии.')
                name=eco.backup(kind); flash('Создана и проверена копия '+name)
            elif action=='verify': eco.verify_backup(name); flash('Все контрольные суммы совпадают.')
            elif action=='restore':
                if request.form.get('confirm')!='RESTORE': raise ValueError('Для восстановления введите RESTORE.')
                target=eco.restore_backup(name); flash('Восстановлено и проверено: '+str(target))
            else: raise ValueError('Неизвестная операция.')
            commit('Резервное копирование: '+action,name); return redirect(url_for('backups'))
        base=eco.STATE/'backups'; rows=[]
        if base.exists():
            for p in sorted(base.iterdir(),reverse=True):
                if (p/'manifest.json').exists(): rows.append(dict(name=p.name,**json.loads((p/'manifest.json').read_text(encoding='utf-8'))))
        return page('Резервные копии',view='backups',rows=rows)

    @app.get('/about')
    def about(): return page('Об авторе',view='about',cfg=eco.settings(g.db))

    @app.errorhandler(Exception)
    def error(e):
        if hasattr(g,'db'): g.db.rollback()
        code=e.code if isinstance(e,HTTPException) else 400 if isinstance(e,(ValueError,KeyError)) else 500
        app.logger.exception('Request failed') if code==500 else None
        message=str(e) if code==400 else {403:'Недостаточно прав.',404:'Страница или запись не найдена.',413:'Размер загрузки превышает 20 МиБ.'}.get(code,'Операция не выполнена. Проверьте доступность файлов и базы; подробности в .local/application.log.')
        return page('Ошибка',view='error',message=message),code
    return app

app=create_app()
if __name__=='__main__':
    # Keep the address/request log visible in PyCharm as well as in the log file.
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    logging.getLogger('werkzeug').addHandler(console)
    app.run(host='127.0.0.1',port=5002,debug=False,use_reloader=False,threaded=True)

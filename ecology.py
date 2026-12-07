"""Inventory, transparent metrics and verified versioned backup snapshots."""
import csv
import hashlib
import json
import math
import os
import re
import shutil
import sqlite3
import uuid
import zlib
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from sqlalchemy import func
from database.db import Session, FileRecord, DATABASE_PATH, BASE_DIR, init_db
from database.models import User, Setting, Audit, Analysis

ROOT = Path(os.environ.get('ECOLOGY_ARCHIVE', str(BASE_DIR / 'university_archive'))).resolve()
STATE = Path(os.environ.get('ECOLOGY_STATE', str(BASE_DIR / '.local'))).resolve()
DEFAULTS = dict(auto_archive=False, outdated_days=730, dark_days=365, retention={'general':3650, 'temporary':30, 'backups':365}, cost_per_gib_month=2.0, kwh_per_gib_month=0.01, weights=[0.15,0.35,0.30,0.20], author_name='', author_group='', author_contact='', author_experience='', started='2026-11-16', finished='')
ROLES = {'owner':'Владелец', 'steward':'Специалист по данным', 'admin':'Администратор', 'auditor':'Аудитор'}

def initialize():
    STATE.mkdir(parents=True, exist_ok=True)
    ROOT.mkdir(parents=True, exist_ok=True)
    init_db()

def settings(s):
    values = dict(DEFAULTS)
    values.update({v.key:json.loads(v.value) for v in s.query(Setting)})
    return values

def audit(s, actor, action, detail=''):
    s.add(Audit(actor=actor, action=action, detail=str(detail)))

def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024), b''): h.update(block)
    return h.hexdigest()

def safe_path(relative, root=ROOT):
    p = Path(str(relative).replace('\\','/'))
    if not str(relative) or p.is_absolute() or '..' in p.parts or ':' in str(p):
        raise ValueError('Недопустимый путь файла.')
    result = (root / p).resolve()
    if result == root or not result.is_relative_to(root.resolve()):
        raise ValueError('Путь выходит за каталог архива.')
    return result

def scan(s):
    # Read everything before mutating the inventory: failed scans never mark files missing.
    metadata = {}
    source = BASE_DIR / 'test_metadata.csv'
    if source.exists() and ROOT == (BASE_DIR/'university_archive').resolve():
        with source.open(encoding='utf-8-sig', newline='') as f:
            metadata = {r['relative_path'].replace('\\','/'):r for r in csv.DictReader(f)}
    found = []
    for p in ROOT.rglob('*'):
        if p.is_symlink(): raise ValueError('Символические ссылки в архиве не поддерживаются.')
        if not p.is_file(): continue
        st = p.stat()
        found.append((p, st, digest(p)))
    records = {r.path.replace('\\','/'):r for r in s.query(FileRecord) if r.status != 'deleted'}
    seen = set()
    for p, st, sha in found:
        rel = p.relative_to(ROOT).as_posix(); seen.add(rel)
        r = records.get(rel)
        if r is None:
            # A previously deleted path can legitimately be uploaded again.
            r = s.query(FileRecord).filter_by(path=rel).first() or FileRecord(path=rel)
            s.add(r)
        r.name=p.name; r.extension=p.suffix.lower(); r.size=st.st_size; r.sha256=sha
        r.created=datetime.fromtimestamp(st.st_ctime); r.modified=datetime.fromtimestamp(st.st_mtime)
        r.status='active'; r.path=rel
        r.category = (None if r.category=='general' and rel.startswith(('temporary/','backups/')) else r.category) or ('temporary' if rel.startswith('temporary/') else 'backups' if rel.startswith('backups/') else 'general')
        row = metadata.get(rel)
        if row:
            if not r.owner: r.owner=row.get('owner')
            if r.last_access is None and row.get('simulated_last_access'): r.last_access=datetime.fromisoformat(row['simulated_last_access'])
    for rel,r in records.items():
        if rel not in seen and r.status != 'archived': r.status='missing'
    s.flush()
    return len(found)

def analyze(s, owner=None):
    cfg=settings(s); now=datetime.now()
    query=s.query(FileRecord).filter(FileRecord.status=='active')
    if owner: query=query.filter(FileRecord.owner==owner)
    rows=query.order_by(FileRecord.path).all()
    groups=defaultdict(list); types=defaultdict(int); departments=defaultdict(int); categories=defaultdict(int)
    candidates={}; versions=defaultdict(list); total=sum(r.size or 0 for r in rows)
    compressed=0; original=0; ages=[]; quality=set(); missing=set(); anomalous=set(); dark=[]; outdated=[]; trivial=[]; expired=[]
    def candidate(r, reason):
        item=candidates.setdefault(r.path,dict(id=r.id,path=r.path,size=r.size or 0,reasons=[]))
        item['reasons'].append(reason)
    for r in rows:
        size=r.size or 0; types[r.extension or 'без расширения']+=size; categories[r.category or 'general']+=size
        departments[r.path.replace('\\','/').split('/')[0]]+=size
        if r.sha256: groups[r.sha256].append(r)
        age=max(0,(now-(r.modified or now)).days); ages.append(age)
        if not all([r.name,r.owner,r.created,r.modified,r.last_access,r.sha256]): missing.add(r.id)
        if size<0 or (r.last_access and r.last_access>now) or (r.modified and r.modified>now) or (r.created and r.created>now): anomalous.add(r.id)
        if r.id in missing or r.id in anomalous: quality.add(r.id)
        if r.modified and age>cfg['outdated_days']: outdated.append(r.path); candidate(r,'Давно не изменялся')
        if r.last_access and (now-r.last_access).days>cfg['dark_days']: dark.append(r.path); candidate(r,'Давно нет обращений')
        if size==0 or r.extension in {'.tmp','.log'} or re.match(r'^(temp|draft|test|backup)(_|$)',Path(r.name).stem.lower()): trivial.append(r.path); candidate(r,'Тривиальный кандидат')
        limit=cfg['retention'].get(r.category or 'general', cfg['retention']['general'])
        if age>limit: expired.append(r.path); candidate(r,'Истёк срок хранения')
        key=re.sub(r'([_ -](?:v(?:ersion)?[_ -]?)?\d{1,4}|[_ -](?:copy|backup|version))','',Path(r.name).stem.lower())+r.extension
        versions[key].append(r)
        p=safe_path(r.path)
        if not p.is_file() or (p.is_file() and (p.stat().st_size != size or digest(p) != r.sha256)):
            quality.add(r.id)
        if p.is_file():
            co=zlib.compressobj()
            with p.open('rb') as f:
                for block in iter(lambda:f.read(65536),b''):
                    original+=len(block); compressed+=len(co.compress(block))
            compressed+=len(co.flush())
    duplicates=[]; extra=0; extra_bytes=0
    for sha,items in groups.items():
        if len(items)<2: continue
        # Deterministic retained representative. All other categories still require review.
        surplus=items[1:]; saved=sum(r.size or 0 for r in surplus)
        duplicates.append(dict(sha256=sha,paths=[r.path for r in items],count=len(items),bytes=saved))
        extra+=len(surplus); extra_bytes+=saved
        for r in surplus: candidate(r,'Лишняя полная копия (предварительно)')
    version_groups=[[r.path for r in v] for v in versions.values() if len(v)>1 and len({r.sha256 for r in v})>1]
    n=len(rows); fraction=lambda x: x/n if n else 0
    copy_count=sum(1 for r in rows if r.category=='backups' or 'backup' in r.name.lower() or 'copy' in r.name.lower())
    stale=set(dark)|set(expired)
    union_bytes=sum(i['size'] for i in candidates.values())
    # Four normalized penalties. Volume uses candidate bytes / total, avoiding a size-dependent score.
    penalties=[union_bytes/total if total else 0, fraction(extra), fraction(len(stale)),fraction(len(quality))]
    score=round(100*(1-sum(w*p for w,p in zip(cfg['weights'],penalties))),2) if n else None
    gib=total/1024**3; candidate_gib=union_bytes/1024**3
    return dict(total_files=n,total_bytes=total,types=dict(types),categories=dict(categories),departments=dict(departments),duplicates=duplicates,duplicate_bytes=extra_bytes,duplicate_share=fraction(extra),copy_share=fraction(copy_count),compression_ratio=round(original/compressed,4) if compressed else None,dark=dark,outdated=outdated,trivial=trivial,expired=expired,versions=version_groups,missing_share=fraction(len(missing)),anomaly_share=fraction(len(anomalous)),verification_share=fraction(len(quality)),quality_count=len(quality),quality_share=fraction(len(quality)),dark_share=fraction(len(dark)),expired_share=fraction(len(expired)),mean_age=round(sum(ages)/n,1) if n else 0,max_age=max(ages,default=0),index=score,weights=cfg['weights'],penalties=penalties,candidates=list(candidates.values()),candidate_bytes=union_bytes,cost=gib*cfg['cost_per_gib_month'],energy=gib*cfg['kwh_per_gib_month'],potential_cost=candidate_gib*cfg['cost_per_gib_month'],potential_energy=candidate_gib*cfg['kwh_per_gib_month'],recommendations=['Проверить лишние полные копии, сохраняя обязательные резервные экземпляры.','Согласовать архивирование неиспользуемых документов и сроки хранения.','Заполнить отсутствующие метаданные; проверить будущие даты.'],created=now.isoformat())

def mongo_save(payload):
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError
    try:
        with MongoClient(os.environ.get('ECOLOGY_MONGO','mongodb://localhost:27017'), serverSelectionTimeoutMS=1000,connectTimeoutMS=1000,socketTimeoutMS=1000) as client:
            document=dict(payload)
            if document.get('local_id') is not None:
                client.data_ecology.analysis_history.replace_one({'local_id':document['local_id']}, document, upsert=True)
            else:
                client.data_ecology.analysis_history.insert_one(document)
        return True
    except PyMongoError:
        return False

def backup(kind='full'):
    base=STATE/'backups'; base.mkdir(exist_ok=True)
    previous=sorted(p for p in base.iterdir() if p.is_dir() and (p/'manifest.json').exists())
    if kind=='incremental' and not previous: raise ValueError('Сначала создайте полную копию.')
    name=datetime.now().strftime('%Y%m%d_%H%M%S_')+uuid.uuid4().hex[:8]
    dest=base/name; dest.mkdir(); (dest/'files').mkdir()
    prior=json.loads((previous[-1]/'manifest.json').read_text(encoding='utf-8')) if previous and kind=='incremental' else {}
    manifest=dict(kind=kind,parent=previous[-1].name if prior else None,files={})
    try:
        for folder,prefix in [(ROOT,''),(STATE/'archived','__archived__/')]:
            if not folder.exists(): continue
            for p in folder.rglob('*'):
                if p.is_symlink(): raise ValueError('Ссылки в резервной копии запрещены.')
                if not p.is_file(): continue
                rel=prefix+p.relative_to(folder).as_posix(); sha=digest(p)
                source=name
                old=prior.get('files',{}).get(rel)
                if old and old['sha256']==sha: source=old['source']
                else:
                    target=safe_path(rel,dest/'files'); target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(p,target)
                    if digest(target)!=sha: raise ValueError('Файл изменился при копировании. Повторите копию.')
                manifest['files'][rel]=dict(sha256=sha,source=source)
        with closing(sqlite3.connect(DATABASE_PATH)) as src, closing(sqlite3.connect(dest/'inventory.sqlite')) as dst:
            src.backup(dst)
        manifest['db_sha256']=digest(dest/'inventory.sqlite')
        from pymongo import MongoClient
        from pymongo.errors import PyMongoError
        from bson import json_util
        try:
            with MongoClient(os.environ.get('ECOLOGY_MONGO','mongodb://localhost:27017'),serverSelectionTimeoutMS=800,connectTimeoutMS=800,socketTimeoutMS=800) as client:
                history=list(client.data_ecology.analysis_history.find())
            (dest/'mongo_history.json').write_text(json_util.dumps(history),encoding='utf-8')
            manifest['mongo_sha256']=digest(dest/'mongo_history.json')
            manifest['mongo_status']='saved'
        except PyMongoError:
            manifest['mongo_status']='unavailable'
        manifest['encrypted']=True
        for payload in dest.rglob('*'):
            if payload.is_file(): encrypt_snapshot(payload)
        (dest/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        verify_backup(name)
    except Exception:
        shutil.rmtree(dest)
        raise
    return name

def verify_backup(name):
    base=STATE/'backups'; folder=safe_path(name,base)
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    if snapshot_digest(folder/'inventory.sqlite')!=manifest['db_sha256']: raise ValueError('Повреждена копия базы.')
    if manifest.get('mongo_sha256') and snapshot_digest(folder/'mongo_history.json')!=manifest['mongo_sha256']: raise ValueError('Повреждён экспорт MongoDB.')
    for rel,item in manifest['files'].items():
        source=safe_path(item['source'],base)/'files'; p=safe_path(rel,source)
        if not p.is_file() or snapshot_digest(p)!=item['sha256']: raise ValueError('Повреждён файл копии: '+rel)
    return manifest

def restore_backup(name):
    # Restore into a separate folder: never overwrite the live archive or current users/audit.
    manifest=verify_backup(name)
    target=STATE/'restored'/ (name+'_'+uuid.uuid4().hex[:6]); target.mkdir(parents=True)
    for rel,item in manifest['files'].items():
        src=safe_path(rel,safe_path(item['source'],STATE/'backups')/'files')
        dst=safe_path(rel,target/'archive'); dst.parent.mkdir(parents=True,exist_ok=True); dst.write_bytes(snapshot_read(src))
        if digest(dst)!=item['sha256']: raise ValueError('Проверка восстановления не пройдена.')
    (target/'inventory.sqlite').write_bytes(snapshot_read(STATE/'backups'/name/'inventory.sqlite'))
    if manifest.get('mongo_sha256'):
        (target/'mongo_history.json').write_bytes(snapshot_read(STATE/'backups'/name/'mongo_history.json'))
    (target/'RESTORE_INFO.txt').write_text('Inventory and files verified. MongoDB BSON JSON export is included when available. Live database was not overwritten.',encoding='utf-8')
    return target

@contextmanager
def archive_files(s, files):
    moves = []
    for record in files:
        if record.status != 'active':
            raise ValueError('Архивировать можно только рабочие файлы.')
        source = safe_path(record.path)
        destination = safe_path(record.path, STATE / 'archived')
        if not source.is_file():
            raise ValueError('Источник недоступен: ' + record.path)
        if destination.exists():
            raise ValueError('Файл уже есть в хранилище архива: ' + record.path)
        moves.append((record, source, destination))

    completed = []
    try:
        for record, source, destination in moves:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            completed.append((source, destination))
            record.status = 'archived'
        s.flush()
        yield len(completed)
    except Exception:
        for source, destination in reversed(completed):
            shutil.move(str(destination), str(source))
        s.rollback()
        raise


def apply_retention(s):
    cfg = settings(s)
    due = []
    for record in s.query(FileRecord).filter_by(status='active'):
        days = cfg['retention'].get(record.category or 'general', cfg['retention']['general'])
        if record.modified and (datetime.now() - record.modified).days > days:
            due.append(record)
    with archive_files(s, due) as moved:
        return moved


def legacy_history():
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError
    try:
        with MongoClient(os.environ.get('ECOLOGY_MONGO','mongodb://localhost:27017'),serverSelectionTimeoutMS=800,connectTimeoutMS=800,socketTimeoutMS=800) as client:
            return list(client.data_ecology.analysis_history.find({'local_id':{'$exists':False}}, {'created_at':1,'total_files':1,'counts':1}).sort('created_at',-1).limit(50)), None
    except PyMongoError:
        return [], 'MongoDB недоступна. Показана локальная история; старые запуски из MongoDB временно недоступны.'


SNAPSHOT_MAGIC = b'ECOLOGY_ENCRYPTED_V1\n'

def snapshot_cipher():
    from cryptography.fernet import Fernet
    key = STATE/'backup.key'
    if not key.exists(): key.write_bytes(Fernet.generate_key())
    return Fernet(key.read_bytes())

def encrypt_snapshot(path):
    path.write_bytes(SNAPSHOT_MAGIC + snapshot_cipher().encrypt(path.read_bytes()))

def snapshot_read(path):
    raw=path.read_bytes()
    if raw.startswith(SNAPSHOT_MAGIC):
        from cryptography.fernet import InvalidToken
        try: return snapshot_cipher().decrypt(raw[len(SNAPSHOT_MAGIC):])
        except InvalidToken: raise ValueError('Повреждена зашифрованная копия или неверный backup.key.')
    return raw

def snapshot_digest(path):
    return hashlib.sha256(snapshot_read(path)).hexdigest()

"""Authoritative private state. Timestamps use UTC epoch microseconds."""
import contextlib
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import time

SH = timezone(timedelta(hours=8), 'Asia/Shanghai')
TEAM_LIMIT = 47
ESTIMATE_EXACT_LIMIT = 10
ESTIMATE_CLOSE_OFFSET = 30 * 60_000_000  # 23:30 CST (30 min past 23:00)
def now():
    return time.time_ns()//1000

def day_at(at):
    return datetime.fromtimestamp(at/1e6,SH).date().isoformat()

def cutoff(day, hour=0):
    d=date.fromisoformat(day)
    return int(datetime(d.year,d.month,d.day,hour,tzinfo=SH).timestamp())*10**6

def digest(data):
    return hashlib.sha256(data).hexdigest()

def dump(data):
    return json.dumps(data,ensure_ascii=False,separators=(',',':'),sort_keys=True)

def _published_result_available(run, day, at):
    return bool(run and run['status']=='ready' and run['published'] and run['result'] and at>=cutoff(day,8))

def has_estimate_snapshots(seed):
    if 'round_snapshots' not in seed:
        return False
    if 'match_error_counts' in seed:
        return True
    # Legacy results with errors cannot reconstruct when a budget was exhausted.
    return not (any(seed['errors'].values()) or any(seed.get('ref_errors',{}).values()))

SCHEMA = """
CREATE TABLE IF NOT EXISTS teams(id INTEGER PRIMARY KEY, token TEXT UNIQUE, invite TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS team_names(seq INTEGER PRIMARY KEY, team INTEGER NOT NULL, at INTEGER NOT NULL, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS membership(seq INTEGER PRIMARY KEY, team INTEGER NOT NULL, at INTEGER NOT NULL, active INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS versions(id INTEGER PRIMARY KEY, team INTEGER NOT NULL, hash TEXT NOT NULL, code BLOB, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS selected(seq INTEGER PRIMARY KEY, team INTEGER NOT NULL, version INTEGER NOT NULL, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, team INTEGER NOT NULL, at INTEGER NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs(day TEXT PRIMARY KEY, manifest TEXT NOT NULL, status TEXT NOT NULL, result TEXT, published INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS seeds(day TEXT NOT NULL, idx INTEGER NOT NULL, state TEXT, result TEXT, PRIMARY KEY(day,idx));
CREATE TABLE IF NOT EXISTS reference_sources(sha256 TEXT PRIMARY KEY, code BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS settings(at INTEGER PRIMARY KEY, config TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS retired(team INTEGER PRIMARY KEY, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS admin_invites(seq INTEGER PRIMARY KEY, at INTEGER NOT NULL, actor TEXT NOT NULL, team INTEGER NOT NULL, action TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS estimates(day TEXT NOT NULL, team INTEGER NOT NULL, version INTEGER NOT NULL, status TEXT NOT NULL, mode TEXT, created INTEGER NOT NULL, finished INTEGER, result TEXT, error TEXT, PRIMARY KEY(day,team));
CREATE INDEX IF NOT EXISTS idx_team_names_lookup ON team_names(team, at, seq);
CREATE INDEX IF NOT EXISTS idx_membership_lookup ON membership(team, at, seq);
CREATE INDEX IF NOT EXISTS idx_selected_lookup ON selected(team, at, seq);
CREATE INDEX IF NOT EXISTS idx_versions_team_id ON versions(team, id);
CREATE INDEX IF NOT EXISTS idx_events_team_id ON events(team, id);
CREATE INDEX IF NOT EXISTS idx_estimates_queue ON estimates(status, created);
"""

class InviteConflict(ValueError):
    pass

class EstimateConflict(ValueError):
    pass

class Store:
    def __init__(self,path):
        self.path=Path(path)
        group=os.environ.get('ARENA_DB_GROUP')
        if group:
            import grp
            try:
                gid=grp.getgrnam(group).gr_gid
            except KeyError:
                raise RuntimeError('ARENA_DB_GROUP must name an existing group') from None
            metadata=self.path.stat()
            if metadata.st_gid!=gid or stat.S_IMODE(metadata.st_mode)!=0o660:
                raise RuntimeError('shared database must have mode 0660 and group ARENA_DB_GROUP')
        else:
            self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            fd=os.open(self.path,os.O_CREAT|os.O_RDWR,0o600)
            os.close(fd)
            if self.path.stat().st_mode & 0o077:
                raise RuntimeError('private database must be owner-only')
        with self.tx() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA)
    @contextlib.contextmanager
    def tx(self,write=False):
        db=sqlite3.connect(self.path,timeout=30)
        db.row_factory=sqlite3.Row
        try:
            db.execute('PRAGMA secure_delete=ON')
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()
    def invite(self,team,*,actor=None,reissue=None,revoke=False):
        if not 1<=team<=9999:
            raise ValueError('invalid team number')
        return self._issue_invites((team,),actor,reissue,revoke)[0]['invite']
    def invite_batch(self,first,count,*,actor):
        if not 1<=count<=TEAM_LIMIT or not 1<=first<=first+count-1<=9999:
            raise ValueError(f'组号须在 1–9999 之间，每批可签发 1–{TEAM_LIMIT} 组')
        return self._issue_invites(range(first,first+count),actor,reissue=False)
    def _issue_invites(self,teams,actor,reissue,revoke=False):
        with self.tx(True) as db:
            existing={}
            for team in teams:
                if db.execute('SELECT 1 FROM retired WHERE team=?',(team,)).fetchone():
                    raise InviteConflict(f'第 {team} 组已退役，请使用其他组号')
                exists=db.execute('SELECT 1 FROM teams WHERE id=?',(team,)).fetchone() is not None
                if reissue is not None and exists!=reissue:
                    raise InviteConflict(f'组号 {team} 已被使用' if exists else '找不到该小组')
                existing[team]=exists
            # An outstanding invite or access token reserves a seat, including for paused teams.
            reserved={row[0] for row in db.execute('SELECT id FROM teams WHERE token IS NOT NULL OR invite IS NOT NULL')}
            remaining=TEAM_LIMIT-len(reserved)
            if len(existing.keys()-reserved)>remaining:
                raise InviteConflict(f'剩余 {remaining} 个正式名额，请减少签发数量')
            issued=[]
            at=now()
            for team,exists in existing.items():
                raw=secrets.token_urlsafe(32)
                db.execute('INSERT INTO teams(id,invite) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET invite=excluded.invite',
                           (team,digest(raw.encode())))
                if revoke:
                    db.execute('UPDATE teams SET token=NULL WHERE id=?',(team,))
                if actor is not None:
                    db.execute('INSERT INTO admin_invites(at,actor,team,action) VALUES(?,?,?,?)',
                               (at,actor,team,'revoke' if revoke else 'reissue' if exists else 'issue'))
                issued.append(dict(group=team,invite=raw))
        return issued
    def enroll(self,raw,at=None):
        with self.tx(True) as db:
            row=db.execute('SELECT id FROM teams WHERE invite=?',(digest(raw.encode()),)).fetchone()
            if row is None:
                raise PermissionError()
            token=secrets.token_urlsafe(32)
            db.execute('UPDATE teams SET token=?,invite=NULL WHERE id=?',(digest(token.encode()),row['id']))
            db.execute('''INSERT INTO membership(team,at,active) SELECT ?,?,1
                WHERE NOT EXISTS (SELECT 1 FROM membership WHERE team=?)''',
                       (row['id'],now() if at is None else at,row['id']))
            return dict(group=row['id'],token=token)
    def authenticate(self,raw):
        with self.tx() as db:
            r=db.execute('SELECT id FROM teams WHERE token=?',(digest(raw.encode()),)).fetchone()
            if r is None:
                raise PermissionError()
            return r['id']
    def rename(self,team,raw,*,token=None):
        name=raw.strip(' ')
        if (not re.fullmatch(r'[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff ·_-]{1,12}',name)
                or not re.search(r'[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff]',name)):
            raise ValueError('组名须为 1–12 个字符，包含汉字、英文字母或数字，可使用空格及 · _ -')
        with self.tx(True) as db:
            self.assert_live(db,team,token)
            db.execute('INSERT INTO team_names(team,at,name) VALUES(?,?,?)',(team,now(),name))
        return name
    def member(self,team,active,at=None,*,token=None):
        with self.tx(True) as db:
            self.assert_live(db,team,token)
            db.execute('INSERT INTO membership(team,at,active) VALUES(?,?,?)',(team,now() if at is None else at,int(active)))
    def assert_live(self,db,team,token=None):
        if token is not None:
            if db.execute('SELECT 1 FROM teams WHERE id=? AND token=?',(team,digest(token.encode()))).fetchone():
                return
            raise PermissionError()
        if db.execute('SELECT 1 FROM retired WHERE team=?',(team,)).fetchone():
            raise PermissionError()
    def submit(self,team,code,at=None,*,token=None):
        h=digest(code)
        with self.tx(True) as db:
            self.assert_live(db,team,token)
            ts=now() if at is None else at
            r=db.execute('INSERT INTO versions(team,hash,code,created) VALUES(?,?,?,?)',(team,h,code,ts))
            db.execute('INSERT INTO selected(team,version,at) VALUES(?,?,?)',(team,r.lastrowid,ts))
            db.execute("INSERT INTO events(team,at,status) VALUES(?,?,'validated')",(team,ts))
            seq=db.execute('SELECT COUNT(*) FROM versions WHERE team=? AND id<=?',(team,r.lastrowid)).fetchone()[0]
            return dict(id=r.lastrowid,seq=seq,sha256=h)
    def reject(self,team,*,token=None):
        with self.tx(True) as db:
            self.assert_live(db,team,token)
            db.execute("INSERT INTO events(team,at,status) VALUES(?,?,'rejected')",(team,now()))
    def restore(self,team,vid,at=None,*,token=None):
        with self.tx(True) as db:
            self.assert_live(db,team,token)
            if not db.execute('SELECT id FROM versions WHERE id=? AND team=? AND code IS NOT NULL',(vid,team)).fetchone():
                raise LookupError()
            db.execute('INSERT INTO selected(team,version,at) VALUES(?,?,?)',(team,vid,now() if at is None else at))
    def retire(self,team,at=None,*,token=None):
        with self.tx(True) as db:
            self.assert_live(db,team,token)
            ts=now() if at is None else at
            db.execute('INSERT INTO retired VALUES(?,?)',(team,ts))
            db.execute('INSERT INTO membership(team,at,active) VALUES(?,?,0)',(team,ts))
            db.execute('UPDATE teams SET token=NULL,invite=NULL WHERE id=?',(team,))
            db.execute('DELETE FROM events WHERE team=?',(team,))
            db.execute('DELETE FROM estimates WHERE team=?',(team,))
    def _estimate_state(self,db,team,ts):
        today=day_at(ts)
        run_row=db.execute('SELECT manifest,status,result,published FROM runs WHERE day=?',(today,)).fetchone()
        released=_published_result_available(run_row,today,ts)
        rec=db.execute('SELECT * FROM estimates WHERE day=? AND team=?',(today,team)).fetchone()
        record=None
        if rec and released:
            vseq=db.execute('SELECT COUNT(*) FROM versions WHERE team=? AND id<=?',(team,rec['version'])).fetchone()[0]
            qpos=0
            if rec['status']=='queued':
                ahead=db.execute("SELECT COUNT(*) FROM estimates WHERE day=? AND status='queued' AND created<?",(today,rec['created'])).fetchone()[0]
                running=db.execute("SELECT COUNT(*) FROM estimates WHERE day=? AND status='running'",(today,)).fetchone()[0]
                qpos=ahead+running
            record=dict(day=rec['day'],version=rec['version'],version_seq=vseq,status=rec['status'],mode=rec['mode'],
                        created=rec['created'],finished=rec['finished'],queue_position=qpos,
                        result=json.loads(rec['result']) if rec['result'] else None,error=rec['error'])
        active=db.execute('SELECT active FROM membership WHERE team=? ORDER BY at DESC,seq DESC LIMIT 1',(team,)).fetchone()
        current=db.execute("""SELECT s.version,v.code IS NOT NULL AS available FROM selected s
            JOIN versions v ON v.id=s.version WHERE s.team=? ORDER BY s.at DESC,s.seq DESC LIMIT 1""",(team,)).fetchone()
        current_id=current['version'] if current and current['available'] else None
        available,reason,mode=False,None,None
        if record and rec['status'] in ('queued','running','ready'):
            reason='今日估榜名额已使用（每组每日限 1 次）'
        elif not (active and active[0]):
            reason='已暂停参赛，恢复参赛后可使用估榜'
        elif current_id is None:
            reason='请先提交一份通过验证的策略'
        elif not released:
            reason='今日正式榜单尚未公布，公布后开放估榜'
        elif ts>=cutoff(today,23)+ESTIMATE_CLOSE_OFFSET:
            reason='今日估榜已于北京时间 23:30 截止，明日 08:00 后开放'
        else:
            manifest=json.loads(run_row['manifest'])
            res_obj=json.loads(run_row['result'])
            if len(manifest['players'])<2 or not res_obj.get('rows'):
                reason='今日无成赛记录，无法估榜'
            else:
                roster_ids={int(p) for p in manifest['players']}|{team}
                if len(roster_ids)<=ESTIMATE_EXACT_LIMIT:
                    available,mode=True,'exact'
                else:
                    seeds=db.execute('SELECT result FROM seeds WHERE day=? ORDER BY idx',(today,)).fetchall()
                    has_snaps=len(seeds)==len(manifest['seeds']) and all(
                        s['result'] and has_estimate_snapshots(json.loads(s['result'])) for s in seeds
                    )
                    if has_snaps:
                        available,mode=True,'mean_field'
                    else:
                        reason='今日场次缺少估榜所需快照，明日 08:00 后可用'
        publication_pending=not released and (not run_row or run_row['status'] not in ('empty','expired'))
        info=dict(day=today,available=available,reason=reason,mode=mode,window='08:00–23:30',record=record,
                  publication_pending=publication_pending)
        return info,current_id,mode
    def request_estimate(self,team,at=None,*,expected_version=None,token=None):
        with self.tx(True) as db:
            ts=now() if at is None else at
            self.assert_live(db,team,token)
            info,version_id,mode=self._estimate_state(db,team,ts)
            if expected_version is not None and expected_version!=version_id:
                raise EstimateConflict('下次冻结版本已更改，请刷新后重新确认估榜版本')
            if not info['available']:
                raise EstimateConflict(info['reason'] or '当前暂不可使用估榜')
            db.execute("""
                INSERT INTO estimates(day,team,version,status,mode,created,finished,result,error)
                VALUES(?,?,?,'queued',?,?,NULL,NULL,NULL)
                ON CONFLICT(day,team) DO UPDATE SET
                    version=excluded.version, status='queued', mode=excluded.mode,
                    created=excluded.created, finished=NULL, result=NULL, error=NULL
                WHERE status='failed'
            """,(info['day'],team,version_id,mode,ts))
            updated,_,_=self._estimate_state(db,team,ts)
            return updated
    def console(self,team,*,token=None):
        ts=now()
        with self.tx() as db:
            db.execute('BEGIN')
            self.assert_live(db,team,token)
            name=db.execute('SELECT name FROM team_names WHERE team=? ORDER BY at DESC,seq DESC LIMIT 1',(team,)).fetchone()
            active=db.execute('SELECT active FROM membership WHERE team=? ORDER BY at DESC,seq DESC LIMIT 1',(team,)).fetchone()
            current=db.execute("""SELECT s.version,v.hash FROM selected s JOIN versions v ON v.id=s.version
                WHERE s.team=? ORDER BY s.at DESC,s.seq DESC LIMIT 1""",(team,)).fetchone()
            current_id=current['version'] if current else None
            current_hash=current['hash'] if current else None
            versions=[dict(x) for x in db.execute("""
                SELECT id, seq, sha256, created FROM (
                    SELECT id, seq, sha256, created FROM (
                        SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS seq,
                               hash AS sha256, created, code IS NOT NULL AS available
                          FROM versions WHERE team=?
                    ) WHERE available ORDER BY (id=?) DESC,id DESC LIMIT 100
                ) ORDER BY id DESC
            """,(team,current_id))]
            events=[dict(x) for x in db.execute('SELECT at,status FROM events WHERE team=? ORDER BY id DESC LIMIT 20',(team,))]
            today=day_at(ts)
            r=db.execute('SELECT manifest,status,result,published FROM runs WHERE day=?',(today,)).fetchone()
            group=str(team)
            frozen=json.loads(r['manifest'])['players'].get(group) if r else None
            if frozen and 'version' in frozen:
                fseq=db.execute('SELECT COUNT(*) FROM versions WHERE team=? AND id<=?',(team,frozen['version'])).fetchone()[0]
                frozen=dict(frozen,seq=fseq)
            current_seq=db.execute('SELECT COUNT(*) FROM versions WHERE team=? AND id<=?',(team,current_id)).fetchone()[0] if current_id is not None else None
            released=frozen is not None and _published_result_available(r,today,ts)
            result=json.loads(r['result']) if released else None
            report=result['errors'].get(group,{}) if result is not None else None
            review=result.get('needs_review',{}).get(group,0) if result is not None and frozen else None
            estimate,_,_=self._estimate_state(db,team,ts)
            return dict(group=team,name=name[0] if name else None,active=bool(active and active[0]),
                        current=current_id,current_seq=current_seq,current_sha256=current_hash,
                        versions=versions,events=events,frozen=frozen,errors=report,review_seeds=review,estimate=estimate)
    def freeze(self,day,config,revision,at=None):
        from .course_validation import MAX_COURSE_GROUP
        from .sandbox import EXAMPLES
        boundary=cutoff(day)
        with self.tx(True) as db:
            if (now() if at is None else at)<boundary:
                raise ValueError('not time to freeze')
            old=db.execute('SELECT manifest FROM runs WHERE day=?',(day,)).fetchone()
            if old:
                return json.loads(old[0])
            configured=db.execute('SELECT config FROM settings WHERE at<? ORDER BY at DESC LIMIT 1',(boundary,)).fetchone()
            if configured:
                settings=json.loads(configured[0])
                if config.get('course'):
                    from .engine import course_league
                    config=course_league(settings)
                else:
                    config=settings
            players={}
            team_names={}
            for (team,) in db.execute('SELECT id FROM teams').fetchall():
                if config.get('course') and not 1<=team<=MAX_COURSE_GROUP:
                    continue
                a=db.execute('SELECT active FROM membership WHERE team=? AND at<? ORDER BY at DESC,seq DESC LIMIT 1',(team,boundary)).fetchone()
                v=db.execute('SELECT v.id,v.hash, v.code IS NOT NULL AS available FROM selected s JOIN versions v ON v.id=s.version WHERE s.team=? AND s.at<? ORDER BY s.at DESC,s.seq DESC LIMIT 1',(team,boundary)).fetchone()
                if a and a[0] and v:
                    if not v['available']:
                        raise RuntimeError('frozen version has been removed')
                    players[str(team)]=dict(version=v['id'],sha256=v['hash'])
                    name=db.execute('SELECT name FROM team_names WHERE team=? AND at<? ORDER BY at DESC,seq DESC LIMIT 1',(team,boundary)).fetchone()
                    if name:
                        team_names[str(team)]=name[0]
            for i,name in enumerate(sorted(config['baselines']),10000):
                players[str(i)]=dict(example=name,sha256=digest(EXAMPLES[name]),weight=config['baselines'][name])
            seedlist=config['fixed_seeds']
            if seedlist is None:
                seedlist=[]
                while len(seedlist)<config['seed_count']:
                    v=secrets.randbits(53)
                    if v not in seedlist:
                        seedlist.append(v)
            m=dict(day=day, players=players, config=config, seeds=seedlist, revision=revision,
                   publish_at=cutoff(day,8), timeout_ms=500, error_limit=3)
            if team_names:
                m['team_names']=team_names
            ref=config.get('reference')
            if ref:
                if ref.get('path'):
                    ref_src=Path(ref['path']).read_bytes()
                    if not 0<len(ref_src)<=32768:
                        raise RuntimeError('reference source must be 1..32768 bytes')
                    sha256=digest(ref_src)
                    db.execute('INSERT OR IGNORE INTO reference_sources VALUES(?,?)',(sha256,ref_src))
                    m['reference']=dict(name=ref['name'],sha256=sha256)
                else:
                    ref_src=EXAMPLES[ref['name']]
                    m['reference']=dict(name=ref['name'],example=ref['name'],sha256=digest(ref_src))
            db.execute("INSERT INTO runs(day,manifest,status) VALUES(?,?,'frozen')",(day,dump(m)))
            db.executemany('INSERT INTO seeds(day,idx) VALUES(?,?)',[(day,i) for i in range(len(seedlist))])
            return m
    def set_config(self, config):
        with self.tx(True) as db:
            db.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(now(),dump(config)))
    def admin_overview(self):
        from .engine import DEFAULT, course_league
        today=day_at(now())
        tomorrow=(date.fromisoformat(today)+timedelta(days=1)).isoformat()
        with self.tx() as db:
            db.execute('BEGIN')
            teams=[dict(row) for row in db.execute("""
                SELECT t.id AS team, t.token IS NOT NULL AS activated, t.invite IS NOT NULL AS pending_invite,
                       (SELECT name FROM team_names WHERE team=t.id ORDER BY at DESC,seq DESC LIMIT 1) AS name,
                       COALESCE((SELECT active FROM membership WHERE team=t.id ORDER BY at DESC,seq DESC LIMIT 1),0) AS active,
                       (SELECT version FROM selected WHERE team=t.id ORDER BY at DESC,seq DESC LIMIT 1) AS version,
                       CASE WHEN (SELECT version FROM selected WHERE team=t.id ORDER BY at DESC,seq DESC LIMIT 1) IS NULL
                            THEN NULL
                            ELSE (SELECT COUNT(*) FROM versions v WHERE v.team=t.id AND v.id<=(
                                SELECT version FROM selected WHERE team=t.id ORDER BY at DESC,seq DESC LIMIT 1
                            )) END AS version_seq
                  FROM teams t WHERE t.token IS NOT NULL OR t.invite IS NOT NULL ORDER BY t.id
            """)]
            runs=[]
            current=None
            for row in db.execute("""
                SELECT day,status,manifest,result,published,
                       (SELECT COUNT(*) FROM seeds WHERE seeds.day=runs.day AND seeds.result IS NOT NULL) AS finished
                  FROM runs ORDER BY day DESC LIMIT 14
            """):
                manifest=json.loads(row['manifest'])
                if row['day']==today and not manifest.get('missed'):
                    current=manifest['config']
                seed_count=len(manifest.get('seeds',()))
                ref_error_count=0
                review_teams=[]
                if row['result']:
                    res_obj=json.loads(row['result'])
                    ref_errs=(res_obj.get('ref_errors') or {}).get('20000') or {}
                    ref_error_count=sum(ref_errs.values())
                    if row['published']:
                        review_teams=sorted(map(int,res_obj.get('needs_review',{})))
                runs.append(dict(day=row['day'],status=row['status'],published=bool(row['published']),
                                 finished=seed_count if row['status']=='ready' else row['finished'],
                                 seed_count=seed_count,ref_error_count=ref_error_count,review_teams=review_teams))
            def settings(day):
                row=db.execute('SELECT config FROM settings WHERE at<? ORDER BY at DESC LIMIT 1',(cutoff(day),)).fetchone()
                return course_league(json.loads(row['config']) if row else DEFAULT)
            def rule_view(config):
                ref=config.get('reference')
                return config | {'fixed_seeds':config['fixed_seeds'] is not None,
                                 'reference':ref['name'] if isinstance(ref,dict) else None}
            current=rule_view(current if current is not None else settings(today))
            next_rules=rule_view(settings(tomorrow))
            audit=[dict(row) for row in db.execute('SELECT at,actor,team,action FROM admin_invites ORDER BY seq DESC LIMIT 8')]
            retired=[row[0] for row in db.execute('SELECT team FROM retired ORDER BY team')]
        return dict(teams=teams,capacity=TEAM_LIMIT,remaining=TEAM_LIMIT-len(teams),
                    runs=runs,today=today,next_day=tomorrow,rules=current,next_rules=next_rules,audit=audit,retired=retired)
    def cleanup(self, at=None):
        at=now() if at is None else at
        seven, thirty = at-7*86400*10**6,at-30*86400*10**6
        with self.tx(True) as db:
            keep=set()
            today=day_at(at)
            # Protect pre-midnight versions even if the runner has not frozen today yet.
            if not db.execute('SELECT 1 FROM runs WHERE day=?',(today,)).fetchone():
                for (team,) in db.execute('SELECT id FROM teams'):
                    r=db.execute('SELECT version FROM selected WHERE team=? AND at<? ORDER BY at DESC,seq DESC LIMIT 1',(team,cutoff(today))).fetchone()
                    if r:
                        keep.add(r[0])
            for (manifest,) in db.execute("SELECT manifest FROM runs WHERE status NOT IN ('ready','empty','expired') OR day=?",(today,)):
                for v in json.loads(manifest)['players'].values():
                    if 'version' in v:
                        keep.add(v['version'])
            db.execute("""DELETE FROM reference_sources WHERE NOT EXISTS (
                SELECT 1 FROM runs WHERE (status IN ('frozen','running') OR day=?)
                  AND json_extract(manifest,'$.reference.sha256')=reference_sources.sha256)""",(today,))
            for (vid,) in db.execute("SELECT version FROM estimates WHERE status IN ('queued','running')"):
                keep.add(vid)
            for (team,) in db.execute('SELECT id FROM teams WHERE id NOT IN (SELECT team FROM retired)'):
                r=db.execute('SELECT version FROM selected WHERE team=? ORDER BY at DESC,seq DESC LIMIT 1',(team,)).fetchone()
                if r:
                    keep.add(r[0])
            for (vid,) in db.execute('SELECT id FROM versions WHERE code IS NOT NULL AND (created<? OR team IN (SELECT team FROM retired))',(thirty,)).fetchall():
                if vid not in keep:
                    db.execute('UPDATE versions SET code=NULL WHERE id=?',(vid,))
            db.execute('DELETE FROM events WHERE at<?',(seven,))
            db.execute('DELETE FROM estimates WHERE day<?',(day_at(seven),))
            db.execute('UPDATE runs SET result=NULL WHERE day<? AND published=1',(day_at(seven),))
            db.execute('DELETE FROM seeds WHERE day IN (SELECT day FROM runs WHERE day<? AND published=1)',(day_at(seven),))

"""Capability-based shared snapshots; SQLite or PostgreSQL transactions serialize updates."""
import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from fastapi import APIRouter, HTTPException, Header
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from typing import Literal


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Row(BaseModel):
    key: str = Field(max_length=1000)
    from_participant: str = Field(min_length=1, max_length=100)
    to_participant: str = Field(min_length=1, max_length=100)
    amount: int = Field(gt=0, le=10**12, strict=True)


class Create(BaseModel):
    title: str = Field(max_length=100)
    participants: list[str] = Field(max_length=200)
    rows: list[Row] = Field(max_length=2000)
    paid: list[str] = Field(default_factory=list, max_length=2000)
    owner: str
    external_only: bool = False


class Change(BaseModel):
    key: str
    status: Literal['SENT', 'CONFIRMED']


def shared_router(path, page, database_url=None):
    router = APIRouter()

    print(
        "[Shared DB] Backend:",
        "PostgreSQL" if database_url else "SQLite",
        flush=True
    )

    if not database_url:
        Path(path).parent.mkdir(parents=True, exist_ok=True)

    class PostgresConnection:
        def __init__(self, connection):
            self.connection = connection

        def execute(self, sql, params=()):
            return self.connection.execute(sql.replace('?', '%s'), params)


    @contextmanager
    def transaction():
        if database_url:
            import psycopg
            with psycopg.connect(database_url, connect_timeout=10, sslmode='require') as connection:
                db = PostgresConnection(connection)
                # Serialize snapshot and token operations across workers, including
                # token revocation. Transaction-scoped lock releases on rollback.
                db.execute('SELECT pg_advisory_xact_lock(71492831)')
                yield db
        else:
            db = sqlite3.connect(path, timeout=15)
            try:
                db.execute('BEGIN IMMEDIATE')
                yield db
                db.commit()
            finally:
                db.close()

    with transaction() as db:
        db.execute('CREATE TABLE IF NOT EXISTS shared_snapshots (id TEXT PRIMARY KEY, document TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS shared_tokens (hash TEXT PRIMARY KEY, sid TEXT NOT NULL, actor TEXT NOT NULL, owner INTEGER NOT NULL, expires BIGINT NOT NULL)')
        db.execute('CREATE INDEX IF NOT EXISTS shared_tokens_sid_actor ON shared_tokens (sid, actor)')

    print(
        "[Shared DB] Table initialization committed",
        flush=True
    )

    if database_url:
        with transaction() as db:
            info = db.execute(
                "SELECT current_database(), current_schema()"
            ).fetchone()

            print(
                "[Shared DB] Database:", info[0],
                "Schema:", info[1],
                flush=True
            )

            tables = db.execute(
                """
                SELECT table_schema, table_name
                FROM information_schema.tables
                WHERE table_name IN (
                    'shared_snapshots',
                    'shared_tokens'
                )
                ORDER BY table_name
                """
            ).fetchall()

            print(
                "[Shared DB] PostgreSQL tables:",
                tables,
                flush=True
            )

            expected = {
                "shared_snapshots",
                "shared_tokens"
            }

            actual = {row[1] for row in tables}

            if not expected.issubset(actual):
                raise RuntimeError(
                    "Shared settlement tables are missing."
                )

        print(
            "[Shared DB] PostgreSQL initialization successful",
            flush=True
        )

    def issue(db, sid, actor, owner=False):
        token = secrets.token_urlsafe(32)
        db.execute('INSERT INTO shared_tokens VALUES (?,?,?,?,?)', (digest(token), sid, actor, int(owner), int(time.time())+90*86400))
        return token

    def access(db, authorization):
        token = authorization.removeprefix('Bearer ') if authorization.startswith('Bearer ') else ''
        row = db.execute('SELECT sid,actor,owner,expires FROM shared_tokens WHERE hash=?', (digest(token),)).fetchone()
        if not row or row[3] < time.time():
            raise HTTPException(401, '초대 링크가 만료되었거나 유효하지 않습니다.')
        sid, actor, owner, _ = row
        doc = json.loads(db.execute('SELECT document FROM shared_snapshots WHERE id=?', (sid,)).fetchone()[0])
        return sid, actor, bool(owner), doc

    def save(db, sid, doc):
        db.execute('UPDATE shared_snapshots SET document=? WHERE id=?', (json.dumps(doc, ensure_ascii=False), sid))

    def view(doc, actor, owner):
        rows = doc['rows']
        return dict(title=doc['title'], actor=actor, owner=owner, external_only=doc['external_only'], participants=doc['participants'] if owner else [actor], rows=[r for r in rows if owner or actor in (r['from_participant'],r['to_participant'])], total=len(rows), confirmed=sum(r['status']=='CONFIRMED' for r in rows), activities=doc['activities'] if owner else [])

    @router.post('/api/shared/create')
    def create(body: Create):
        people = set(body.participants)
        if body.owner not in people or len(people)!=len(body.participants) or any(not p.strip() or len(p)>100 for p in people):
            raise HTTPException(422,'참여자 정보가 올바르지 않습니다.')
        keys = {r.key for r in body.rows}
        if len(keys)!=len(body.rows) or not set(body.paid)<=keys or any(r.from_participant==r.to_participant or not {r.from_participant,r.to_participant}<=people for r in body.rows):
            raise HTTPException(422,'송금 내역이 올바르지 않습니다.')
        sid = secrets.token_urlsafe(24)
        doc = dict(title=body.title, participants=body.participants, external_only=body.external_only, rows=[dict(r.model_dump(),status='CONFIRMED' if r.key in body.paid else 'PENDING') for r in body.rows], activities=[])
        with transaction() as db:
            db.execute('INSERT INTO shared_snapshots VALUES (?,?)',(sid,json.dumps(doc,ensure_ascii=False)))
            token=issue(db,sid,body.owner,True)
        return {'token':token, **view(doc,body.owner,True)}

    @router.get('/api/shared/state')
    def state(authorization: str = Header(default='')):
        with transaction() as db:
            _,actor,owner,doc=access(db,authorization)
            return view(doc,actor,owner)

    @router.post('/api/shared/invite')
    def invite(participant: str, authorization: str = Header(default='')):
        with transaction() as db:
            sid,_,owner,doc=access(db,authorization)
            if not owner or participant not in doc['participants']:
                raise HTTPException(403,'초대 권한이 없습니다.')
            db.execute('DELETE FROM shared_tokens WHERE sid=? AND actor=? AND owner=0',(sid,participant))
            return {'token':issue(db,sid,participant)}

    @router.post('/api/shared/status')
    def status(body: Change, authorization: str = Header(default='')):
        with transaction() as db:
            sid,actor,owner,doc=access(db,authorization)
            row=next((r for r in doc['rows'] if r['key']==body.key),None)
            if row is None: raise HTTPException(404,'송금 내역이 없습니다.')
            if actor != row['from_participant' if body.status=='SENT' else 'to_participant']:
                raise HTTPException(403,'본인의 송금 또는 수취 내역만 변경할 수 있습니다.')
            old=row['status']
            if old==body.status: return view(doc,actor,owner)
            if old=='CONFIRMED' or (body.status=='SENT' and old!='PENDING'):
                raise HTTPException(409,'이미 처리된 송금입니다.')
            row['status']=body.status
            doc['activities'].append(dict(key=body.key,actor=actor,previous=old,status=body.status,at=int(time.time())))
            save(db,sid,doc)
            return view(doc,actor,owner)

    @router.get('/join', response_class=HTMLResponse)
    def join():
        return HTMLResponse(Path(page).read_text(encoding='utf-8'),headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer','Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"})
    return router

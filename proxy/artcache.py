"""Bounded installation-local episode artwork cache. Dedicated IO worker only."""
import asyncio
import hashlib
import json
import os
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

_PATH=Path(__file__).resolve().parent.parent/'state'/'episode-art-cache.sqlite'
_POOL=ThreadPoolExecutor(max_workers=1,thread_name_prefix='episode-art-cache')
MAX_BYTES=96*1024*1024
MAX_ROWS=4096
TTL=30*86400
_generation=0


def _key(key):
    return hashlib.sha256(json.dumps(key,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def _operate(action,key=None,value=None,generation=None,ttl=None):
    global _generation
    _PATH.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(_PATH,timeout=2)) as db, db:
        os.chmod(_PATH,0o600)
        db.execute('PRAGMA auto_vacuum=FULL')
        db.execute('CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value BLOB, expires REAL, touched REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS meta (id INTEGER PRIMARY KEY, generation INTEGER)')
        db.execute('INSERT OR IGNORE INTO meta VALUES (1,0)')
        _generation=db.execute('SELECT generation FROM meta WHERE id=1').fetchone()[0]
        now=time.time()
        if action=='clear':
            _generation=max(_generation+1,time.time_ns())
            db.execute('DELETE FROM cache')
            db.execute('UPDATE meta SET generation=? WHERE id=1',(_generation,))
            return _generation
        if action=='get_many':
            result=[]
            for entry in key:
                digest=_key(entry)
                row=db.execute('SELECT value,expires FROM cache WHERE key=?',(digest,)).fetchone()
                valid=row is not None and row[1]>now
                result.append(bytes(row[0]) if valid else None)
                # custom: 读到即顺延有效期（常用数据不过期；容量上限仍按最久未用淘汰）
                if valid:db.execute('UPDATE cache SET touched=?,expires=max(expires,?) WHERE key=?',(now,now+TTL,digest))
            return result
        if action=='delete':
            # custom: 单键删除（作废错误的 TMDb 绑定等），返回删除行数
            return db.execute('DELETE FROM cache WHERE key=?',(_key(key),)).rowcount
        if action=='get':
            row=db.execute('SELECT value,expires FROM cache WHERE key=?',(_key(key),)).fetchone()
            if row and row[1]>now:
                db.execute('UPDATE cache SET touched=?,expires=max(expires,?) WHERE key=?',(now,now+TTL,_key(key)))
                return bytes(row[0])
        if action in ('put','put_many') and generation==_generation:
            entries=[(key,value)] if action=='put' else value[:32]
            for entry,content in entries:
                if len(content)<=1024*1024:
                    db.execute('INSERT OR REPLACE INTO cache VALUES (?,?,?,?)',(_key(entry),content,now+(ttl or TTL),now))
            db.execute('DELETE FROM cache WHERE expires<=?',(now,))
            count,size=db.execute('SELECT count(*),coalesce(sum(length(value)),0) FROM cache').fetchone()
            if count>MAX_ROWS or size>MAX_BYTES:
                for old,n in db.execute('SELECT key,length(value) FROM cache ORDER BY touched').fetchall():
                    if count<=MAX_ROWS and size<=MAX_BYTES:break
                    db.execute('DELETE FROM cache WHERE key=?',(old,));count-=1;size-=n
        return None


async def call(action,key=None,value=None,generation=None,ttl=None):
    try:
        return await asyncio.get_running_loop().run_in_executor(_POOL,_operate,action,key,value,generation,ttl)
    except (OSError,sqlite3.Error):return None


async def get(key):return await call('get',key)
async def put(key,value,generation,ttl=None):return await call('put',key,value,generation,ttl)
async def delete(key):return await call('delete',key)

async def get_many(keys):return await call('get_many',keys) or [None]*len(keys)
async def put_many(entries,generation):return await call('put_many',value=entries,generation=generation)

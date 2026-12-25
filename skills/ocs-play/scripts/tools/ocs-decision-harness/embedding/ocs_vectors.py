"""Offline-only Qwen encoder. Never follows redirects, reads proxies or sends labels to a remote API."""
import hashlib
import http.client
import json
import math
import os
import sqlite3
import struct
from contextlib import closing
from pathlib import Path

SPACE = 'qwen3-embedding-0.6b-q8_0-06507c7b-llama-b13710-last-v1'
DIM = 1024
FORMAT = struct.Struct('<1024f')
HERE = Path(__file__).resolve().parent


def home():
    if os.environ.get('OCS_EMBED_HOME'):
        return Path(os.environ['OCS_EMBED_HOME'])
    for root in [HERE/'local'] + [p/'ocs-decision-harness/embedding/local' for p in HERE.parents]:
        if (root/'service.key').is_file():
            return root
    return HERE/'local'


def configured():
    return os.environ.get('OCS_EMBED_DISABLE') != '1' and (home()/'service.key').is_file()


def request(texts):
    key = (home()/'service.key').read_text('ascii').strip()
    data = json.dumps(dict(model='ocs-qwen3-06507c7b',input=texts,encoding_format='float')).encode('ascii')
    with closing(http.client.HTTPConnection('127.0.0.1',17983,timeout=45)) as conn:
        conn.request('POST','/v1/embeddings',data,
                     {'Content-Type':'application/json','Authorization':'Bearer '+key})
        res = conn.getresponse()
        if res.status != 200:
            raise OSError('Local Qwen returned HTTP '+str(res.status))
        rows = sorted(json.loads(res.read().decode('utf8'))['data'],key=lambda r:r['index'])
    if [r['index'] for r in rows] != list(range(len(texts))):
        raise ValueError('Incomplete Qwen batch')
    vectors=[]
    for row in rows:
        v=row['embedding']
        norm=math.sqrt(sum(x*x for x in v))
        if len(v)!=DIM or not math.isfinite(norm) or norm<=0:
            raise ValueError('Invalid Qwen output')
        vectors.append(FORMAT.pack(*(x/norm for x in v)))
    return vectors


def encode(texts, required=False):
    """Content-addressed float32 cache. The database holds no raw source text."""
    if not configured():
        if required:
            raise ValueError('Qwen service is not configured')
        return None
    try:
        inputs = [t.strip() for t in texts]
        if not inputs or any(not t for t in inputs):
            raise ValueError('Empty embedding input')
        keys = [hashlib.sha256((SPACE+'\0'+t).encode('utf8')).digest() for t in inputs]
        with closing(sqlite3.connect(str(home()/'vectors.sqlite'),timeout=10)) as db:
            db.execute('create table if not exists vectors (k blob primary key, v blob not null)')
            saved = {}
            for k in set(keys):
                row=db.execute('select v from vectors where k=?',(k,)).fetchone()
                if row and len(row[0])==FORMAT.size:
                    saved[k]=row[0]
            missing=list({k:t for k,t in zip(keys,inputs) if k not in saved}.items())
            for i in range(0,len(missing),8):
                chunk=missing[i:i+8]
                values=request([t for _,t in chunk])
                pairs=[(k,v) for (k,t),v in zip(chunk,values)]
                with db:
                    db.executemany('insert or replace into vectors values (?,?)',pairs)
                saved.update(pairs)
            return [FORMAT.unpack(saved[k]) for k in keys]
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error,http.client.HTTPException,struct.error) as e:
        if required:
            raise ValueError('Local Qwen unavailable: '+str(e))
        return None


def rank(query, entries, limit, required=False):
    if not entries:
        return []
    vectors=encode([query]+[text for key,text in entries],required)
    if not vectors:
        return None
    q=vectors[0]
    scores=[(key,round(min(1.,max(-1.,sum(x*y for x,y in zip(q,v)))),6))
            for (key,_),v in zip(entries,vectors[1:])]
    return sorted(scores,key=lambda pair:-pair[1])[:limit]

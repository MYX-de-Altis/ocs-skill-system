"""复盘工具的只读取数。Python 3.6+。

只用 SQLite 的 mode=ro 打开调度器库和记忆库，不经过 Scheduler 或 Ledger 对象，不写任何表。
表或列不存在时按“没有记录”处理，以便兼容调度器和决策账的后续增量。
"""
import json
import sqlite3
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
JSON_COLS = dict(question=('ident', 'watch', 'wake', 'result'),
                 attempt=('facts', 'evidence', 'params', 'affects', 'reasons', 'result'))


def need(ok, why):
    if not ok:
        raise ValueError(why)


def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def ro(path):
    p = Path(str(path))
    need(p.is_file(), '找不到库文件 ' + str(path))
    return sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True)


def read_json(path):
    """读 JSON 或 JSONL。"""
    text = Path(str(path)).read_text(encoding='utf-8-sig')
    try:
        return json.loads(text)
    except ValueError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]


def emit(x):
    sys.stdout.buffer.write(json.dumps(x, ensure_ascii=False, indent=2, sort_keys=True).encode('utf8') + b'\n')


def _rows(db, cols, table, order):
    if table not in cols:
        return []
    names = cols[table]
    out = []
    for r in db.execute('select {} from {} order by {}'.format(','.join(names), table, order)):
        row = dict(zip(names, r))
        for k in JSON_COLS.get(table, ()):
            if isinstance(row.get(k), str):
                try:
                    row[k] = json.loads(row[k])
                except ValueError:
                    pass
        out.append(row)
    return out


def load(path):
    """读出一方的调度器库：最终状态、journal、决策账。"""
    db = ro(path)
    try:
        cols = {}
        for (name,) in db.execute("select name from sqlite_master where type='table'").fetchall():
            cols[name] = [c[1] for c in db.execute('pragma table_info({})'.format(name))]
        need('journal' in cols and 'state' in cols, '不是调度器库：缺 state 或 journal 表')
        row = db.execute('select seq,body from state where id=1').fetchone()
        need(row, '该库尚未建立对局')
        journal = _rows(db, cols, 'journal', 'n')
        for j in journal:
            j['body'] = json.loads(j['body'])
        d = dict(path=str(path), seq=row[0], state=json.loads(row[1]), journal=journal,
                 questions=_rows(db, cols, 'question', 'rowid'), attempts=_rows(db, cols, 'attempt', 'n'),
                 grants=_rows(db, cols, 'grant_log', 'n'), timed='at' in cols['journal'])
    finally:
        db.close()
    d['steps'] = steps(journal)
    d['level'] = {q['key']: q.get('level') or '?' for q in d['questions']}
    return d


def steps(journal):
    """把 journal 里的指令和它的结果配对。被外部同步顶掉、没有结果的指令 report 为 None。"""
    out, cur = [], None
    for j in journal:
        body = j['body'] if isinstance(j['body'], dict) else {}
        if j['kind'] == 'instruction':
            cur = dict(ins=body, n=j['n'], at=j.get('at'), report=None, rn=None, rat=None)
            out.append(cur)
        elif j['kind'] == 'report' and cur and cur['report'] is None and body.get('id') == cur['ins'].get('id'):
            cur.update(report=body, rn=j['n'], rat=j.get('at'))
    return out


def bump(d, key, n=1):
    d[key] = d.get(key, 0) + n


def ratio(a, b):
    return round(float(a) / b, 4) if b else None


def target_of(ins):
    return ins.get('focus') or ins.get('item') or ins.get('key')


def level_of_target(d, target):
    """事项按自己的 level，计划按键的前缀。"""
    item = d['state'].get('items', {}).get(target)
    if item:
        return item.get('level', 'L0')
    return str(target).split(':')[0]


def memory(path, seq=None):
    """只读取记忆库某一版快照（默认最新）。直接解 revisions 表，不加载记忆库代码。"""
    db = ro(path)
    try:
        sql = 'select data from revisions '
        row = db.execute(sql + ('order by seq desc limit 1' if seq is None else 'where seq=?'),
                         () if seq is None else (seq,)).fetchone()
    except sqlite3.DatabaseError:
        row = None
    finally:
        db.close()
    need(row, '不是记忆库，或该时点没有快照')
    return json.loads(zlib.decompress(row[0]).decode('utf8'))

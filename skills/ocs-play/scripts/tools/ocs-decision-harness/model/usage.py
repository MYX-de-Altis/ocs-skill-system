"""模型用量日志。独立的 SQLite 文件，一方一个，与调度器的库分开存放，不写决策账。

三类次数的口径：
- 决策次数：调度器发出、并已把结果报回的 MODEL 指令数。一条指令算一次，与决策账里带 step 的尝试一一对应。
- 模型请求次数：实际发给模型的输入数。首次、带工具结果的续问、超时重发、格式修复都各算一次。
- 工具调用次数：模型在一次决策内请求、并且实际执行了的查询数。被拒的查询单列为 refused，不计入。
"""
import csv
import json
import sqlite3
import time
from pathlib import Path

from .core import canon, digest, need

TABLES = """
create table if not exists decision(id text primary key, scope text, level text, focus text, question text,
  opened real, closed real, outcome text, request text);
create table if not exists call(n integer primary key autoincrement, decision text, kind text, purpose text,
  name text, digest text, started real, ended real, status text, tokens_in integer, tokens_out integer,
  estimated integer, seconds real, chars_in integer, chars_out integer, result text, detail text);
create table if not exists grant_log(n integer primary key autoincrement, decision text, what text,
  amount integer, by text, reason text, at real);
create index if not exists call_decision on call(decision, kind, n);
create index if not exists call_status on call(kind, status);
create index if not exists call_name on call(name);
create index if not exists decision_level on decision(level, outcome);
"""
FAILURES = ('timeout', 'interrupted', 'malformed', 'invalid', 'overreach', 'stale')
REQUEST_STATUS = ('open', 'final', 'query') + FAILURES
TOOL_STATUS = ('open', 'ok', 'error', 'refused')
LIMITED = ('tool_rounds', 'tool_calls', 'requests', 'tokens', 'seconds')
CHARS_PER_TOKEN = 2


class Usage:
    def __init__(self, path, clock=time.time):
        self.path = str(path)
        self.clock = clock
        self.db = sqlite3.connect(self.path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        for st in TABLES.split(';'):
            if st.strip():
                self.db.execute(st)

    def close_db(self):
        self.db.close()

    # 决策 ---------------------------------------------------------------
    def decision(self, did):
        row = self.db.execute('select * from decision where id=?', (did,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d['request'] = json.loads(d['request'])
        return d

    def open(self, request):
        """登记一次决策并保存请求底稿。同一指令重复登记只返回已有记录。"""
        did, scope = request['id'], digest([request['scope'][k] for k in ('game', 'side', 'branch')])
        old = self.decision(did)
        if old:
            need(old['scope'] == scope, '用量库里的 {} 属于另一对局或分支，一方一个文件'.format(did))
            return old
        ins = request['instruction']
        self.db.execute('insert into decision values(?,?,?,?,?,?,?,?,?)',
                        (did, scope, ins['level'], ins['focus'], digest(ins['question']['ident']),
                         self.clock(), None, None, canon(request)))
        return self.decision(did)

    def rebase(self, did, request):
        """读点变了，换一份新底稿。已有的调用记录保留。"""
        self.db.execute('update decision set request=? where id=?', (canon(request), did))

    def close(self, did, outcome):
        need(self.decision(did), '没有这次决策 ' + str(did))
        self.db.execute('update decision set closed=?, outcome=? where id=? and closed is null',
                        (self.clock(), outcome, did))

    # 调用 ---------------------------------------------------------------
    def start(self, did, kind, purpose='', name='', dig='', chars=0, detail=None):
        need(kind in ('request', 'tool'), 'kind 取 request 或 tool')
        d = self.decision(did)
        need(d and d['closed'] is None, '决策不存在或已结束 ' + str(did))
        cur = self.db.execute(
            'insert into call(decision,kind,purpose,name,digest,started,status,chars_in,detail) '
            'values(?,?,?,?,?,?,?,?,?)', (did, kind, purpose, name, dig, self.clock(), 'open', chars, canon(detail)))
        return cur.lastrowid

    def call(self, n):
        row = self.db.execute('select * from call where n=?', (n,)).fetchone()
        need(row, '没有这次调用 ' + str(n))
        c = dict(row)
        for k in ('result', 'detail'):
            c[k] = json.loads(c[k]) if c[k] else None
        return c

    def end(self, n, status, tokens_in=None, tokens_out=None, seconds=None, chars=0, result=None, detail=None):
        c = self.call(n)
        need(c['status'] == 'open', '这次调用已结束，不能改写')
        need(status in (REQUEST_STATUS if c['kind'] == 'request' else TOOL_STATUS) and status != 'open',
             '未知状态 ' + str(status))
        now = self.clock()
        est = 0
        if c['kind'] == 'request' and (tokens_in is None or tokens_out is None):
            # 宿主没报 token 数时按字符数估算，并标明是估算
            est = 1
            tokens_in = tokens_in if tokens_in is not None else -(-(c['chars_in'] or 0) // CHARS_PER_TOKEN)
            tokens_out = tokens_out if tokens_out is not None else -(-chars // CHARS_PER_TOKEN)
        merged = dict(c['detail'] or {})
        merged.update(detail or {})
        self.db.execute('update call set ended=?, status=?, tokens_in=?, tokens_out=?, estimated=?, seconds=?,'
                        'chars_out=?, result=?, detail=? where n=?',
                        (now, status, tokens_in, tokens_out, est,
                         seconds if seconds is not None else round(now - c['started'], 3),
                         chars, canon(result) if result is not None else None, canon(merged), n))
        return self.call(n)

    def calls(self, did, kind=None):
        sql, args = 'select n from call where decision=?', [did]
        if kind:
            sql += ' and kind=?'
            args.append(kind)
        return [self.call(r['n']) for r in self.db.execute(sql + ' order by n', args).fetchall()]

    # 额度 ---------------------------------------------------------------
    def grant(self, did, what, amount, by, reason):
        """有权方追加一次决策内的额度。只加不改历史。"""
        need(self.decision(did), '没有这次决策 ' + str(did))
        need(what in LIMITED and isinstance(amount, int) and amount > 0 and by and reason,
             '追加额度须给项目（{}）、正整数、批准人和理由'.format('、'.join(LIMITED)))
        self.db.execute('insert into grant_log(decision,what,amount,by,reason,at) values(?,?,?,?,?,?)',
                        (did, what, amount, by, reason, self.clock()))
        return self.granted(did)

    def granted(self, did):
        return {r['what']: r['n'] for r in self.db.execute(
            'select what, sum(amount) as n from grant_log where decision=? group by what', (did,))}

    def state(self, did):
        """一次决策已经用掉多少。"""
        reqs, tools = self.calls(did, 'request'), self.calls(did, 'tool')
        failures = {}
        for c in reqs:
            if c['status'] in FAILURES:
                failures[c['status']] = failures.get(c['status'], 0) + 1
        return dict(requests=len(reqs), tool_rounds=sum(c['status'] == 'query' for c in reqs),
                    tool_calls=sum(c['status'] != 'refused' for c in tools),
                    refused=sum(c['status'] == 'refused' for c in tools),
                    tokens=sum((c['tokens_in'] or 0) + (c['tokens_out'] or 0) for c in reqs),
                    seconds=round(sum(c['seconds'] or 0 for c in reqs + tools), 3),
                    estimated=any(c['estimated'] for c in reqs), failures=failures)

    # 统计与索引 -----------------------------------------------------------
    def counts(self):
        one = lambda sql: self.db.execute(sql).fetchone()[0]
        return dict(
            decisions=one("select count(*) from decision where outcome='reported'"),
            decisions_open=one('select count(*) from decision where closed is null'),
            decisions_abandoned=one("select count(*) from decision where closed is not null and outcome!='reported'"),
            requests=one("select count(*) from call where kind='request'"),
            tool_calls=one("select count(*) from call where kind='tool' and status!='refused'"),
            tool_refused=one("select count(*) from call where kind='tool' and status='refused'"))

    def stats(self, by='level'):
        """按 level、decision、status、tool、purpose 汇总。"""
        keys = dict(level='d.level', decision='c.decision', status="c.kind||':'||c.status", tool='c.name',
                    purpose='c.purpose')
        need(by in keys, 'by 取 ' + '、'.join(sorted(keys)))
        where = "where c.kind='tool'" if by == 'tool' else ''
        rows = self.db.execute(
            'select {k} as key, count(distinct c.decision) as decisions,'
            " sum(c.kind='request') as requests, sum(c.kind='tool' and c.status!='refused') as tool_calls,"
            ' sum(coalesce(c.tokens_in,0)) as tokens_in, sum(coalesce(c.tokens_out,0)) as tokens_out,'
            ' sum(coalesce(c.estimated,0)) as estimated_calls, round(sum(coalesce(c.seconds,0)),3) as seconds'
            ' from call c join decision d on d.id=c.decision {w} group by key order by key'.format(
                k=keys[by], w=where)).fetchall()
        return [dict(r) for r in rows]

    def export(self, folder):
        """导出两张索引表，供复盘和外部表格使用。"""
        folder = Path(str(folder))
        folder.mkdir(parents=True, exist_ok=True)
        out = {}
        for name, sql in (('decisions', 'select id,level,focus,question,opened,closed,outcome from decision order by opened'),
                          ('calls', 'select n,decision,kind,purpose,name,digest,started,ended,status,tokens_in,'
                                    'tokens_out,estimated,seconds,chars_in,chars_out from call order by n')):
            cur = self.db.execute(sql)
            path = folder / (name + '.csv')
            with open(str(path), 'w', encoding='utf-8-sig', newline='') as f:
                w = csv.writer(f)
                w.writerow([c[0] for c in cur.description])
                w.writerows(cur.fetchall())
            out[name] = str(path)
        return out

    def reconcile(self, loop_db):
        """与决策账对账：只读打开调度器的库，比较带 step 的 MODEL 尝试和本库已报回的决策。"""
        uri = Path(str(loop_db)).resolve().as_uri() + '?mode=ro'
        db = sqlite3.connect(uri, uri=True)
        try:
            steps = {r[0] for r in db.execute("select step from attempt where step like '%-MODEL'")}
        finally:
            db.close()
        mine = {r['id'] for r in self.db.execute("select id from decision where outcome='reported'")}
        return dict(ledger=len(steps), usage=len(mine), match=steps == mine,
                    only_in_ledger=sorted(steps - mine), only_in_usage=sorted(mine - steps))

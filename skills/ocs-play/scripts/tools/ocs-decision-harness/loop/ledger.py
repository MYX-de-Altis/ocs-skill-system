"""OCS 决策账。按“同一问题”保存每次尝试，回答调用模型前的检查。Python 3.6+。

同一问题由 game、side、branch、lineage、item、point 六项定位，与会话、层级、任务编号无关。
本模块不调用模型，也不判断依据的真伪；依据的事件号和事实值由调用方提供并留档。
"""
import datetime
import hashlib
import json
import sqlite3

IDENT = ('game', 'side', 'branch', 'lineage', 'item', 'point')
OUTCOMES = ('accepted', 'rejected', 'repeat', 'escalated', 'waiting', 'done', 'dropped')
STATUS = dict(accepted='decided', rejected='open', repeat='open', escalated='escalated',
              waiting='waiting', done='closed', dropped='closed')
BUDGET = 3

TABLES = """
create table if not exists question(key text primary key, ident text, level text, status text,
  budget integer, used integer, watch text, wake text, result text, basis text);
create table if not exists attempt(n integer primary key autoincrement, key text, step text unique,
  grounds text, facts text, fp text, evidence text, candidate text, params text, affects text,
  outcome text, reasons text, result text, target text, note text, at text);
create table if not exists alias(scope text, lineage text, root text, primary key(scope, lineage));
create table if not exists grant_log(n integer primary key autoincrement, key text, amount integer,
  by text, reason text, at text);
"""


def canon(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(x):
    return hashlib.sha256(canon(x).encode('utf8')).hexdigest()[:16]


def need(ok, why):
    if not ok:
        raise ValueError(why)


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')


class Ledger:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        with self.db:
            self.db.executescript(TABLES)

    # 定位 ---------------------------------------------------------------
    def resolve(self, ident):
        need(isinstance(ident, dict) and set(ident) == set(IDENT), '问题需给出 ' + '、'.join(IDENT))
        ident = {k: str(ident[k]) for k in IDENT}
        scope = canon([ident['game'], ident['side'], ident['branch']])
        seen = set()
        while True:
            row = self.db.execute('select root from alias where scope=? and lineage=?',
                                  (scope, ident['lineage'])).fetchone()
            if not row or row['root'] in seen:
                break
            seen.add(ident['lineage'])
            ident['lineage'] = row['root']
        return digest(ident), ident

    def inherit(self, game, side, branch, old, new):
        """任务改号、方向重组或续接后，新沿革继承旧沿革的全部尝试记录。"""
        need(old != new, '新旧沿革相同')
        scope = canon([str(game), str(side), str(branch)])
        with self.db:
            self.db.execute('insert or replace into alias values(?,?,?)', (scope, str(new), str(old)))

    def question(self, key):
        row = self.db.execute('select * from question where key=?', (key,)).fetchone()
        if not row:
            return None
        q = dict(row)
        for k in ('ident', 'watch', 'wake', 'result'):
            q[k] = json.loads(q[k])
        return q

    def attempts(self, key):
        out = []
        for row in self.db.execute('select * from attempt where key=? order by n', (key,)):
            a = dict(row)
            for k in ('facts', 'evidence', 'params', 'affects', 'reasons', 'result'):
                a[k] = json.loads(a[k])
            out.append(a)
        return out

    # 调用前检查 -----------------------------------------------------------
    def ask(self, ident, facts=None, evidence=(), candidate=None, affects=(), budget=None):
        """上次判断后具体变了什么？它可能改变哪项选择或验收结果？答不出就不允许再调。"""
        key, ident = self.resolve(ident)
        q = self.question(key)
        rows = self.attempts(key)
        facts = dict(facts or {})
        cand = digest(candidate) if candidate is not None else None
        out = dict(key=key, ident=ident, allow=False, grounds=None, changed={}, evidence=[],
                   candidate=cand, ignored=[], reason=None, reuse=None, reuse_current=False,
                   status=q['status'] if q else 'new')
        if not rows:
            left = (q['budget'] - q['used']) if q else (budget or BUDGET)
            out.update(grounds='first', evidence=list(evidence), remaining=left, facts=facts, fp=digest(facts))
            out['allow'] = left > 0
            out['reason'] = None if left > 0 else 'budget'
            return out
        last = rows[-1]['facts']
        out['ignored'] = sorted(k for k in facts if k not in q['watch'])
        current = dict(last)
        current.update({k: v for k, v in facts.items() if k in q['watch']})
        fp = digest(current)
        if fp not in {r['fp'] for r in rows}:
            out['changed'] = {k: [last.get(k), v] for k, v in current.items() if last.get(k) != v}
        used = {e for r in rows for e in r['evidence']}
        out['evidence'] = [e for e in evidence if e not in used]
        fresh = cand is not None and cand not in {r['candidate'] for r in rows}
        out['grounds'] = ('fact' if out['changed'] else 'counterexample' if out['evidence']
                          else 'candidate' if fresh else None)
        out.update(remaining=q['budget'] - q['used'], facts=current, fp=fp)
        if q['status'] == 'decided':
            out.update(reuse=q['result'], reuse_current=q['basis'] == fp)
        if not out['grounds']:
            out['reason'] = 'no_new_basis'
        elif not list(affects):
            out['reason'] = 'no_stated_effect'
        elif out['remaining'] <= 0:
            out['reason'] = 'budget'
        else:
            out['allow'] = True
        return out

    def record(self, ident, outcome, facts=None, evidence=(), candidate=None, affects=(), result=None,
               reasons=(), target=None, level=None, budget=None, watch=None, wake=None, note='',
               step=None, spend=True):
        """如实记下一次尝试。不合检查的调用也会记录，grounds 写 none。"""
        need(outcome in OUTCOMES, '未知结果 ' + str(outcome))
        if step is not None:
            row = self.db.execute('select n,key from attempt where step=?', (str(step),)).fetchone()
            if row:
                return dict(key=row['key'], attempt=row['n'], duplicate=True)
        t = self.ask(ident, facts, evidence, candidate, affects, budget)
        key = t['key']
        q = self.question(key)
        with self.db:
            if not q:
                names = sorted(watch if watch is not None else (facts or {}))
                self.db.execute('insert into question values(?,?,?,?,?,?,?,?,?,?)',
                                (key, canon(t['ident']), level, 'open', budget or BUDGET, 0,
                                 canon(names), 'null', 'null', None))
                stored = {k: v for k, v in (facts or {}).items() if k in names}
                t.update(facts=stored, fp=digest(stored))
            cur = self.db.execute(
                'insert into attempt(key,step,grounds,facts,fp,evidence,candidate,params,affects,outcome,'
                'reasons,result,target,note,at) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (key, None if step is None else str(step), t['grounds'] or 'none', canon(t['facts']), t['fp'],
                 canon(list(evidence)), t['candidate'], canon(candidate), canon(list(affects)), outcome,
                 canon(list(reasons)), canon(result), target, note, now()))
            sets = ['status=?', 'used=used+?', 'wake=?']
            args = [STATUS[outcome], 1 if spend else 0, canon(wake if outcome == 'waiting' else None)]
            if outcome == 'accepted':
                sets += ['result=?', 'basis=?']
                args += [canon(result), t['fp']]
            if level:
                sets.append('level=?')
                args.append(level)
            self.db.execute('update question set ' + ','.join(sets) + ' where key=?', args + [key])
        return dict(key=key, attempt=cur.lastrowid, grounds=t['grounds'] or 'none', duplicate=False)

    def wait(self, ident, wake, reason, facts=None, level=None, budget=None, watch=None, step=None):
        """没有新依据或缺事实时挂起，写明由什么唤醒。不消耗预算。"""
        need(isinstance(wake, dict) and any(wake.get(k) for k in ('facts', 'events', 'after')),
             '挂起须写明唤醒条件 facts、events 或 after')
        return self.record(ident, 'waiting', facts=facts, wake=wake, note=reason, level=level,
                           budget=budget, watch=watch, step=step, spend=False)

    def wake(self, facts=None, events=(), clock=None):
        """按事实值、事件号和时点找出应唤醒的问题。唤醒只恢复可调度状态，再次调用仍须通过 ask。"""
        facts = facts or {}
        out = []
        for row in self.db.execute("select key from question where status='waiting'").fetchall():
            q = self.question(row['key'])
            w = q['wake'] or {}
            rows = self.attempts(q['key'])
            last = rows[-1]['facts'] if rows else {}
            why = dict(facts=[k for k in w.get('facts', []) if k in facts and facts[k] != last.get(k)],
                       events=[e for e in events for p in w.get('events', [])
                               if e == p or (p.endswith('*') and e.startswith(p[:-1]))])
            after = w.get('after')
            if after and clock and (clock['turn'], clock['sop']) >= (after['turn'], after.get('sop', 0)):
                why['after'] = after
            if any(why.values()):
                with self.db:
                    self.db.execute("update question set status='open' where key=?", (q['key'],))
                out.append(dict(key=q['key'], ident=q['ident'], why={k: v for k, v in why.items() if v}))
        return out

    def grant(self, ident, amount, by, reason):
        """有权方追加预算。只改余额，不抹去历史。"""
        key, _ = self.resolve(ident)
        need(self.question(key), '没有这个问题')
        need(isinstance(amount, int) and amount > 0 and by and reason, '追加预算须给正整数、批准人和理由')
        with self.db:
            self.db.execute('update question set budget=budget+? where key=?', (amount, key))
            self.db.execute('insert into grant_log(key,amount,by,reason,at) values(?,?,?,?,?)',
                            (key, amount, by, reason, now()))
        return self.question(key)

    # 查询 ---------------------------------------------------------------
    def history(self, ident=None, key=None):
        if key is None:
            key, _ = self.resolve(ident)
        q = self.question(key)
        need(q, '没有这个问题')
        q['attempts'] = self.attempts(key)
        return q

    def summary(self):
        return [dict(key=r['key'], ident=json.loads(r['ident']), level=r['level'], status=r['status'],
                     used=r['used'], budget=r['budget'])
                for r in self.db.execute('select * from question order by rowid')]

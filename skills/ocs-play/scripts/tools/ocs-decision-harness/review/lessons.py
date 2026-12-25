"""长期经验库（11.15、11.17–11.21）。Python 3.6+，需 jsonschema。

经验存在自己的 SQLite 文件里，与调度器库、记忆库分开，跨局使用。每次修改追加一个版本，旧版本不改不删。
优先级固定为：正式规则 > 玩家裁定与剧本规定 > 本局事实 > 长期指令 > 经验。
检索只输出建议（advisory），与规则依据冲突、与本局事实不符、或证据晚于当前时点的经验一律不给。
"""
import datetime
import json
import sqlite3
from pathlib import Path

from jsonschema import Draft7Validator

from common import canon, need

HERE = Path(__file__).resolve().parent
SCHEMA = Draft7Validator(json.loads((HERE / 'lesson.schema.json').read_text(encoding='utf8')))
PRIORITY = ['rules', 'rulings', 'facts', 'standing_orders', 'lessons']
FINAL = ('superseded', 'retired', 'overruled')
MIN_SUPPORT = 2
SPECIFIC = dict(general=0, game=1, scenario=2)
TABLE = ('create table if not exists lesson(id text, rev integer, status text, body text, by text, reason text,'
         ' at text, primary key(id, rev))')


def now():
    return datetime.datetime.now().replace(microsecond=0).isoformat()


def validate(rec):
    errors = sorted(SCHEMA.iter_errors(rec), key=lambda e: list(e.absolute_path))
    need(not errors, '经验记录不合结构：' + '；'.join(
        '/'.join(str(p) for p in e.absolute_path) + ' ' + e.message for e in errors[:5]))
    ids = [e['id'] for e in rec['evidence']]
    need(len(set(ids)) == len(ids), '样本 id 重复')


def samples(rec, usable=None):
    ev = [e for e in rec['evidence'] if usable is None or usable(e)]
    return dict(support=sum(e['kind'] == 'support' for e in ev), counter=sum(e['kind'] == 'counter' for e in ev),
                matches=len({e['match'] for e in ev if e['kind'] == 'support'}))


def check_status(rec):
    """状态与证据的对应。一个样本不足以确认，也不足以推翻。"""
    s, n = rec['status'], samples(rec)
    if s == 'verified':
        need(rec.get('verified_by'), '确认经验须写 verified_by')
        need(n['support'] >= MIN_SUPPORT and n['support'] > n['counter'],
             '确认经验至少要 {} 个支持样本，且多于反例'.format(MIN_SUPPORT))
    need((s == 'superseded') == bool(rec.get('superseded_by')), 'superseded 与 superseded_by 须同时出现')
    need((s == 'overruled') == bool(rec.get('overruled_by')), 'overruled 与 overruled_by 须同时出现')
    need(s != 'disputed' or rec.get('conflicts_with'), 'disputed 须写明 conflicts_with')


class Lessons:
    def __init__(self, path, write=True):
        p = Path(str(path))
        if write:
            self.db = sqlite3.connect(str(p), isolation_level=None)
            self.db.execute(TABLE)
        else:
            need(p.is_file(), '找不到经验库 ' + str(path))
            self.db = sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True)

    def close(self):
        self.db.close()

    # 读 -----------------------------------------------------------------
    def get(self, lid, rev=None):
        sql = 'select rev,body from lesson where id=? ' + ('order by rev desc limit 1' if rev is None else 'and rev=?')
        row = self.db.execute(sql, (lid,) if rev is None else (lid, rev)).fetchone()
        need(row, '没有这条经验 ' + str(lid))
        return dict(json.loads(row[1]), rev=row[0])

    def history(self, lid):
        rows = self.db.execute('select rev,status,by,reason,at,body from lesson where id=? order by rev', (lid,)).fetchall()
        need(rows, '没有这条经验 ' + str(lid))
        out, before = [], None
        for rev, status, by, reason, at, body in rows:
            rec = json.loads(body)
            changed = sorted(k for k in set(rec) | set(before or {}) if (before or {}).get(k) != rec.get(k))
            out.append(dict(rev=rev, status=status, by=by, reason=reason, at=at, changed=changed,
                            samples=samples(rec)))
            before = rec
        return out

    def all(self):
        ids = [r[0] for r in self.db.execute('select distinct id from lesson order by id')]
        return [self.get(i) for i in ids]

    # 写 -----------------------------------------------------------------
    def _put(self, rec, rev, by, reason):
        need(by and reason, '须写明修改人 by 和理由 reason')
        validate(rec)
        check_status(rec)
        self.db.execute('insert into lesson values(?,?,?,?,?,?,?)',
                        (rec['id'], rev, rec['status'], canon(rec), by, reason, now()))
        return dict(rec, rev=rev)

    def add(self, rec, by, reason):
        """新经验只能以候选入库。"""
        validate(rec)
        need(rec['status'] == 'candidate', '新经验只能是 candidate，确认要另行修订并附样本')
        need(not self.db.execute('select 1 from lesson where id=?', (rec['id'],)).fetchone(), '经验 id 已存在')
        return self._put(rec, 1, by, reason)

    def revise(self, lid, expect_rev, patch, by, reason):
        """追加一个新版本。样本只增不删；已失效的经验不能复活。"""
        self.db.execute('begin immediate')
        try:
            old = self.get(lid)
            rev = old.pop('rev')
            need(rev == expect_rev, '版本已变，当前是 {}'.format(rev))
            need(old['status'] not in FINAL, '该经验已 {}，不能再改。需要时新建一条并引用它'.format(old['status']))
            need('id' not in patch or patch['id'] == lid, '不能改 id')
            new = dict(old)
            new.update(patch)
            new = {k: v for k, v in new.items() if v is not None}
            kept = [e for e in new.get('evidence', []) if e in old['evidence']]
            need(kept == old['evidence'], '已有样本不能删改，只能追加')
            if new.get('superseded_by'):
                need(new['superseded_by'] != lid, '不能被自己取代')
                self.get(new['superseded_by'])
            out = self._put(new, rev + 1, by, reason)
            self.db.execute('commit')
            return out
        except BaseException:
            self.db.execute('rollback')
            raise

    def add_evidence(self, lid, expect_rev, sample, by, reason):
        return self.revise(lid, expect_rev, dict(evidence=self.get(lid)['evidence'] + [sample]), by, reason)

    def conflict(self, a, b, by, reason):
        """登记两条经验互相冲突。双方都转为 disputed，解决前不参与检索。"""
        need(a != b, '须是两条不同的经验')
        out = []
        for x, y in ((a, b), (b, a)):
            rec = self.get(x)
            need(rec['status'] not in FINAL, x + ' 已失效，不必登记冲突')
            links = sorted(set(rec.get('conflicts_with', [])) | {y})
            out.append(self.revise(x, rec['rev'], dict(status='disputed', conflicts_with=links, verified_by=None),
                                   by, reason))
        return out

    def overrule(self, lid, by_source, by, reason):
        """被正式规则、裁定或本局事实推翻。终态。"""
        rec = self.get(lid)
        return self.revise(lid, rec['rev'], dict(status='overruled', overruled_by=by_source, verified_by=None),
                           by, reason)

    # 检索 ---------------------------------------------------------------
    def search(self, ctx, limit=5, include_candidates=False):
        """按当前情境取适用的经验。ctx 字段见 README。"""
        ctx = dict(ctx or {})
        given, excluded, hits = [], [], []
        clock = ctx.get('clock')

        def usable(e):
            # 本局自己的样本：只算同一分支、时点明确且不晚于当前时点的，防止把之后的结果带回当前决定
            if ctx.get('match') is None or e['match'] != ctx['match']:
                return True
            if e.get('branch', 'main') != ctx.get('branch', 'main') or not e.get('point') or not clock:
                return False
            return (e['point']['turn'], e['point']['sop']) < (clock['turn'], clock['sop'])

        for rec in self.all():
            why = self.unfit(rec, ctx, usable, include_candidates)
            if why:
                excluded.append(dict(id=rec['id'], rev=rec['rev'], why=why))
                continue
            assumes = rec['applies'].get('assumes', {})
            unchecked = sorted(k for k in assumes if k not in (ctx.get('facts') or {}))
            n = samples(rec, usable)
            tags = set(rec['applies'].get('tags', [])) & set(ctx.get('tags') or [])
            score = 3 * len(tags) + 2 * SPECIFIC[rec['scope']['level']] + overlap(ctx.get('text'), rec) \
                + min(n['support'] - n['counter'], 5) * 0.5 - len(unchecked)
            hits.append((score, rec['id'], dict(
                id=rec['id'], rev=rec['rev'], kind=rec['kind'], title=rec['title'], statement=rec['statement'],
                status=rec['status'], scope=rec['scope'], boundaries=rec['boundaries'],
                counterexamples=rec['counterexamples'], samples=n, matched_tags=sorted(tags),
                unchecked_assumptions=unchecked, advisory=True, score=round(score, 2))))
        hits.sort(key=lambda h: (-h[0], h[1]))
        given = [h[2] for h in hits[:limit]]
        return dict(authority='advisory', priority=PRIORITY,
                    notice='经验只供参考。与规则、裁定、本局事实或长期指令不一致时，一律以后者为准，并把这条经验报回复盘',
                    lessons=given, excluded=excluded, dropped_by_limit=max(0, len(hits) - limit))

    def unfit(self, rec, ctx, usable, include_candidates):
        """返回不适用的原因；适用则返回 None。"""
        s, scope, ap = rec['status'], rec['scope'], rec['applies']
        if s in FINAL or s == 'disputed':
            return s
        if s == 'candidate' and not include_candidates:
            return 'candidate'
        if rec.get('expires_on') and str(ctx.get('today') or datetime.date.today().isoformat()) > rec['expires_on']:
            return 'expired'
        for k in ('game', 'scenario', 'module', 'rules_version', 'side'):
            if scope.get(k) is not None and scope[k] != ctx.get(k):
                return ('scope_' + k) if ctx.get(k) is not None else ('context_missing_' + k)
        if ap.get('levels') and ctx.get('level') and ctx['level'] not in ap['levels']:
            return 'level'
        if ap.get('segments') and ctx.get('segment') and ctx['segment'] not in ap['segments']:
            return 'segment'
        hit = sorted(set(ap.get('rules', [])) & set(ctx.get('overridden_rules') or []))
        if hit:
            return 'rule_overridden:' + ','.join(hit)
        facts = ctx.get('facts') or {}
        bad = sorted(k for k, v in ap.get('assumes', {}).items() if k in facts and facts[k] != v)
        if bad:
            return 'fact_mismatch:' + ','.join(bad)
        if s == 'verified':
            n = samples(rec, usable)
            if n['support'] < MIN_SUPPORT or n['support'] <= n['counter']:
                return 'insufficient_prior_evidence'
        return None


def grams(text):
    text = ''.join(str(text or '').lower().split())
    return {text[i:i + 2] for i in range(len(text) - 1)}


def overlap(text, rec):
    a = grams(text)
    if not a:
        return 0.0
    b = grams(rec['title'] + rec['statement'] + ''.join(rec['applies'].get('tags', [])))
    return round(4.0 * len(a & b) / len(a), 3)

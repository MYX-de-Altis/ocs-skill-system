"""复盘与能力评估的命令行。输出 UTF-8 JSON；失败写 stderr 并返回 2。Python 3.6+。"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common
import compare
import forecast
import stats
import templates


def args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--out', help='把结果另存为文件')
    sub = p.add_subparsers(dest='cmd')
    sub.required = True

    def run_db(c):
        c.add_argument('run', help='调度器库')
        c.add_argument('--memory', help='记忆库，只读')
        c.add_argument('--usage', help='运行计量文件 JSON 或 JSONL')
        c.add_argument('--prices', help='单价表 {模型:{input,output}}，每百万 token')
        c.add_argument('--outcomes', help='结果文件 {目标:{success,loss,supply_T,finished}}')
        c.add_argument('--label')
    c = sub.add_parser('stats', help='全部统计')
    run_db(c)
    c.add_argument('--only', choices=['goals', 'calls', 'intercepts', 'autonomy', 'tools', 'rules', 'forecast'])
    c = sub.add_parser('compare', help='对比两份 stats 结果')
    c.add_argument('a')
    c.add_argument('b')
    c = sub.add_parser('check', help='检查复盘答复的证据要求')
    c.add_argument('template', choices=sorted(templates.CHECKS))
    c.add_argument('reply')
    c.add_argument('--run', help='调度器库，用来核对引用')
    c = sub.add_parser('lesson', help='经验库')
    c.add_argument('db')
    c.add_argument('op', choices=['add', 'revise', 'evidence', 'conflict', 'overrule', 'get', 'history', 'list', 'search'])
    c.add_argument('file', nargs='?', help='add 为记录；revise 为 {id,expect_rev,patch}；evidence 为 {id,expect_rev,sample}；'
                                           'conflict 为 {a,b}；overrule 为 {id,source}；search 为情境')
    c.add_argument('--id')
    c.add_argument('--by')
    c.add_argument('--reason')
    c.add_argument('--limit', type=int, default=5)
    c.add_argument('--candidates', action='store_true', help='检索时带上未确认的候选')
    return p.parse_args()


def lesson(a):
    import lessons
    write = a.op in ('add', 'revise', 'evidence', 'conflict', 'overrule')
    body = common.read_json(a.file) if a.file else None
    common.need(body is not None or a.op in ('get', 'history', 'list'), '该操作需要一个 JSON 文件')
    store = lessons.Lessons(a.db, write=write)
    try:
        if a.op == 'add':
            return store.add(body, a.by, a.reason)
        if a.op == 'revise':
            return store.revise(body['id'], body['expect_rev'], body['patch'], a.by, a.reason)
        if a.op == 'evidence':
            return store.add_evidence(body['id'], body['expect_rev'], body['sample'], a.by, a.reason)
        if a.op == 'conflict':
            return store.conflict(body['a'], body['b'], a.by, a.reason)
        if a.op == 'overrule':
            return store.overrule(body['id'], body['source'], a.by, a.reason)
        if a.op == 'get':
            return store.get(a.id)
        if a.op == 'history':
            return store.history(a.id)
        if a.op == 'list':
            return [dict(id=r['id'], rev=r['rev'], status=r['status'], scope=r['scope'], title=r['title'],
                         samples=lessons.samples(r)) for r in store.all()]
        return store.search(body, a.limit, a.candidates)
    finally:
        store.close()


def run(a):
    if a.cmd == 'stats':
        out = stats.summary(a.run, usage=common.read_json(a.usage) if a.usage else None,
                            prices=common.read_json(a.prices) if a.prices else None,
                            outcomes=common.read_json(a.outcomes) if a.outcomes else None,
                            memory=common.memory(a.memory) if a.memory else None, label=a.label)
        return out[a.only] if a.only else out
    if a.cmd == 'compare':
        return compare.compare(common.read_json(a.a), common.read_json(a.b))
    if a.cmd == 'check':
        return templates.check(a.template, common.read_json(a.reply), common.load(a.run) if a.run else None)
    return lesson(a)


def main():
    a = args()
    try:
        out = run(a)
    except (ValueError, KeyError, OSError) as e:
        sys.stderr.buffer.write(('错误：' + str(e) + '\n').encode('utf8'))
        return 2
    if a.out:
        Path(a.out).write_text(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True) + '\n', encoding='utf8')
    common.emit(out)
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""监督工具命令行。Python 3.6+。输入 JSON（文件或标准输入 -），输出 JSON。

  python -B cli.py validate    委托.json            校验委托
  python -B cli.py oversee     输入.json            监督结论（调度器登记为 supervise 工具时走标准输入）
  python -B cli.py metrics|scope|protect|budget|premises|stops|deviation|stall 输入.json   单个检测器
  python -B cli.py contingency 输入.json            有效预案
  python -B cli.py level       输入.json            最小裁决层
  python -B cli.py dedup       输入.json            失败委托去重
  python -B cli.py status      调度库.sqlite         监督状态回报
  python -B cli.py takeover    调度库.sqlite 请求.json  玩家接管

可加 --stops 表.json 和 --authority 表.json 换用别的中止事件表和权限表。出错时退出码为 1，原因写到标准错误。
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cond  # noqa: E402
import delegation as dg  # noqa: E402
import detect  # noqa: E402
import oversee as ov  # noqa: E402
import recover  # noqa: E402

DETECTORS = ('metrics', 'scope', 'protect', 'budget', 'premises', 'stops', 'deviation', 'stall')


def load(path):
    raw = sys.stdin.buffer.read() if path in (None, '-') else Path(path).read_bytes()
    return json.loads(raw.decode('utf-8-sig'))


def scheduler(db):
    sys.path.insert(0, str(HERE.parent / 'loop'))
    import scheduler as sch
    cond.need(Path(db).is_file(), '找不到调度库 ' + str(db))
    return sch.Scheduler(db)


def run(argv):
    args, opts = [], {}
    it = iter(argv)
    for a in it:
        if a in ('--stops', '--authority'):
            opts[a[2:]] = next(it, None)
            cond.need(opts[a[2:]], a + ' 后须给文件')
        else:
            args.append(a)
    cond.need(args, __doc__)
    cmd = args[0]
    stops = dg.stop_table(opts.get('stops'))
    auth = dg.authority(opts.get('authority'))
    if cmd == 'status':
        cond.need(len(args) == 2, '用法：status 调度库')
        s = scheduler(args[1])
        try:
            return s.supervision()
        finally:
            s.db.close()
    if cmd == 'takeover':
        cond.need(len(args) == 3, '用法：takeover 调度库 请求.json')
        s = scheduler(args[1])
        try:
            return s.takeover(load(args[2]))
        finally:
            s.db.close()
    p = load(args[1] if len(args) > 1 else '-')
    if cmd == 'validate':
        return dg.validate(p, stops)
    if cmd == 'oversee':
        return ov.oversee(p, stops, auth)
    cond.need(isinstance(p, dict), '输入须为对象')
    if cmd == 'dedup':
        return recover.dedup(p.get('delegation'), p.get('batch'), p.get('failed') or (p.get('item') or {}).get('failed'),
                             p.get('facts'), p.get('evidence') or (p.get('item') or {}).get('evidence') or [])
    d = p.get('delegation')
    val = dg.validate(d, stops)
    cond.need(val['ok'], '委托不合格：' + '；'.join(val['problems']))
    ctx = detect.context(p)
    if cmd == 'metrics':
        return dict(metrics=ctx['metrics'],
                    reached={m['id']: detect.reached(m, ctx['metrics'].get(m['id'])) for m in d.get('progress') or []})
    if cmd == 'budget':
        rows, found = detect.budget(d, ctx)
        return dict(budget=rows, findings=found)
    if cmd == 'stops':
        return dict(findings=detect.stops(d, ctx, stops))
    if cmd in DETECTORS:
        return dict(findings=getattr(detect, cmd)(d, ctx))
    every = detect.stops(d, ctx, stops) + detect.scope(d, ctx) + detect.protect(d, ctx) + detect.budget(d, ctx)[1] + \
        detect.premises(d, ctx) + detect.deviation(d, ctx) + detect.stall(d, ctx)
    active = [f for f in every if f['verdict'] != 'continue']
    if cmd == 'contingency':
        return recover.contingencies(d, ctx, active)
    if cmd == 'level':
        return recover.min_level(active, d, ctx, auth)
    raise ValueError('未知命令 ' + cmd)


def main(argv=None):
    try:
        out = run(sys.argv[1:] if argv is None else argv)
    except (ValueError, KeyError, OSError) as e:
        sys.stderr.buffer.write((str(e) + '\n').encode('utf-8'))
        return 1
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=1).encode('utf-8') + b'\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())

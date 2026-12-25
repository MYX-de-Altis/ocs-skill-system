"""战场感知层命令行。全部只读；结果是 UTF-8 JSON，失败写 stderr 并以退出码 2 结束。"""
import argparse
import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perception import base, coverage, diff, query, reader, summary, traffic, weather   # noqa: E402
from perception.base import PerceptionError, need                                       # noqa: E402
from perception.world import World                                                      # noqa: E402


def load(path):
    if str(path) == '-':
        return json.loads(sys.stdin.read())
    return base.load(path)


def legs(value):
    if value is None:
        return None
    try:
        return [float(x) for x in value.split(',')]
    except ValueError:
        return value        # 预设名


def run(a):
    c = a.command
    if c == 'packs':
        return [dict(p.stamp(*base.FILES), module=p.meta['module'], folder=str(p.folder)) for p in base.packs()]
    if c == 'coverage':
        pack = base.open_pack(a.pack, a.save) if (a.save or a.pack != 'auto') else None
        snap, error = None, None
        if a.save:
            snap = reader.read_save(a.save, pack)
            if pack:
                try:
                    World(a.save, pack, snapshot=snap)
                except PerceptionError as e:
                    error = e.message
        return coverage.report(pack, snap, a.vmods, error)
    if c == 'counters':
        pack = base.open_pack(a.pack)
        need(pack and pack.get('counters'), 'no_pack', '用 --pack 指定带算子主数据的数据包')
        d = pack.get('counters')
        rows = {k: dict(e, printed=d['types'][e['type']]) for k, e in d['counters'].items()
                if not a.name or a.name.lower() in e['name'].lower() or a.name == k}
        return base.result('counters', dict(counters=rows, by_name=d.get('by_name', {}), types=sorted(d['types']),
                                            fields=d['fields'], source=d['source'], lineage=d['lineage']),
                           dict(counters='module_data', by_name='module_data', types='module_data', fields='module_data',
                                source='module_data', lineage='module_data'), None, pack, files=('counters',),
                           gaps=['只登记了 %d 枚算子，其余没有印刷数值' % len(d['counters'])])
    if c == 'hexes':
        pack = base.open_pack(a.pack)
        need(pack and pack.get('hexes') and pack.get('terrain'), 'no_pack', '用 --pack 指定带格数据的数据包')
        d, tec = pack.get('hexes'), pack.get('terrain')
        need(not a.hex or all(h in d['hexes'] for h in a.hex), 'not_covered', '这些格没有地形数据',
             hexes=[h for h in a.hex or [] if h not in d['hexes']], region=d['region'])
        rows = {}
        for h, v in d['hexes'].items():
            if a.hex and h not in a.hex:
                continue
            rows[h] = dict(v, movement=tec['movement'][v.get('ground', v['terrain'])], combat=tec['combat']['hex'][v['terrain']],
                           edges={(y if x == h else x): spec for x, y, spec in d['edges'] if h in (x, y)})
        return base.result('hexes', dict(region=d['region'], hexes=rows, source=d['source']),
                           dict(region='module_data', hexes='module_data', source='module_data'), None, pack,
                           files=('hexes', 'terrain'), gaps=[d['region']['note']])
    if c == 'diff':
        pack = base.open_pack(a.pack, a.after)
        return diff.compare(reader.read_save(a.before, pack, a.viewer), reader.read_save(a.after, pack, a.viewer), pack)
    snap = reader.read_save(a.save, a.pack, getattr(a, 'viewer', None))
    pack = base.open_pack(a.pack, a.save)
    if c == 'read':
        if a.summary:
            return reader.summary(snap)
        rows = reader.select(snap, a.map, a.hex, a.side, a.category, a.name, a.id, a.limit)
        return dict(schema=snap['schema'], source=snap['source'], module=snap['module'], pack=snap['pack'],
                    viewer=snap['viewer'], clock=snap['clock'], unknown=snap['unknown'], matched=len(rows), pieces=rows)
    need(pack, 'no_pack', '这个模组没有数据包。read 和 diff 仍可用，其余命令需要数据包', module=snap['module'])
    if c == 'weather':
        return weather.table(snap, pack, a.month, a.day)
    if c == 'transport':
        return summary.transport(snap, pack)
    if c == 'calendar':
        cal = summary.calendar(snap, pack, a.year, a.detail)
        if a.support:
            need(a.side, 'bad_request', '--support 需要 --side')
            rows = summary.support_rows(cal, a.since, a.side)
            out = io.StringIO()
            w = csv.DictWriter(out, 'id type side refs profiles since until snapshot asset_id source text'.split(),
                               lineterminator='\n')
            w.writeheader()
            w.writerows(rows)
            return out.getvalue()
        return cal
    if c == 'triggers':
        spec = load(a.spec)
        before = reader.read_save(a.before, pack, a.viewer) if a.before else None
        known = load(a.known) if a.known else None
        ruled = any(f.get('kind') in diff.RULED for f in spec.get('facts', []))
        wa = wb = None
        if ruled:
            try:
                wa = World(a.save, pack, state=a.state, snapshot=snap)
                wb = World(a.before, pack, state=a.state, snapshot=before) if before else None
            except PerceptionError:
                pass            # 规则类事实记为取不出，由 unknown 说明
        return diff.match(spec, snap, pack, before, wa, wb, known)
    if c == 'query':
        return query.answer(a.save, load(a.request), pack)
    if c == 'directions':
        spec = load(a.plan)
        if a.side:
            spec = dict(spec, side=a.side)
        try:
            world = World(a.save, pack, state=a.state, snapshot=snap)
        except PerceptionError:
            world = None
        return summary.directions(snap, pack, spec, world)
    world = World(a.save, pack, state=a.state, first=a.first, snapshot=snap)
    if c == 'control':
        return world.control(a.hex)
    if c == 'unit':
        return world.unit(a.unit)
    if c == 'moves':
        return world.moves(a.unit, a.target)
    if c == 'reach':
        return world.reach(a.unit, legs(a.legs), a.mode)
    if c == 'supply':
        return world.supply(a.side)
    if c == 'air':
        return world.air(a.side, a.hex)
    if c == 'strength':
        return world.strength(a.hex, a.side)
    if c == 'traffic':
        return traffic.analyse(world, a.side, a.mob, a.source, legs(a.legs) or (1,))
    raise PerceptionError('bad_request', '未知命令')


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--pack', default='auto', help='数据包目录或 id。默认按存档里的模组名匹配')
    p.add_argument('--out', help='把结果写到文件（不能覆盖已有文件）')
    sub = p.add_subparsers(dest='command')
    sub.add_parser('packs', help='列出数据包')
    x = sub.add_parser('coverage', help='04.20 覆盖与缺项')
    x.add_argument('save', nargs='?')
    x.add_argument('--vmods', help='扫描这个目录里的 VMOD')
    x = sub.add_parser('read', help='04.01 / 04.15 读盘面')
    x.add_argument('save')
    for name in ('map', 'hex', 'side', 'category', 'name'):
        x.add_argument('--' + name)
    x.add_argument('--id', action='append')
    x.add_argument('--limit', type=int)
    x.add_argument('--viewer')
    x.add_argument('--summary', action='store_true')
    x = sub.add_parser('counters', help='04.02 算子主数据')
    x.add_argument('--name')
    x = sub.add_parser('hexes', help='04.03 格与格边')
    x.add_argument('--hex', action='append')
    x = sub.add_parser('weather', help='04.04 天气')
    x.add_argument('save')
    x.add_argument('--month', type=int)
    x.add_argument('--day', type=int)
    ruled = {}
    for name, text in (('control', '04.05 ZOC、控制、堆叠'), ('unit', '单枚算子当前数值'), ('moves', '04.06 合法移动'),
                       ('reach', '04.07 多段可达'), ('supply', '04.08 补给网络'), ('air', '04.10 航程覆盖'),
                       ('strength', '04.11 局部战力'), ('traffic', '04.13 交通与侧翼'), ('directions', '04.12 分方向汇总')):
        x = ruled[name] = sub.add_parser(name, help=text)
        x.add_argument('save')
        x.add_argument('--state', help='假设的天气状态，默认读记录板')
        x.add_argument('--first', help='先手方')
    ruled['control'].add_argument('--hex', action='append')
    ruled['unit'].add_argument('unit')
    ruled['moves'].add_argument('unit')
    ruled['moves'].add_argument('--target')
    ruled['reach'].add_argument('unit')
    ruled['reach'].add_argument('--legs', help='逗号分隔的 MA 比例或预设名，默认 two_turns')
    ruled['reach'].add_argument('--mode', choices=['combat', 'move'])
    ruled['supply'].add_argument('side')
    ruled['air'].add_argument('side')
    ruled['air'].add_argument('--hex', action='append')
    ruled['strength'].add_argument('hex')
    ruled['strength'].add_argument('side')
    ruled['traffic'].add_argument('side')
    ruled['traffic'].add_argument('--mob', default='truck')
    ruled['traffic'].add_argument('--source', action='append')
    ruled['traffic'].add_argument('--legs')
    ruled['directions'].add_argument('plan')
    ruled['directions'].add_argument('--side')
    sub.add_parser('transport', help='04.09 运输容量').add_argument('save')
    x = sub.add_parser('calendar', help='04.14 增援及撤回日历')
    x.add_argument('save')
    x.add_argument('--year', type=int)
    x.add_argument('--detail', action='store_true')
    x.add_argument('--support', action='store_true', help='输出记忆库 support.csv 的 arrival 行')
    x.add_argument('--side')
    x.add_argument('--since', type=int, default=1)
    x = sub.add_parser('diff', help='04.17 盘面差异')
    x.add_argument('before')
    x.add_argument('after')
    x.add_argument('--viewer')
    x = sub.add_parser('triggers', help='04.18 触发条件匹配')
    x.add_argument('save')
    x.add_argument('spec')
    x.add_argument('--before')
    x.add_argument('--known', help='上次记下的事实值 JSON（调度器 status 的 facts）')
    x.add_argument('--viewer')
    x.add_argument('--state')
    x = sub.add_parser('query', help='04.19 分层态势查询')
    x.add_argument('save')
    x.add_argument('request')
    return p


def main(argv=None):
    def emit(stream, text):         # Python 3.6 在 Windows 管道上默认不是 UTF-8，直接写字节
        stream.flush()
        getattr(stream, 'buffer', stream).write(text.encode('utf-8') if hasattr(stream, 'buffer') else text)
        stream.flush()
    p = parser()
    a = p.parse_args(argv)
    if not a.command:
        p.print_help()
        return 2
    try:
        out = run(a)
    except PerceptionError as e:
        emit(sys.stderr, json.dumps(e.as_dict(), ensure_ascii=False, indent=1) + '\n')
        return 2
    except (OSError, ValueError, KeyError) as e:
        err = PerceptionError('bad_request', '%s: %s' % (type(e).__name__, e))
        emit(sys.stderr, json.dumps(err.as_dict(), ensure_ascii=False, indent=1) + '\n')
        return 2
    text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=1) + '\n'
    if a.out:
        try:
            with open(a.out, 'x', encoding='utf-8', newline='\n') as f:
                f.write(text)
        except OSError as e:
            emit(sys.stderr, json.dumps(PerceptionError('bad_request', '写不了输出文件：%s' % e).as_dict(), ensure_ascii=False) + '\n')
            return 2
    else:
        emit(sys.stdout, text)
    return 0


if __name__ == '__main__':
    sys.exit(main())

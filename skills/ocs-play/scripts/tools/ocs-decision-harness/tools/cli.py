"""OCS harness 工具目录与调用入口的命令行。Python 3.6+。输出 UTF-8 JSON，失败返回 2。

  filter    按层级、角色、阶段、权限、模组筛选工具（供模型会话层取工具清单）
  show      一个工具的完整登记项
  table     各登记表：catalog compat phases permissions writes verification limits policy side_effects errors modules
  validate  校验全部目录文件；--sources 另查登记的子命令是否与实现一致
  call      经统一入口调用一个工具
  slot      作为调度器的外部核算命令：标准输入收 payload，标准输出给工具结果
  module    识别模组档案
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import invoke
import registry


def emit(data, stream=None, code=0):
    (stream or sys.stdout).buffer.write((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf8'))
    return code


def read_json(path):
    if path == '-':
        return json.loads(sys.stdin.buffer.read().decode('utf-8-sig'))
    return json.loads(Path(path).read_text('utf-8-sig'))


def parser():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--catalog', action='append', default=[], help='额外的目录文件或目录，可重复')
    sub = p.add_subparsers(dest='cmd')

    def scope(c, phase=True):
        c.add_argument('--role', help='player、model、scheduler、executor、reviewer、tool')
        c.add_argument('--level', help='L4、ORG、L3、L2、L1、L0')
        c.add_argument('--permission', help='对局权限 plan_only 或 execute')
        c.add_argument('--module', help='模组档案 id 或 VMOD 路径')
        c.add_argument('--rules', help='规则集 id，如 "OCS 4.3"')
        if phase:
            c.add_argument('--segment', help='时序表的 segment，如 movement')
            c.add_argument('--sop', type=int, help='时序表节点号，按 --sop-table 换成 segment')
            c.add_argument('--sop-table', help='时序表 CSV，默认 memory-design/sop.csv')
    c = sub.add_parser('filter')
    scope(c)
    c.add_argument('--max-side-effect', help='read、compute、simulate、plan_write、execute')
    c.add_argument('--side-effect', action='append')
    c.add_argument('--group')
    c.add_argument('--status', action='append', help='默认只取 available；all 表示全部')
    c.add_argument('--text')
    c.add_argument('--verified-only', action='store_true', help='只留在该模组上验收过的工具')
    c.add_argument('--callable-only', action='store_true')
    c.add_argument('--format', default='brief', choices=['brief', 'model', 'full', 'names'])
    c.add_argument('--explain', action='store_true', help='附带被筛掉的工具及原因')
    sub.add_parser('show').add_argument('name')
    c = sub.add_parser('table')
    c.add_argument('kind')
    c.add_argument('--md', action='store_true', help='输出 Markdown 表')
    sub.add_parser('validate').add_argument('--sources', action='store_true')
    c = sub.add_parser('call')
    c.add_argument('name')
    c.add_argument('args', nargs='?', help='参数 JSON 文件，- 为标准输入，省略为空对象')
    c.add_argument('--context', help='调用上下文 JSON 文件；下面的选项逐项覆盖')
    c.add_argument('--approval', help='玩家批准的来源')
    c.add_argument('--dry-run', action='store_true')
    scope(c)
    sub.add_parser('slot').add_argument('name')
    sub.add_parser('module').add_argument('module')
    return p


def main(argv=None):
    p = parser()
    a = p.parse_args(argv)
    if not a.cmd:
        p.error('请选择命令')
    try:
        reg = registry.Registry(extra=a.catalog)
        if a.cmd == 'filter':
            keys = ('role', 'level', 'permission', 'module', 'rules', 'segment', 'sop', 'sop_table', 'max_side_effect',
                    'side_effect', 'group', 'text', 'verified_only', 'callable_only')
            crit = {k: getattr(a, k) for k in keys if getattr(a, k) is not None and getattr(a, k) is not False}
            if a.status:
                crit['status'] = tuple(a.status)
            return emit(reg.select(fmt=a.format, explain=a.explain, **crit))
        if a.cmd == 'show':
            if a.name not in reg.tools:
                bad = [x for x in reg.problems if x['tool'] == a.name]
                return emit(dict(error='目录里没有工具 ' + a.name, rejected=bad), sys.stderr, 2)
            return emit(dict(reg.tools[a.name], registered_in=reg.origin[a.name]))
        if a.cmd == 'table':
            rows = reg.table(a.kind)
            if a.md:
                sys.stdout.buffer.write((registry.markdown(rows) + '\n').encode('utf8'))
                return 0
            return emit(rows)
        if a.cmd == 'validate':
            out = dict(files=reg.files, tools=len(reg.tools), problems=reg.problems)
            if a.sources:
                out['sources'] = reg.source_problems()
            return emit(out, code=2 if reg.problems else 0)
        if a.cmd == 'module':
            profile = reg.module_profile(a.module)
            return emit(dict(module=profile, known=bool(profile)))
        if a.cmd == 'slot':
            try:
                spec = reg.tools.get(a.name)
                if spec is None:
                    raise invoke.ToolError('E_UNKNOWN_TOOL', '目录里没有工具 ' + a.name)
                payload = read_json('-')
                result = invoke.invoke(a.name, invoke.slot_args(spec, payload), dict(role='scheduler'), reg)
            except invoke.ToolError as e:
                return emit(dict(error=str(e), code=e.code), sys.stderr, 2)
            return emit(result)
        ctx = read_json(a.context) if a.context else {}
        for k in ('role', 'level', 'permission', 'module', 'rules', 'segment', 'sop', 'sop_table', 'approval'):
            if getattr(a, k) is not None:
                ctx[k] = getattr(a, k)
        out = invoke.call(a.name, read_json(a.args) if a.args else {}, ctx, reg, a.dry_run)
        return emit(out, code=0 if out['ok'] else 2)
    except (ValueError, KeyError, OSError) as e:
        return emit(dict(error=str(e)), sys.stderr, 2)


if __name__ == '__main__':
    sys.exit(main())

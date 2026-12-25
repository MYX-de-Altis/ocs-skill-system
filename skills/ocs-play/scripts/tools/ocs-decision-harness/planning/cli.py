"""规划工具的统一命令行入口。输入输出都是 UTF-8 JSON。

  python -B planning/cli.py 工具名 输入.json      输入也可以用 - 读标准输入
  python -B planning/cli.py list

输入是一个对象，键即该工具的参数名。成功时打印结果并返回 0；
输入不合规时打印 {"ok":false,"error":"…"} 并返回 2。工具只读写传入的 JSON，不碰存档、调度库和记忆库。
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from planning import authority  # noqa: E402
from planning import deps  # noqa: E402
from planning import index  # noqa: E402
from planning import order  # noqa: E402
from planning import plan as plans  # noqa: E402
from planning import requests as reqs  # noqa: E402
from planning import resources  # noqa: E402
from planning import templates  # noqa: E402


def check(instruction=None, report=None, snapshot=None, **_):
    """可登记为调度器的 check:层级 工具。提案带 template（如 "03.37"）时核模板答复，带 plan 时核计划结构和资源冲突。"""
    proposal = (report or {}).get('proposal')
    defects = []
    if not isinstance(proposal, dict):
        return dict(ok=False, defects=['报回里没有 proposal 对象'])
    did = False
    if proposal.get('template'):
        did = True
        defects += templates.check(proposal['template'], proposal.get('reply', proposal))['defects']
    if isinstance(proposal.get('plan'), dict):
        did = True
        try:
            plans.validate(proposal['plan'])
            defects += [c['why'] for c in resources.conflicts(proposal['plan'])['conflicts'] if not c['auto']]
            defects += deps.evaluate(proposal['plan'])['problems']
        except plans.PlanError as e:
            defects.append(str(e))
    if not did:
        defects.append('提案里没有 template 或 plan，规划工具无可核算的内容')
    return dict(ok=not defects, defects=defects)


TOOLS = dict(
    validate=lambda plan: dict(ok=True, turn=plans.validate(plan)['turn']),
    table=plans.table, carry=plans.carry_over, records=lambda **kw: dict(records=plans.to_records(**kw)),
    deps=deps.evaluate,
    summary=lambda plan: dict(accounts=resources.summary(plan)),
    reserve=lambda **kw: dict(plan=resources.reserve(**kw)), pay=resources.pay,
    release=lambda **kw: dict(plan=resources.release(**kw)),
    transfer=lambda **kw: dict(plan=resources.transfer(**kw)), arrive=resources.arrive,
    claim=lambda **kw: dict(plan=resources.claim(**kw)), unclaim=lambda **kw: dict(plan=resources.unclaim(**kw)),
    conflicts=resources.conflicts,
    index=index.build, impact=index.impact, downstream=index.downstream,
    candidates=order.candidates, sequence=order.sequence,
    decide=lambda request: authority.decide(request), shortfall=authority.shortfall, may_auto=authority.may_auto,
    request=lambda plan, request, aliases=None: reqs.submit(plan, request, aliases=aliases),
    rule=lambda plan, id, ruling: reqs.rule(plan, id, ruling),
    duplicate=reqs.duplicate, fingerprint=lambda request, aliases=None: dict(fingerprint=reqs.fingerprint(request, aliases)),
    template=lambda template, reply: templates.check(template, reply),
    check=check,
)


def run(name, payload):
    if name not in TOOLS:
        raise plans.PlanError('未知工具 %s。可用：%s' % (name, '、'.join(sorted(TOOLS))))
    if not isinstance(payload, dict):
        raise plans.PlanError('输入须为 JSON 对象')
    try:
        return TOOLS[name](**payload)
    except TypeError as e:
        if 'argument' in str(e):
            raise plans.PlanError('参数不符：' + str(e))
        raise


def main(argv):
    out = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', newline='\n')
    try:
        if argv[:1] == ['list']:
            result = dict(tools=sorted(TOOLS))
        else:
            if len(argv) != 2:
                raise plans.PlanError('用法：cli.py 工具名 输入.json|-')
            raw = sys.stdin.buffer.read().decode('utf-8-sig') if argv[1] == '-' else io.open(argv[1], encoding='utf-8-sig').read()
            result = run(argv[0], json.loads(raw))
        code = 0
    except (plans.PlanError, ValueError, IOError) as e:
        result, code = dict(ok=False, error=str(e)), 2
    out.write(json.dumps(result, ensure_ascii=False, indent=1, sort_keys=True) + '\n')
    out.flush()
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

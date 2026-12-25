"""模型会话层的公共部分。Python 3.6+。本层不调用模型、不执行工具、不改调度器和决策账。"""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
H = HERE.parent
SKILL = H.parents[2]  # ocs-play/scripts/tools/ocs-decision-harness


def canon(x):
    """与决策账相同的规范化写法，指纹可以互相比对。"""
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def digest(x):
    return hashlib.sha256(canon(x).encode('utf8')).hexdigest()[:16]


def need(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(Path(str(path)).read_text('utf-8-sig'))


def write(path, data):
    Path(str(path)).write_text(json.dumps(data, ensure_ascii=False, indent=1) + '\n', 'utf8')


def roles(path=None):
    r = read(path or HERE / 'roles.json')
    need(r.get('rank') and r.get('levels'), '职责表须有 rank 和 levels')
    for name, lv in r['levels'].items():
        for k in ('profile', 'skill', 'template', 'decides', 'must_not', 'outputs', 'tool_effects'):
            need(k in lv, '职责表 {} 缺 {}'.format(name, k))
    return r


def policy(path=None):
    p = read(path or HERE / 'policy.json')
    need(all(k in p for k in ('limits', 'exhaust', 'retry', 'catalog')) and 'default' in p['limits'],
         '策略须有 limits.default、exhaust、retry、catalog')
    return p


def limits(pol, level):
    out = dict(pol['limits']['default'])
    out.update(pol['limits'].get(level, {}))
    return out

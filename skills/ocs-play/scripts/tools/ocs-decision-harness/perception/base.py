"""公共部分：路径、错误、数据包装载和证据分类。只读，不写任何存档。"""
from pathlib import Path
import hashlib
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PACKS = HERE / 'packs'
VASSAL = ROOT / 'vassal'
if str(VASSAL) not in sys.path:   # vassal/ 下的模块按平铺方式互相引用
    sys.path.insert(0, str(VASSAL))

# 来源和证据分类（04.16）。每个结果字段必须归入其中一类。
BASIS = {
    'observed': '原始事实：直接从存档读出的算子、位置和原生状态',
    'module_data': '模组数据：数据包里的印刷数值、地形、图表，带来源和版本',
    'derived': '规则推导：由原始事实和模组数据按列明的规则条号算出',
    'inferred': '推断：启发式估算或模型判断，不是事实也不是规则结论',
    'unknown': '未知：缺数据或不可见，不得按零或按默认值使用',
}
ORDER = ['observed', 'module_data', 'derived', 'inferred', 'unknown']
FILES = ('rules', 'counters', 'terrain', 'hexes', 'weather', 'transport', 'calendar', 'gaps')


class PerceptionError(Exception):
    """可预期的失败。code 供调用方分支：bad_request、no_pack、adapter、not_covered、unreadable。"""

    def __init__(self, code, message, **detail):
        Exception.__init__(self, message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_dict(self):
        return dict(ok=False, error=dict(code=self.code, message=self.message, detail=self.detail))


def need(ok, code, message, **detail):
    if not ok:
        raise PerceptionError(code, message, **detail)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def weakest(*kinds):
    """多个来源合成一个值时，取最弱的一类。"""
    return max(kinds, key=ORDER.index)


def module_info(path):
    """VMOD 或 VSAV 里的 moduledata：模组名和版本。读不到返回 None。"""
    try:
        with zipfile.ZipFile(str(path)) as z:
            if 'moduledata' not in z.namelist():
                return None
            meta = ET.fromstring(z.read('moduledata'))
        return dict(name=meta.findtext('name'), version=meta.findtext('version'),
                    vassal=meta.findtext('VassalVersion'))
    except (zipfile.BadZipFile, ET.ParseError, OSError):
        return None


class Pack(object):
    """一个模组的数据包。所有模组相关数值都从这里取，逻辑里不写死。"""

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        need((self.folder / 'pack.json').exists(), 'no_pack', '数据包目录缺少 pack.json', folder=str(self.folder))
        self.meta = load(self.folder / 'pack.json')
        need(self.meta.get('schema') == 'ocs-perception/pack/1' and self.meta.get('id') and self.meta.get('version'),
             'no_pack', 'pack.json 须有 schema、id、version', folder=str(self.folder))
        need(set(self.meta.get('sides', {})) and all(isinstance(v, dict) for v in self.meta['sides'].values()),
             'no_pack', 'pack.json 须列出 sides')
        self.id = self.meta['id']
        self.sides = list(self.meta['sides'])
        self.data, self.files = {}, {}
        for key, name in self.meta.get('files', {}).items():
            need(key in FILES, 'no_pack', '未知数据文件类别 ' + key)
            path = self.folder / name
            if not path.exists():
                continue
            d = load(path)
            need(d.get('schema') == 'ocs-perception/%s/1' % key and d.get('version'), 'no_pack',
                 name + ' 须有匹配的 schema 和 version')
            need(key == 'gaps' or all(d.get('source', {}).get(k) for k in ('origin', 'method', 'verified')),
                 'no_pack', name + ' 须写明 source 的 origin、method、verified')
            self.data[key] = d
            self.files[key] = dict(file=name, version=d['version'], sha256=sha(path)[:16])

    def get(self, key):
        return self.data.get(key)

    def stamp(self, *keys):
        """结果里引用了哪些数据文件及其版本。"""
        out = dict(id=self.id, version=self.meta['version'])
        if keys:
            out['files'] = {k: self.files[k] for k in keys if k in self.files}
        return out

    def other(self, side):
        need(side in self.sides and len(self.sides) == 2, 'bad_request', '阵营须为 ' + ' 或 '.join(self.sides))
        return self.sides[1 - self.sides.index(side)]

    def param(self, name):
        rules = self.get('rules')
        need(rules and name in rules['params'], 'not_covered', '数据包缺规则参数 ' + name)
        return rules['params'][name]['value']

    def matches(self, info):
        m = self.meta.get('module', {})
        return bool(info) and info.get('name') == m.get('name')


def packs(folder=None):
    out = []
    for p in sorted(Path(folder or PACKS).iterdir()):
        if (p / 'pack.json').exists():
            out.append(Pack(p))
    return out


def find_pack(info, folder=None):
    """按模组名和版本找数据包。找不到返回 None，由调用方按缺项处理。"""
    found = [p for p in packs(folder) if p.matches(info)]
    exact = [p for p in found if p.meta['module'].get('version') == info.get('version')]
    return (exact or found or [None])[0]


def open_pack(value, save=None):
    """value 为数据包目录、数据包 id 或 auto。auto 按存档里的模组名和版本匹配。"""
    if value in (None, 'auto'):
        return find_pack(module_info(save)) if save else None
    if value == 'none':
        return None
    if Path(value).is_dir():
        return Pack(value)
    for p in packs():
        if p.id == value:
            return p
    raise PerceptionError('no_pack', '找不到数据包 ' + str(value))


def result(tool, data, basis, snapshot=None, pack=None, files=(), rules=(), assumptions=(), gaps=()):
    """统一的结果信封。basis 把 data 的每个顶层字段归入一类证据。"""
    missing = sorted(set(data) - set(basis))
    need(not missing and all(v in BASIS for v in basis.values()), 'bad_request',
         '结果字段缺证据分类 ' + '、'.join(missing), tool=tool)
    out = dict(schema='ocs-perception/result/1', tool=tool, ok=True)
    if snapshot:
        out['snapshot'] = dict(sha256=snapshot['source']['sha256'], phase=snapshot['clock']['phase'])
    out['pack'] = pack.stamp(*files) if pack else None
    out['result'] = data
    out['evidence'] = dict(basis={k: basis[k] for k in data}, rules=sorted(set(rules)),
                           assumptions=list(assumptions), gaps=list(gaps))
    return out


def check_result(obj):
    """校验一个结果是否带齐证据分类。返回问题列表，空表示合格。"""
    bad = []
    if obj.get('schema') != 'ocs-perception/result/1':
        return ['schema 不是 ocs-perception/result/1']
    ev = obj.get('evidence') or {}
    for k in obj.get('result', {}):
        if ev.get('basis', {}).get(k) not in BASIS:
            bad.append('字段 %s 没有证据分类' % k)
    for k in ('rules', 'assumptions', 'gaps'):
        if not isinstance(ev.get(k), list):
            bad.append('缺 evidence.' + k)
    if any(v in ('derived',) for v in ev.get('basis', {}).values()) and not ev.get('rules'):
        bad.append('有规则推导字段但没有列出规则条号')
    if any(v != 'observed' for v in ev.get('basis', {}).values()) and 'observed' not in ev.get('basis', {}).values() \
            and not obj.get('pack'):
        bad.append('非原始事实字段没有数据包出处')
    return bad


def rx(pattern):
    return re.compile(pattern)

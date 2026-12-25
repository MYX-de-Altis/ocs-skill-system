"""Local Qwen or sparse OCS embeddings and host-model review."""
import json
import math
import re
import unicodedata
from pathlib import Path
import sys
if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parents[1]))
from embedding import ocs_vectors

from ledger import canon, digest, need

# Each row is an axis of the sparse bilingual embedding. Longest phrase wins.
CONCEPTS = """
capture 占领 攻占 夺取 拿下 夺下 占据 seize take
hold 守住 坚守 防守 防御 固守 保卫 defend retain
attack 进攻 攻击 突击 强攻 发起进攻 assault
encircle 包围 合围 围歼 surround
retreat 撤退 后撤 撤出 撤离 withdraw
advance 推进 前进 挺进
move 移动 机动 转移 movement
reinforce 增援 增兵 支援 reinforcement
cut 切断 截断 阻断 interdict
open 打通 疏通 开通 reopen
block 封锁 封闭 堵塞 blockade
preserve 保全 保留 保存 留存 conserve
spend 消耗 耗尽 动用 expend
delay 暂缓 延后 推迟 延迟 postpone
immediate 立即 立刻 马上 immediately
lift 解除 撤销 取消 终止 rescind
north 北路 北翼 北侧 北部 北线 northern
south 南路 南翼 南侧 南部 南线 southern
east 东路 东翼 东侧 东部 东线 eastern
west 西路 西翼 西侧 西部 西线 western
breakthrough 突破
supply 补给 供给 物资 supplies
route 路线 路径 通路 线路
rail 铁路 铁路线 铁轨 railroad railway
road 公路 道路 highway
bridgehead 桥头堡 桥头
bridge 桥梁 大桥 桥
river 河流 河川 河
crossing 渡口 渡河 过河
airfield 机场 航空基地 空军基地 airbase
port 港口 港湾
city 城市 城镇
fuel 燃料 油料 加油
transport 运输 运送 输送
depot 仓库 补给站 补给点
reserve 预备队 预备役 预备
armor 装甲 坦克 armour tank
infantry 步兵
artillery 炮兵 火炮
air 航空兵 空军 航空 空中
barrage 炮击 轰击 轰炸 bombardment bombard
suppress 压制 火力压制 suppression
disorganize 打乱 混乱 dg
overrun 碾压
reaction 反应 反应阶段
exploit 扩张 战果扩张 exploitation
moscow 莫斯科
kharkov 哈尔科夫 哈尔科夫市 kharkiv
rostov 罗斯托夫
stalingrad 斯大林格勒
grozny 格罗兹尼
maikop 迈科普 maykop
"""
AXIS = {w: row.split()[0] for row in CONCEPTS.strip().splitlines() for w in row.split()}
GUARDS = set('capture hold attack encircle retreat advance cut moscow kharkov rostov stalingrad grozny maikop'.split())
GUARDS.update('north south east west open block preserve spend delay immediate lift'.split())
AIR_COUNT = re.compile(r'(单机|双机|[一二两三四五六七八九十]架)')
COUNTS = dict(zip('一二三四五六七八九十',range(1,11)))
COUNTS.update({'单':1,'双':2,'两':2})
TOKEN = re.compile(r'[a-z]*\d+(?:[.:-]\d+)*[a-z]*|[a-z]+|'
                   + '|'.join(sorted((k for k in AXIS if ord(k[0]) > 127), key=len, reverse=True))
                   + r'|[\u3400-\u9fff]')
NEGATIVE = re.compile(r'不|勿|别|禁止|避免|取消|放弃|不得|无需|停止|\b(?:not|no|never|avoid|cancel|stop|without)\b')


def embed(text):
    """Unit length sparse concept vector plus residual character bigrams and words."""
    text = unicodedata.normalize('NFKC', text).lower()
    v, anchors, previous = {}, [], ''
    for word in TOKEN.findall(text):
        if word in AXIS:
            v['c:' + AXIS[word]] = 1.
        elif re.search(r'\d', word):
            anchors.append(word)
            v['#' + word] = 1.
        elif word[0] >= '\u3400':
            if previous:
                v['g:' + previous + word] = .65
            previous = word
            continue
        elif word not in ('the', 'a', 'of', 'to', 'and', 'at', 'in', 'on'):
            v['w:' + word] = .65
        previous = ''
    norm = math.sqrt(sum(x*x for x in v.values()))
    return {k: x/norm for k, x in v.items()}, anchors, bool(NEGATIVE.search(text))


def signature(text):
    """Exact bilingual synonym match only when all content tokens are recognized."""
    words=TOKEN.findall(unicodedata.normalize('NFKC',text).lower())
    parts=[AXIS.get(w,w) for w in words if w not in ('the','a','of','at','in','on')]
    if len(parts)>=2 and all(p in AXIS or re.search(r'\d',p) for p in parts):
        # A single coordinate may precede or follow a translated noun.
        # Coordinates and quantities are already checked independently in scope.
        ids=[p for p in parts if re.search(r'\d',p)]
        if len(ids)==1 and len(parts)>1:
            return [p for p in parts if p!=ids[0]]
        return parts


def options(cfg):
    c = cfg.get('semantic_cache', {})
    need(isinstance(c, dict) and isinstance(c.get('enabled', True), bool)
         and isinstance(c.get('subjects', {}), dict), 'Invalid semantic_cache configuration')
    threshold = c.get('threshold', .82)
    need(c.get('backend','auto') in ('auto','concept','qwen'), 'Unknown semantic_cache.backend')
    need(type(threshold) in (int, float) and 0 < threshold <= 1, 'Invalid semantic_cache.threshold')
    vectors = c.get('embeddings', {})
    need(isinstance(vectors, dict), 'semantic_cache.embeddings must map text to vectors')
    if vectors:
        need(isinstance(c.get('space'), str) and c['space'].strip(), 'Name the embedding space and version')
        size = None
        for values in vectors.values():
            need(isinstance(values, list) and 0 < len(values) <= 4096 and len(values) == (size or len(values))
                 and all(type(x) in (int, float) and abs(x) < 1e20 for x in values)
                 and sum(x*x for x in values) > 0, 'Invalid or inconsistent embedding')
            size = len(values)
    return c


def describe(s, ins):
    c = s.get('semantic_cache', {})
    level, focus = ins['level'], ins['focus']
    if (not c.get('enabled', True) or level not in ('L4','ORG','L3','L2','L1','L0')
            or focus == 'pending' or level == 'L3' and (s.get('l3_round') or s['links'].get('plan'))):
        return
    item = s['items'].get(focus, {})
    q = ins['question']
    # Plans can supply a per-turn objective via facts, or a stable per-level subject.
    subjects = c.get('subjects', {})
    text = (item.get('objective') or item.get('goal') or s['facts'].get('objective:' + focus)
            or subjects.get(focus) or subjects.get(level))
    if not isinstance(text, str) or not text.strip() or len(text) > 512:
        return
    v, anchors, negative = embed(text)
    anchors.extend(sorted('air:'+str(COUNTS[m[0]]) for m in AIR_COUNT.findall(text)))
    guards = sorted(x for x in GUARDS if 'c:' + x in v)
    dense = c.get('embeddings', {}).get(text)
    name = c.get('space')
    if not dense and c.get('backend') != 'concept':
        encoded = ocs_vectors.encode([text],required=c.get('backend')=='qwen')
        if encoded:
            dense,name = encoded[0],ocs_vectors.SPACE
    space = 'ocs-concept-v1'
    if dense:
        norm = math.sqrt(sum(x*x for x in dense))
        v = {str(i): x/norm for i, x in enumerate(dense)}
        space = ['dense', name, len(dense)]
    elif len(v) < 2 or not any(k.startswith('c:') for k in v):
        return
    scope = [s.get(k) for k in ('game','side','branch','module','scenario','permission','delegated')]
    scope.extend([level, q['ident']['item'], anchors, negative, guards, c.get('rules_version')])
    # Keep only hashes of potentially large or private state in the retrieval index.
    state = dict(clock=ins['clock'], snapshot=ins['snapshot'], facts=s['facts'], watched=q['facts'],
                 evidence=q['evidence'], directions=s['directions'], parent=item.get('parent'),
                 constraints={k: val for k, val in item.items() if k not in
                              ('objective','id','lineage','status','priority','candidate','question')},
                 plans={k: p.get('version') for k, p in s['plans'].items()},
                 rulings=ins.get('rulings'), escalations=ins.get('escalations'))
    return dict(scope=digest([space, scope]), text=text, vector=v, focus=focus, space=space,
                signature=signature(text),
                state={k: digest(val) for k, val in state.items()}, step=ins['id'])


def remember(s, ins, result):
    plan = result.get('proposal')
    if (isinstance(plan, dict) and plan.get('objective') and len(canon(plan)) <= 1600
            and not set(plan).intersection(('batch','tasks','check','children','approval','commands'))):
        meta = describe(s, ins)
        if meta:
            result['semantic'] = meta


def offer(sch, ins):
    if ins['kind'] != 'MODEL':
        return
    now = describe(sch.s, ins)
    if not now:
        return
    best = None
    qwen = isinstance(now['space'],list) and now['space'][1]==ocs_vectors.SPACE
    cfg = sch.s.get('semantic_cache', {})
    threshold = cfg.get('threshold', .77 if qwen else .82)
    rows = sch.ledger.db.execute("""select key,result from question where status='decided'
        and level=? order by rowid desc limit 256""", (ins['level'],))
    for key, raw in rows:
        result = json.loads(raw)
        meta = result.get('semantic') if isinstance(result, dict) else None
        if not meta or meta['scope'] != now['scope']:
            continue
        if result.get('batch') is not None and sch.s['items'].get(meta['focus'], {}).get('cleared') is False:
            continue
        score = min(1., sum(x * meta['vector'].get(k, 0.) for k, x in now['vector'].items()))
        equivalent = bool(qwen and 'threshold' not in cfg and now['signature'] and
                          now['signature']==meta.get('signature'))
        if not equivalent and score + 1e-10 < threshold:
            continue
        changes = sorted(k for k, val in now['state'].items() if meta['state'].get(k) != val)
        rank = (not changes, equivalent, round(score, 6))
        if best is None or rank > best[0]:
            best = rank, key, meta, result, changes
    if not best:
        return
    rank, key, meta, result, changes = best
    choices = ['revise','reject']
    if not changes and ins['level'] != 'L0':
        choices.insert(0, 'reuse')
    ins['cache_review'] = dict(token=digest([now, key, result]), source=meta['step'], key=key,
        space=now['space'],
        score=rank[2], matched_by='concepts' if rank[1] else 'cosine',
        previous=meta['text'], current=now['text'], from_focus=meta['focus'],
        proposal=result['proposal'], changed=changes, allowed=choices,
        checked_by=result.get('checked_by', 'structure only'),
        instruction='核对目标、前提、盘面、规则、资产和时限。提交 cache_review 的 token、verdict 和 reason。'
                    'reuse 只沿用方案，revise 给 patch，reject 给新方案。子任务、执行参数和依据须重新提供。')


def stats(db):
    """Count explicit host votes, independently of downstream approval."""
    counts = dict(offered=0, reuse=0, revise=0, reject=0)
    rows = db.execute("select kind,body from journal where kind in ('instruction','report') "
                      "and body like '%\"cache_review\"%'")
    for kind, body in rows:
        vote = json.loads(body).get('cache_review')
        if isinstance(vote, dict):
            name = 'offered' if kind == 'instruction' else vote.get('verdict')
            if name in counts:
                counts[name] += 1
    return counts


def prepare(sch, ins, reply):
    """Resolve the host's explicit verdict. Never import prior batches, checks or authority."""
    offer = ins.get('cache_review')
    vote = reply.get('cache_review')
    if not offer or 'wait' in reply or 'escalate' in reply:
        need('cache_review' not in reply, 'No cache review for this response')
        return reply
    need(isinstance(vote, dict) and vote.get('token') == offer['token'], 'Missing or stale cache_review')
    verdict = vote.get('verdict')
    need(verdict in offer['allowed'] and isinstance(vote.get('reason'), str) and vote['reason'].strip(),
         'Invalid cache verdict or missing reason')
    need(set(vote) == {'token','verdict','reason'} | ({'patch'} if verdict == 'revise' else set()),
         'Unexpected cache_review fields')
    if verdict == 'reject':
        need(reply.get('proposal') is not None, 'Supply a fresh proposal')
        return reply
    row = sch.ledger.question(offer['key'])
    need(row and row['status'] == 'decided' and
         digest([describe(sch.s, ins), offer['key'], row['result']]) == vote['token'],
         'Cache source or state changed. Reject and supply a fresh proposal.')
    plan = dict(offer['proposal'])
    if verdict == 'revise':
        patch = vote.get('patch')
        need(isinstance(patch, dict) and patch and dict(plan, **patch) != plan, 'Need a changed proposal')
        plan.update(patch)
    need('proposal' not in reply or reply['proposal'] == plan, 'Conflicting cache proposal')
    out = dict(reply, proposal=plan)
    if ins['level'] != 'L0':
        need('candidate' not in out or out['candidate'] == plan, 'Conflicting candidate')
        out['candidate'] = plan
    return out

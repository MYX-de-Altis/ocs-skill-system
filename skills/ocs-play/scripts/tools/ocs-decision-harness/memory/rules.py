"""Local OCS rule sources, topic expansion and explicit, scoped rulings."""
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import sys
if str(Path(__file__).resolve().parents[1]) not in sys.path:
    sys.path.append(str(Path(__file__).resolve().parents[1]))
from embedding import ocs_vectors

HERE = Path(__file__).resolve().parent
DESIGN = HERE.parent/'memory-design'
SHARE = Path(os.environ.get('OCS_RULES_ROOT', HERE.parents[3]))
INDEX = Path(os.environ.get('OCS_RULE_INDEX', HERE/'local'/'rules.json.gz'))
if 'OCS_RULE_INDEX' not in os.environ and not INDEX.is_file():
    # Only the two bundled workspace layouts may borrow the main project's index.
    for root in HERE.parents:
        if root.name in ('.agents','ocs-skill-system'):
            shared=root.parent/'ocs-decision-harness/memory/local/rules.json.gz'
            if shared.is_file():
                INDEX=shared
            break


def check(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def table(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def join_unique(values):
    return list(dict.fromkeys(values))


def builtin_sources(root=SHARE):
    gb = root/'GB2'
    return {'ocs': root/'OCS-v4.3-rules.pdf', 'zh': gb/'OCS4.3.pdf',
            'cb': gb/'Case-Blue-Rules-v2.04-12-2015.pdf', 'gb': gb/'GBII.pdf',
            'gbzh': next(gb.glob('Guderian*V1.0*.pdf'), gb/'missing.pdf'),
            'charts': gb/'OCSv4.3图表汉化 新.pdf'}


# Column wraps can leave a cross reference at the beginning of a line.
HEADER = re.compile(r'^(?:[√•]\s*)?([1-9]\d?\.\d{1,2}[a-z]?)\s+(.+)')
REF = re.compile(r'(?<![\w.])(?:[1-9]|1\d|2[01])\.\d{1,2}[a-z]?(?!\w)')


def extract(doc, path):
    raw = subprocess.check_output(['pdftotext', '-raw', '-enc', 'UTF-8', str(path), '-'])
    pages = raw.decode('utf8').replace('\r', '').split('\f')
    if not pages[-1].strip():
        pages.pop()
    check(any(x.strip() for x in pages), '无可提取文本 '+str(path))
    sections, current = {}, None
    for page, body in enumerate(pages, 1):
        if doc == 'ocs' and not 2 <= page <= 44:
            continue
        if doc == 'zh' and not 2 <= page <= 48:
            continue
        if doc=='ocs' and page==3:
            # -raw reads the middle/right columns before the left column.
            start=body.find('2.2 Outline')
            if start>0:
                body=body[start:]+'\n'+body[:start]
        for line in body.splitlines():
            line = line.strip()
            if not line or re.match(r'^(Page \d+\b|©|OCS Series Rules v4.3|Multi-Man Publishing)',line):
                continue
            m = HEADER.match(line)
            if m and doc == 'ocs' and (page == 2 and m[1]=='6.2' or
                                      page == 8 and m[1]=='14.2a' or m[1] in sections):
                m = None
            if m and m[1] in sections:
                m=None
            if m:
                current = sections.setdefault(m[1], {'page':page,'text':''})
            if current is not None:
                current['text'] += (' ' if current['text'] else '') + line
    return dict(file=path.name,path=str(path.resolve()),sha256=sha(path),
                empty_pages=[i for i,t in enumerate(pages,1) if not t.strip()],
                pages=[' '.join(t.split()) for t in pages],sections=sections)


def build(path=INDEX, sources=None):
    path = Path(path)
    docs = {k:extract(k,p) for k,p in (sources or builtin_sources()).items() if p.is_file()}
    check('ocs' in docs and '9.2' in docs['ocs']['sections'], '缺 OCS 4.3 英文通规或条文提取失败')
    path.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.NamedTemporaryFile(dir=str(path.parent),delete=False) as f:
        f.write(gzip.compress(json.dumps(docs,ensure_ascii=False).encode('utf8')))
    os.replace(f.name,str(path))
    return {k:dict(file=d['file'],sha256=d['sha256'],pages=len(d['pages']),
                   empty_pages=d['empty_pages'],anchors=len(d['sections'])) for k,d in docs.items()}


def load(path=INDEX):
    with gzip.open(str(path),'rt',encoding='utf8') as f:
        return json.load(f)


def stale(docs):
    return [key for key,d in docs.items() if not Path(d['path']).is_file() or sha(d['path'])!=d['sha256']]


# These are locators, not a second rules engine.
TOPICS = {
 'sequence':'2.2 2.3','calendar':'2.1 2.3','initiative':'2.3','weather':'17.0 17.0a',
 'refit':'15.1 18.2b','drop_plan':'14.10b 14.10c','reinforcement':'13.6 13.6a 13.6b 13.6c',
 'rebuild':'13.5 13.5a 13.9','formation':'13.7 12.6f','breakout':'12.8e',
 'movement':'6.0 6.1a 6.1f 6.2 4.5 5.4 12.5a','zoc':'4.5 4.5a 4.5b','stack':'4.8 4.8a',
 'terrain':'6.2 6.2a 6.2b 6.2c','mode':'5.4 5.7 5.9 5.10','fuel':'12.5 12.5a 12.5c 12.5d',
 'overrun':'8.0 8.1 8.1a 8.1b 8.1c 8.1e 8.1f 9.2 9.8 12.4',
 'combat':'9.0 9.1 9.2 9.5 9.8 9.10 9.13','combat_order':'9.0 9.2 9.5 9.8',
 'combat_supply':'9.5 9.5a 12.3 12.3a 12.3b 12.4 12.10a',
 'internals':'12.10 12.10a 12.10b 12.10c 12.10d','supply':'12.0 12.3 12.4 12.5 12.6',
 'trace':'12.6 12.6a 12.6b 12.6c 12.6e 12.6f 12.7','recovery':'12.10e 12.10f',
 'attrition':'12.8 12.8a 12.8b 12.8c','reaction':'7.0 7.0a 5.7b 14.9d',
 'reserve':'5.7 5.7b 5.7c 5.7d 5.7g','exploitation':'11.0 11.0a 11.0b 5.9 9.13b',
 'barrage':'10.0 10.0b 10.0c 10.0e','artillery':'10.1 10.1b 13.4',
 'air':'14.2f 14.3 14.5 14.4 14.7','hip_shoot':'14.7d 14.2f 10.0b',
 'trainbusting':'14.8 14.8a 14.8b 14.8c','interception':'14.5 14.3','flak':'14.4 14.4a',
 'air_transport':'14.9 14.9d 14.9e 14.9f','air_drop':'14.10 14.10a 14.10b 14.10c 14.10d',
 'transfer_base':'14.11','naval':'18.1 18.3 18.3a 18.4 18.5 18.6','shipping':'19.0f',
 'rail':'13.3 13.3a 13.3b 13.3c 13.3e 13.3g','transport':'12.2 13.2 13.2a',
 'engineer':'13.8 15.3 16.0 19.0d','hedgehog':'16.0 16.0d 16.0e',
 'retreat':'9.12 9.12d 9.12e 5.10','capture':'9.14 9.14b 9.14c 9.14d 9.14f 9.14h',
 'surprise':'9.6 9.8','crt':'9.2 9.3 9.4 9.6 9.8 9.9','loss':'9.10 9.11 9.11c',
 'advance':'9.2 9.13 9.14','cleanup':'2.3 5.9 5.10 12.5d 14.8',
 'breakdown':'20.0 20.0a 20.0d','dg':'5.10 5.10b','extender':'12.7 12.7a 9.14d'}
ALIASES = dict(x.split(':') for x in (
 '突袭:overrun 守方补给:combat_supply 防御补给:combat_supply 战斗补给:combat_supply 部队储备:internals '
 '补给:supply 追溯:trace 移动:movement 地形:terrain 战斗:combat 退却:retreat 缴获:capture 射击:barrage '
 '炮击:artillery 防空:flak 拦截:interception 空袭:air 空军:air 空运:air_transport 空降:air_drop '
 '整备:refit 增援:reinforcement 反应:reaction 预备:reserve 进击:exploitation 燃油:fuel 铁路:rail '
 '工事:hedgehog 突围:breakout 清理:cleanup 奇袭:surprise 运输破坏:trainbusting 天气:weather '
 'move:movement transfer:transport spend:supply receive:reinforcement phase:sequence '
 'defender_supply:combat_supply attacker_supply:combat_supply hipshoot:hip_shoot').split())
EXTERNAL = {'victory','scenario_events','scenario','game_exceptions'}
PLACEHOLDERS = {'action_specific','step_specific','historical_ruleset'}
GAME_TOPICS = {
    'cb': {'terrain':'1.1','weather':'1.3 2.3','supply':'1.5 1.6','trace':'1.6 1.10',
           'rail':'1.12','reinforcement':'1.8 1.13 1.14','rebuild':'1.13','hip_shoot':'2.1 3.4',
           'air':'2.1 3.4','movement':'4.0 4.1','retreat':'4.2','hedgehog':'4.3','victory':'5.0'},
    'gb': {'terrain':'1.1','weather':'1.3 2.9','supply':'1.4','trace':'1.4 1.9',
           'rail':'1.5','breakout':'1.8','reinforcement':'1.6 2.11 3.15','rebuild':'1.6',
           'hip_shoot':'2.1 3.1','air':'2.1 3.1 3.3','retreat':'3.2','artillery':'1.7 3.6',
           'movement':'2.2','victory':'4.0 4.1 4.2'}}


def normalize(t):
    t = t.strip().lower().lstrip('§').strip().replace(' ','_')
    return ALIASES.get(t,t)


def snippet(doc, entry, num, length):
    t = entry['text']
    return dict(id=doc+':'+num,page=entry['page'],excerpt=t[:length],truncated=len(t)>length,
                see=join_unique(x for x in REF.findall(t) if x!=num)[:16])


# Search vocabulary only. These terms do not enable rules or change precedence.
LEXICON = {
    'fuel':'燃油 燃料', 'flak':'防空 高射炮', 'combat supply':'战斗补给 作战补给',
    'reserve mode':'预备模式 预备队', 'overrun':'突袭 碾压', 'hip shoots':'低空扫射 临时近距轰炸',
    'trainbusting':'运输破坏 破坏敌方铁路', 'retreat':'撤退 退却 后退',
    'advance':'前进 推进', 'disorganized':'混乱 DG', 'dg':'混乱', 'effect':'影响 效果',
    'rail artillery':'铁路炮 列车炮', 'railroads':'铁路 铁道', 'air transport':'空运 空中运输',
    'cargo':'货物 载荷', 'stalin':'斯大林', 'soviet':'苏联 苏军', 'defense lines':'防线',
    'hedgehog':'工事', 'barrage':'炮击 射击', 'surprise':'奇袭', 'attrition':'损耗',
    'interception':'拦截', 'reinforcements':'增援', 'breakout':'突围', 'supply':'补给',
    'weather':'天气', 'artillery':'炮兵', 'air drop':'空投', 'victory':'胜利',
    'exploitation':'进击', 'reaction':'反应', 'replacements':'补充', 'movement':'移动',
}


def boost(query, section):
    q=query.lower().replace(' ','')
    text=''.join(section.lower().split())
    head=REF.sub('',text,1)[:32]
    points=0.
    for term,translations in LEXICON.items():
        words=[term.replace(' ', '')]+translations.lower().split()
        if any(w in q for w in words):
            if any(w in head for w in words):
                points+=.15
            elif any(w in text[:160] for w in words):
                points+=.032
    # Literal adjacent characters are useful for place names and game-specific concepts.
    pairs=set(re.findall(r'(?=([\u3400-\u9fff]{2}))',q))
    points+=min(.15,.036*sum(p in head for p in pairs))
    return min(.50,points)


def semantic_search(docs, query, source=None, limit=8, length=420, required=False, hybrid=True):
    """Rank indexed sections as reading suggestions only. Never change resolve()."""
    check(not source or source in docs,'未索引该来源')
    check(limit>0 and length>0 and query.strip(),'查询参数无效')
    entries=[]
    for key,doc in docs.items():
        if source and key!=source:
            continue
        mapping=TOPICS if key in ('ocs','zh') else GAME_TOPICS.get(key,{})
        labels={}
        for topic,refs in mapping.items():
            for ref in refs.split():
                labels.setdefault(ref,[]).append(topic.replace('_',' '))
        for num,sec in doc['sections'].items():
            body=' '.join(sec['text'].split())
            if body:
                entries.append(((key,num),(' '.join(labels.get(num,[]))+' '+body[:160]).strip()))
    ranked=ocs_vectors.rank(query,entries,len(entries),required)
    if ranked is None:
        return None
    hits=[]
    for (key,num),score in ranked:
        sec=docs[key]['sections'][num]
        extra=boost(query,sec['text']) if hybrid else 0.
        hits.append((score+extra,key,num,score))
    hits.sort(key=lambda h:-h[0])
    return [dict(snippet(key,docs[key]['sections'][num],num,length),cosine=score,
                 rank_score=round(rank,6),via='qwen3+terms' if hybrid else 'qwen3',advisory=True)
            for rank,key,num,score in hits[:limit]]


def search(docs, query, source=None, limit=8, length=420, semantic='auto'):
    check(not source or source in docs,'未索引该来源')
    check(limit>0 and length>0 and query.strip(),'查询参数无效')
    q = normalize(query)
    if semantic in ('only','hybrid'):
        return semantic_search(docs,query,source,limit,length,True,semantic=='hybrid')
    if q in TOPICS and source in (None,'ocs'):
        return [snippet('ocs',docs['ocs']['sections'][ref],ref,length)
                for ref in TOPICS[q].split() if ref in docs['ocs']['sections']][:limit]
    results = []
    for key, doc in docs.items():
        if source and key!=source:
            continue
        if REF.fullmatch(q):
            if q in doc['sections']:
                results.append(snippet(key,doc['sections'][q],q,length))
            continue
        for n, txt in enumerate(doc['pages'],1):
            start = txt.lower().find(query.lower())
            if start>=0:
                a=max(0,start-length//4)
                results.append(dict(id=key+':page'+str(n),page=n,excerpt=txt[a:a+length],
                                    truncated=a>0 or len(txt)>a+length))
    if semantic=='auto' and not REF.fullmatch(q) and len(results)<limit:
        extra=semantic_search(docs,query,source,limit-len(results),length)
        if extra:
            results.extend(extra)
    return results[:limit]


def resolve(docs, topics, config, cards=(), phase=None, tags=(), depth=0):
    """Only explicit, applicable replacements may displace a base rule."""
    needed = join_unique(normalize(t) for t in topics if t and t not in PLACEHOLDERS)
    needed = join_unique(needed + [normalize(t) for t in tags if normalize(t) in TOPICS])
    gaps = list(config.get('missing', []))
    if config.get('coverage')!='complete':
        gaps.append('规则组合尚未核全')
    if config.get('series')!='OCS 4.3':
        gaps.append('当前索引仅映射 OCS 4.3')
    sources = {'ocs'} | set(config.get('game_specific',[]))
    for key in sorted(sources):
        if key not in docs:
            gaps.append('缺少原件 '+key)
    opts = set(config.get('enabled_options',[]))
    ids, selected, disabled = [], [], []
    for key in sorted(sources):
        for topic in needed:
            ids.extend(key+':'+n for n in GAME_TOPICS.get(key,{}).get(topic,'').split())
    for opt in sorted(opts):
        if REF.fullmatch(opt):
            ids.append('ocs:'+opt)
        elif not any(c.get('option')==opt for c in cards):
            gaps.append('选规缺少索引 '+opt)
    for field,key in [('scenario_overrides','scenario'),('rulings','ruling')]:
        for n in config.get(field,[]):
            if not any(c.get(key)==n for c in cards):
                gaps.append('未找到已启用的剧本条款或裁定 '+n)
    for c in cards:
        origin=c.get('source_id') or 'ocs'
        if origin not in sources and origin not in ('player','scenario'):
            continue
        if origin=='player' and not c.get('ruling') or origin=='scenario' and not c.get('scenario'):
            gaps.append('缺少裁定或剧本标识 '+c['rule_id'])
            continue
        if c.get('option') and c['option'] not in opts:
            continue
        if c.get('ruling') and c['ruling'] not in config.get('rulings',[]):
            continue
        if c.get('scenario') and c['scenario'] not in config.get('scenario_overrides',[]):
            continue
        if c.get('phases') and str(phase) not in c['phases'].split('|'):
            continue
        if c.get('requires') and not set(c['requires'].split('|')) <= set(tags):
            continue
        selected.append(c)
    active = []
    for topic in needed:
        if topic in TOPICS:
            ids.extend('ocs:'+n for n in TOPICS[topic].split())
        elif ':' in topic and topic.split(':')[0] in sources and REF.fullmatch(topic.split(':',1)[1]):
            ids.append(topic)
        elif REF.fullmatch(topic):
            ids.append('ocs:'+topic)
        elif not any(c['topic']==topic for c in selected):
            gaps.append('需查剧本或专规 '+topic if topic in EXTERNAL else '无规则映射 '+topic)
    # Expand named cards and explicit references to a fixed point.
    required = set()
    while True:
        new = [c for c in selected if c not in active and
               (c['topic'] in needed or c['rule_id'] in required or
                c.get('replaces') in ids or c.get('replaces') in [x['rule_id'] for x in active])]
        if not new:
            break
        for c in new:
            active.append(c)
            if c.get('source_id') in docs and REF.fullmatch(c.get('section','')):
                ids.append(c['source_id']+':'+c['section'])
            for ref in filter(None,c.get('also_check','').split('|')):
                if ref in TOPICS:
                    ids.extend('ocs:'+n for n in TOPICS[ref].split())
                elif REF.fullmatch(ref):
                    ids.append('ocs:'+ref)
                elif ref in EXTERNAL:
                    if not any(x['topic']==ref for x in selected):
                        gaps.append('需核适用例外 '+ref)
                    else:
                        needed.append(ref)
                else:
                    required.add(ref)
    for missing in sorted(required-{c['rule_id'] for c in active}):
        gaps.append('缺少关联卡 '+missing)
    winners = {}
    for c in active:
        target = c.get('replaces')
        if (c.get('source_id') or 'ocs')!='ocs' and (not c.get('basis') or c.get('verified')!='yes'):
            gaps.append('专规或裁定待核 '+c['rule_id'])
        if not target:
            continue
        if target not in ids and target not in {x['rule_id'] for x in active}:
            gaps.append('覆盖目标未定位 '+target)
            continue
        if not c.get('basis') or c.get('verified')!='yes':
            gaps.append('覆盖缺少核验依据 '+c['rule_id'])
            continue
        winners.setdefault(target,[]).append(c)
    for target, choices in winners.items():
        if len(choices)!=1:
            gaps.append('覆盖冲突 '+target)
            continue
        trail, k = set(),target
        while k in winners:
            if k in trail:
                gaps.append('循环覆盖 '+target)
                break
            trail.add(k)
            k=winners[k][0]['rule_id']
        else:
            disabled.append(dict(id=target,by=choices[0]['rule_id'],basis=choices[0]['basis']))
    shadow = {x['id'] for x in disabled}
    entries, seen = [], set()
    for level in range(depth+1):
        upcoming=[]
        for key in join_unique(ids):
            if key in seen or key in shadow:
                continue
            seen.add(key)
            doc, n=key.split(':',1)
            if doc=='ocs' and n.startswith('21.') and not any(n==opt or re.fullmatch(re.escape(opt)+'[a-z]',n) for opt in opts):
                if level==0:
                    gaps.append('选规未启用 '+n)
                continue
            part = docs.get(doc,{}).get('sections',{}).get(n)
            if not part:
                gaps.append('未定位条款 '+key)
                continue
            e=snippet(doc,part,n,260)
            entries.append(e)
            if doc=='ocs':
                upcoming.extend(doc+':'+x for x in e['see'] if x in docs[doc]['sections'])
        ids=upcoming
    return dict(topics=join_unique(needed),cards=[c for c in active if c['rule_id'] not in shadow],
                sections=entries,overrides=disabled,gaps=join_unique(gaps),
                sources={k:dict(file=d['file'],sha256=d['sha256']) for k,d in docs.items() if k in sources})

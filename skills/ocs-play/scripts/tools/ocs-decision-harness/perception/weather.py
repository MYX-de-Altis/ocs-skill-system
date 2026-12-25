"""04.04 天气状态表：从记录板读当前天气和日期，按天气表给出某个日期的分布。"""
from . import base
from .base import need


def _inside(box, x, y):
    return box[0] <= x < box[2] and box[1] <= y < box[3]


def _nearest(points, x, y, limit):
    best = min(points, key=lambda p: (p['at'][0] - x) ** 2 + (p['at'][1] - y) ** 2)
    d = ((best['at'][0] - x) ** 2 + (best['at'][1] - y) ** 2) ** .5
    return (best, d) if d <= limit else (None, d)


def read(snap, pack):
    """当前地面状态、飞行状态和日期。读不出的项为 None 并列入 unknown，不给默认值。"""
    w = pack.get('weather') if pack else None
    need(w, 'not_covered', '数据包没有天气资料')
    t = w['track']
    out = dict(ground={}, flight={}, date=dict(month=None, day=None), unknown=[], unverified=[])
    for p in snap['pieces']:
        if p['map'] != t['map'] or p['name'] is None:
            continue
        if p['name'] in t['ground_markers']:
            region = t['ground_markers'][p['name']]
            hit = [b for b in t['ground_boxes'] if _inside(b['box'], p['x'], p['y'])]
            if len(hit) == 1:
                state = hit[0]['state']
                out['ground'][region] = dict(state=state, label=w['states'][state]['label'],
                                             column=w['states'][state]['column'], verified=hit[0]['verified'])
                if not hit[0]['verified']:
                    out['unverified'].append('ground:' + region)
        elif p['name'] in t['flight_markers']:
            region = t['flight_markers'][p['name']]
            value = t['flight_layer']['values'].get(str(p['layers'].get(t['flight_layer']['label'])))
            if value:
                out['flight'][region] = dict(state=value, text=w['flight'][value])
        elif p['name'] == t['month_marker']:
            best, _ = _nearest(t['month_points'], p['x'], p['y'], t['max_point_distance'])
            if best:
                out['date']['month'] = best['month']
                if not best['verified']:
                    out['unverified'].append('month')
        elif p['name'] == t['turn_marker']:
            best, _ = _nearest(t['turn_points'], p['x'], p['y'], t['max_point_distance'])
            if best:
                out['date']['day'] = best['day']
                if not best['verified']:
                    out['unverified'].append('day')
    for region in w['regions']:
        if region not in out['ground']:
            out['unknown'].append('ground:' + region)
        if region not in out['flight']:
            out['unknown'].append('flight:' + region)
    out['unknown'] += [k for k in ('month', 'day') if out['date'][k] is None]
    return out


def forecast(pack, month, day):
    """某个日期掷天气骰的结果分布（一枚骰，各面等概率）。"""
    w = pack.get('weather') if pack else None
    need(w, 'not_covered', '数据包没有天气资料')
    need(isinstance(month, int) and isinstance(day, int) and 1 <= month <= 12, 'bad_request', '日期须为月份和日期的整数')
    rows = [r for r in w['table']['rows'] if r['month'] == month and r['days'][0] <= day <= r['days'][1]]
    need(len(rows) == 1, 'not_covered', '天气表没有覆盖该日期', month=month, day=day)
    row = rows[0]
    north, south = {}, {}
    for state, span in zip(w['table']['columns'], row['dice']):
        if span:
            n = span[1] - span[0] + 1
            north[state] = n
            s = w['south_of_north'][state]
            south[s] = south.get(s, 0) + n
    need(sum(north.values()) == 6, 'not_covered', '天气表该行骰点不完整', month=month, day=day)
    lim = row['flight_limited'][1] - row['flight_limited'][0] + 1
    return dict(month=month, days=row['days'], denominator=6, north=north, south=south,
                flight=dict(limited=lim, normal=6 - lim))


def table(snap, pack, month=None, day=None):
    """04.04 的对外结果：当前状态、其效果，以及指定或当前日期的分布。"""
    w = pack.get('weather') if pack else None
    need(w, 'not_covered', '数据包没有天气资料')
    now = read(snap, pack)
    month = month or now['date']['month']
    day = day or now['date']['day']
    data = dict(now=now, effects={r: w['states'][v['state']] for r, v in now['ground'].items()},
                forecast=forecast(pack, month, day) if month and day else None)
    gaps = ['读不出：' + x for x in now['unknown']] + ['格位未经存档样本验证：' + x for x in now['unverified']]
    if not data['forecast']:
        gaps.append('没有日期，未给出天气分布')
    return base.result('weather', data, dict(now='observed', effects='module_data', forecast='derived'),
                       snap, pack, files=('weather', 'terrain'), rules=['CB/GBII Weather Table'],
                       assumptions=['分布只是天气表上的骰点比例，不含专规的首次泥泞等特殊处理'], gaps=gaps)

#!/usr/bin/env python3
"""含量/含量单位:规格规则在 1 万条商品名上的回放(只读,不改任何项目文件)。

回答的问题(方案一「规格预解析 → 模型选候选 → 代码复算」里,代码这一半能解到哪):
  Q1 一期链式规则对上历史 spec/spec_unit 的有多少,没对上的分别是哪一类
  Q2 只做代码工程(文本归一、补单位、中文数字)能多解多少;每种改法救回几条、弄错几条
  Q3 「有计数就取计数」「没有数量表达式默认 1 个」这两条口径规则,各自救回几条、弄错几条
  Q4 历史自己怎么记:多件装、范围、赠品、含量与计数并存时取哪边
  Q5 文档里列的规格案例,规则逐条输出什么

口径:历史 spec/spec_unit 是运营录入的参照值,不是金标;「一致」= 同量纲换算后相等(克↔千克、毫升↔升),
     量纲不同一律算不一致。W1~W4 是在这份数据上试出来的,数字偏乐观,只用来说明"哪类问题归谁"。

用法: python3 规格规则回放.py [数据集.json] [--old-branch <旧分支 goods_attr 目录>]
      不传数据集时读 ../../调研背景/商品名品牌数据集-1万条-非超级仓-2026-12-05.json;
      规格函数直接加载 ../01-一期商品属性拆分/验证脚本/规则召回验证-1万条.py,不复制一份。
      --old-branch 给了就顺带跑旧分支的规则兜底 postprocess.parse_from_name(清洗后)。
依赖: zhconv(装不上时用内置的少量繁简字表,数字以装了 zhconv 的为准)
"""
import argparse
import collections
import importlib.util
import json
import math
import re
import sys
import types
import unicodedata
from pathlib import Path

sys.dont_write_bytecode = True                         # 加载一期脚本时不在它的目录里留 __pycache__

try:
    import zhconv

    def t2s(text):
        return zhconv.convert(text, 'zh-cn')
except ImportError:                                   # 一期脚本顶部也 import zhconv,给它垫一个空的
    _T2S = dict('個个 塊块 條条 裝装 隻只 雙双 顆颗 組组 對对 捲卷 貼贴 兩两'.split())
    t2s = lambda s: ''.join(_T2S.get(c, c) for c in s)  # noqa: E731
    sys.modules.setdefault('zhconv', types.SimpleNamespace(convert=lambda s, _t: s))

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]                                # 相似匹配/
ONE_SCRIPT = HERE.parents[1] / '01-一期商品属性拆分' / '验证脚本' / '规则召回验证-1万条.py'


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ap = argparse.ArgumentParser()
ap.add_argument('dataset', nargs='?')
ap.add_argument('--old-branch')
args = ap.parse_args()
DATA = Path(args.dataset) if args.dataset else ROOT / '调研背景' / '商品名品牌数据集-1万条-非超级仓-2026-12-05.json'
rows = json.load(open(DATA, encoding='utf-8'))
one = load_module(ONE_SCRIPT, 'one_rules')

# ---------- 文本预处理与单位表 ----------
CN_NUM = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10}
ADD_UNITS = '毫克|mg|盆|束|件|贴|颗|组|提|串|夹|码|盒装|袋装|瓶装|罐装'
_p = one._UNIT_RE.pattern                          # 取出一期脚本单位表,避免这里再抄一份
_start = _p.rindex('\\s*(') + len('\\s*(')          # 最后一个分组里的单位 alternation,到 ")(" 为止
ORIG_UNITS = _p[_start:_p.index(')(', _start)]


def prep(name):
    """文本归一:全半角(NFKC)、数字后的小写 m + 大写 I 当 ml(475mI)、逐字繁转简。"""
    s = unicodedata.normalize('NFKC', name)
    s = re.sub(r'(?<=\d)mI', 'ml', s)
    return ''.join(t2s(c) for c in s)


def prep_ext(name):
    """prep + 中文数字转阿拉伯数字(一个、四件套、一双),只在后面紧跟单位时转。"""
    s = prep(name)
    return re.sub(r'([一二两三四五六七八九十])(?=(?:%s|%s))' % (ORIG_UNITS, ADD_UNITS),
                  lambda m: str(CN_NUM[m.group(1)]), s)


CANON = dict(one._CANON)
CANON.update({'mg': '毫克', '毫克': '毫克'})
CONTENT = ('克', '千克', '毫升', '升', '毫克')
FACTOR = {'毫克': 0.001, '克': 1, '千克': 1000, '毫升': 1, '升': 1000}
COUNT_FIX = {'双': '个', '只': '个', '辆': '个'}      # 与一期 spec_rule 相同
SYN = {'公斤': '千克'}
FOOD_CATS = ('生鲜果蔬', '休闲零食', '饮料冲调', '冷藏食品', '冷饮冻食', '粮油调味', '保健医疗', '宠物生活', '彩妆香水')


def cw(unit):
    return CANON.get(unit, unit)


def is_content(unit):
    return cw(unit) in CONTENT


def dim(unit):
    u = SYN.get(unit, unit)
    return '重量' if u in ('毫克', '克', '千克') else '容量' if u in ('毫升', '升') else '计数'


def base(value, unit):
    u = SYN.get(unit, unit)
    return value * FACTOR[u] if u in FACTOR else None


def norm(value, unit):
    if unit == '毫升' and value >= 1000:
        return round(value / 1000, 4), '升'
    if unit == '克' and value >= 1000:
        return round(value / 1000, 4), '千克'
    return value, unit


def select(chains, *, count_first=False, default_one=False, mg=False):
    """与一期 spec_rule 同一套选择(含量链优先、多条相加;没有含量链取最后一条计数链)。
    开关全关时必须逐行等于 spec_rule——下面有自检。"""
    if not chains:
        return (1, '个') if default_one else None
    content_units = CONTENT if mg else CONTENT[:4]
    content = [c for c in chains if cw(c[0][1]) in content_units]
    counts = [c for c in chains if cw(c[0][1]) not in content_units]
    if content and not (count_first and counts):
        total, first = 0.0, cw(content[0][0][1])
        for c in content:
            product = math.prod(v for v, _ in c)
            total += product * FACTOR[cw(c[0][1])] if mg else one._base(*one._norm(product, cw(c[0][1])))
        return norm(total, '克' if first in ('克', '千克', '毫克') else '毫升')
    c = (counts or chains)[-1]
    u = cw(c[-1][1] or c[0][1])
    return math.prod(v for v, _ in c), COUNT_FIX.get(u, u)


TV = [(float(r['spec']), r['spec_unit'].strip()) for r in rows]


def verdict(got, hist):
    if got is None:
        return '无结果'
    (value, unit), (hv, hu) = got, hist
    if dim(unit) != dim(hu):
        return '不一致'
    b = base(value, unit)
    if b is not None:
        return '一致' if abs(b - base(hv, hu)) < 1e-6 else '不一致'
    return '一致' if abs(value - hv) < 1e-6 and unit == hu else '不一致'


def fmt(got):
    return f'{got[0]} {got[1]}' if got else '留空'


# ---------- 各种「含量链」:先算原单位表的,再换扩展单位表 ----------
BASE_CH = [one.spec_chains(r['good_name']) for r in rows]
NORM_CH = [one.spec_chains(prep(r['good_name'])) for r in rows]
_neq = sum(1 for r, ch in zip(rows, BASE_CH) if fmt(one.spec_rule(r['good_name'])) != fmt(select(ch)))
print(f'自检:本文件的选择函数与一期 spec_rule 不相等的行数 = {_neq}(应为 0)')

one._UNIT_RE = re.compile(r'\s*(\d+(?:\.\d+)?)\s*(mg|%s|%s)(?![a-zA-Z])' % (ORIG_UNITS, ADD_UNITS), re.I)
EXT_CH = [one.spec_chains(prep_ext(r['good_name'])) for r in rows]
_gift_re = one._GIFT_RE
one._GIFT_RE = re.compile(r'(?!x)x')                  # 不摘赠品说明再算一遍,用来看历史怎么记赠品
NOGIFT_CH = [one.spec_chains(prep_ext(r['good_name'])) for r in rows]
one._GIFT_RE = _gift_re

# ---------- Q1~Q3 ----------
VARIANTS = [
    ('W0 一期原规则(基线)', lambda i: select(BASE_CH[i])),
    ('W1 = 文本归一(全半角/繁简/mI→ml)', lambda i: select(NORM_CH[i])),
    ('W2 = W1 + 补单位(mg 换克、盆/束/件/贴/颗…)+ 中文数字', lambda i: select(EXT_CH[i], mg=True)),
    ('W3 = W2 + 名称里有计数就取计数', lambda i: select(EXT_CH[i], mg=True, count_first=True)),
    ('W4 = W2 + 没有数量表达式默认 1 个', lambda i: select(EXT_CH[i], mg=True, default_one=True)),
]
res = {}
print('\n' + '=' * 78 + f'\nQ1~Q3 规则变体 vs 历史 spec/spec_unit(全部 {len(rows)} 行)\n' + '=' * 78)
for label, fn in VARIANTS:
    per = [verdict(fn(i), TV[i]) for i in range(len(rows))]
    res[label] = per
    c = collections.Counter(per)
    print(f'{label}: 一致 {c["一致"]}  不一致 {c["不一致"]}  无结果 {c["无结果"]}')


def show(idx, n=6):
    return [(rows[i]['good_name'][:40], f'{TV[i][0]} {TV[i][1]}') for i in idx[:n]]


for a, b in ((0, 1), (1, 2), (2, 3), (2, 4)):
    pa, pb = res[VARIANTS[a][0]], res[VARIANTS[b][0]]
    up = [i for i in range(len(rows)) if pa[i] != '一致' and pb[i] == '一致']
    down = [i for i in range(len(rows)) if pa[i] == '一致' and pb[i] != '一致']
    blank2wrong = sum(pa[i] == '无结果' and pb[i] == '不一致' for i in range(len(rows)))
    print(f'\n「{VARIANTS[b][0]}」相对「{VARIANTS[a][0]}」:救回 {len(up)} 条,弄错 {len(down)} 条,留空变填错 {blank2wrong} 条')
    if up:
        print('   救回例:', show(up))
    if down:
        print('   弄错例:', show(down))

# ---------- Q1 细目:W2 之后没对上的分别是哪一类 ----------
G = [select(c, mg=True) for c in EXT_CH]
V = res[VARIANTS[2][0]]
big, sub, ex = collections.Counter(), collections.Counter(), collections.defaultdict(list)
for i, v in enumerate(V):
    if v == '一致':
        continue
    g, hist, name = G[i], TV[i], rows[i]['good_name']
    if g is None:
        k = 'A 名称里没有可用的数量信息'
        sk = 'A1 名称里没有数字' if not re.search(r'\d', prep(name)) else 'A2 有数字但没跟单位(1*500、300元)'
    elif dim(g[1]) != '计数' and dim(hist[1]) != '计数' and dim(g[1]) != dim(hist[1]):
        k, sk = 'E 历史标签自身量纲冲突(克↔毫升)', 'E'
    elif (dim(g[1]) == '计数') != (dim(hist[1]) == '计数'):
        k = 'B 取含量还是取计数不同'
        sk = 'B1 历史记计数,规则取了含量' if dim(hist[1]) == '计数' else 'B2 历史记含量,规则取了计数'
    elif dim(g[1]) == '计数':
        k = 'C 都是计数,单位或件数记法不同'
        sk = 'C1 单位不同、数值相同' if abs(g[0] - hist[0]) < 1e-6 else 'C2 件数不同'
    else:
        k = 'D 都是含量,数值不同'
        q = g[0] / hist[0] if hist[0] else 0
        sk = ('D1 规则值是历史的整数倍' if abs(q - round(q)) < 1e-6 and round(q) >= 2 else
              'D2 历史值是规则的整数倍' if abs(1 / q - round(1 / q)) < 1e-6 and round(1 / q) >= 2 else 'D3 其它数值差')
    big[k] += 1
    sub[sk] += 1
    ex[sk].append(f'{name[:44]} | 历史 {hist[0]} {hist[1]} | 规则 {fmt(g)}')
print('\n' + '=' * 78 + f'\nQ1 细目:W2(纯代码工程)之后没对上的 {sum(big.values())} 条\n' + '=' * 78)
for k, n in sorted(big.items()):
    print(f'  {k}: {n}')
for k, n in sorted(sub.items()):
    print(f'    {k}: {n}')
    for e in ex[k][:4]:
        print(f'        {e}')

# ---------- Q4 历史怎么记 ----------
print('\n' + '=' * 78 + '\nQ4 历史自己怎么记\n' + '=' * 78)
n0 = sum(1 for c in EXT_CH if not c)
single = [i for i, c in enumerate(EXT_CH) if len(c) == 1 and len(c[0]) == 1]
multi = [i for i, c in enumerate(EXT_CH) if c and not (len(c) == 1 and len(c[0]) == 1)]
single_ok = sum(V[i] == '一致' for i in single)
multi_ok = sum(V[i] == '一致' for i in multi)
print(f'结构:只有一处「数字+单位」{len(single)} 行(规则对 {single_ok},{single_ok / len(single):.1%});'
      f'多处/带乘号/连加 {len(multi)} 行(规则对 {multi_ok},{multi_ok / len(multi):.1%});没有任何数量表达式 {n0} 行')

stat, sex = collections.Counter(), collections.defaultdict(list)
RANGE_RE = re.compile(r'(\d+(?:\.\d+)?)\s*[-~～至]\s*(\d+(?:\.\d+)?)\s*(kg|mg|g|ml|l|斤|千克|公斤|克|毫克|毫升|升)', re.I)
for i in multi:                                     # 多件装:名称里只有这一组带乘号的数量
    text = f"{rows[i]['good_name'][:40]} → {TV[i][0]} {TV[i][1]}"
    b = base(*TV[i])
    packs = [c for c in EXT_CH[i] if is_content(c[0][1]) and len(c) >= 2]
    if len(EXT_CH[i]) == 1 and len(packs) == 1:
        each, unit = packs[0][0]
        total = math.prod(v for v, _ in packs[0]) * FACTOR[cw(unit)]
        k = ('历史记计数' if b is None else '记总量(单件×件数)' if abs(total - b) < 1e-6 else
             '只记单件' if abs(each * FACTOR[cw(unit)] - b) < 1e-6 else '其它')
        stat['多件装·' + k] += 1
        sex['多件装·' + k].append(text)
for i in range(len(rows)):                          # 范围规格:取下限后只剩一处数量,所以要在全部行里找
    m = RANGE_RE.search(prep(rows[i]['good_name']))
    if not m:
        continue
    text = f"{rows[i]['good_name'][:40]} → {TV[i][0]} {TV[i][1]}"
    b = base(*TV[i])
    u = CANON.get(t2s(m.group(3).lower()), t2s(m.group(3).lower()))
    lo, hi = (float(x) * FACTOR.get(u, 0) for x in m.groups()[:2])
    k = ('历史记计数' if b is None or u not in FACTOR else '记下限' if abs(lo - b) < 1e-6 else
         '记上限' if abs(hi - b) < 1e-6 else '记平均值' if abs((lo + hi) / 2 - b) < 1e-6 else '其它')
    stat['范围·' + k] += 1
    sex['范围·' + k].append(text)
for k, n in sorted(stat.items()):
    print(f'  {k}: {n}   例: {sex[k][:3]}')

gs, gex = collections.Counter(), collections.defaultdict(list)
for i, r in enumerate(rows):
    if not re.search(r'赠|送', r['good_name']):
        continue
    text = f"{r['good_name'][:44]} → {TV[i][0]} {TV[i][1]}"
    chs = [c for c in NOGIFT_CH[i] if is_content(c[0][1])]
    if len(chs) < 2:
        k = '赠品不带克/毫升(规则摘掉赠品说明后算主品)'
    else:
        vals = [math.prod(v for v, _ in c) * FACTOR[cw(c[0][1])] for c in chs]
        b = base(*TV[i])
        k = ('赠品自己带克/毫升·历史记计数(套/个)' if b is None else '赠品自己带克/毫升·记合计(主+赠)' if abs(sum(vals) - b) < 1e-6 else
             '赠品自己带克/毫升·只记主品' if abs(vals[0] - b) < 1e-6 else '赠品自己带克/毫升·其它')
    gs[k] += 1
    gex[k].append(text)
print(f'  名称带 赠/送 的共 {sum(gs.values())} 行:')
for k, n in gs.most_common():
    print(f'    {k}: {n}')
    for e in gex[k][:3]:
        print(f'        {e}')

by = collections.defaultdict(collections.Counter)
for i, c in enumerate(EXT_CH):
    if any(is_content(x[0][1]) for x in c) and any(not is_content(x[0][1]) for x in c):
        by[rows[i]['cat1']]['历史取含量' if dim(TV[i][1]) != '计数' else '历史取计数'] += 1
tot, group = collections.Counter(), collections.defaultdict(collections.Counter)
for cat, c in sorted(by.items(), key=lambda kv: -sum(kv[1].values())):
    tot.update(c)
    group['食品类' if cat in FOOD_CATS else '非食品类'].update(c)
    print(f'  含量与计数并存 · {cat}: 取含量 {c["历史取含量"]} / 取计数 {c["历史取计数"]}')
print(f'  合计 {dict(tot)};食品类(生鲜/零食/饮料/冷藏/冷饮/粮油/保健/宠物/彩妆) {dict(group["食品类"])};'
      f'其余类目 {dict(group["非食品类"])}')

# ---------- 旧分支(可选),要在 Q5 之前算 ----------
OLD = None
if args.old_branch:
    d = Path(args.old_branch)
    old = load_module(d / 'postprocess.py', 'old_post')
    old_nrm = load_module(d / 'normalize.py', 'old_norm')
    OLD, c = [], collections.Counter()
    for i, r in enumerate(rows):
        s = old.parse_from_name(old_nrm.clean_marketing(r['good_name'].strip())[0])
        got = None if s is None or s.content == '' else (s.content, s.unit)
        OLD.append(got)
        c[verdict(got, TV[i])] += 1
    print(f'\n旧分支规则兜底 parse_from_name(清洗后): 一致 {c["一致"]}  不一致 {c["不一致"]}  无结果 {c["无结果"]}'
          f'(05 技术设计里记的是 9,245 / 326 / 429,相差的几条来自单位等价的判定口径)')

# ---------- Q5 文档案例 ----------
CASES = ['三得利乌龙茶无糖原味', '旺旺碎冰冰大满足', '红颜草莓300g', '黄心大白菜2-2.5kg', 'HEXKIN赫诗琴', 'Jada捷达速度与激情1967',
         '汰渍全效360', '积木熊bilibiliGoods', 'ABC棉柔表层卫生护垫163mm', '欧莱雅复颜专研抗皱紧致面霜50ml加赠',
         '加！由咖啡美式黑咖啡1.8g*10', '双拼瑞士卷（伯爵红茶味*原味）', '藜麦吐司', '次元探秘变形金刚擎天柱桌面充能站45W',
         '乐事玻璃吸管杯480ml', '老三镇 1927']
print('\n' + '=' * 78 + '\nQ5 文档案例:规则输出 vs 历史(✓ = 与历史一致)' + '\n' + '=' * 78)
for key in CASES:
    hit = [i for i in range(len(rows)) if key in rows[i]['good_name']]
    if not hit:
        print(f'· {key}: 数据集里没找到')
        continue
    i = hit[0]
    line = (f"· {rows[i]['good_name']}\n    历史 {TV[i][0]} {TV[i][1]}[{rows[i]['cat1']}/{rows[i]['cat3']}]"
            f"  W2 规则 {fmt(G[i])} {'✓' if V[i] == '一致' else '✗'}")
    if OLD is not None:
        line += f"  旧分支兜底 {fmt(OLD[i])} {'✓' if verdict(OLD[i], TV[i]) == '一致' else '✗'}"
    print(line)

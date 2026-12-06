#!/usr/bin/env python3
"""同一张写法表上的多模式扫描对照实测(只读,不改任何项目文件)。

写法表口径与整体设计方案一致:标准名(归一化)+ 斜杠拆半,不做长短过滤;
扫描串 = 归一化后的商品名(口径同 候选分层统计.py 的 norm)。

对照的扫法(输入同一张写法表):
  A 逐写法 find      —— 现分支 recall.py:72-81 的做法(这里收全部出现位,不只首个)
  B n-gram 查表      —— 商品名每个片段切出来查写法表("只用切分数据集、不建树")
  C Trie 逐起点      —— 一期文档「用法 2」:每个字当起点各走一次,收全部命中
  D AC 自动机        —— Trie + 失败指针,一次扫描(纯 Python)
  E AC 自动机        —— pyahocorasick(C 扩展),装不上则跳过
  F Trie 贪心最长匹配 —— "先切分再查表"的正向最长匹配:命中就跳到词尾

用法: python3 扫描方式对照实测.py [json路径]
不传路径时默认取上级目录的 商品名品牌提取-10000条.json(与 候选分层统计.py 同一份数据)。
"""
import collections
import json
import os
import platform
import random
import re
import sys
import time
import tracemalloc
import unicodedata

_T2S_PAIRS = ('粵粤 農农 飲饮 麵面 麪面 滙汇 萬万 龍龙 華华 廣广 東东 車车 馬马 鳥鸟 雞鸡 '
              '麗丽 蘭兰 鐵铁 鈣钙 鹽盐 糧粮 陳陈 淨净 圓圆 樂乐 藥药 曆历 鐘钟 頭头 餅饼 '
              '檸柠 凍冻 滷卤 鹹咸 醬酱 麥麦 優优 鮮鲜 強强 營营 養养 紅红 無无 礦矿 樣样 '
              '漿浆 實实 鍋锅 燒烧 麴曲 釀酿 濃浓 縮缩 鈉钠 補补 鋅锌 維维 條条 堅坚 乾干 '
              '饅馒 風风').split()
T2S = dict(_T2S_PAIRS)


def norm(s):
    s = unicodedata.normalize('NFKC', s).casefold()
    s = ''.join(T2S.get(c, c) for c in s)
    return re.sub(r'\s+', '', s)


def is_placeholder(b):
    b = b.strip()
    return b == 'ok' or '待审核' in b or b == '活动用品' or '无品牌' in b


# ---------- 写法表 ----------
def build_writings(real):
    """写法 -> {品牌标号}。品牌标号这里用标注里的 brand_name 原文(样本没有 ID 字段)。"""
    writings = collections.defaultdict(set)
    for d in real:
        b0 = norm(d['brand_name'])
        writings[b0].add(d['brand_name'])
        for p in b0.split('/'):
            if p:
                writings[p].add(d['brand_name'])
    return dict(writings)


# ---------- A 逐写法 find(现分支做法,收全部出现位) ----------
def scan_find(writings, t):
    out = []
    chars = set(t)
    for w in writings:
        if w[0] not in chars:
            continue
        idx = t.find(w)
        while idx >= 0:
            out.append((idx, idx + len(w), w))
            idx = t.find(w, idx + 1)
    return out


# ---------- B n-gram 查表 ----------
def make_ngram(writings):
    lmax = max(len(w) for w in writings)

    def scan(t):
        out = []
        n = len(t)
        for i in range(n):
            top = min(n, i + lmax)
            for j in range(i + 1, top + 1):
                w = t[i:j]
                if w in writings:
                    out.append((i, j, w))
        return out
    return scan


# ---------- C / F Trie ----------
def build_trie(writings):
    root = {}
    nodes = 1
    for w in writings:
        node = root
        for ch in w:
            nxt = node.get(ch)
            if nxt is None:
                nxt = {}
                node[ch] = nxt
                nodes += 1
            node = nxt
        node[None] = w            # 终止标记:None 键不会和字符冲突
    return root, nodes


def trie_scan(root, t, stats=None):
    """每个字当起点各走一次;沿途经过的终止节点全部收下(不只留最长的)。"""
    out = []
    n = len(t)
    steps = 0
    for i in range(n):
        node = root
        for j in range(i, n):
            node = node.get(t[j])
            steps += 1
            if node is None:
                break
            w = node.get(None)
            if w is not None:
                out.append((i, j + 1, w))
    if stats is not None:
        stats['restarts'] += n
        stats['steps'] += steps
    return out


def trie_greedy(root, t):
    """正向最长匹配(先切分再查表):从当前位置找最长命中,命中则跳到词尾,否则前进 1 字。"""
    out = []
    i = 0
    n = len(t)
    while i < n:
        node = root
        best = None
        for j in range(i, n):
            node = node.get(t[j])
            if node is None:
                break
            if node.get(None) is not None:
                best = j + 1
        if best is None:
            i += 1
        else:
            out.append((i, best, t[i:best]))
            i = best
    return out


# ---------- D AC 自动机(纯 Python) ----------
def build_ac(writings):
    children = [{}]
    fail = [0]
    out = [[]]
    for w in writings:
        s = 0
        for ch in w:
            nxt = children[s].get(ch)
            if nxt is None:
                children.append({})
                fail.append(0)
                out.append([])
                nxt = len(children) - 1
                children[s][ch] = nxt
            s = nxt
        out[s].append(w)
    q = collections.deque()
    for v in children[0].values():
        q.append(v)
    while q:
        u = q.popleft()
        for ch, v in children[u].items():
            f = fail[u]
            while f and ch not in children[f]:
                f = fail[f]
            nv = children[f].get(ch, 0)
            fail[v] = 0 if nv == v else nv
            out[v] = out[v] + out[fail[v]]      # 把失败指针上的输出并进来
            q.append(v)
    return children, fail, out


def ac_scan(aut, t, stats=None):
    children, fail, out = aut
    res = []
    s = 0
    for i, c in enumerate(t):
        jumped = False
        while s and c not in children[s]:
            s = fail[s]
            jumped = True
            if stats is not None:
                stats['fail_jumps'] += 1
        s = children[s].get(c, 0)
        if stats is not None:
            stats['steps'] += 1
        if out[s]:
            if jumped and stats is not None:
                stats['hit_after_jump'] += 1
                stats.setdefault('jump_examples', []).append((t, i, list(out[s])))
            for w in out[s]:
                res.append((i - len(w) + 1, i + 1, w))
    return res


# ---------- E pyahocorasick ----------
def build_pyac(writings):
    import ahocorasick
    a = ahocorasick.Automaton()
    for w in writings:
        a.add_word(w, w)
    a.make_automaton()
    return a


def pyac_scan(a, t):
    return [(e - len(w) + 1, e + 1, w) for e, w in a.iter(t)]


def timed_build(fn, *args):
    """构建耗时(不开 tracemalloc)与内存峰值(另建一次,tracemalloc 会拖慢构建)分开量。"""
    best = float('inf')
    for _ in range(5):
        t0 = time.perf_counter()
        obj = fn(*args)
        best = min(best, time.perf_counter() - t0)
    tracemalloc.start()
    fn(*args)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return obj, best, peak


def bench_all(methods, rounds=7):
    """多轮交替执行,每种取最好一轮,降低沙箱 CPU 抖动。"""
    best = {name: float('inf') for name, _ in methods}
    res = {}
    for _ in range(rounds):
        for name, fn in methods:
            t0 = time.perf_counter()
            res[name] = fn()
            best[name] = min(best[name], time.perf_counter() - t0)
    return best, res


def show(best, res, titles, base_name):
    base = res[base_name]
    for name in best:
        hits = sum(len(r) for r in res[name])
        same = '一致' if all(sorted(a) == sorted(b) for a, b in zip(res[name], base)) else '不一致'
        print(f'  {name}\t单条均值 {best[name]/len(titles)*1e6:7.1f} us\t全量 {best[name]*1000:8.1f} ms'
              f'\t命中 {hits}\t与 AC 命中集合:{same}')


def main(path):
    data = json.load(open(path))
    real = [d for d in data if not is_placeholder(d['brand_name'])]
    writings = build_writings(real)
    ws = list(writings)
    titles = [norm(d['good_name']) for d in data]
    n_tot = sum(len(t) for t in titles)
    multi = [w for w, ids in writings.items() if len(ids) > 1]
    lens = sorted(len(t) for t in titles)
    print(f'Python {platform.python_version()}')
    print(f'样本 {len(data)} 条;占位外 {len(real)} 条;写法 {len(ws)} 条(标准名 + 斜杠拆半,未做长短过滤)')
    print(f'写法长度 最长 {max(len(w) for w in ws)};同写法对应多个标号 {len(multi)} 条')
    for w in multi:
        print(f'    {w} -> {sorted(writings[w])}')
    print(f'商品名归一化后长度 中位 {lens[len(lens)//2]} / P95 {lens[int(len(lens)*.95)]} / 最长 {lens[-1]},'
          f'合计 {n_tot} 字')

    # ---- 构建 ----
    (trie_nodes, t_trie, peak_trie) = timed_build(build_trie, ws)
    trie, n_nodes = trie_nodes
    (ac, t_ac, peak_ac) = timed_build(build_ac, ws)
    ngram = make_ngram(writings)
    tracemalloc.start()
    writings_copy = dict(writings)
    _, peak_map = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    del writings_copy
    try:
        pyac, t_pyac, peak_pyac = timed_build(build_pyac, ws)
    except Exception as e:      # noqa
        pyac = None
        print(f'(pyahocorasick 不可用,跳过 E: {type(e).__name__}: {e})')

    print('\n=== 构建(样本字典) ===')
    print(f'  写法表(HashMap)  键 {len(writings)}\t峰值 {peak_map/1e6:.2f} MB')
    print(f'  Trie            节点 {n_nodes}\t构建 {t_trie*1000:.1f} ms\t峰值 {peak_trie/1e6:.2f} MB')
    print(f'  AC 自动机        节点 {len(ac[0])}\t构建 {t_ac*1000:.1f} ms\t峰值 {peak_ac/1e6:.2f} MB')
    if pyac is not None:
        print(f'  pyahocorasick    构建 {t_pyac*1000:.1f} ms\t峰值 {peak_pyac/1e6:.2f} MB')

    # ---- 扫描 ----
    methods = [
        ('A 逐写法find(现分支做法)', lambda: [scan_find(writings, t) for t in titles]),
        ('B n-gram查表(不建树)', lambda: [ngram(t) for t in titles]),
        ('C Trie逐起点', lambda: [trie_scan(trie, t) for t in titles]),
        ('D AC自动机(纯Python)', lambda: [ac_scan(ac, t) for t in titles]),
    ]
    if pyac is not None:
        methods.append(('E AC自动机(pyahocorasick)', lambda: [pyac_scan(pyac, t) for t in titles]))
    print(f'\n=== 扫描 10,000 条商品名(7 轮交替,各取最好一轮) ===')
    best, res = bench_all(methods)
    show(best, res, titles, 'D AC自动机(纯Python)')
    base = res['D AC自动机(纯Python)']

    # ---- 步数统计 ----
    st_t = collections.Counter()
    st_a = collections.Counter()
    for t in titles:
        trie_scan(trie, t, st_t)
        ac_scan(ac, t, st_a)
    print('\n=== 步数(同一批 10,000 条) ===')
    print(f'  Trie 逐起点: 回到根重新出发 {st_t["restarts"]} 次(= 总字数 {n_tot}),向下走 {st_t["steps"]} 步')
    print(f'  AC 自动机  : 向下走 {st_a["steps"]} 步(= 总字数,每个字只走 1 步),'
          f'失败指针回跳 {st_a["fail_jumps"]} 次;回跳后当场命中的 {st_a["hit_after_jump"]} 次')
    print('  回跳后命中的样例(商品名, 第几个字, 命中的写法):')
    for e in st_a['jump_examples'][:6]:
        print('    ', e)

    # ---- 真实的"失败指针"用例:写法 a 是另一条写法 b 的某个前缀的后缀 ----
    suffix_pairs = []
    for b in ws:
        for k in range(1, len(b)):
            pre = b[:k]
            for a in ws:
                if a != pre and pre.endswith(a):
                    suffix_pairs.append((b, pre, a))
    print(f'\n=== 存在失败指针可跳的写法对(读 b 读到一半断掉时,已读部分的后缀正好是 a): {len(suffix_pairs)} 组 ===')
    print('  例: ' + str(suffix_pairs[:10]))

    # ---- 命中结构 ----
    nested_pairs = [(a, b) for b in ws for a in ws if a != b and len(a) < len(b) and a in b]
    print(f'\n=== 写法之间的包含关系(短写法是长写法的子串): {len(nested_pairs)} 对 ===')
    hit_any = [r for r in base if r]
    nested_in_title, crossing = [], []
    for t, r in zip(titles, base):
        s = sorted(set(r))
        for i, x in enumerate(s):
            for y in s[i + 1:]:
                if y[0] >= x[1]:
                    break
                if x[0] <= y[0] and y[1] <= x[1] and x != y:
                    nested_in_title.append((t, x, y))
                elif x[0] < y[0] < x[1] < y[1]:
                    crossing.append((t, x, y))
    print(f'有命中的商品名 {len(hit_any)} 条;命中区间有包含关系的 {len(nested_in_title)} 处;交叉重叠的 {len(crossing)} 处')
    print('  交叉重叠全部样例(商品名, 命中1, 命中2):')
    for t, x, y in crossing:
        print(f'    「{t}」 {x[2]}({sorted(writings[x[2]])}) 与 {y[2]}({sorted(writings[y[2]])})')

    # ---- 先切分再查表(F)丢了什么 ----
    greedy = [trie_greedy(trie, t) for t in titles]
    lost_hits = lost_titles = gold_lost = 0
    ex = []
    for d, t, f, g in zip(data, titles, base, greedy):
        missing = set(f) - set(g)
        lost_hits += len(missing)
        lost_titles += 1 if missing else 0
        if is_placeholder(d['brand_name']):
            continue
        gbrands = {b for _, _, w in g for b in writings[w]}
        fbrands = {b for _, _, w in f for b in writings[w]}
        if d['brand_name'] in fbrands and d['brand_name'] not in gbrands:
            gold_lost += 1
            if len(ex) < 8:
                ex.append((d['good_name'], d['brand_name'], sorted(missing), sorted(g)))
    full_hits = sum(len(r) for r in base)
    print(f'\n=== 先切分再查表(正向最长匹配) vs 全部命中 ===')
    print(f'  全部命中 {full_hits} 个;贪心切分少收 {lost_hits} 个,涉及 {lost_titles} 条商品名;'
          f'其中 {gold_lost} 条把标注品牌本身切丢了')
    for e in ex:
        print('    ', e)
    kinds = collections.Counter()
    for t, f, g in zip(titles, base, greedy):
        gs = set(g)
        for h in set(f) - gs:
            rel = '被更长命中盖住(包含)' if any(k[0] <= h[0] and h[1] <= k[1] for k in gs) else '交叉重叠'
            kinds[rel] += 1
    print(f'  少收的 {lost_hits} 个命中按类型: {dict(kinds)}')
    shown = 0
    for t, f, g in zip(titles, base, greedy):
        miss = sorted(set(f) - set(g))
        if miss and shown < 6:
            print(f'    「{t}」 全部命中 {sorted(set(f))} / 贪心切分只收 {sorted(g)}')
            shown += 1

    # ---- 现分支的"包含剪枝"(recall.py:94-103)丢掉的是不是标注品牌 ----
    # 样本没有品牌等级:只复现"区间被严格包住的丢掉";同区间按等级择一无法复现,单独计数。
    dropped = gold_dropped = 0
    same_span_titles = 0
    ex2 = []
    for d, t, f in zip(data, titles, base):
        per = {}
        for s, e, w in f:
            for b in writings[w]:
                old = per.get(b)
                if old is None or s < old[0] or (s == old[0] and e - s > old[1] - old[0]):
                    per[b] = (s, e, w)
        if not per:
            continue
        spans = collections.Counter(per.values())
        if any(n > 1 for n in spans.values()):
            same_span_titles += 1
        kept = []
        for b, (s, e, w) in sorted(per.items(), key=lambda kv: -(kv[1][1] - kv[1][0])):
            if any(s0 <= s and e <= e0 and (e - s) < (e0 - s0) for _, (s0, e0, _) in kept):
                dropped += 1
                if b == d['brand_name'] and len(ex2) < 8:
                    ex2.append((d['good_name'], '被丢:', (b, s, e, w),
                                '留下的:', [(k, v[2]) for k, v in kept]))
            else:
                kept.append((b, (s, e, w)))
        if d['brand_name'] in per and all(k[0] != d['brand_name'] for k in kept):
            gold_dropped += 1
    print(f'\n=== 现分支"包含剪枝"(区间被严格包住的候选丢掉)在本样本的代价 ===')
    print(f'  丢掉候选 {dropped} 个;其中被丢的是标注品牌的 {gold_dropped} 条商品名')
    print(f'  另:同一区间对应多个品牌的商品名 {same_span_titles} 条(真实代码按等级择一;'
          f'样本无等级字段,留下的是否标注品牌无法判断)')
    for e in ex2:
        print('    ', e)

    short = [w for w in ws if len(w) <= 3]
    short_hits = sum(1 for r in base for _, _, w in r if len(w) <= 3)
    print(f'\n长度 ≤3 的短写法 {len(short)} 条(现分支过滤会丢的那类),在 10,000 条里命中 {short_hits} 次;'
          f'例: {[w for w in short if not re.search("[a-z]", w)][:8]}')

    # ---- 合成扩容(不是真实字典,只看量级趋势) ----
    random.seed(7)
    vocab = sorted({c for w in ws for c in w})
    synth = dict(writings)
    while len(synth) < 20000:
        cand = ''.join(random.choice(vocab) for _ in range(random.choice((2, 2, 3, 3, 4))))
        if cand not in synth:
            synth[cand] = {'合成'}
    trie2, nodes2 = build_trie(list(synth))
    ac2 = build_ac(synth)
    ngram2 = make_ngram(synth)
    methods2 = [
        ('A 逐写法find', lambda: [scan_find(synth, t) for t in titles]),
        ('B n-gram查表', lambda: [ngram2(t) for t in titles]),
        ('C Trie逐起点', lambda: [trie_scan(trie2, t) for t in titles]),
        ('D AC自动机(纯Python)', lambda: [ac_scan(ac2, t) for t in titles]),
    ]
    if pyac is not None:
        pyac2 = build_pyac(list(synth))
        methods2.append(('E AC自动机(pyahocorasick)', lambda: [pyac_scan(pyac2, t) for t in titles]))
    print(f'\n=== 合成扩容到 {len(synth)} 条写法(真实 {len(ws)} + 随机拼的假写法;非真实全字典,只看量级) ===')
    best2, res2 = bench_all(methods2)
    show(best2, res2, titles, 'D AC自动机(纯Python)')


if __name__ == '__main__':
    default = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           '..', '商品名品牌提取-10000条.json')
    main(sys.argv[1] if len(sys.argv) > 1 else default)

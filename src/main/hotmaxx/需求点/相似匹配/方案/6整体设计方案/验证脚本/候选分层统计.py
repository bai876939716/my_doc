#!/usr/bin/env python3
"""候选分层统计 · 整体设计方案第二节数字的复现脚本

对 商品名品牌提取-10000条.json 全量回测,输出:
- 占位/无品牌条数与真实条数、归一化写法种数
- T1~T6 分层计数与代表样例
- 斜杠双语比例(记录口径 / 写法口径)
- 命中证据完全被现过滤规则(中文>=2字、英文>=4字母)丢弃的记录数

用法: python3 -I 候选分层统计.py [json路径]
不传路径时默认取同目录的 商品名品牌提取-10000条.json。
"""
import json, re, sys, unicodedata, collections, difflib, os

# 常用繁简对照(样本中出现的主要差异字,显式对儿避免错位;非完整表,线上实现应使用完整繁简转换)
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

def strip_sym(s):
    return re.sub(r'[^一-鿿a-z0-9]', '', s)

def is_placeholder(b):
    b = b.strip()
    return b == 'ok' or '待审核' in b or b == '活动用品' or '无品牌' in b

def parts(b):
    return [p for p in b.split('/') if p]

def has_valid_token(w):
    cn = len(re.findall(r'[一-鿿]', w))
    en = len(re.findall(r'[a-z0-9]', w))
    return cn >= 2 or en >= 4   # 现分支过滤口径:中文至少2字、英文至少4字母

def main(path):
    data = json.load(open(path))
    real = [d for d in data if not is_placeholder(d['brand_name'])]
    writings = {norm(d['brand_name']) for d in real}
    print(f'总样本 {len(data)};占位/无品牌 {len(data)-len(real)};真实 {len(real)};'
          f'归一化写法 {len(writings)} 种')

    tier = collections.Counter()
    ex = collections.defaultdict(list)

    def put(name, d, extra=None):
        tier[name] += 1
        if len(ex[name]) < 4:
            ex[name].append((d['good_name'], d['brand_name'], extra))

    for d in real:
        t0, b0 = norm(d['good_name']), norm(d['brand_name'])
        ps = [p for p in b0.split('/') if p]
        ts = strip_sym(t0)
        ps2 = [strip_sym(p) for p in ps]
        b2 = strip_sym(b0)
        if b0 in t0:
            put('T1全称命中', d); continue
        if any(p in t0 for p in ps):
            put('T2半边命中(斜杠双语)', d); continue
        if b2 in ts or any(p in ts for p in ps2):
            put('T3符号/牌后缀归一后命中', d); continue
        frag = None
        for L in range(min(len(ts), 10), 1, -1):
            found = next((f for f in (ts[s:s+L] for s in range(len(ts)-L+1))
                          if f in b2 or any(f in p for p in ps2)), None)
            if found:
                frag = found; break
        if frag:
            put('T4部分提及(片段⊂品牌)', d, frag); continue
        bset = [b2] + ps2
        tri = collections.defaultdict(list)
        for w in set(bset):
            for k in range(len(w)-2):
                tri[w[k:k+3]].append(w)
        cand = set()
        for k in range(len(ts)-2):
            cand.update(tri.get(ts[k:k+3], []))
        best = 0.0
        for w in cand:
            for k in range(max(2, len(w)-4), min(len(ts), len(w)+2)+1):
                for s in range(len(ts)-k+1):
                    best = max(best, difflib.SequenceMatcher(None, ts[s:s+k], w).ratio())
        if best >= 0.60:
            put('T5疑似变体错字(0.60-0.75)', d, round(best, 2))
        else:
            put('T6无文本证据', d, round(best, 2))

    print('\n=== 分层(占位外 %d 条) ===' % len(real))
    for k, v in sorted(tier.items()):
        print(f'{k}\t{v}\t{v*100/len(real):.1f}%')
    strong = tier['T1全称命中'] + tier['T2半边命中(斜杠双语)'] + tier['T3符号/牌后缀归一后命中']
    print(f'强层合计(T1+T2+T3)\t{strong}\t{strong*100/len(real):.1f}%')

    lost = []
    for d in real:
        t, b = norm(d['good_name']), norm(d['brand_name'])
        ws = [b] + parts(b)
        hit = [w for w in ws if w in t]
        if hit and all(not has_valid_token(w) for w in hit):
            lost.append(d)
    print(f'\n命中证据完全被现过滤丢弃: {len(lost)} 条'
          f'({len(lost)*100/len(real):.1f}%) 例: '
          + str([(d['good_name'][:20], d['brand_name']) for d in lost[:5]]))

    en = cn = 0
    for d in real:
        t, b = norm(d['good_name']), norm(d['brand_name'])
        if b in t:
            continue
        for p in parts(b):
            if p in t:
                if re.search(r'[一-鿿]', p):
                    cn += 1
                else:
                    en += 1
                break
    print(f'T2 首个命中半边: 英文半 {en} / 中文半 {cn}')

    slash_w = len([b for b in writings if '/' in b])
    slash_r = len([d for d in data if '/' in norm(d['brand_name'])])
    print(f'斜杠: 写法口径 {slash_w}/{len(writings)}={slash_w*100/len(writings):.1f}%'
          f' 记录口径 {slash_r}/{len(data)}={slash_r*100/len(data):.1f}%')

    print('\n=== 各层样例 ===')
    for k in sorted(ex):
        print('--', k)
        for e in ex[k]:
            print('  ', e)

if __name__ == '__main__':
    default = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           '..', '商品名品牌提取-10000条.json')
    main(sys.argv[1] if len(sys.argv) > 1 else default)

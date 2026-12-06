#!/usr/bin/env python3
"""品牌怎么定 · 1 万条样本按方案二的判定顺序统计(整体设计方案 6.3 数字的复现脚本)

对每条商品名,用样本内全部品牌(1,961 个)的写法做字面召回,再按方案二的顺序判:
  ① 无品牌占位:ok / 含「待审核」/ 活动用品 / 含「无品牌」
  ② 直接回填:只命中一个品牌,且它的命中位置在商品名开头(【产地】等括号前缀之后)
  ③ 交模型:命中了品牌但不满足 ②(命中多个品牌 / 只命中一个但不在开头)
  ④ 无字面命中:一个品牌的字面都没出现 → 品牌留空,简称只作建议

写法口径与整体设计方案的强层一致:登记名 + 斜杠拆半 + 去符号 / 去「牌」变体。
英文写法两侧不能再是英文字母(同现分支 recall.py 的边界规则:vita 不能在 vitamin 里命中);
归一化时空白折成边界符而不是删掉;折叠变体至少 2 个字符。
没做的:「嵌在通用品名内部」的判断(本机没有品名字典),所以 ② 的比例实际会略低。
品牌编号用标注里的 brand_name 原文代替(样本没有 ID 字段)。

用法: python3 -I 品牌直达回填统计.py [json路径]
不传路径时默认取上级目录的 商品名品牌提取-10000条.json。
"""
import collections
import json
import os
import re
import sys
import unicodedata

_T2S_PAIRS = ('粵粤 農农 飲饮 麵面 麪面 滙汇 萬万 龍龙 華华 廣广 東东 車车 馬马 鳥鸟 雞鸡 '
              '麗丽 蘭兰 鐵铁 鈣钙 鹽盐 糧粮 陳陈 淨净 圓圆 樂乐 藥药 曆历 鐘钟 頭头 餅饼 '
              '檸柠 凍冻 滷卤 鹹咸 醬酱 麥麦 優优 鮮鲜 強强 營营 養养 紅红 無无 礦矿 樣样 '
              '漿浆 實实 鍋锅 燒烧 麴曲 釀酿 濃浓 縮縮 鈉钠 補补 鋅锌 維维 條条 堅坚 乾干 '
              '饅馒 風风').split()
T2S = dict(_T2S_PAIRS)
_WORD = re.compile(r'[一-鿿a-z0-9]')
_LEAD = re.compile(r'^(?:【[^】]*】|\[[^\]]*\])+')
_ASCII_WORD = re.compile(r'^[a-z0-9]*[a-z][a-z0-9]*$')
_ASCII_LETTER = frozenset('abcdefghijklmnopqrstuvwxyz')


def find(text, w):
    """写法在文本里的首个位置;英文写法两侧不能再是英文字母。找不到 -1。"""
    if not _ASCII_WORD.match(w):
        return text.find(w)
    i = text.find(w)
    while i >= 0:
        end = i + len(w)
        if (i == 0 or text[i - 1] not in _ASCII_LETTER) and \
                (end == len(text) or text[end] not in _ASCII_LETTER):
            return i
        i = text.find(w, i + 1)
    return -1


def norm(s):
    """归一化。空白折成边界符「·」而不是删掉:删掉会让相邻的英文单词粘在一起,
    「52TOYS PandaRoll」里的 52toys 就过不了英文边界检查。"""
    s = unicodedata.normalize('NFKC', s).casefold()
    s = ''.join(T2S.get(c, c) for c in s)
    return re.sub(r'\s+', '·', s).strip('·')


def strip_sym(s):
    return ''.join(c for c in s if _WORD.match(c))


def is_placeholder(b):
    b = b.strip()
    return b == 'ok' or '待审核' in b or b == '活动用品' or '无品牌' in b


def writings_of(label):
    """登记名 → 写法集合。'plain' 直接在归一化商品名里找;'folded' 去掉符号后找。
    登记名里带空格的(Tim Hortons)两种写法都收:带边界符的 tim·hortons,和不带的 timhortons。"""
    b0 = norm(label)
    out = {}
    for p in [b0] + b0.split('/'):
        if not p:
            continue
        out[p] = 'plain'
        if '·' in p:
            out[p.replace('·', '')] = 'plain'
        f = strip_sym(p)
        if len(f) >= 2 and f != p:
            out[f] = 'folded'
        if f.endswith('牌') and len(f) >= 4:       # Yupi牌 → yupi
            out[f[:-1]] = 'folded'
    return out


def main(path):
    data = json.load(open(path))
    real = [d for d in data if not is_placeholder(d['brand_name'])]
    plain, folded = collections.defaultdict(set), collections.defaultdict(set)
    for d in real:
        for w, kind in writings_of(d['brand_name']).items():
            (plain if kind == 'plain' else folded)[w].add(d['brand_name'])

    cnt = collections.Counter()
    agree = collections.Counter()
    ex = collections.defaultdict(list)

    def put(bucket, d, extra=None):
        cnt[bucket] += 1
        if len(ex[bucket]) < 5:
            ex[bucket].append((d['good_name'], d['brand_name'], extra))

    for d in data:
        t0 = norm(d['good_name'])
        keep = [(i, c) for i, c in enumerate(t0) if _WORD.match(c)]
        ts = ''.join(c for _, c in keep)
        pos = [i for i, _ in keep]
        head = len(t0) - len(_LEAD.sub('', t0))
        first = {}
        chars0, chars_s = set(t0), set(ts)
        for table, text, chars, offset in ((plain, t0, chars0, None), (folded, ts, chars_s, pos)):
            for w, labels in table.items():
                if w[0] not in chars:
                    continue
                i = find(text, w)
                if i < 0:
                    continue
                start = i if offset is None else offset[i]
                for b in labels:
                    if b not in first or start < first[b]:
                        first[b] = start
        if is_placeholder(d['brand_name']):
            put('① 无品牌占位', d)
        elif not first:
            put('④ 无字面命中', d)
        elif len(first) == 1 and next(iter(first.values())) == head:
            b = next(iter(first))
            put('② 直接回填', d)
            agree['②'] += 1
            agree['② 且与标注一致'] += (b == d['brand_name'])
            if b != d['brand_name'] and len(ex['② 不一致']) < 8:
                ex['② 不一致'].append((d['good_name'], '程序回填:' + b, '标注:' + d['brand_name']))
        elif len(first) == 1:
            b = next(iter(first))
            put('③ 交模型·只命中一个但不在开头', d, '命中:' + b)
            agree['③单个'] += 1
            agree['③单个 且与标注一致'] += (b == d['brand_name'])
            if b != d['brand_name']:
                ex['③单个 不一致'].append((d['good_name'], '命中:' + b, '标注:' + d['brand_name']))
        else:
            put('③ 交模型·命中多个品牌', d, sorted(first))
            agree['③多个'] += 1
            agree['③多个 其中含标注品牌'] += (d['brand_name'] in first)

    n = len(data)
    print(f'样本 {n} 条;真实品牌 {len(real)} 条;写法 {len(plain) + len(folded)} 条'
          f'(登记名 + 斜杠拆半 + 去符号 / 去牌变体)')
    print('\n=== 按方案二的判定顺序(占全部 %d 条) ===' % n)
    for k in ['② 直接回填', '③ 交模型·命中多个品牌', '③ 交模型·只命中一个但不在开头',
              '④ 无字面命中', '① 无品牌占位']:
        print(f'{k}\t{cnt[k]}\t{cnt[k]*100/n:.1f}%')
    a, a_ok = agree['②'], agree['② 且与标注一致']
    print(f'\n② 直接回填 {a} 条,与标注一致 {a_ok} 条({a_ok*100/a:.1f}%)')
    b_, b_ok = agree['③单个'], agree['③单个 且与标注一致']
    print(f'不加「在开头」会多回填 {b_} 条,其中与标注一致 {b_ok} 条({b_ok*100/b_:.1f}%),'
          f'不一致 {b_ - b_ok} 条')
    c_, c_ok = agree['③多个'], agree['③多个 其中含标注品牌']
    print(f'命中多个品牌的 {c_} 条里,含标注品牌 {c_ok} 条')
    print('\n=== 样例 ===')
    for k in ['② 不一致', '③单个 不一致', '③ 交模型·命中多个品牌', '④ 无字面命中']:
        print('--', k)
        for e in ex[k]:
            print('  ', e)


if __name__ == '__main__':
    default = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           '..', '商品名品牌提取-10000条.json')
    main(sys.argv[1] if len(sys.argv) > 1 else default)

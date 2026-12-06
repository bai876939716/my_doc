"""相似匹配 · 规则召回验证脚本（1 万条商品名品牌数据集）。

每一行输出都对应方案设计 v2 里的一个数字；方案改了先跑它，再改文档。

    python3 规则召回验证-1万条.py 商品名品牌数据集-1万条-非超级仓-2026-12-05.json [--dump 结果.json]

回答的问题：
  Q0 这份数据长什么样（长度、重复、【产地】前缀、营销词、盲盒词、占位品牌）？
  Q1 文本归一化每一步在这份数据里救回多少行？（消融：关掉一步，掉多少）
  Q2 规则全开，真值品牌召回率多少？没召回的长什么样？
  Q3 一条商品名命中多个品牌（母子品牌 / 联名 IP / 字典重复）各多少？标注自己一致吗？
  Q4 纯规则择一：选对 / 选错 / 留空 各多少？每条择一规则的贡献是多少？
  Q5 建索引（AC 自动机）要多久、扫一条要多久，对比「逐片段找子串」？
  Q6 规格正则能对上 spec / spec_unit 标签的多准？
  Q7 规则留空的行，别名挖掘 / 错别字容错 / 字面向量 各能救回多少？

口径：
  - 真值 = 该行自己的 brand_name（数据集自带标注）
  - 品牌全集 = 这 1 万行出现过的去重品牌（约 2 千），不是 13,565 全字典，多品牌冲突数是下限
  - 占位品牌（ok / 活动用品 / 【待审核】无品牌商品专用 / 辰达）不算真实品牌，单独统计
依赖：pip install zhconv
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict

from zhconv import convert

# ============================================================ 读数据
_ALIAS = {"good_name": ("good_name", "商品名"), "brand_name": ("brand_name", "品牌"),
          "cat1": ("cat1", "一级类目"), "cat3": ("cat3", "三级类目"),
          "spec": ("spec", "规格值"), "spec_unit": ("spec_unit", "规格单位"),
          "code2": ("code2", "条码")}
PLACEHOLDER_BRANDS = {"ok", "活动用品", "【待审核】无品牌商品专用", "辰达"}


def load(path: str) -> list[dict]:
    if path.lower().endswith(".json"):
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    else:
        with open(path, encoding="utf-8-sig", newline="") as f:
            raw = list(csv.DictReader(f))
    out = []
    for r in raw:
        item = {}
        for k, (en, zh) in _ALIAS.items():
            v = r.get(en, r.get(zh, ""))
            item[k] = ("" if v is None else str(v)).strip()
        item["id"] = r.get("id", "")
        out.append(item)
    return out


# ============================================================ 文本折叠
SEP = "\x1f"
_T2S: dict = {}


def _c2s(ch: str) -> str:                         # 字级繁转简（不走词组：哪吒≠哪咤、忌廉≠奶油）
    v = _T2S.get(ch)
    if v is None:
        v = convert(ch, "zh-cn")
        _T2S[ch] = v
    return v


class Folded:
    """原串 → 折叠串。字母数字保留（小写 / 字级简体 / NFKC），其余折叠成一个边界符 SEP。
    记住每个折叠字符对应的原串下标，供边界判断（大小写转折）与原文回溯用。
    compact = 去掉 SEP 的串；c2f = compact 下标 → folded 下标。"""

    def __init__(self, s: str, *, nfkc=True, t2s=True, lower=True, fold_sep=True):
        self._src = s
        folded, orig, sep_span = [], [], {}
        for i, ch in enumerate(s):
            for c in (unicodedata.normalize("NFKC", ch) if nfkc else ch):
                if lower:
                    c = c.lower()
                if t2s:
                    c = _c2s(c)
                if c.isalnum():
                    folded.append(c)
                    orig.append(i)
                elif fold_sep:
                    if folded and folded[-1] == SEP:
                        sep_span[len(folded) - 1][1] = i + 1
                    else:
                        folded.append(SEP)
                        orig.append(i)
                        sep_span[len(folded) - 1] = [i, i + 1]
        self.folded = "".join(folded)
        self.orig = orig
        self.sep_span = sep_span
        self.compact = self.folded.replace(SEP, "")
        self.c2f = [i for i, c in enumerate(self.folded) if c != SEP]

    def is_ascii_letter(self, i: int) -> bool:
        return 0 <= i < len(self.folded) and self.folded[i].isascii() and self.folded[i].isalpha()

    def camel_boundary(self, i: int) -> bool:
        """folded 下标 i 处是不是原文里的「小写→大写」转折（meihaoStore|PRO）。"""
        if not 0 < i < len(self.orig):
            return False
        a, b = self._src[self.orig[i - 1]], self._src[self.orig[i]]
        return a.islower() and b.isupper()

    def check(self, needle: str, cs: int, *, glued_prefix=True, max_gap=3) -> tuple[int, int] | None:
        """needle（已规范化、无 SEP）落在 compact 下标 cs 处时做边界校验，通过返回折叠区间 [fs, fe)。
        英文边界：needle 的字母端旁边不能再是英文字母，两个例外——原文里的小写→大写转折；
        位置 0 的全大写英文品牌后面紧贴字母（DODOSUGAR|Pancy、SEGA|VOCALOID）。
        中间允许跳过 SEP，但被跳过的原文必须全是符号且长度 ≤ max_gap（TALA'S 的撇号可以，
        「（伯爵红茶味*原味）」不行）。"""
        if self.compact[cs:cs + len(needle)] != needle:
            return None                                  # 不是从 cs 精确起头
        fs, fe = self.c2f[cs], self.c2f[cs + len(needle) - 1] + 1
        ok = True
        if needle[0].isascii() and needle[0].isalpha() and self.is_ascii_letter(fs - 1):
            ok = self.camel_boundary(fs)
        if ok and needle[-1].isascii() and needle[-1].isalpha() and self.is_ascii_letter(fe):
            src = self._src[self.orig[fs]: self.orig[fe - 1] + 1]
            allcaps = src.upper() == src and len(re.findall(r"[A-Z]", src)) >= 4
            ok = self.camel_boundary(fe) or (glued_prefix and cs == 0 and allcaps)
        if ok:
            for k in range(fs, fe):
                if self.folded[k] == SEP:
                    a, b = self.sep_span[k]
                    if b - a > max_gap or any(self._src[j].isalnum() for j in range(a, b)):
                        return None
        return (fs, fe) if ok else None

    def text(self, fs: int, fe: int) -> str:       # 折叠区间 → 原文
        if fs >= fe:
            return ""
        return self._src[self.orig[fs]: self.orig[fe - 1] + 1]


def fold(s: str, **flags) -> Folded:
    return Folded(s, **flags)


# ============================================================ 品牌切片段
_CJK_RE = re.compile(r"[㐀-䶿一-鿿豈-﫿]")
_BRAND_SEP_RE = re.compile(r"[/\\|｜、，,;；&＆@＠×·•]")
_ASCII_CJK_RE = re.compile(r"(?<=[0-9A-Za-z])(?=[㐀-䶿一-鿿豈-﫿])|(?<=[㐀-䶿一-鿿豈-﫿])(?=[0-9A-Za-z])")
_REGION_RE = re.compile(r"^\s*[【\[]\s*([^】\]]{1,12})[】\]]")
_NOTE_RE = re.compile(r"[（(][^（()）]*[)）]")
_STOP = {"公司", "有限公司", "集团", "品牌", "商标"}


def cjk_len(s: str) -> int:
    return len(_CJK_RE.findall(s))


def letters(s: str) -> int:
    return len(re.findall(r"[A-Za-z]", s))


def ascii_alnum(s: str) -> int:
    return sum(c.isascii() and c.isalnum() for c in s)


DEFAULT = dict(                                  # 全部规则打开
    nfkc=True, t2s=True, lower=True, fold_sep=True,      # 文本折叠
    split_sep=True, split_boundary=True, strip_note=True,  # 切片段
    whole_frag=True, short_ascii=True, short_pos0=True, glued_prefix=True,  # 片段资格与边界
    strip_region=True, union_span=True, prune=True, dominant_demote=True, pair_table=True,  # 扫描与择一
    cjk2_pos0=False, cjk2_pos0_cats=(),                 # 守卫：2 字中文品牌片段只在位置 0 生效（全类目 / 指定类目）
)
FRESH_CATS = ("生鲜果蔬", "冷藏食品", "冷饮冻食", "门店物料")
TEXT_FLAGS = ("nfkc", "t2s", "lower", "fold_sep")


def brand_frags(brand: str, cfg: dict) -> list[str]:
    """品牌名 → 去重、规范化、够格参与召回的片段。
      'VTech/伟易达' → ['vtech', '伟易达', 'vtech伟易达']（斜杠拆 + 整段）
      'I lovebaking恒芙' → 中英边界再切出 '恒芙'
      'M&Ms'        → ['mms']（整段去符号）
      '阳光（茶）'   → ['阳光']（括注剥掉）
      'U9' 'a1' 'X11' → ['u9', 'a1', 'x11']（短英文，只在位置 0 可召回）"""
    seen, out = set(), []
    base = brand.strip()
    if cfg["strip_note"]:
        base = _NOTE_RE.sub("", base).strip() or base
    segs = [x.strip() for x in _BRAND_SEP_RE.split(base) if x.strip()] if cfg["split_sep"] else [base]
    raws: list[str] = []
    for seg in segs:
        if cfg["split_boundary"]:
            raws.extend(x.strip() for x in _ASCII_CJK_RE.sub(SEP, seg).split(SEP) if x.strip())
        raws.append(seg)
    if cfg["whole_frag"] and cfg["split_sep"] and len(segs) > 1:
        raws.append(base)                              # M&Ms → mms；VTech/伟易达 → vtech伟易达
    for raw in dict.fromkeys(raws):
        f = fold(raw, **{k: cfg[k] for k in TEXT_FLAGS}).compact
        if not f or f in seen or f in _STOP:
            continue
        if cjk_len(f) >= 2 or letters(f) >= 4 or (cfg["short_ascii"] and ascii_alnum(f) >= 2):
            seen.add(f)
            out.append(f)
    return out


# ============================================================ 扫描（线性版，便于对照）
def all_index(hay: str, needle: str) -> list[int]:
    out, start = [], 0
    while True:
        k = hay.find(needle, start)
        if k < 0:
            return out
        out.append(k)
        start = k + 1


class Index:
    """片段索引。线性版 = 按首字分桶后逐片段找子串；AC 版 = Aho-Corasick 自动机。"""

    def __init__(self, frag_brands: dict[str, set], *, automaton=True):
        self.frag_brands = frag_brands
        self.by_first: dict[str, list] = defaultdict(list)
        for f, bs in frag_brands.items():
            self.by_first[f[0]].append((f, bs))
        self.automaton = None
        if automaton:
            self.automaton = self._build_ac(frag_brands)

    @staticmethod
    def _build_ac(patterns) -> dict:
        goto: dict = {0: {}}
        fail = [0]
        out = [set()]
        for p in patterns:
            s = 0
            for ch in p:
                nxt = goto[s].get(ch)
                if nxt is None:
                    nxt = len(goto)
                    goto[s][ch] = nxt
                    goto[nxt] = {}
                    fail.append(0)
                    out.append(set())
                s = nxt
            out[s].add(p)
        queue = []
        for ch, s in goto[0].items():
            fail[s] = 0
            queue.append(s)
        head = 0
        while head < len(queue):
            s = queue[head]
            head += 1
            for ch, t in goto[s].items():
                queue.append(t)
                f = fail[s]
                while f and ch not in goto[f]:
                    f = fail[f]
                fail[t] = goto[f][ch] if ch in goto[f] and goto[f][ch] != t else 0
                out[t] |= out[fail[t]]
        return {"goto": goto, "fail": fail, "out": out}

    def scan(self, fd: Folded, short: set, cfg: dict, *, use_ac=True) -> dict[str, tuple[int, int]]:
        """返回 {品牌: 折叠区间}。同一品牌多个片段命中 → 取并集区间。"""
        cands: list[tuple[str, set]] = []
        if use_ac and self.automaton:
            ac, s, text = self.automaton, 0, fd.compact
            goto, fail, outp = ac["goto"], ac["fail"], ac["out"]
            for i, ch in enumerate(text):
                while s and ch not in goto[s]:
                    s = fail[s]
                s = goto[s].get(ch, 0)
                if outp[s]:
                    for p in outp[s]:
                        cands.append((i - len(p) + 1, p))
        else:
            for ch in set(fd.compact):
                for f, _bs in self.by_first.get(ch, ()):
                    for cs in ([0] if f in short else all_index(fd.compact, f)):
                        cands.append((cs, f))
        spans: dict[str, list[int]] = {}
        done: set = set()
        for cs, p in sorted(cands):                     # 每个片段取最靠前的合法位置
            if p in done or (p in short and cs != 0):   # 短英文只认位置 0
                continue
            span = fd.check(p, cs, glued_prefix=cfg["glued_prefix"])
            if not span:
                continue
            done.add(p)
            for b in self.frag_brands[p]:
                s0 = spans.setdefault(b, [span[0], span[1]])
                if cfg["union_span"]:
                    s0[0], s0[1] = min(s0[0], span[0]), max(s0[1], span[1])
                elif span[0] < s0[0]:
                    s0[0], s0[1] = span[0], span[1]
        return {b: tuple(s) for b, s in spans.items()}


# ============================================================ 择一
def prune(hits: dict) -> dict:
    """区间被别的品牌完全包住的丢掉（利奥 ⊂ 奥利奥；只命中 hotmaxx 的兄弟品牌 ⊂ hotmaxx+超值）。"""
    kept = {}
    for b, (s, e) in sorted(hits.items(), key=lambda kv: (-(kv[1][1] - kv[1][0]), kv[1][0])):
        if any(s >= s2 and e <= e2 and (s, e) != (s2, e2) for b2, (s2, e2) in kept.items()):
            continue
        kept[b] = (s, e)
    return kept


def order_cands(kept: dict) -> list:
    """候选排序：先按出现位置，再按区间长短，最后按名字——结果不随进程哈希种子变。"""
    return sorted(kept, key=lambda b: (kept[b][0], -(kept[b][1] - kept[b][0]), b))


def has_tie(kept: dict, span: tuple) -> bool:
    """同一区间有几个品牌并列（共片段、字典重复条目）。"""
    return sum(1 for s in kept.values() if s == span) > 1


def decide(hits: dict, own: Counter, co: Counter, pairs: dict, cfg: dict) -> tuple[str | None, str]:
    """返回 (选中的品牌 | None, 去向)。去向 ∈ 唯一 / 母子表 / 最前 / 歧义不猜 / 空。"""
    if not hits:
        return None, "空"
    kept = prune(hits) if cfg["prune"] else dict(hits)
    if cfg["dominant_demote"]:
        nd = {b: v for b, v in kept.items() if not (co[b] >= 3 and co[b] >= own[b])}
        if nd:                                         # 全是共生主导时不清空（联名 IP 自己的商品照样能认）
            kept = nd
    if len(kept) == 1:
        return next(iter(kept)), "唯一"
    cands = order_cands(kept)
    if has_tie(kept, kept[cands[0]]):
        return None, "歧义不猜"                          # 最前面的区间就有多个品牌并列：不猜
    if cfg["pair_table"]:
        for a, b in zip(cands, cands[1:]):
            if kept[a][1] == kept[b][0] and (a, b) in pairs:
                st = pairs[(a, b)]
                ratio = st["b"] / (st["a"] + st["b"])
                if ratio >= 0.8:
                    return b, "母子表"
                if ratio <= 0.2:
                    return a, "母子表"
    return cands[0], "最前"


def build_pairs(real, rows, hits_all) -> dict:
    """母子对表：相邻两个品牌 A|B 都被标注过为真值的次数。"""
    st: dict = defaultdict(lambda: {"a": 0, "b": 0})
    for i in real:
        r = rows[i]
        kept = prune(hits_all[i])
        if r["brand_name"] not in kept:
            continue
        if any(has_tie(kept, s) for s in kept.values()):
            continue                                   # 有并列区间的行不进表（谁跟谁相邻说不清）
        c = order_cands(kept)
        for a, b in zip(c, c[1:]):
            if kept[a][1] == kept[b][0] and r["brand_name"] in (a, b):
                st[(a, b)]["a" if r["brand_name"] == a else "b"] += 1
    return {k: v for k, v in st.items() if v["a"] + v["b"] >= 2}


# ============================================================ 主流程
def evaluate(rows, real, brands, own, cfg, *, use_ac=True, pairs=None):
    text_flags = {k: cfg[k] for k in TEXT_FLAGS}
    fds = [fold(_REGION_RE.sub("", r["good_name"]) if cfg["strip_region"] else r["good_name"], **text_flags)
           for r in rows]
    frag_brands: dict[str, set] = defaultdict(set)
    for b in brands:
        for f in brand_frags(b, cfg):
            frag_brands[f].add(b)
    short = {f for f in frag_brands if cjk_len(f) == 0 and letters(f) < 4} if cfg["short_pos0"] else set()
    idx = Index(frag_brands, automaton=use_ac)
    cjk2 = {f for f in frag_brands if len(f) == 2 and cjk_len(f) == 2} if (cfg["cjk2_pos0"] or cfg["cjk2_pos0_cats"]) else set()
    short_gate = short | cjk2
    hits_all = [idx.scan(fds[i], short_gate if (cfg["cjk2_pos0"] or rows[i]["cat1"] in cfg["cjk2_pos0_cats"]) else short,
                         cfg, use_ac=use_ac) for i in range(len(rows))]
    co = Counter()
    for i in real:
        for b in hits_all[i]:
            if b != rows[i]["brand_name"]:
                co[b] += 1
    if pairs is None and cfg["pair_table"]:
        pairs = build_pairs(real, rows, hits_all)
    return fds, frag_brands, idx, short, hits_all, co, (pairs or {})


def matrix(rows, real, hits_all, own, co, pairs, cfg) -> dict:
    m, route = Counter(), Counter()
    wrong_sel, wrong_rec, ambiguous = [], [], []
    for i in real:
        r = rows[i]
        p, how = decide(hits_all[i], own, co, pairs, cfg)
        route[how] += 1
        if p is None:
            m["留空"] += 1
            if how == "歧义不猜":
                ambiguous.append((r["id"], r["good_name"], r["brand_name"], sorted(prune(hits_all[i]))))
        elif p == r["brand_name"]:
            m["选对"] += 1
        elif r["brand_name"] in hits_all[i]:
            m["选错·真值在候选"] += 1
            wrong_sel.append((r["id"], r["good_name"], r["brand_name"], p))
        else:
            m["选错·真值没召回"] += 1
            wrong_rec.append((r["id"], r["good_name"], r["brand_name"], p))
    n = len(real)
    rec = sum(1 for i in real if rows[i]["brand_name"] in hits_all[i])
    by_route = Counter()                               # 去向 × 对错
    for i in real:
        p, how = decide(hits_all[i], own, co, pairs, cfg)
        by_route[(how, "留空" if p is None else "对" if p == rows[i]["brand_name"] else "错")] += 1
    placeholder = [i for i in range(len(rows)) if rows[i]["brand_name"] in PLACEHOLDER_BRANDS]   # 该留空的行
    ph_filled = [i for i in placeholder if decide(hits_all[i], own, co, pairs, cfg)[0] is not None]
    wrong = m["选错·真值在候选"] + m["选错·真值没召回"]
    return {"recall": rec, "recall_pct": rec / n, "correct": m["选对"], "correct_pct": m["选对"] / n,
            "wrong": wrong, "wrong_pct": wrong / n, "wrong_sel": m["选错·真值在候选"],
            "wrong_rec": m["选错·真值没召回"], "empty": m["留空"], "empty_pct": m["留空"] / n,
            "route": dict(route), "route_matrix": {f"{a}·{b}": v for (a, b), v in sorted(by_route.items())},
            "ph_filled": len(ph_filled), "ph_filled_rows": [(rows[i]["good_name"], decide(hits_all[i], own, co, pairs, cfg)[0])
                                                            for i in ph_filled],
            "wrong_sel_rows": wrong_sel, "wrong_rec_rows": wrong_rec, "ambiguous_rows": ambiguous}


def profile(rows) -> dict:
    """数据画像。方案里凡是说『数据里有/没有这种情况』，数字都从这里来。"""
    names = [r["good_name"] for r in rows]
    brands = {r["brand_name"] for r in rows if r["brand_name"] not in PLACEHOLDER_BRANDS}
    own_n = Counter(r["brand_name"] for r in rows)
    slash = [b for b in brands if "/" in b]
    note = sorted(b for b in brands if _NOTE_RE.search(b))
    trad = [r for r in rows if any(_c2s(c) != c for c in r["good_name"] + r["brand_name"])]
    trad_chars = Counter(c for r in trad for c in r["good_name"] + r["brand_name"] if _c2s(c) != c)
    dup = Counter(names)
    L = sorted(len(x) for x in names)
    region = [_REGION_RE.match(x) for x in names]
    market = re.compile(r"临期|特价|清仓|促销|秒杀|买一送|新老包装|包邮|爆款|限时")
    blind = re.compile(r"随机款|随机附赠|随机赠|隐藏概率|大隐藏|小隐藏|超隐藏|无隐藏")
    return {"rows": len(rows), "dup_names": sum(1 for v in dup.values() if v > 1),
            "len": {"min": L[0], "p50": L[len(L) // 2], "p95": L[int(len(L) * .95)], "p99": L[int(len(L) * .99)], "max": L[-1]},
            "region_prefix": sum(1 for m in region if m),
            "region_top": Counter(m.group(1) for m in region if m).most_common(10),
            "marketing": sum(1 for x in names if market.search(x)),
            "marketing_examples": [x for x in names if market.search(x)][:5],
            "blind_box": sum(1 for x in names if blind.search(x)),
            "cat1": Counter(r["cat1"] for r in rows).most_common(),
            "slash_brands": len(slash), "slash_rows": sum(own_n[b] for b in slash),
            "note_brands": note, "note_rows": sum(own_n[b] for b in note),
            "trad_rows": len(trad), "trad_top": trad_chars.most_common(8),
            "corp_suffix_brands": [b for b in brands if re.search(r"(公司|集团|有限公司)$", b)],
            "pending_brands": [b for b in brands if "待审核" in b],
            "placeholder_cat1": Counter(r["cat1"] for r in rows if r["brand_name"] in PLACEHOLDER_BRANDS).most_common(6)}


def t2s_phrase_side_effects(rows) -> list:
    """词组级繁转简（zhconv 整句转）相对字级转换多改了什么——方案里繁转简只用字级的依据。"""
    chg = Counter()
    ex = {}
    for r in rows:
        a = "".join(_c2s(c) for c in r["good_name"])
        b = convert(r["good_name"], "zh-cn")
        if a != b:
            # 逐字对齐（两边等长时才可比）
            if len(a) == len(b):
                for x, y in zip(a, b):
                    if x != y:
                        chg[(x, y)] += 1
                        ex.setdefault((x, y), r["good_name"])
            else:
                chg[("(长度变化)", "")] += 1
                ex.setdefault("(长度变化)", r["good_name"])
    return [(k, v, ex[k]) for k, v in chg.most_common()]


def wrong_reasons(rows, real, hits_all, own, co, pairs, cfg, frags_of) -> dict:
    """选错的每一行归一个原因：真值没被召回 / 被包含剪枝去掉 / 被共生降级去掉 / 留在候选里但选了别的；
    另标出『所选与真值是同一品牌的重复登记』。"""
    cat, ex = Counter(), defaultdict(list)
    for i in real:
        r, h = rows[i], hits_all[i]
        p, how = decide(h, own, co, pairs, cfg)
        if p is None or p == r["brand_name"]:
            continue
        t = r["brand_name"]
        if t not in h:
            reason = "① 真值没召回，候选里只有别的品牌"
        elif t not in prune(h):
            reason = "② 真值被包含剪枝去掉"
        elif co[t] >= 3 and co[t] >= own[t]:
            reason = "③ 真值被共生降级去掉"
        else:
            reason = "④ 真值留在候选里，但择一选了别的"
        if set(frags_of.get(p, ())) & set(frags_of.get(t, ())):
            reason += "（与所选是同一品牌的重复登记）"
        cat[reason] += 1
        ex[reason].append((r["good_name"], t, p))
    return {"counts": dict(cat), "examples": {k: v[:20] for k, v in ex.items()}}


# ============================================================ 规格
_UNIT_RE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*(kg|g|ml|l|mm|cm|m|千克|公斤|克|毫升|升|片装|支装|粒装|条装|人装|片|张|粒|抽|枚|条|包|袋|瓶|支|个|只|卷|杯|块|份|把|双|辆|听|桶|罐|盒|套|对|本)(?![a-zA-Z])", re.I)
_DIM_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:mm|cm|m)(?![a-zA-Z])", re.I)
_RANGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[-~～至]\s*\d+(?:\.\d+)?(\s*(?:kg|g|ml|l|千克|克|毫升|升))(?![a-zA-Z])", re.I)
_BRACKET_RE = re.compile(r"[（(][^（()）]*[)）]")
_GIFT_RE = re.compile(r"(?:内)?赠[^，。]*$")
_MUL_RE = re.compile(r"\s*[*×xX＊]\s*")
_CANON = {"kg": "千克", "g": "克", "ml": "毫升", "l": "升", "公斤": "千克", "片装": "片", "支装": "支",
          "粒装": "粒", "条装": "条", "人装": "个"}


def spec_chains(name: str) -> list[list[tuple[float, str]]]:
    s = _GIFT_RE.sub("", _BRACKET_RE.sub(" ", name.replace("３", "3")))   # 括注（单果重）与赠品说明先摘掉
    s = _DIM_RE.sub(lambda m: " " * len(m.group(0)), s)                  # 尺寸挖掉
    s = _RANGE_RE.sub(lambda m: m.group(1) + m.group(2), s)              # 250-300g 取下限
    chains, i = [], 0
    while i < len(s):
        m = _UNIT_RE.match(s, i)
        if not m:
            i += 1
            continue
        parts = [(float(m.group(1)), m.group(2).lower())]
        j = m.end()
        while True:
            mm = _MUL_RE.match(s, j)
            if not mm:
                break
            m2 = _UNIT_RE.match(s, mm.end())
            if m2:
                parts.append((float(m2.group(1)), m2.group(2).lower()))
                j = m2.end()
                continue
            m3 = re.match(r"\s*(\d+(?:\.\d+)?)(?![a-zA-Z])", s[mm.end():])
            if m3:
                parts.append((float(m3.group(1)), ""))
                j = mm.end() + m3.end()
                continue
            break
        chains.append(parts)
        i = j
    return chains


def _canon(u: str) -> str:
    return _CANON.get(u.lower(), u)


def _norm(v: float, u: str) -> tuple[float, str]:
    if u == "毫升" and v >= 1000:
        return round(v / 1000, 4), "升"
    if u == "克" and v >= 1000:
        return round(v / 1000, 4), "千克"
    return v, u


def _base(v: float, u: str):
    return v * {"克": 1, "千克": 1000, "毫升": 1, "升": 1000}[u] if u in ("克", "千克", "毫升", "升") else None


def spec_rule(name: str):
    """含量链优先、多条相加（6g加19g加2g → 27）；没有含量链取最后一条计数链（8枚1盒 → 1盒）；
    链内连乘（1.8g*10 → 18）；毫升≥1000→升、克≥1000→千克；双/只/辆 → 个。"""
    chains = spec_chains(name)
    if not chains:
        return None
    content = [c for c in chains if _canon(c[0][1]) in ("克", "千克", "毫升", "升")]
    if content:
        total, first = 0.0, _canon(content[0][0][1])
        for c in content:
            p = math.prod(v for v, _ in c)
            total += _base(*_norm(p, _canon(c[0][1])))
        return _norm(total, "克" if first in ("克", "千克") else "毫升")
    c = chains[-1]
    u = _canon(c[-1][1] or c[0][1])
    return math.prod(v for v, _ in c), {"双": "个", "只": "个", "辆": "个"}.get(u, u)


def spec_eval(rows) -> dict:
    m = Counter()
    bad, miss = [], []
    for r in rows:
        try:
            tv, tu = float(r["spec"]), r["spec_unit"]
        except ValueError:
            continue
        got = spec_rule(r["good_name"])
        if got is None:
            m["抽不出"] += 1
            miss.append((r["good_name"], r["spec"], r["spec_unit"]))
        elif (abs(got[0] - tv) < 1e-6 and got[1] == tu) or (
                _base(*got) is not None and _base(tv, tu) is not None and abs(_base(*got) - _base(tv, tu)) < 1e-6):
            m["对"] += 1
        else:
            m["错"] += 1
            bad.append((r["good_name"], r["spec"], r["spec_unit"], f"{got[0]} {got[1]}"))
    n = sum(m.values())
    return {"n": n, "ok": m["对"], "wrong": m["错"], "miss": m["抽不出"], "ok_pct": m["对"] / n,
            "wrong_pct": m["错"] / n, "miss_pct": m["抽不出"] / n,
            "wrong_unit": Counter(x[2] for x in bad).most_common(), "bad": bad[:60], "miss_rows": miss[:30]}


# ============================================================ 留空行的三种救法
_SUFFIXES = ["股份有限公司", "有限公司", "公司", "集团", "食品", "啤酒", "饮料", "咖啡", "玩具", "文化", "饼家",
             "杂物社", "乳业", "药业", "科技", "茶", "酒"]


def mine_aliases(rows, brands, brand_frags_of, name_norm, *, min_support=2, min_precision=0.95):
    """别名挖掘（离线）：① 品牌片段去品类后缀（起亮食品 → 起亮）② 品牌片段与商品名开头的公共前缀（≥2 个汉字）。
    每个候选别名拿全量数据校验：以它开头的商品名 ≥ min_support 行，且这些行里 ≥ min_precision 与目标品牌同一家
    （同一品牌的重复登记算一家）。返回 (别名 → 品牌)。"""
    fam = {b: set(brand_frags_of(b)) for b in brands}

    def validate(alias, brand):
        hit_rows = [i for i in range(len(rows)) if name_norm(rows[i]).startswith(alias)]
        if not hit_rows:
            return 0, 0.0
        same = sum(1 for i in hit_rows if fam.get(rows[i]["brand_name"], set()) & fam[brand])
        return len(hit_rows), same / len(hit_rows)

    votes = defaultdict(Counter)
    for b in brands:
        for f in brand_frags_of(b):
            for suf in _SUFFIXES:
                if f.endswith(suf) and len(f) - len(suf) >= 2:
                    votes[f[:len(f) - len(suf)]][b] += 1
    for i in range(len(rows)):
        nm, b = name_norm(rows[i]), rows[i]["brand_name"]
        for f in brand_frags_of(b):
            k = 0
            while k < min(len(f), len(nm)) and f[k] == nm[k]:
                k += 1
            if 2 <= k < len(f):
                votes[f[:k]][b] += 1
    accepted = {}
    for alias, c in votes.items():
        brand = c.most_common(1)[0][0]
        support, precision = validate(alias, brand)
        if support >= min_support and precision >= min_precision:
            accepted[alias] = brand
    return accepted, len(votes)


def with_aliases(hits_all, empty, rows, accepted, name_norm):
    """别名只在前面的规则留空时才用：商品名以别名开头 → 该品牌进候选。"""
    out = [dict(h) for h in hits_all]
    used = 0
    for i in empty:
        nm = name_norm(rows[i])
        hits = {b: (0, len(a)) for a, b in accepted.items() if nm.startswith(a)}
        if len(hits) == 1:
            out[i] = hits
            used += 1
    return out, used


def rescue_alias(empty, rows, real, brands, brand_frags_of, name_norm):
    """留空行里别名能救回多少；以及别名若抢在精确匹配之前生效会改错多少。"""
    accepted, n_cand = mine_aliases(rows, brands, brand_frags_of, name_norm)
    uniq = []
    for i in empty:
        nm = name_norm(rows[i])
        a = next((a for a, b in accepted.items() if nm.startswith(a) and b == rows[i]["brand_name"]), None)
        if a:
            uniq.append((rows[i]["good_name"], rows[i]["brand_name"], a))
    fam = {b: set(brand_frags_of(b)) for b in brands}
    hurt = 0
    for i in real:
        if i in empty:
            continue
        nm = name_norm(rows[i])
        if any(nm.startswith(a) and not fam.get(rows[i]["brand_name"], set()) & fam[b] for a, b in accepted.items()):
            hurt += 1
    return {"candidates": n_cand, "accepted": len(accepted), "saved": len(uniq), "saved_rows": uniq[:40],
            "alias_sample": sorted(accepted.items())[:60], "hurt_if_first": hurt, "accepted_map": accepted}


def rescue_typo(empty, rows, brands, brand_frags_of, name_norm):
    """错别字容错：商品名开头片段与品牌片段（≥3 个汉字）编辑距离 ≤1。"""
    def edit(a, b):
        prev = list(range(len(b) + 1))
        for x in range(1, len(a) + 1):
            cur = [x]
            for y in range(1, len(b) + 1):
                cur.append(min(prev[y] + 1, cur[y - 1] + 1, prev[y - 1] + (a[x - 1] != b[y - 1])))
            prev = cur
        return prev[-1]
    saved = []
    for i in empty:
        nm = name_norm(rows[i])
        best = None
        for f in brand_frags_of(rows[i]["brand_name"]):
            if cjk_len(f) < 3:
                continue
            for L in (len(f) - 1, len(f), len(f) + 1):
                if 2 <= L <= len(nm) and edit(nm[:L], f) <= 1 and (best is None or L > best[0]):
                    best = (L, nm[:L], f)
        if best:
            saved.append((rows[i]["good_name"], rows[i]["brand_name"], best[1], best[2]))
    return saved


def rescue_lexical_vector(empty, rows, brands):
    """字面向量代理：字符 1~2 gram 余弦，top-1 是否等于真值，相似度能不能分开对错。
    （真实语义向量请用 向量召回验证-待跑.py 在能连模型源的机器上跑）"""
    def vec(s):
        v = Counter()
        s = s[:12]
        for k in (1, 2):
            v.update(s[j:j + k] for j in range(len(s) - k + 1))
        nrm = math.sqrt(sum(c * c for c in v.values())) or 1
        return {g: c / nrm for g, c in v.items()}
    bvec = [(b, vec(fold(b, **{k: True for k in TEXT_FLAGS}).compact)) for b in brands if cjk_len(b)]
    right, wrong = [], []
    for i in empty:
        if not cjk_len(rows[i]["brand_name"]):
            continue
        q = vec(fold(_REGION_RE.sub("", rows[i]["good_name"])).compact[:8])
        top = max(((sum(c * v.get(g, 0) for g, c in q.items()), b) for b, v in bvec), key=lambda x: x[0])
        (right if top[1] == rows[i]["brand_name"] else wrong).append(top[0])
    th = []
    for t in (0.4, 0.5, 0.6, 0.7):
        tp, fp = sum(s >= t for s in right), sum(s >= t for s in wrong)
        th.append({"th": t, "take": tp + fp, "right": tp, "wrong": fp, "precision": tp / (tp + fp) if tp + fp else 0})
    return {"n": len(right) + len(wrong), "top1_right": len(right), "top1_wrong": len(wrong), "thresholds": th,
            "right_sim": (round(min(right), 2), round(sorted(right)[len(right) // 2], 2), round(max(right), 2)) if right else None,
            "wrong_sim": (round(min(wrong), 2), round(sorted(wrong)[len(wrong) // 2], 2), round(max(wrong), 2)) if wrong else None}


# ============================================================ 入口
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("--dump")
    args = ap.parse_args()
    rows = load(args.dataset)
    N = len(rows)
    is_ph = [r["brand_name"] in PLACEHOLDER_BRANDS for r in rows]
    real = [i for i in range(N) if not is_ph[i]]
    brands = sorted({r["brand_name"] for r in rows if r["brand_name"] not in PLACEHOLDER_BRANDS})
    own = Counter(rows[i]["brand_name"] for i in range(N))
    out: dict = {"rows": N, "placeholder_rows": sum(is_ph), "real_rows": len(real), "brands": len(brands)}
    print(f"行数 {N}；占位品牌行 {sum(is_ph)}（{Counter(r['cat1'] for r, p in zip(rows, is_ph) if p).most_common(5)}）；"
          f"真实商品行 {len(real)}；去重品牌 {len(brands)}")
    print(f"品牌名形态：{Counter(('中英' if _CJK_RE.search(b) and re.search('[A-Za-z]', b) else '纯中' if _CJK_RE.search(b) else '纯英/数字') + ('+斜杠' if '/' in b else '') for b in brands).most_common()}")

    # ---------- Q0 数据画像 ----------
    print("\n" + "=" * 78)
    print("Q0 数据画像")
    print("=" * 78)
    pf = profile(rows)
    print(f"商品名长度 {pf['len']}；重复的商品名 {pf['dup_names']} 行")
    print(f"【产地】前缀 {pf['region_prefix']} 行，前 10：{pf['region_top']}")
    print(f"营销词（临期/特价/清仓/买一送…）{pf['marketing']} 行：{pf['marketing_examples']}")
    print(f"盲盒词（随机款/隐藏概率…）{pf['blind_box']} 行")
    print("一级类目：", pf["cat1"])
    print(f"带斜杠的品牌 {pf['slash_brands']} 个（{sum(1 for _ in pf['slash_brands'] and []) or ''}共 {pf['slash_rows']} 行）；带括注的品牌 {len(pf['note_brands'])} 个"
          f"（{pf['note_rows']} 行）：{pf['note_brands']}；含繁体字的行 {pf['trad_rows']}（改动最多的字 {pf['trad_top']}）")
    print(f"以 公司/集团 结尾的品牌 {pf['corp_suffix_brands']}；带【待审核】的品牌 {pf['pending_brands']}")
    raw = sum(1 for r in rows if r["brand_name"] and r["brand_name"] in r["good_name"])
    raw_real = sum(1 for i in real if rows[i]["brand_name"] in rows[i]["good_name"])
    print(f"最朴素的做法（品牌全称是不是商品名的子串）：全部 {raw}/{N} = {raw/N:.1%}；真实商品 {raw_real}/{len(real)} = {raw_real/len(real):.1%}")
    out["profile"] = pf
    out["raw_substring"] = {"all": raw, "real": raw_real}

    # ---------- Q4 基线（全规则） ----------
    fds, frag_brands, idx, short, hits, co, pairs = evaluate(rows, real, brands, own, DEFAULT)
    base = matrix(rows, real, hits, own, co, pairs, DEFAULT)
    n = len(real)
    print("\n" + "=" * 78)
    print(f"Q2/Q4 全规则：品牌片段 {len(frag_brands)}，其中短英文（仅位置 0）{len(short)}；母子对表 {len(pairs)} 对")
    print("=" * 78)
    print(f"真值召回 {base['recall']}/{n} = {base['recall_pct']:.2%}")
    print(f"择一：选对 {base['correct']}（{base['correct_pct']:.2%}）  选错 {base['wrong']}（{base['wrong_pct']:.2%}；"
          f"真值在候选 {base['wrong_sel']} / 真值没召回 {base['wrong_rec']}）  留空 {base['empty']}（{base['empty_pct']:.2%}）")
    print(f"去向：{base['route']}")
    print(f"去向 × 对错：{base['route_matrix']}")
    multi = sum(1 for i in real if len(prune(hits[i])) >= 2)
    print(f"剪枝后仍有 ≥2 个品牌的行：{multi}（{multi/n:.1%}）")
    print(f"占位品牌 {sum(is_ph)} 行（该留空）里被填了品牌的：{base['ph_filled']} 行")
    for x in base["ph_filled_rows"][:12]:
        print("    ", x)
    at0 = sum(1 for i in real if rows[i]["brand_name"] in hits[i] and hits[i][rows[i]["brand_name"]][0] == 0)
    print(f"真值命中区间从位置 0 开始的：{at0}/{base['recall']} = {at0 / base['recall']:.1%}")
    out.update({"frags": len(frag_brands), "pairs": len(pairs), "base": {k: v for k, v in base.items() if not k.endswith("rows")},
                "multi_rows": multi, "truth_at_pos0": at0})

    # ---------- Q1 消融 ----------
    print("\n" + "=" * 78)
    print("Q1 消融：以全规则为基线，每次只关一项（真实商品行）")
    print("=" * 78)
    abl = []
    for label, off in [
        ("NFKC 全半角 / 康熙部首归一", {"nfkc": False}),
        ("繁转简", {"t2s": False}),
        ("英文小写", {"lower": False}),
        ("符号折叠为边界（改成直接删除）", {"fold_sep": False}),
        ("剥【产地】前缀", {"strip_region": False}),
        ("品牌名按 / & · 拆片段", {"split_sep": False}),
        ("中英粘连边界再切", {"split_boundary": False}),
        ("括注剥离（阳光（茶））", {"strip_note": False}),
        ("整段去符号片段（M&Ms → mms）", {"whole_frag": False}),
        ("短英文可召回（U9 / a1 / rio）", {"short_ascii": False}),
        ("位置 0 全大写胶着前缀", {"glued_prefix": False}),
        ("同一品牌多片段取并集区间", {"union_span": False}),
        ("包含剪枝", {"prune": False}),
        ("共生主导降级", {"dominant_demote": False}),
        ("母子对表", {"pair_table": False}),
    ]:
        cfg = {**DEFAULT, **off}
        *_x, h, c, pr = evaluate(rows, real, brands, own, cfg)
        if not cfg["pair_table"]:
            pr = {}
        m = matrix(rows, real, h, own, c, pr, cfg)
        lost_c, lost_r = base["correct"] - m["correct"], base["recall"] - m["recall"]
        wrong_d = m["wrong"] - base["wrong"]
        print(f"  关掉「{label}」 → 召回 {m['recall']:>5}（少 {lost_r:>4}）  选对 {m['correct']:>5}（少 {lost_c:>4}）  "
              f"选错 {m['wrong']:>3}（{'+' if wrong_d >= 0 else ''}{wrong_d}）  留空 {m['empty']:>4}")
        abl.append({"rule": label, "recall_lost": lost_r, "correct_lost": lost_c, "wrong_delta": wrong_d, "empty": m["empty"]})
    # 短英文放开到全位置的风险
    cfg = {**DEFAULT, "short_pos0": False}
    *_x, h, c, pr = evaluate(rows, real, brands, own, cfg)
    m_short = matrix(rows, real, h, own, c, pr, cfg)
    print(f"  短英文放开到全位置 → 召回 {m_short['recall']}（多 {m_short['recall'] - base['recall']}）  选对 {m_short['correct']}  "
          f"选错 {m_short['wrong']}（{'+' if m_short['wrong'] - base['wrong'] >= 0 else ''}{m_short['wrong'] - base['wrong']}）  留空 {m_short['empty']}")
    print("  词组级繁转简相对字级多改掉的字（所以只用字级）：")
    for (x, y), times, name in t2s_phrase_side_effects(rows)[:12]:
        print(f"    {x} → {y} ×{times}   例：{name}")
    out["ablation"] = abl

    print("\n  守卫实验：2 字中文品牌片段只在商品名位置 0 生效")
    print(f"  {'方案':<40} 召回     选对            选错  留空  占位行被填")
    guard_rows = []
    for label, g in [("不加守卫（基线）", {}),
                     ("全部类目都加", {"cjk2_pos0": True}),
                     ("只在 生鲜果蔬/冷藏食品/冷饮冻食/门店物料 类目加", {"cjk2_pos0_cats": FRESH_CATS}),
                     ("只在上述类目加 + 不做括注剥离", {"cjk2_pos0_cats": FRESH_CATS, "strip_note": False})]:
        cfg = {**DEFAULT, **g}
        *_x, h, c, pr = evaluate(rows, real, brands, own, cfg)
        m = matrix(rows, real, h, own, c, pr, cfg)
        print(f"  {label:<40} {m['recall']:>5}  {m['correct']:>5}（{m['correct_pct']:.2%}）  {m['wrong']:>4}  {m['empty']:>4}  {m['ph_filled']:>4}")
        guard_rows.append({"plan": label, "recall": m["recall"], "correct": m["correct"], "wrong": m["wrong"],
                           "empty": m["empty"], "ph_filled": m["ph_filled"]})
    out["guard"] = guard_rows
    out["short_ascii_everywhere"] = {k: m_short[k] for k in ("recall", "correct", "wrong", "empty")}

    # ---------- Q2 留空分解 ----------
    print("\n" + "=" * 78)
    print("Q2 留空行分解")
    print("=" * 78)

    def name_norm(r):
        return fold(_REGION_RE.sub("", r["good_name"]), **{k: True for k in TEXT_FLAGS}).compact

    frags_of = defaultdict(list, {b: brand_frags(b, DEFAULT) for b in brands})   # 占位品牌 → 空片段
    empty = [i for i in real if decide(hits[i], own, co, pairs, DEFAULT)[0] is None]
    cat, ex = Counter(), defaultdict(list)
    for i in empty:
        r = rows[i]
        frs = frags_of[r["brand_name"]] or [fold(r["brand_name"]).compact]
        if frs and all(cjk_len(f) == 0 for f in frs):
            k = "纯英文品牌"
        else:
            cov = max(len(set(f) & set(name_norm(r))) / max(1, len(set(f))) for f in frs if f)
            k = "字全在但不相邻" if cov == 1.0 else "一半以上字在" if cov >= 0.5 else "字面基本不在"
        cat[k] += 1
        ex[k].append((r["brand_name"], r["good_name"]))
    for k, v in cat.most_common():
        c = Counter(b for b, _ in ex[k])
        print(f"  {k}（{v}）：{len(c)} 个品牌，行数前 12 {c.most_common(12)}")
    print("  留空行的一级类目：", Counter(rows[i]["cat1"] for i in empty).most_common(8))
    out["empty_breakdown"] = dict(cat)

    # ---------- Q3 多品牌冲突 ----------
    print("\n" + "=" * 78)
    print("Q3 多品牌冲突与标注一致性")
    print("=" * 78)
    before, after = 0, 0
    for i in real:
        r, t = rows[i], hits[i].get(rows[i]["brand_name"])
        if not t:
            continue
        for b, s in prune(hits[i]).items():
            if b != r["brand_name"]:
                before += s[1] <= t[0]
                after += s[0] >= t[1]
    print(f"真值命中且别的品牌也命中：别的品牌在真值之前 {before} 处，在真值之后 {after} 处")
    amb = {k: v for k, v in pairs.items() if v["a"] and v["b"]}
    print(f"相邻品牌对（支持 ≥2 行）{len(pairs)} 对；两种真值都出现过的 {len(amb)} 对，"
          f"涉及 {sum(v['a'] + v['b'] for v in amb.values())} 行，任何确定性规则最少错 {sum(min(v['a'], v['b']) for v in amb.values())} 行：")
    for k, v in sorted(amb.items(), key=lambda kv: -(kv[1]["a"] + kv[1]["b"])):
        print(f"    {k[0]} | {k[1]} → 母品牌为真值 {v['a']} 行 / 子品牌为真值 {v['b']} 行")
    child = sorted(((k, v["b"]) for k, v in pairs.items() if v["a"] == 0), key=lambda x: -x[1])
    parent = sorted(((k, v["a"]) for k, v in pairs.items() if v["b"] == 0), key=lambda x: -x[1])
    print(f"标注一致·子品牌为真值 {len(child)} 对（前 8）：{[(a + '→' + b, n) for (a, b), n in child[:8]]}")
    print(f"标注一致·母品牌/联名方为真值 {len(parent)} 对（前 8）：{[(b + '←' + a, n) for (a, b), n in parent[:8]]}")
    ips = sorted([b for b in co if co[b] >= 3 and co[b] >= own[b]], key=lambda b: -co[b])
    print(f"共生主导品牌（共生 ≥3 行且 ≥ 自有行数）{len(ips)} 个，前 12：{[(b, own[b], co[b]) for b in ips[:12]]}")
    print(f"歧义不猜 {len(base['ambiguous_rows'])} 行（同一区间多个品牌并列）：")
    for x in base["ambiguous_rows"]:
        print("    ", x[1], "| 真值", x[2], "| 并列", x[3])
    out.update({"other_before": before, "other_after": after, "pairs": len(pairs),
                "inconsistent": {f"{a} | {b}": v for (a, b), v in amb.items()},
                "min_wrong_inconsistent": sum(min(v["a"], v["b"]) for v in amb.values()),
                "child_pairs": [(a, b, n) for (a, b), n in child], "parent_pairs": [(b, a, n) for (a, b), n in parent],
                "ip_like": [(b, own[b], co[b]) for b in ips], "ambiguous_rows": base["ambiguous_rows"]})

    # ---------- Q7 留空行的救法 ----------
    print("\n" + "=" * 78)
    print("Q7 留空行：别名挖掘 / 错别字容错 / 字面向量代理")
    print("=" * 78)
    ra = rescue_alias(empty, rows, real, brands, lambda b: frags_of[b], name_norm)
    print(f"别名挖掘：候选 {ra['candidates']}，通过校验（支持≥2、准确≥95%）{ra['accepted']}，救回留空 {ra['saved']} 行；"
          f"若抢在精确匹配之前生效会改错 {ra['hurt_if_first']} 行")
    print("   救回样例：", ra["saved_rows"][:6])

    print("\n" + "=" * 78)
    print("Q8 合并效果：规则 + 别名表 + 重复品牌条目按一家算（同一份数据既挖又评，偏乐观）")
    print("=" * 78)
    h2, used = with_aliases(hits, empty, rows, ra["accepted_map"], name_norm)
    fam = {b: set(frags_of[b]) for b in brands}

    def same_family(a, b):
        return a == b or bool(fam.get(a) & fam.get(b))
    m2, w2, route2 = Counter(), [], Counter()
    for i in real:
        r = rows[i]
        p, how = decide(h2[i], own, co, pairs, DEFAULT)
        route2[how] += 1
        if p is None:
            m2["留空"] += 1
        elif same_family(p, r["brand_name"]):
            m2["选对"] += 1
        else:
            m2["选错"] += 1
            w2.append((r["good_name"], r["brand_name"], p))
    print(f"别名生效 {used} 行；合并后：选对 {m2['选对']}（{m2['选对']/n:.2%}）  选错 {m2['选错']}（{m2['选错']/n:.2%}）  "
          f"留空 {m2['留空']}（{m2['留空']/n:.2%}）  去向 {dict(route2)}")
    rest = Counter()
    for i in real:
        if decide(h2[i], own, co, pairs, DEFAULT)[0] is not None:
            continue
        r = rows[i]
        frs = frags_of[r["brand_name"]]
        rest["名字里没有品牌字面（自有/门店物料/无品牌）" if any(
            k in r["brand_name"] for k in ("好特卖", "生鲜", "烘焙", "活动", "无品牌", "辰达")) or r["cat1"] == "门店物料"
            else "简称/中英名/缩写，别名没过校验" if frs else "其它"] += 1
    print(f"  仍留空的构成：{dict(rest)}")
    out["combined"] = {"alias_applied": used, "correct": m2["选对"], "correct_pct": m2["选对"] / n, "wrong": m2["选错"],
                       "wrong_pct": m2["选错"] / n, "empty": m2["留空"], "empty_pct": m2["留空"] / n, "rest": dict(rest)}
    rt = rescue_typo(empty, rows, brands, lambda b: frags_of[b], name_norm)
    print(f"编辑距离 ≤1：{len(rt)} 行（含缩写）", rt[:8])
    rv = rescue_lexical_vector(empty, rows, brands)
    print(f"字面 1~2 gram 余弦 top-1：命中真值 {rv['top1_right']} / 未命中 {rv['top1_wrong']}；"
          f"阈值实验 {[(t['th'], t['take'], t['right'], t['precision']) for t in rv['thresholds']]}")
    out.update({"alias": {k: v for k, v in ra.items() if k not in ("alias_sample", "accepted_map")}, "typo": rt,
                "lexical_vector": rv})

    # ---------- Q5 建索引 ----------
    print("\n" + "=" * 78)
    print("Q5 索引：AC 自动机 vs 逐片段找子串（本机 Python，片段数 = 本数据集品牌全集）")
    print("=" * 78)
    import tracemalloc
    tracemalloc.start()
    t0 = time.perf_counter()
    Index(frag_brands, automaton=True)
    t_build = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    t0 = time.perf_counter()
    for i in real:
        idx.scan(fds[i], short, DEFAULT, use_ac=True)
    t_ac = (time.perf_counter() - t0) / len(real) * 1000
    t0 = time.perf_counter()
    for i in real:
        idx.scan(fds[i], short, DEFAULT, use_ac=False)
    t_lin = (time.perf_counter() - t0) / len(real) * 1000
    t0 = time.perf_counter()
    for i in real:
        fd = fold(_REGION_RE.sub("", rows[i]["good_name"]), **{k: True for k in TEXT_FLAGS})
        decide(idx.scan(fd, short, DEFAULT, use_ac=True), own, co, pairs, DEFAULT)
    t_rule = (time.perf_counter() - t0) / len(real) * 1000
    t0 = time.perf_counter()
    for i in real:
        spec_rule(rows[i]["good_name"])
    t_spec = (time.perf_counter() - t0) / len(real) * 1000
    print(f"规则全链路（折叠 + 扫描 + 择一）单条 {t_rule:.3f} ms；规格解析单条 {t_spec:.3f} ms（本机 Python，不含 HTTP 与模型）")
    print(f"片段 {len(frag_brands)}：AC 构建 {t_build * 1000:.0f} ms、峰值内存 {peak / 1024 / 1024:.0f} MB；"
          f"单条扫描 AC {t_ac:.3f} ms / 逐片段找子串 {t_lin:.3f} ms（{t_lin / t_ac:.0f}×）")
    out["index"] = {"frags": len(frag_brands), "build_ms": round(t_build * 1000), "peak_mb": round(peak / 1024 / 1024),
                    "scan_ac_ms": round(t_ac, 3), "scan_linear_ms": round(t_lin, 3),
                    "rule_full_chain_ms": round(t_rule, 4), "spec_ms": round(t_spec, 4)}

    # ---------- Q6 规格 ----------
    print("\n" + "=" * 78)
    print("Q6 规格正则 vs spec / spec_unit 标签（全部 1 万行）")
    print("=" * 78)
    rs = spec_eval(rows)
    print(f"对 {rs['ok']}（{rs['ok_pct']:.2%}）  错 {rs['wrong']}（{rs['wrong_pct']:.2%}）  抽不出 {rs['miss']}（{rs['miss_pct']:.2%}）")
    print("  错例的标签单位：", rs["wrong_unit"])
    for x in rs["bad"][:10]:
        print("    错例：", *x)
    for x in rs["miss_rows"][:6]:
        print("    抽不出：", *x)
    out["spec"] = {k: v for k, v in rs.items() if k not in ("bad", "miss_rows")}

    # ---------- 选错明细 ----------
    print("\n" + "=" * 78)
    print("选错明细（全规则 + 母子对表）")
    print("=" * 78)
    for x in base["wrong_sel_rows"]:
        print("  真值在候选：", *x)
    for x in base["wrong_rec_rows"]:
        print("  真值没召回：", *x)
    out["wrong_sel_rows"] = base["wrong_sel_rows"]
    out["wrong_rec_rows"] = base["wrong_rec_rows"]
    wr = wrong_reasons(rows, real, hits, own, co, pairs, DEFAULT, frags_of)
    print("\n选错原因分解：")
    for k, v in sorted(wr["counts"].items(), key=lambda kv: -kv[1]):
        print(f"  {k}: {v} 行")
    out["wrong_reasons"] = wr

    if args.dump:
        with open(args.dump, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1, default=str)
        print("\nwritten", args.dump)
    return 0


if __name__ == "__main__":
    sys.exit(main())

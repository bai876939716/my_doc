"""相似匹配 · 向量召回验证（待跑）——在能连模型源的机器上跑，跑完把数字填回方案 v2 §8。

为什么没跑：写方案时的沙箱连不上 huggingface.co，模型下不到。方案里关于向量的结论
只有一条是实测的（字符 n-gram 这种「字面向量」top-1 命中 30/161、阈值分不开对错），
语义向量的召回率、误命中率以本脚本的输出为准，不要凭印象。

    pip install fastembed zhconv
    python3 向量召回验证-待跑.py 商品名品牌数据集-1万条-非超级仓-2026-12-05.json

它回答三个问题：
  V1 规则留空的行，向量 top-1 能对多少？相似度阈值能不能把对错分开？
  V2 规则已经唯一命中的行，向量 top-1 有多少和规则不一致？（向量若在线上抢着定品牌的误伤面）
  V3 跨语言别名（黑灯屋 ↔ HIDDEN WOOO、心彩滋 ↔ SANTREATS）向量能不能对上？
"""
from __future__ import annotations

import importlib.util
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("rules", HERE / "规则召回验证-1万条.py")
E = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(E)

MODELS = [                                            # 依次都跑；换成百炼 text-embedding 也行，改 embed 函数即可
    "BAAI/bge-small-zh-v1.5",                         # 中文，512 维，约 90 MB
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",   # 多语言，384 维，约 220 MB
]


def embed_all(model, texts: list[str]) -> list[list[float]]:
    return [list(v) for v in model.embed(texts, batch_size=64)]


def cos(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def main() -> int:
    rows = E.load(sys.argv[1])
    n = len(rows)
    is_ph = [r["brand_name"] in E.PLACEHOLDER_BRANDS for r in rows]
    real = [i for i in range(n) if not is_ph[i]]
    brands = sorted({r["brand_name"] for r in rows if r["brand_name"] not in E.PLACEHOLDER_BRANDS})
    own = Counter(r["brand_name"] for r in rows)
    cfg = E.DEFAULT
    text = {k: cfg[k] for k in E.TEXT_FLAGS}
    *_, hits, co, pairs = E.evaluate(rows, real, brands, own, cfg)
    frags = {b: E.brand_frags(b, cfg) for b in brands}

    def norm_name(s):
        return E.fold(E._REGION_RE.sub("", s), **text).compact

    empty = [i for i in real if E.decide(hits[i], own, co, pairs, cfg)[0] is None]
    unique = [i for i in real if E.decide(hits[i], own, co, pairs, cfg)[1] == "唯一"]
    print(f"真实商品 {len(real)} 行；规则留空 {len(empty)} 行；规则唯一命中 {len(unique)} 行")

    # 字典侧：每个品牌的几种写法各建一个向量（原名、中文片段、英文片段），命中任一写法都算命中该品牌
    keys: list[tuple[str, str]] = []
    for b in brands:
        keys.append((b, b))
        keys.extend((b, f) for f in frags[b])

    from fastembed import TextEmbedding
    for name in MODELS:
        print("\n" + "=" * 78)
        print(f"模型 {name}")
        print("=" * 78)
        model = TextEmbedding(model_name=name)
        dict_vec = embed_all(model, [k for _, k in keys])
        for label, head in (("商品名开头 8 个字", 8), ("整条商品名", 999)):
            queries = embed_all(model, [norm_name(rows[i]["good_name"])[:head] for i in empty])
            right, wrong = [], []
            for qi, i in enumerate(empty):
                truth = rows[i]["brand_name"]
                best = max(((cos(queries[qi], dv), b) for (b, _), dv in zip(keys, dict_vec)), key=lambda x: x[0])
                (right if best[1] == truth else wrong).append(best[0])
            print(f"\nV1 查询文本 = {label}：top-1 命中真值 {len(right)} / 未命中 {len(wrong)}")
            if right:
                right.sort()
                print(f"   命中时相似度 最小 {right[0]:.2f} / 中位 {right[len(right) // 2]:.2f} / 最大 {right[-1]:.2f}")
            if wrong:
                wrong.sort()
                print(f"   未命中时相似度 最小 {wrong[0]:.2f} / 中位 {wrong[len(wrong) // 2]:.2f} / 最大 {wrong[-1]:.2f}")
            for th in (0.5, 0.6, 0.7, 0.8, 0.9):
                tp, fp = sum(s >= th for s in right), sum(s >= th for s in wrong)
                prec = tp / (tp + fp) if tp + fp else 0
                print(f"   阈值 {th}：采纳 {tp + fp} 行，对 {tp}、错 {fp}，准确 {prec:.0%}")
        # V2：规则唯一命中的行，向量 top-1 与规则不一致的比例（抽前 2000 行省时间）
        sample = unique[:2000]
        queries = embed_all(model, [norm_name(rows[i]["good_name"])[:8] for i in sample])
        disagree = Counter()
        for qi, i in enumerate(sample):
            rule_brand = E.decide(hits[i], own, co, pairs, cfg)[0]
            best = max(((cos(queries[qi], dv), b) for (b, _), dv in zip(keys, dict_vec)), key=lambda x: x[0])
            if not (set(frags.get(best[1], ())) & set(frags.get(rule_brand, ()))):
                disagree["向量 top-1 ≠ 规则结果"] += 1
        print(f"\nV2 规则唯一命中的前 {len(sample)} 行里，向量 top-1 与规则结果不是同一家品牌的：{sum(disagree.values())}")
        # V3：跨语言别名点名核对
        probes = [("黑灯屋", "HIDDEN WOOO"), ("心彩滋", "SANTREATS"), ("Tims", "Tim Hortons"),
                  ("札幌", "三宝乐"), ("必恩贝", "B＆B/保宁"), ("瑞土莲", "lindt/瑞士莲")]
        for q, brand in probes:
            qv = list(model.embed([E.fold(q, **text).compact]))[0]
            target = [i for i, (b, _) in enumerate(keys) if b == brand]
            best = max(((cos(qv, dict_vec[i]), keys[i][1]) for i in range(len(keys))), key=lambda x: x[0])
            in_target = max(cos(qv, dict_vec[i]) for i in target) if target else 0
            print(f"V3 「{q}」→ 目标品牌 {brand!r} 相似度 {in_target:.2f}；全集 top-1 = {best[1]!r}（{best[0]:.2f}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

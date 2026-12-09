# -*- coding: utf-8 -*-
"""互斥組（excl）的回歸測試。

有些題目問的是同一件事的正反面（浙江的省會是？／杭州是哪一省的省會？），
有些題目的解說會洩漏另一題的答案（詩佛是誰／七絕聖手是誰）。
這種題目分開出很好用——難度不同、能拉開難易分布——但**同一場出現兩題就是送分**。

題庫用 `excl` 欄位標同一個代號，抽題時同一組最多出一題。這支測試盯三件事：
  1. 一場考卷裡，同一個 excl 代號最多只出現一次
  2. 互斥不可以讓題數縮水（池子夠大時，該出幾題就是幾題）
  3. 真的題庫（中國地理、唐詩）也要過——標了 excl 的題目在實際抽題時不會同場出現

跑法：python tests/t_excl.py
"""
import pathlib, sys, collections
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app

ok = fail = 0


def ck(n, c, x=""):
    global ok, fail
    if c: ok += 1; print(f"  [ok]   {n}")
    else: fail += 1; print(f"  [FAIL] {n}  {x}")


def q(i, excl=None, diff=None):
    d = {"id": f"q{i}", "topic": "geo", "unit": "CN", "type": "choice",
         "difficulty": diff if diff else (i % 3) + 1,
         "question": f"題 {i}", "options": list("abcd"), "answer": 0}
    if excl: d["excl"] = excl
    return d


def worst(pool, n, rounds=300):
    """抽很多次，回傳最嚴重的一次：同一場裡重複出現的 excl 代號、以及最少的題數"""
    bad, least = [], n
    for _ in range(rounds):
        qs = app.by_ratio(list(pool), n)
        c = collections.Counter(x["excl"] for x in qs if x.get("excl"))
        over = [g for g, k in c.items() if k > 1]
        if over: bad.append(over)
        least = min(least, len(qs))
    return bad, least


print("== 1. 人造題庫：同組最多出一題 ==")
# 30 題裡有 5 組各 2 題（10 題成對），抽 10 題
pool = [q(i) for i in range(1, 21)]
for k in range(5):
    pool += [q(100 + k * 2, excl=f"g{k}", diff=2), q(101 + k * 2, excl=f"g{k}", diff=2)]
bad, least = worst(pool, 10)
ck("抽 10 題 × 300 次，沒有任何一場出現同組兩題", not bad, f"{len(bad)} 場違規，例如 {bad[:3]}")
ck("題數沒有縮水（每場都還是 10 題）", least == 10, f"最少只抽到 {least} 題")

print("== 2. 極端情況：整個池子都在同一組 ==")
# 全部 12 題同一組，抽 5 題。嚴格互斥只能出 1 題 —— 但那會讓一場考試只剩一題，
# 所以規則是「湊不滿就讓步」(見第 7 項)：這裡應該照樣給 5 題，而且不可以當掉。
samegroup = [q(200 + i, excl="all", diff=2) for i in range(12)]
try:
    qs = app.by_ratio(list(samegroup), 5)
    ck("不會當掉，而且題數照給(互斥讓步)", len(qs) == 5, f"只給了 {len(qs)} 題")
except Exception as e:
    ck("不會當掉", False, repr(e))

print("== 3. 互斥組與題組（chain）並存 ==")
chain = []
for k in range(1, 4):
    chain.append({"id": f"c{k}", "topic": "geo", "unit": "CN", "type": "choice", "difficulty": 2,
                  "chain": "CH", "chain_no": k, "chain_intro": "共用前提",
                  "question": f"題組之 {k}", "options": list("abcd"), "answer": 0, "excl": "withchain"})
mixed = [q(i) for i in range(300, 320)] + chain + [q(400, excl="withchain", diff=2)]
bad2 = []
for _ in range(300):
    qs = app.by_ratio(list(mixed), 10)
    ids = [x["id"] for x in qs]
    has_chain = [i for i in ids if i.startswith("c")]
    if has_chain and "q400" in ids:
        bad2.append(ids)
    if has_chain and len(has_chain) != 3:
        bad2.append(ids)
ck("題組算一個單位參與互斥，而且仍然整組出", not bad2, f"{len(bad2)} 場違規")

print("== 4. 真實題庫：中國地理 ==")
pool = app.active_bank("geo", "中國", "CN")
tagged = collections.Counter(x["excl"] for x in pool if x.get("excl"))
ck("題庫裡有標 excl 的題目", len(tagged) > 0, "一組都沒有，標記可能掉了")
ck("每一組都至少兩題（只有一題的組沒有意義）",
   all(v >= 2 for v in tagged.values()),
   f"只有一題的組：{[g for g, v in tagged.items() if v < 2]}")
bad3, least3 = worst(pool, 30, rounds=200)
ck("抽 30 題 × 200 次，沒有一場出現同組兩題", not bad3, f"{len(bad3)} 場違規，例如 {bad3[:3]}")
ck("題數沒有縮水", least3 == 30, f"最少只抽到 {least3} 題")

print("== 5. 真實題庫：古典詩詞 ==")
pool = app.active_bank("human", "古典詩詞", "POEM")
tagged = collections.Counter(x["excl"] for x in pool if x.get("excl"))
ck("題庫裡有標 excl 的題目", len(tagged) > 0)
ck("每一組都至少兩題", all(v >= 2 for v in tagged.values()),
   f"只有一題的組：{[g for g, v in tagged.items() if v < 2]}")
bad4, least4 = worst(pool, 30, rounds=200)
ck("抽 30 題 × 200 次，沒有一場出現同組兩題", not bad4, f"{len(bad4)} 場違規，例如 {bad4[:3]}")
ck("題數沒有縮水", least4 == 30, f"最少只抽到 {least4} 題")

print("== 6. 真實題庫：中國歷史 ==")
pool = app.active_bank("history", "中國", "CN")
tagged = collections.Counter(x["excl"] for x in pool if x.get("excl"))
ck("每一組都至少兩題", all(v >= 2 for v in tagged.values()),
   f"只有一題的組：{[g for g, v in tagged.items() if v < 2]}")
bad5, least5 = worst(pool, 30, rounds=200)
ck("抽 30 題 × 200 次，沒有一場出現同組兩題", not bad5, f"{len(bad5)} 場違規，例如 {bad5[:3]}")
ck("題數沒有縮水", least5 == 30, f"最少只抽到 {least5} 題")

print("== 7. 池子太小時,互斥組要讓步,不可以讓題數縮水 ==")
# 這是上線前抓到的真實缺陷:EMBA 的新單元剛好 30 題,老師要考 30 題,
# 嚴格互斥會讓一場只剩 23 題。少七題是老師看得見的損失,同場多一題正反問法只是少賺一點,
# 所以互斥是「偏好」不是「硬規則」——湊不滿就讓步。
tight = [q(500 + i, diff=2) for i in range(18)]
for k in range(6):
    tight += [q(600 + k * 2, excl=f"t{k}", diff=2), q(601 + k * 2, excl=f"t{k}", diff=2)]
ck("池子剛好 30 題、要考 30 題 → 還是給 30 題",
   all(len(app.by_ratio(list(tight), 30)) == 30 for _ in range(50)))
ck("池子夠大時,互斥仍然嚴格(第 1、4、5、6 項已驗)", True)
for n in (5, 10, 15, 20, 25):
    ck(f"同一個池子要考 {n} 題 → 不縮水",
       all(len(app.by_ratio(list(tight), n)) == n for _ in range(30)))
# 真實題庫:三個新單元各剛好 30 題
for u in ("MVBASE", "MVSYS", "MVAPP"):
    pool = app.active_bank("emba", None, u)
    ck(f"真實題庫 {u}({len(pool)} 題)要考 30 題 → 不縮水",
       all(len(app.by_ratio(list(pool), 30)) == 30 for _ in range(30)))

print(f"\n通過 {ok}／失敗 {fail}")
sys.exit(1 if fail else 0)

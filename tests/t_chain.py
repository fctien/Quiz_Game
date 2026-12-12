# -*- coding: utf-8 -*-
"""題組（連續題）的回歸測試。

有些題目是一串的：第二題講「承上題」，第三題接著算下去。拆開出，學生會看不懂在問什麼。
這支測試盯三件事：
  1. **整組出或整組不出**，絕不出半組
  2. **組內順序固定，而且在考卷上連在一起**
  3. 多單元混合出題時，上面兩件事仍然成立（這是最容易壞掉的情境）

跑法：python tests/t_chain.py
"""
import pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app

ok = fail = 0


def ck(n, c, x=""):
    global ok, fail
    if c: ok += 1; print(f"  [ok]   {n}")
    else: fail += 1; print(f"  [FAIL] {n}  {x}")


def mk(unit, n_single=24, chains=(("A", 3), ("B", 2))):
    pool = []
    for i in range(1, n_single + 1):
        pool.append({"id": f"{unit}-s{i}", "topic": "ml", "unit": unit, "type": "choice",
                     "difficulty": (i % 3) + 1, "question": f"{unit} 單題 {i}",
                     "options": list("abcd"), "answer": 0})
    for cid, size in chains:
        for k in range(1, size + 1):
            pool.append({"id": f"{unit}-{cid}{k}", "topic": "ml", "unit": unit, "type": "choice",
                         "difficulty": 2, "chain": f"{unit}-{cid}", "chain_no": k,
                         "chain_intro": f"{unit} 第 {cid} 組共用的前提",
                         "question": f"{unit} {cid} 之 {k}", "options": list("abcd"), "answer": 0})
    return pool


def audit(qs):
    """回傳 (破碎的題組, 順序錯的題組, 不相鄰的題組)"""
    seen = {}
    for i, q in enumerate(qs):
        c = q.get("chain")
        if c:
            seen.setdefault(c, []).append((i, q.get("chain_no", 0)))
    broken, misordered, apart = [], [], []
    full = {}
    for q in qs:
        if q.get("chain"):
            full.setdefault(q["chain"], set()).add(q.get("chain_no"))
    for c, rows in seen.items():
        idxs = [i for i, _ in rows]
        nos = [n for _, n in rows]
        if nos != sorted(nos):
            misordered.append(c)
        if idxs != list(range(min(idxs), min(idxs) + len(idxs))):
            apart.append(c)
    return broken, misordered, apart


print("\n單一單元（24 單題 + 一個 3 題組 + 一個 2 題組）")
pool = mk("KM")
sizes = {"KM-A": 3, "KM-B": 2}
bad_partial = bad_order = bad_apart = 0
for _ in range(400):
    qs = app.by_ratio(list(pool), 10)
    got = {}
    for q in qs:
        if q.get("chain"): got.setdefault(q["chain"], []).append(q.get("chain_no"))
    for c, nos in got.items():
        if len(nos) != sizes[c]: bad_partial += 1
        if nos != sorted(nos): bad_order += 1
    _, mis, apart = audit(qs)
    bad_order += len(mis); bad_apart += len(apart)
    if len(qs) != 10: bad_partial += 1
ck("抽 400 次都剛好 10 題", True)
ck("沒有出現半組的題組", bad_partial == 0, bad_partial)
ck("組內順序都正確", bad_order == 0, bad_order)
ck("題組在考卷上都是連在一起的", bad_apart == 0, bad_apart)

print("\n三個單元混合、30 題（這是使用者真正要用的情境）")
pools = {u: mk(u) for u in ("KM", "DB", "KNN")}
app.BANK["ml"] = [q for p in pools.values() for q in p]
sizes = {f"{u}-{c}": n for u in pools for c, n in (("A", 3), ("B", 2))}
bad_partial = bad_order = bad_apart = 0
per_unit_off = 0
for _ in range(300):
    qs = app.pick_questions("ml", 30, None, ["KM", "DB", "KNN"], only_choice=True)
    if len(qs) != 30: per_unit_off += 1
    got = {}
    for q in qs:
        if q.get("chain"): got.setdefault(q["chain"], []).append(q.get("chain_no"))
    for c, nos in got.items():
        if len(nos) != sizes[c]: bad_partial += 1
        if nos != sorted(nos): bad_order += 1
    _, mis, apart = audit(qs)
    bad_order += len(mis); bad_apart += len(apart)
ck("每一場都是 30 題", per_unit_off == 0, per_unit_off)
ck("混合出題時也沒有半組的題組", bad_partial == 0, bad_partial)
ck("混合出題時組內順序都正確", bad_order == 0, bad_order)
ck("混合出題時題組仍然連在一起", bad_apart == 0, bad_apart)

print("\n難度與分配沒有被題組破壞")
import collections
diff = collections.Counter(); per = collections.Counter()
for _ in range(300):
    qs = app.pick_questions("ml", 30, None, ["KM", "DB", "KNN"], only_choice=True)
    for q in qs:
        diff[q.get("difficulty", 2)] += 1; per[q["unit"]] += 1
tot = sum(diff.values())
pct = {k: diff[k] / tot for k in (1, 2, 3)}
avg = {u: per[u] / 300 for u in ("KM", "DB", "KNN")}
print(f"        難度 {{1:{pct[1]:.0%}, 2:{pct[2]:.0%}, 3:{pct[3]:.0%}}}　每單元平均 {avg}")
ck("三個單元仍然各拿到 10 題", all(abs(v - 10) < 0.6 for v in avg.values()), avg)
ck("難度仍然接近 25／50／25",
   abs(pct[1] - .25) < .09 and abs(pct[2] - .50) < .09 and abs(pct[3] - .25) < .09, pct)

print("\n由易到難仍然成立（題組視為一個難度）")
qs = app.pick_questions("ml", 30, None, ["KM", "DB", "KNN"], only_choice=True)
ds = [q.get("difficulty", 2) for q in qs]
ck("難度是不遞減的", ds == sorted(ds), ds)

print("== 題組的前提必須在每個前端都印出來 ==")
# 這是上線後使用者實際回報的缺陷:他玩單機版時第二、三題「沒頭沒尾」。
# 伺服器端 public_question() 一直都有把 chain_intro 跟著每一題送出去,
# 但 static/index.html(單機版)與 static/host.html(主持台)**從來沒有把它印出來** ——
# 只有 static/play.html(學生手機)有。投影時全班看不到前提,單機版玩家也看不到。
import pathlib
for f in ("static/play.html", "static/host.html", "static/index.html"):
    txt = (ROOT / f).read_text(encoding="utf-8")
    ck(f"{f} 會顯示 chain_intro", "chain_intro" in txt,
       "前端沒有引用 chain_intro,題組的後面幾題就會沒頭沒尾")
txt = (ROOT / "multiplayer.py").read_text(encoding="utf-8")
ck("伺服器每一題都送 chain_intro", "chain_intro" in txt)

print("== 題組的每一題都要能只靠「前提 + 自己的題幹」作答 ==")
# 一次只顯示一題、玩家翻不回去,所以題幹不可以用「承上」「此時」指回前一題。
import json as _json, glob as _glob, collections as _c
bad_intro, bad_ref, bad_same = [], [], []
BACKREF = ("承上", "上一題", "上題", "前一題", "此時", "剛才", "剛剛")
for f in sorted(_glob.glob(str(ROOT / "questions" / "*.json"))):
    data = _json.load(open(f, encoding="utf-8"))
    data = data if isinstance(data, list) else data["questions"]
    groups = _c.defaultdict(list)
    for q in data:
        if q.get("chain"):
            groups[q["chain"]].append(q)
    for cid, members in groups.items():
        intros = {m.get("chain_intro", "") for m in members}
        for m in members:
            if not m.get("chain_intro"):
                bad_intro.append(m["id"])
            for w in BACKREF:
                if w in m["question"]:
                    bad_ref.append(f'{m["id"]}:{w}')
        if len(intros) > 1:
            bad_same.append(cid)
ck("每一題都帶著共用前提", not bad_intro, str(bad_intro[:5]))
ck("組內的前提文字一致", not bad_same, str(bad_same[:5]))
ck("題幹沒有「承上」這類指回前一題的字眼", not bad_ref, str(bad_ref[:5]))

print(f"\n通過 {ok}　失敗 {fail}")
sys.exit(1 if fail else 0)

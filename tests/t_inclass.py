# -*- coding: utf-8 -*-
"""課堂題（inclass）的回歸測試。

有一批題目的題幹指向課堂上剛放過的動畫、圖表或手算示範
（「動畫範例的 45 顆水果用了哪兩個特徵」「對照表中，ResNet 的 Top-5 錯誤率是多少」）。
老師單選那一個單元、剛放完動畫就考，這種題目很好用；
可是一旦混單元、不分單元或拿去單人練習，學生看不到那張圖，就變成沒頭沒尾的題目。

所以題庫用 `inclass: true` 標起來，規則只在抽題這一層：
  **只有「主持台 + 單選一個單元」才出，其餘場合一律不抽。**
一題都沒刪、題幹也沒改 —— 這支測試就是在盯這條規則不被繞過。

盯六件事：
  1. 單人練習端點（allow_inclass 預設 False）永遠不抽課堂題
  2. 主持台單選一個單元 → 抽得到課堂題
  3. 主持台複選單元（by_units）→ 抽不到課堂題
  4. 主持台不分單元 → 抽不到課堂題
  5. 排除課堂題之後，每個有課堂題的單元都還要 ≥ 一場最低題數
  6. 單機版 static/index.html 的抽題也要過濾掉 inclass（和伺服器同一條規則）

跑法：python tests/t_inclass.py
"""
import pathlib, sys, collections, json, re
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app

ok = fail = 0


def ck(n, c, x=""):
    global ok, fail
    if c: ok += 1; print(f"  [ok]   {n}")
    else: fail += 1; print(f"  [FAIL] {n}  {x}")


def q(i, inclass=False, unit="W1", diff=None):
    d = {"id": f"q{i}", "topic": "ml", "unit": unit, "type": "choice",
         "difficulty": diff if diff else (i % 3) + 1,
         "question": f"題 {i}", "options": list("abcd"), "answer": 0}
    if inclass: d["inclass"] = True
    return d


print("\n== 1. drop_inclass 本身 ==")
pool = [q(1), q(2, inclass=True), q(3), q(4, inclass=True)]
left = app.drop_inclass(pool)
ck("拿掉兩題課堂題", len(left) == 2 and all(not x.get("inclass") for x in left),
   [x["id"] for x in left])
ck("沒標的一題都沒少", {x["id"] for x in left} == {"q1", "q3"})
ck("原本的 list 沒被就地改掉", len(pool) == 4)
ck("沒有 inclass 的題庫完全不受影響",
   len(app.drop_inclass([q(i) for i in range(20)])) == 20)

print("\n== 2. 真的題庫：課堂題的分布 ==")
marked = collections.defaultdict(list)
for t, bank in app.BANK.items():
    for x in bank:
        if x.get("inclass"):
            marked[(t, x.get("unit") or "-")].append(x["id"])
ck("題庫裡確實有課堂題", sum(len(v) for v in marked.values()) > 0,
   sum(len(v) for v in marked.values()))
ck("課堂題都標在有單元的題目上", all(k[1] != "-" for k in marked), list(marked))

print("\n== 3. 排除之後每個單元還夠開一場 ==")
thin = []
for (t, u), got in sorted(marked.items()):
    rest = len(app.drop_inclass(app.active_bank(t, None, u)))
    if rest < app.COUNTS_MIN:
        thin.append((t, u, rest))
ck(f"每個有課堂題的單元扣掉之後都 ≥ {app.COUNTS_MIN} 題", not thin, thin)

print("\n== 4. 單人練習永遠不抽課堂題 ==")
bad = []
for (t, u), got in sorted(marked.items()):
    for _ in range(40):
        qs = app.pick_questions(t, 30, None, u)          # allow_inclass 預設 False
        hit = [x["id"] for x in qs if x.get("inclass")]
        if hit: bad.append((t, u, hit)); break
ck("單選單元也不抽（單人練習端點）", not bad, bad[:3])
bad = []
for t in sorted({k[0] for k in marked}):
    for _ in range(40):
        qs = app.pick_questions(t, 30, None, None)
        hit = [x["id"] for x in qs if x.get("inclass")]
        if hit: bad.append((t, hit)); break
ck("不分單元也不抽", not bad, bad[:3])

print("\n== 5. 主持台單選一個單元 → 抽得到 ==")
hits = {}
for (t, u), got in sorted(marked.items()):
    seen = set()
    for _ in range(80):
        qs = app.pick_questions(t, 30, None, u, only_choice=True, allow_inclass=True)
        seen |= {x["id"] for x in qs if x.get("inclass")}
    hits[(t, u)] = seen
never = [k for k, v in hits.items() if not v]
ck("每個單元在主持台單選時都抽得到課堂題", not never, never)
# 單元題數剛好等於 30 的話，一場 30 題會把整個單元抽完 → 應該全部出現
full = [(k, sorted(set(marked[k]) - hits[k]))
        for k in marked if len(app.active_bank(k[0], None, k[1])) <= 30]
miss = [x for x in full if x[1]]
ck("單元題數 ≤ 30 時，課堂題全部都會被抽到", not miss, miss[:3])

print("\n== 6. 主持台複選單元 → 不抽 ==")
by_topic = collections.defaultdict(list)
for t, u in marked: by_topic[t].append(u)
bad = []
for t, us in sorted(by_topic.items()):
    if len(us) < 2: continue
    pair = sorted(us)[:2]
    for _ in range(40):
        qs = app.pick_questions(t, 30, None, pair, only_choice=True, allow_inclass=True)
        hit = [x["id"] for x in qs if x.get("inclass")]
        if hit: bad.append((t, pair, hit)); break
ck("複選兩個單元時抽不到課堂題", not bad, bad[:3])
bad = []
for t, us in sorted(by_topic.items()):
    if len(us) < 3: continue
    trio = sorted(us)[:3]
    for _ in range(40):
        qs = app.pick_questions(t, 30, None, trio, only_choice=True, allow_inclass=True)
        hit = [x["id"] for x in qs if x.get("inclass")]
        if hit: bad.append((t, trio, hit)); break
ck("複選三個單元時抽不到課堂題", not bad, bad[:3])
bad = []
for t in sorted(by_topic):
    for _ in range(40):
        qs = app.pick_questions(t, 30, None, None, only_choice=True, allow_inclass=True)
        hit = [x["id"] for x in qs if x.get("inclass")]
        if hit: bad.append((t, hit)); break
ck("主持台不分單元時也抽不到課堂題", not bad, bad[:3])

print("\n== 7. 課堂題不會讓題數縮水 ==")
shrink = []
for (t, u), got in sorted(marked.items()):
    avail = len(app.drop_inclass(app.active_bank(t, None, u)))
    want = min(30, avail)
    for _ in range(20):
        n = len(app.pick_questions(t, want, None, u, only_choice=True))
        if n < want: shrink.append((t, u, want, n)); break
ck("單人練習該出幾題就是幾題", not shrink, shrink[:3])

print("\n== 8. 單機版 static/index.html 同一條規則 ==")
src = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
ck("抽題有過濾 inclass", re.search(r"filter\(\s*q\s*=>\s*!q\.inclass\s*\)", src) is not None)
ck("過濾寫在 start() 的題池裡", "!q.inclass" in src.split("const singles")[0])
sa = ROOT / "standalone.html"
if sa.exists():
    s2 = sa.read_text(encoding="utf-8")
    ck("standalone.html 也有過濾（記得跑 build_standalone.py）", "!q.inclass" in s2)
    ck("standalone.html 確實含有課堂題資料（才需要過濾）", '"inclass"' in s2 or "'inclass'" in s2)

print(f"\n{'='*48}\n  通過 {ok} 項，失敗 {fail} 項\n{'='*48}")
sys.exit(1 if fail else 0)

# -*- coding: utf-8 -*-
"""計算題自動放寬作答時間（calc）＋ 連續題一定整組出的回歸測試。

15 秒對觀念題夠用,對計算題不夠 —— 學生在手機上要動筆算幾步,時間到了只能猜,
題目就白出了。所以計算題標 `calc: true`,作答時間自動放寬到 CALC_TIME(30 秒)。
規則只在「這一題給幾秒」這一層:題目一題沒改、分數算法沒改、老師設更長就以老師的為準。

盯的事:
  1. q_limit 的四種情況:普通題、計算題、排序題、老師把時間設得比 30 秒更長
  2. 搶答模式(不限時)不受影響
  3. 考坊是「逐題」算秒數的 —— 同一場裡計算題和觀念題可以不同
  4. 單人練習端點真的會放寬(計算題第 20 秒交卷不算逾時,普通題會)
  5. 單機版 static/index.html 用同一條規則
  6. 連續題(chain)永遠整組出,而且沒有「沒標 chain 卻說承上題」的孤兒題

跑法：python tests/t_calc.py
"""
import pathlib, sys, re, json, time, collections
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import app, multiplayer

ok = fail = 0


def ck(n, c, x=""):
    global ok, fail
    if c: ok += 1; print(f"  [ok]   {n}")
    else: fail += 1; print(f"  [FAIL] {n}  {x}")


print("\n== 1. q_limit ==")
ck("普通選擇題 15 秒", app.q_limit({"type": "choice"}) == 15, app.q_limit({"type": "choice"}))
ck("計算題放寬到 30 秒",
   app.q_limit({"type": "choice", "calc": True}) == app.CALC_TIME,
   app.q_limit({"type": "choice", "calc": True}))
ck("排序題本來就 25 秒,不受影響", app.q_limit({"type": "order"}) == 25)
ck("排序題又是計算題 → 取大的 30", app.q_limit({"type": "order", "calc": True}) == 30)
ck("老師設 20 秒,普通題照 20", app.q_limit({"type": "choice"}, 20) == 20)
ck("老師設 20 秒,計算題放寬到 30", app.q_limit({"type": "choice", "calc": True}, 20) == 30)
ck("老師設 45 秒,計算題不會被壓回 30",
   app.q_limit({"type": "choice", "calc": True}, 45) == 45,
   app.q_limit({"type": "choice", "calc": True}, 45))
ck("calc 不是 True 的值不觸發", app.q_limit({"type": "choice", "calc": False}) == 15)

print("\n== 2. 題庫裡的計算題 ==")
calc = collections.defaultdict(list)
for t, bank in app.BANK.items():
    for q in bank:
        if q.get("calc"):
            calc[t].append(q["id"])
total = sum(len(v) for v in calc.values())
ck("題庫裡有標計算題", total > 0, total)
ck("計算題都是選擇題（排序題另有 25 秒）",
   all(q.get("type") == "choice" for b in app.BANK.values() for q in b if q.get("calc")))
bad = [q["id"] for b in app.BANK.values() for q in b
       if q.get("calc") and not any(ch.isdigit() for ch in q["question"])]
ck("計算題的題幹都有數字（沒數字就算不出來）", not bad, bad[:5])

print("\n== 3. 考坊逐題算秒數 ==")
# import app 時 app.py 已經呼叫過 multiplayer.init,這裡只確認注入成功
ck("app.q_limit 已注入 multiplayer", multiplayer.q_limit is app.q_limit)
r = multiplayer.Room.__new__(multiplayer.Room)
r.limit = 15
r.q_lim = 15
r.questions = [{"type": "choice", "question": "普通", "options": list("abcd"), "answer": 0},
               {"type": "choice", "calc": True, "question": "算 1+1", "options": list("abcd"),
                "answer": 0}]
seen = []
for i in (0, 1):
    r.qi = i
    seen.append(multiplayer.q_limit(r.questions[r.qi], r.limit))
ck("第一題 15 秒、第二題 30 秒", seen == [15, 30], seen)
ck("同一場兩種秒數並存", len(set(seen)) == 2)
r.limit = 0
ck("搶答模式(不限時)不會被計算題變出時間",
   (multiplayer.q_limit(r.questions[1], r.limit) if r.limit else 0) == 0)

print("\n== 4. 單人練習端點真的放寬 ==")
app.app.config["TESTING"] = True
c = app.app.test_client()


def one(calc):
    """直接塞一局進 GAMES,再用 /api/answer 試逾時判定"""
    q = {"id": "x1", "topic": "geo", "type": "choice", "difficulty": 1,
         "question": "測試題", "options": list("abcd"), "answer": 0}
    if calc: q["calc"] = True
    import secrets
    sid = secrets.token_urlsafe(8)
    app.GAMES[sid] = app.new_game("geo", [q], "zh")
    g = app.GAMES[sid]
    g["i"] = 0
    g["shown_at"] = time.time() - 20            # 假裝 20 秒前出題
    res = c.post("/api/answer", json={"session": sid, "index": 0, "answer": 0})
    return res.get_json()


a = one(False)
ck("普通題第 20 秒交卷 → 逾時", a and a.get("timed_out") is True, a)
b = one(True)
ck("計算題第 20 秒交卷 → 還算有效", b and b.get("timed_out") is False, b)
ck("計算題照樣判對", b and b.get("correct") is True, b)

print("\n== 5. 送到前端的欄位 ==")
v = app.public_view({"id": "x", "type": "choice", "calc": True, "question": "q",
                     "options": list("abcd"), "answer": 1, "explanation": "e"})
ck("public_view 有帶 calc（前端才算得出秒數）", v.get("calc") is True, v)
ck("public_view 還是沒帶答案", "answer" not in v and "explanation" not in v)

print("\n== 6. 單機版同一條規則 ==")
src = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
ck("index.html 有 CALC_TIME = 30", re.search(r"CALC_TIME\s*=\s*30", src) is not None)
ck("index.html 有 qLimit()", "const qLimit" in src)
ck("出題時用 qLimit 起算", "startTimer(qLimit(q))" in src)
ck("判分時也用 qLimit", "qLimit(q) + g.extra" in src)
ck("畫面會告訴學生這是計算題", "計算題" in src)
sa = ROOT / "standalone.html"
if sa.exists():
    s2 = sa.read_text(encoding="utf-8")
    ck("standalone.html 有 qLimit（記得跑 build_standalone.py）", "const qLimit" in s2)
    ck("standalone.html 確實含計算題資料", '"calc"' in s2)
for f in ("play.html", "host.html"):
    t = (ROOT / "static" / f).read_text(encoding="utf-8")
    ck(f"{f} 會顯示計算題的秒數", "計算題" in t)

print("\n== 7. 連續題一定整組出 ==")
chains = collections.defaultdict(list)
for t, bank in app.BANK.items():
    for q in bank:
        if q.get("chain"):
            chains[(t, q["chain"])].append(q)
ck("題庫裡有題組", chains, len(chains))
split = []
for (t, ch), qs in sorted(chains.items()):
    want = len(qs)
    u = qs[0].get("unit")
    for _ in range(60):
        got = app.pick_questions(t, 30, None, u, only_choice=True, allow_inclass=True)
        n = len([x for x in got if x.get("chain") == ch])
        if n and n != want:
            split.append((t, ch, want, n)); break
ck("任何一場裡,題組要嘛整組出現、要嘛完全不出現", not split, split[:3])
BACK = ["承上", "上一題", "前一題", "同上", "續上", "依上題", "上題"]
orph = [q["id"] for b in app.BANK.values() for q in b
        if not q.get("chain") and any(w in q["question"] for w in BACK)]
ck("沒有「說承上題卻沒標 chain」的孤兒題", not orph, orph)
order_bad = []
for (t, ch), qs in sorted(chains.items()):
    u = qs[0].get("unit")
    got = app.pick_questions(t, 30, None, u, only_choice=True, allow_inclass=True)
    seq = [x.get("chain_no") for x in got if x.get("chain") == ch]
    if seq and seq != sorted(seq):
        order_bad.append((t, ch, seq))
ck("組內順序照 chain_no,不會被打亂", not order_bad, order_bad[:3])

print(f"\n{'='*48}\n  通過 {ok} 項，失敗 {fail} 項\n{'='*48}")
sys.exit(1 if fail else 0)

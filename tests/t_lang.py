# -*- coding: utf-8 -*-
"""中英雙語的回歸測試。

兩件事最重要：
  1. **同一場考試，學生 A 看中文、學生 B 看英文，判分必須一致。**
     `answer` 存的是索引，兩種語言共用；只要英文選項的順序跟中文一樣，
     兩個人選「第 2 個」就該得到一樣的結果。
  2. **還沒翻的題目要自動退回中文**，而且系統要照常運作 —— 這是能一批一批翻的前提。
"""
import collections, json, os, pathlib, subprocess, sys, time
import http.cookiejar, urllib.error, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5085
BASE = f"http://127.0.0.1:{PORT}"
ok = fail = 0


def ck(n, c, x=""):
    global ok, fail
    if c: ok += 1; print(f"  [ok]   {n}")
    else: fail += 1; print(f"  [FAIL] {n}  {x}")


def client():
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def call(o, m, p, d=None):
    r = urllib.request.Request(BASE + p, method=m); b = None
    if d is not None:
        b = json.dumps(d).encode(); r.add_header("Content-Type", "application/json")
    try:
        with o.open(r, b, timeout=30) as x:
            return x.status, json.loads(x.read().decode() or "null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read().decode() or "null")
        except Exception: return e.code, None
    except Exception:
        return 0, None


def has_cjk(s):
    return any("\u4e00" <= c <= "\u9fff" for c in str(s))


def mostly_en(s):
    """英文句子裡出現少量中文專有名詞是可以的（例如影片或機構的原名），
    整句中文才代表沒翻到。用比例判斷，不是用「有沒有」。"""
    s = str(s)
    if not s: return True
    n = sum(1 for c in s if "\u4e00" <= c <= "\u9fff")
    return n / len(s) < 0.12


env = dict(os.environ); env.pop("RENDER", None); env.pop("TEACH_CODE", None)
srv = subprocess.Popen([sys.executable, str(ROOT / "tests" / "_serve.py"), str(PORT)],
                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
o = client()
for _ in range(80):
    if call(o, "GET", "/api/health")[0] == 200: break
    time.sleep(0.5)

bank = json.loads((ROOT / "questions" / "ai.json").read_text(encoding="utf-8"))
by_zh = {q["question"]: q for q in bank}
by_en = {q["question_en"]: q for q in bank if q.get("question_en")}

try:
    # ---------- 題庫健檢 ----------
    print("\n題庫")
    sys.path.insert(0, str(ROOT)); import i18n
    done, bad = i18n.audit(bank)
    ck("ai.json 的雙語欄位沒有結構問題", not bad, bad[:3])
    ck("W1 翻好了 29 題（ai-W1-27 考的是中文影片的字幕提醒，英文版不提供）", done >= 29, done)
    w1 = [q for q in bank if q["unit"] == "W1" and q.get("options_en")]
    ck("W1 每一題的英文選項數跟中文一樣",
       all(len(q.get("options_en", [])) == len(q["options"]) for q in w1))
    ck("W1 的 answer 索引在英文選項裡也指得到東西",
       all(0 <= q["answer"] < len(q.get("options_en", [])) for q in w1))

    # ---------- 單人練習 ----------
    print("\n單人練習")
    s, d = call(o, "POST", "/api/start", {"category": "ai", "unit": ["W1"], "lang": "en"})
    ck("英文模式開得起來", s == 200, s)
    qs = d["questions"]
    ck("翻過的題目確實是英文", all(mostly_en(q["question"]) for q in qs if q.get("shown_lang") == "en"),
       [q["question"][:24] for q in qs if q.get("shown_lang") == "en" and not mostly_en(q["question"])][:2])
    ck("沒提供英文版的題目會老實標成 shown_lang=zh",
       all(q.get("shown_lang") in ("en", "zh") for q in qs))
    ck("回傳裡沒有夾帶 _en 欄位（不會送兩份）",
       not any(k.endswith("_en") for q in qs for k in q))
    # 答對 → 解析也要是英文
    sid = d["session"]; q0 = by_en[qs[0]["question"]]
    call(o, "POST", "/api/show", {"session": sid, "index": 0})
    s, r = call(o, "POST", "/api/answer", {"session": sid, "index": 0, "answer": q0["answer"]})
    ck("英文模式判分正確", s == 200 and r.get("correct") is True, r)
    ck("解析也是英文", mostly_en(r.get("explanation", "")), r.get("explanation", "")[:40])

    s, d = call(o, "POST", "/api/start", {"category": "ai", "unit": ["W5"], "lang": "en"})
    ck("還沒翻的單元照樣開得起來（退回中文）", s == 200, s)
    ck("退回中文時會標 shown_lang=zh",
       all(q.get("shown_lang") == "zh" for q in d["questions"]))

    # ---------- 考坊：一場兩種語言 ----------
    print("\n考坊（同一場，兩種語言）")
    t = client()
    s, d = call(t, "POST", "/api/mp/create",
                {"category": "ai", "count": 10, "time": 0, "unit": ["W1"], "unit_name": "W1"})
    code, htok = d["code"], d["token"]
    zh = client(); en = client()
    _, ja = call(zh, "POST", "/api/mp/join", {"code": code, "name": "小明", "lang": "zh"})
    _, jb = call(en, "POST", "/api/mp/join", {"code": code, "name": "Alex", "lang": "en"})
    ck("英文學生 join 時回傳 lang=en", jb.get("lang") == "en", jb.get("lang"))
    call(t, "POST", "/api/mp/start", {"code": code, "token": htok}); time.sleep(0.4)

    va = call(zh, "GET", f"/api/mp/view?code={code}&pid={ja['pid']}&token={ja['token']}")[1]
    vb = call(en, "GET", f"/api/mp/view?code={code}&pid={jb['pid']}&token={jb['token']}")[1]
    vh = call(t, "GET", f"/api/mp/view?code={code}&pid=host&token={htok}")[1]
    ck("中文學生看到中文", has_cjk(va["q"]["question"]))
    ck("英文學生看到英文", mostly_en(vb["q"]["question"]), vb["q"]["question"][:30])
    ck("主持台（投影大螢幕）固定中文", has_cjk(vh["q"]["question"]))
    ck("兩個人看的是同一題（index 相同）", va["q"]["index"] == vb["q"]["index"] == vh["q"]["index"])
    ck("選項數一樣（索引才對得上）", len(va["q"]["options"]) == len(vb["q"]["options"]))

    # 兩個人都選正解 → 都要答對
    zq = by_zh[va["q"]["question"]]
    idx = va["q"]["index"]
    call(zh, "POST", "/api/mp/answer",
         {"code": code, "pid": ja["pid"], "token": ja["token"], "choice": zq["answer"], "index": idx})
    call(en, "POST", "/api/mp/answer",
         {"code": code, "pid": jb["pid"], "token": jb["token"], "choice": zq["answer"], "index": idx})
    call(t, "POST", "/api/mp/reveal", {"code": code, "token": htok}); time.sleep(0.3)
    va = call(zh, "GET", f"/api/mp/view?code={code}&pid={ja['pid']}&token={ja['token']}")[1]
    vb = call(en, "GET", f"/api/mp/view?code={code}&pid={jb['pid']}&token={jb['token']}")[1]
    ck("中文學生答對", va["result"]["correct"] is True, va.get("result"))
    ck("英文學生用同一個索引也答對", vb["result"]["correct"] is True, vb.get("result"))
    ck("兩人得分一樣（語言不影響計分）",
       va["result"]["gained"] == vb["result"]["gained"], (va["result"]["gained"], vb["result"]["gained"]))
    ck("公布的正解索引兩邊一致", va["reveal"]["answer"] == vb["reveal"]["answer"] == zq["answer"])
    ck("英文學生看到英文解析", mostly_en(vb["reveal"]["explanation"]),
       vb["reveal"]["explanation"][:40])
    ck("中文學生看到中文解析", has_cjk(va["reveal"]["explanation"]))

    # 中途換語言
    s, r = call(zh, "POST", "/api/mp/lang",
                {"code": code, "pid": ja["pid"], "token": ja["token"], "lang": "en"})
    ck("中途換語言的端點可用", s == 200 and r.get("lang") == "en", r)
    va = call(zh, "GET", f"/api/mp/view?code={code}&pid={ja['pid']}&token={ja['token']}")[1]
    ck("換完立刻看到英文", mostly_en(va["q"]["question"]), va["q"]["question"][:30])
    ck("換語言不影響已經拿到的分數", va["result"]["correct"] is True)
    call(t, "POST", "/api/mp/close", {"code": code, "token": htok})

    # ---------- 還沒翻的單元在考坊裡 ----------
    print("\n考坊（還沒翻的單元）")
    s, d = call(t, "POST", "/api/mp/create",
                {"category": "ai", "count": 10, "time": 0, "unit": ["W5"], "unit_name": "W5"})
    code2, htok2 = d["code"], d["token"]
    _, jc = call(en, "POST", "/api/mp/join", {"code": code2, "name": "Alex", "lang": "en"})
    call(t, "POST", "/api/mp/start", {"code": code2, "token": htok2}); time.sleep(0.4)
    vc = call(en, "GET", f"/api/mp/view?code={code2}&pid={jc['pid']}&token={jc['token']}")[1]
    ck("沒翻的題目退回中文，考試照常進行", has_cjk(vc["q"]["question"]))
    ck("而且標了 shown_lang=zh 讓前端可以提示", vc["q"].get("shown_lang") == "zh")
    call(t, "POST", "/api/mp/close", {"code": code2, "token": htok2})
finally:
    srv.kill(); srv.wait()

print(f"\n通過 {ok}　失敗 {fail}")
sys.exit(1 if fail else 0)

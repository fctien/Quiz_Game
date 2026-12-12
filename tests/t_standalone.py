# -*- coding: utf-8 -*-
"""單機版（standalone.html 與 docs/index.html）的抽題回歸測試。

單機版的抽題是另一套實作（瀏覽器裡的 JS），**不會被伺服器端的測試覆蓋到**。
它曾經只有 `pool.sort(() => Math.random() - .5).slice(0, 10)` 一行，
所以題組（chain）會被拆散而且沒人發現 —— 這支測試就是為了這件事寫的。

盯四件事：
  1. 兩個版本都載得起來、主題格出現、沒有 JS 錯誤
  2. 每個主題都抽滿 10 題（互斥組不可以讓題數縮水）
  3. 題組整組出、而且在考卷上連在一起
  4. 公開版（docs/）與完整版（standalone）行為一致

跑法：python tests/t_standalone.py　（要先跑過 build_standalone.py）
"""
import pathlib, sys
from playwright.sync_api import sync_playwright
ROOT = pathlib.Path(__file__).resolve().parent.parent
CHAIN_PROBE = """async () => {
  const pool = EMBEDDED_BANK['ml'].filter(q => q.chain === 'ml-KM-B')
               .sort((a, b) => (a.chain_no || 0) - (b.chain_no || 0));
  await startGame('ml', '', 'KM');
  G.qs = pool; G.log = [];
  const seen = [];
  for (let i = 0; i < pool.length; i++){
    G.st.i = i; G.picked = []; G.locked = false;
    await showQuestion();
    const card = document.querySelector('.mp-card');
    seen.push({id: pool[i].id, has: !!card, text: card ? card.innerText.slice(0, 40) : ''});
  }
  return seen;
}"""

ok = fail = 0
def ck(n, c, x=""):
    global ok, fail
    if c: ok += 1; print(f"  [ok]   {n}")
    else: fail += 1; print(f"  [FAIL] {n}  {x}")

with sync_playwright() as p:
    b = p.chromium.launch()
    for f in ("standalone.html", "docs/index.html"):
        pg = b.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.goto((ROOT / f).as_uri())
        pg.wait_for_selector(".cat", timeout=15000)
        print(f"== {f}")
        ck("首頁載入、主題格出現", True)
        # 直接呼叫內部抽題函式，驗證各種題數都不縮水
        res = pg.evaluate("""async () => {
          const out = [];
          const cats = Object.keys(EMBEDDED_BANK);
          for (const c of cats.slice(0, 40)){
            const r = await api.start(c, null, null);
            out.push([c, r.questions.length, r.questions.filter(q=>q.chain).length]);
          }
          return out;
        }""")
        short = [r for r in res if r[1] < 10]
        ck(f"每個主題都抽到 10 題（測了 {len(res)} 個主題）", not short, f"縮水的：{short}")
        # 題組不可以被拆開
        bad = pg.evaluate("""async () => {
          const bad = [];
          for (let i = 0; i < 30; i++){
            for (const c of Object.keys(EMBEDDED_BANK)){
              const r = await api.start(c, null, null);
              const seen = {};
              r.questions.forEach((q, idx) => { if (q.chain){ (seen[q.chain] ||= []).push(idx); } });
              for (const [k, v] of Object.entries(seen)){
                const whole = EMBEDDED_BANK[c].filter(q => q.chain === k).length;
                if (v.length !== whole) bad.push([c, k, 'half', v.length, whole]);
                if (v[v.length-1] - v[0] !== v.length - 1) bad.push([c, k, 'split', v]);
              }
            }
          }
          return bad.slice(0, 5);
        }""")
        ck("題組整組出、而且連在一起", not bad, str(bad))
        ck("沒有 JS 錯誤", not errs, str(errs[:3]))
        pg.close()
    # 題組的共用前提要印在每一題上 —— 使用者實際回報的缺陷:單機版第二、三題「沒頭沒尾」。
    # 伺服器端一直都把 chain_intro 跟著每一題送出去,是單機版與主持台沒有印出來。
    pg = b.new_page()
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto((ROOT / "standalone.html").as_uri())
    pg.wait_for_selector(".cat", timeout=15000)
    print("== 題組前提（單機版）")
    res = pg.evaluate(CHAIN_PROBE)
    for r in res:
        ck("%s 印出了題組前提卡" % r["id"],
           r["has"] and "題組" in r["text"] and "/ 3" in r["text"], str(r))
    ck("前提卡沒有造成 JS 錯誤", not errs, str(errs[:2]))
    pg.close()
    b.close()
print(f"\n通過 {ok}／失敗 {fail}")
sys.exit(1 if fail else 0)

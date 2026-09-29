# -*- coding: utf-8 -*-
"""換主題時，先前選的單元要被清掉。

為什麼需要這支測試：週次代號會撞名。AI 導論、Python、VBA 都有 W1、W2、W3，
原本的寫法是「把新主題裡不存在的 key 過濾掉」，撞名的當然過濾不掉，
結果從 AI 導論切到 Python 時 W1–W3 會被留著，而且畫面上的單元名稱會悄悄
變成 Python 的週次 —— 老師不會發現自己考錯東西了。

跑法：python tests/t_unitswitch.py [埠號]
      CHROME=<chrome 執行檔> 可以指定瀏覽器
"""
import os, pathlib, subprocess, sys, time
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 5087
BASE = f"http://127.0.0.1:{PORT}"
ok = fail = 0


def ck(n, c, x=""):
    global ok, fail
    if c: ok += 1; print(f"  [ok]   {n}")
    else: fail += 1; print(f"  [FAIL] {n}  {x}")


env = dict(os.environ); env.pop("RENDER", None); env.pop("TEACH_CODE", None)
srv = subprocess.Popen([sys.executable, str(ROOT / "tests" / "_serve.py"), str(PORT)],
                       env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(7)
errs = []
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch(executable_path=os.environ.get("CHROME") or None)
        p = b.new_page(); p.on("pageerror", lambda e: errs.append(str(e)))
        sel = lambda: p.eval_on_selector_all('#units button[aria-pressed="true"]',
                                             'e=>e.map(x=>x.dataset.u)')
        p.goto(f"{BASE}/host"); p.wait_for_selector("#grp button", timeout=20000)
        p.click('#grp button[data-g="course"]'); p.wait_for_timeout(500)

        p.click('.cat[data-k="ai"]'); p.wait_for_timeout(1200)
        for k in ("W1", "W2", "W3"):
            p.click(f'#units button[data-u="{k}"]'); p.wait_for_timeout(120)
        ck("在 AI 導論選得了三個單元", sel() == ["W1", "W2", "W3"], sel())

        p.click('.cat[data-k="python"]'); p.wait_for_timeout(1500)
        ck("換成 Python 後單元清空（撞名的 W1–W3 不會留下）", sel() == [""], sel())
        ck("送出去的 unit 真的是空的",
           p.evaluate("(JSON.parse(sessionStorage.getItem('mp_setup')||'{}').unit||[]).length") == 0)
        ck("unit_name 也清空（不然會顯示成另一個主題的週次名稱）",
           not p.evaluate("JSON.parse(sessionStorage.getItem('mp_setup')||'{}').unit_name"))
        ck("提示回到預設那一句", "最多 3 個" in p.inner_text("#unithint"), p.inner_text("#unithint"))

        for k in ("W1", "W2"):
            p.click(f'#units button[data-u="{k}"]'); p.wait_for_timeout(120)
        p.click('.cat[data-k="emba"]'); p.wait_for_timeout(1500)
        ck("換成 EMBA（代號完全不同）後也是清空的", sel() == [""], sel())

        p.click('#units button[data-u="MV"]'); p.wait_for_timeout(300)
        p.click('#grp button[data-g="known"]'); p.wait_for_timeout(900)
        p.click('#grp button[data-g="course"]'); p.wait_for_timeout(1200)
        ck("切分頁再切回來，同一個主題的選擇要留著（這不算換主題）", sel() == ["MV"], sel())

        p.click('#grp button[data-g="known"]'); p.wait_for_timeout(900)
        p.click('.cat[data-k="geo"]'); p.wait_for_timeout(1500)
        ck("換成地理後是不分地區", sel() == [""], sel())
        p.click('#units button[data-u="TW"]'); p.wait_for_timeout(250)
        p.click('.cat[data-k="history"]'); p.wait_for_timeout(1500)
        ck("地理→歷史 也會清掉（地區代號同樣會撞名）", sel() == [""], sel())
        b.close()
finally:
    srv.kill(); srv.wait()

ck("沒有 JS 錯誤", not errs, errs[:2])
print(f"\n通過 {ok}　失敗 {fail}")
sys.exit(1 if fail else 0)

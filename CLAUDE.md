# 脈衝 PULSE — 專案規範

課堂搶答遊戲。老師開一間考坊，學生用手機掃 QR 進場搶答；也有不需後端的單機版。

## 目錄
```
app.py               Flask 主程式：主題/單元、題庫載入、單人練習 API
multiplayer.py       多人考坊：房間、SSE 推播、加入/踢人/清單/中斷/換題
classroom.py         班級代碼與累積成績
leaderboard.py       排行榜   news.py 即時新聞主題
questions/*.json     題庫（一個檔一個來源，見下）
static/              index(單人) host(主持台) play(學生) class join qrcard
build_standalone.py  產生 standalone.html（完整版）與 docs/index.html（公開版）
docs/                GitHub Pages 目錄 + 兩份列印用小抄
```

## 題庫規則
- 每題：`id / topic / unit / unit_name / category / difficulty(1-3) / type / question /
  options / answer(索引) / explanation / fun_fact`，`region` 由 `FILES` 依檔名帶入。
  選用欄位：`chain / chain_no / chain_intro`（題組，見下）、`excl`（互斥組，見下）、
  `*_en`（英文版欄位，見 `i18n.py`）。
- `topic` 見 `app.py` 的 `TOPICS`；`unit` 是單元：Python/DL/VBA 用**週次**（W1、L0、V1…），
  地理/歷史/人文用**地區代碼**（見 `REGION_ORDER`），課程主題用 `UNIT_ORDER` 裡定好的代碼。
- 課程主題（`ai`、`ml`、`emba`）的單元順序寫在 `app.py` 的 `UNIT_ORDER`，中文名稱對照在 `UNIT_NAMES`。
  單元清單是由題目長出來的，題庫還沒補的單元不會出現；補進來就會自動照 `UNIT_ORDER` 排好。
- 題庫還是空的主題，主題格子會顯示「準備中」且點不下去，不必為了佔位塞假題目。
- 地區按鈕的順序固定由 `REGION_ORDER` 決定，不受題庫檔順序影響；
  單機版由 `build_standalone.py` 做同樣排序。
- 題數少於一場最低題數（5 題）的單元不會出現在單元清單上。
- 出題品質門檻：難度約 25%/50%/25%、正解索引 0–3 平均分散、
  「最長的選項就是答案」低於 30%、誘答要同類型同層級、繁體中文與台灣慣用譯名、
  不用會過期的數字（人口、排名、現任者）。
- **題組（連續題）**：一串互相接續的題目（第二題講「承上題」那種）用同一個 `chain` 代號，
  `chain_no` 是組內順序，`chain_intro` 是共用的前提。三條規則寫在 `app.py` 的題組段落：
  整組出或整組不出（**絕不出半組**）、組內順序固定且在考卷上連在一起、
  `chain_intro` 跟著**每一題**送到學生手機（一次只顯示一題、學生翻不回去，只給第一題沒有用）。
  抽題一律以「抽題單位」為單位（`as_items`）—— 任何新的抽題或排序邏輯都不可以直接
  `shuffle` 題目列表，那會把題組拆散。`tests/t_chain.py` 就是在盯這件事。
- **互斥組（excl）**：問同一件事的正反面（「浙江的省會是？」／「杭州是哪一省的省會？」），
  或一題的 `explanation` 會洩漏另一題的答案（「詩佛是誰」／「七絕聖手是誰」），
  用同一個 `excl` 代號標起來 —— 抽題時**同一組一場最多出一題**。
  這是為了保留這類題目（它們難度不同，能拉開難易分布），同時避免同場送分。
  實作在 `app.py` 的 `item_excl()` 與 `by_ratio()`，單機版在 `static/index.html` 的 `start()`。
  三個限制要記住：(1) 只在**同一個抽題池**內生效，複選單元時各單元各自抽，跨單元不處理
  （所以要跨單元互斥的，只有在老師選「不分單元」時才會生效）；
  (2) 一組只有一題等於沒標，`tests/t_excl.py` 會抓出來；
  (3) **互斥是偏好，不是硬規則** —— 池子小到湊不滿題數時會讓步。
  這一條是上線前抓到的缺陷：EMBA 三個新單元剛好各 30 題，老師要考 30 題，
  嚴格互斥讓一場只剩 23 題。少七題是老師看得見的損失，同場多一題正反問法只是少賺一點。
  所以 `by_ratio()` 最後會再補一輪、忽略 excl；單機版 `start()` 同一條規則。
  **新單元的題數要留餘裕**：如果一個單元剛好等於最大場次題數（30），又標了互斥組，
  互斥就等於沒作用。想讓互斥真的生效，單元題數要明顯大於 30。
  既有題庫也可以補標（`questions/r_china.json` 的 `geo-CN-002`、
  `questions/poetry.json` 的 `po-024`、`questions/emba.json` 的 `emba-MV-11` 就是回頭補的）。
- **出題與查核要分開**：寫完的題目一定要由另一個獨立的查核流程逐題比對權威來源，
  再把發現的問題逐條修掉。查核員要被明確告知「你的工作是找錯，不是誇它」，
  而且**不可以採信題目自己的 `explanation`** —— 解說本身也會錯（這次 180 題裡答案全對，
  但解說與 fun_fact 有 11 處事實錯誤，還有一個錯字「滯州西澗」直接印在題幹上）。

## 開發慣例
- Python 3，不引入付費服務；Render 免費方案（0.1 CPU / 512 MB）是效能基準線。
- 改完一定要跑過 `scratchpad` 裡的回歸測試（多人、60 人壓測、中斷換題、清名單、
  重複加入、殭屍連線、固定入口、自動公布），以及各單元的判分一致性測試。
  repo 裡的 `tests/` 也要全跑：`t_gate`、`t_ui`、`t_multi`、`t_unitswitch`、`t_lang`、
  `t_chain`、`t_excl`。
- **測試不要寫死會成長的數字**（題數、主題個數）。`t_ui.py` 就因為寫死「五個課程主題」，
  在加了機器學習之後變成假失敗；現在改成從 `app.TOPICS` 讀出來比對。
- 改題庫或前端後要重跑 `python build_standalone.py`。
- 版本字樣同時出現在 `static/*.html`、`DEPLOY-Render.md`、`docs/*.html`，要一起改。
- **公開版（docs/）不可含任何課程題庫**，見 `build_standalone.py` 的 `PRIVATE`。
  新增課程主題時，`TOPICS`、`gate.py` 的 `COURSE_TOPICS`、`build_standalone.py` 的 `PRIVATE`
  **三個地方要一起加**：漏了 `COURSE_TOPICS` 就沒有門禁，漏了 `PRIVATE` 就會流進公開版。
- 課程題庫的門禁一律走 `gate.py`，不要自己在端點裡寫判斷。`TOPICS` 裡的 `group` 只是畫面分類，
  **不是安全依據**。要加 `gate.allow(topic, request)` 的不只是「會吐出題目」的端點，而是
  **任何會決定題目來源的端點**——包括改設定的（`/api/mp/reconfig` 就漏過一次：先開地理考坊
  再換成課程主題，整個鎖就繞過去了）。新增或修改端點時，問自己「這支能不能改變 category？」。
- 密碼（`TEACH_CODE`、`MASTER_CODE`、`SECRET_KEY`）只能從環境變數讀，不可以寫進檔案或預設值。
- **不要對「會吐題目」的端點加以 IP 為單位的速率限制**：整班學生在同一個校園 NAT 後面，
  伺服器看到的是同一個 IP，任何合理門檻都會誤傷整班。速率限制只用在「試密碼」那裡。
- repo 是公開的：課程代碼、管理碼、任何密碼都不可以寫進檔案。
- **改完一定要把檔案同步回使用者的電腦**（`mcp__remote-devices__device_commit_files`
  寫到 `C:\Users\User\Desktop\Tien Research\益智問答開發\quiz_game`）。
  在雲端工作區 commit **不會**讓使用者的電腦有任何改變，他跑 `推上GitHub.bat`
  也推不出東西。順序永遠是：雲端改好 → 測試 → 同步檔案到他的電腦 → 他自己跑 .bat。
- 同步完要確認檔案真的到位，再告訴他可以推了。確認方式用 `md5sum` 兩邊對拉，
  **不要用 `git status`**（見下一條）。
- **不要從掛載層對他的 repo 下任何 git 指令**（`fetch`、`add`、`commit`、`gc`
  **以及 `status`** 都不行）。`git status` 會去寫 `.git/index.lock` 來刷新 index——
  它不是唯讀指令。那一層預設不允許刪檔，git 清不掉自己的 lock，就會留下
  `.git/index.lock`，之後他在 Windows 上跑 `推上GitHub.bat` 會靜靜失敗
  （`git add` 失敗 → .bat 判定「沒有新的變更需要提交」→ 什麼都沒推）。
  真正安全的只有不碰 index 的 `git log`、`git ls-tree`、`git rev-list`。
- 萬一還是留下了 lock：用 `device_request_delete_permission` 要到刪檔權限，
  `rm -f .git/index.lock`，再確認 `.git/*.lock` 已經清空。
- 推上 GitHub 由使用者自己執行 `推上GitHub.bat`。

## 每次工作結束前
把本次過程追加到 `DEVLOG.md`（只追加、不改寫），欄位固定：
需求／做法／產出／驗證／問題與修正／待辦。失敗的嘗試也要寫，並說明原因。

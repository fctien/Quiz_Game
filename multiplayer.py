"""
多人同場搶答（類似 Kahoot)

流程：主持人開考場 → 玩家用手機輸入房號加入 → 主持人開始 → 每題同時作答、計時
     → 公布答案與分布、即時排名 → 最後一題分數加倍 → 放榜（滿格、高峰、躍升)

即時推播使用 Server-Sent Events(SSE):純 Flask 就能做，不需要安裝 WebSocket 套件。
每次房間狀態改變，伺服器把「這位使用者該看到的畫面資料」整包推給他，
斷線重連時也能直接拿到最新狀態。
"""
import csv
import io
import json
import random
import secrets
import socket
import threading
import time

from urllib.parse import quote

from flask import Blueprint, Response, jsonify, request

import classroom
import gate
import i18n

clean_units = None          # 由 init() 從 app.py 注入
MAX_UNITS = 3

bp = Blueprint("mp", __name__)

MAX_PLAYERS = 100
ROOM_TTL = 3 * 60 * 60        # 房間最長保留 3 小時
GRACE = 1.0                   # 網路延遲容忍秒數
COUNTS = (5, 10, 15, 20, 25, 30)  # 一場的題數。複選單元時 30 題剛好每個單元 10 題
TIMES = (0, 10, 15, 20, 30)      # 0 = 手動,由主持人按鈕控制每題的開始與結束
MANUAL_WINDOW = 30               # 手動模式的速度分以 30 秒為基準
BONUS = 0.5                      # 每題最快答對的人,課堂加分

rooms = {}                    # 房號 -> Room
rooms_lock = threading.Lock()

MAX_TEAMS = 8

# 由 app.py 注入
pick_questions = None
clean_name = None
categories = {}
q_limit = None          # app.q_limit:計算題自動放寬作答時間


def init(app, pick, clean, cats, units_cleaner=None, max_units=3, limit_for=None):
    global pick_questions, clean_name, categories, clean_units, MAX_UNITS, q_limit
    pick_questions, clean_name, categories = pick, clean, cats
    clean_units = units_cleaner or (lambda v: [v] if v else [])
    MAX_UNITS = max_units
    q_limit = limit_for or (lambda q, base=None: base)
    app.register_blueprint(bp)


# ================================================================ 房間
class Room:
    def __init__(self, code, category, count, limit, region=None, mode="solo",
                 teams=None, class_code="", roster=None, unit=None, unit_name="", entry=""):
        self.code = code
        self.host_token = secrets.token_urlsafe(16)
        self.category = category
        self.region = region
        self.unit = unit                      # 課程週次,例如 W5
        self.unit_name = unit_name
        self.count = count
        self.limit = limit                    # 老師設定的每題秒數(0 = 搶答模式,不限時)
        self.q_lim = limit                    # 這一題實際給的秒數;計算題會自動放寬,見 q_limit
        self.mode = mode                      # solo(個人賽) / team(分組賽)
        self.teams = list(teams or [])
        self.class_code = class_code          # 課堂累積積分用
        self.entry = entry                    # 固定入口代碼,學生掃印好的 QR 就會進這一間
        self.notice = ""                      # 一句話提示(例如老師中斷了這一場),學生的等待畫面會看到
        self.roster = list(roster or [])      # [{"sid","name","team"}]
        self.saved = False
        self.created = self.touched = time.time()
        self.cond = threading.Condition()
        self.version = 0
        self.soft_at = 0                  # 上一次「作答人數」推播的時間
        self.soft_timer = None
        self.players = {}         # pid -> dict
        self.kicked = {}          # 被主持人移出的 pid -> (姓名, 原因),他的連線要收到通知
        self.closed = False
        self.new_round()

    def roster_of(self, sid):
        return next((r for r in self.roster if r["sid"] == sid), None)

    def new_round(self):
        # 依 25% 簡單 / 50% 中等 / 25% 較難的比例抽題,由易到難排好
        # allow_inclass:考坊是老師在課堂上主持的,單選一個單元時可以出「課堂題」
        # (題幹指向剛放過的動畫或圖表);複選或不分單元時 pick_questions 會自己擋掉。
        self.questions = pick_questions(self.category, self.count, self.region,
                                        self.unit, only_choice=True,
                                        allow_inclass=True)
        self.state = "lobby"      # lobby → question → reveal → … → final
        self.qi = -1
        self.deadline = 0
        self.q_started = 0
        self.answers = {}         # pid -> (choice, elapsed)
        self.reveal = None
        self.prev_rank = {}
        self.round_id = 0
        self.saved = False
        self.soft_at = 0
        for p in self.players.values():
            p.update(score=0, streak=0, right=0, bonus=0.0, last=None, rank=None, move=0)

    # ---------- 狀態改變時通知所有連線 ----------
    def bump(self):
        with self.cond:
            self.version += 1
            self.touched = time.time()
            self.cond.notify_all()

    def bump_soft(self):
        """作答人數的小更新:全班同時按下去時,一秒最多推兩次就好。

        每收到一張答案就推播給全班,55 個人就是 55 次 × 56 個人的推播,
        在 Render 這種只有 0.1 顆 CPU 的機器上會塞住,連帶讓後面的人答題變慢。
        這裡把它合併起來:最多 0.4 秒推一次,最後一張一定會補推。
        """
        now = time.time()
        if now - self.soft_at >= 0.4:
            self.soft_at = now
            self.bump()
            return
        if not self.soft_timer or not self.soft_timer.is_alive():
            self.soft_timer = threading.Timer(0.4, self._soft_fire)
            self.soft_timer.daemon = True
            self.soft_timer.start()

    def _soft_fire(self):
        if self.state == "question" and not self.closed:
            self.soft_at = time.time()
            self.bump()

    # ---------- 流程 ----------
    def is_double(self, i=None):
        i = self.qi if i is None else i
        return i == len(self.questions) - 1 and len(self.questions) > 1

    def start_question(self):
        self.soft_at = 0                  # 新的一題,節流重新計算
        self.notice = ""
        self.qi += 1
        if self.qi >= len(self.questions):
            return self.finish()
        self.state = "question"
        self.answers = {}
        self.reveal = None
        self.q_started = time.time()
        # 計算題要動筆算,15 秒不夠 —— q_limit 會自動放寬到 30 秒(老師設更長就以老師的為準)。
        # 時間是「逐題」算的,所以同一場裡計算題和觀念題可以有不同的秒數。
        self.q_lim = q_limit(self.questions[self.qi], self.limit) if self.limit else 0
        self.deadline = (self.q_started + self.q_lim) if self.q_lim else 0
        self.round_id += 1
        if self.q_lim:                       # 限時模式:時間到自動公布
            rid = self.round_id
            t = threading.Timer(self.q_lim + GRACE, self._timeout, args=(rid,))
            t.daemon = True
            t.start()
        self.bump()

    def _timeout(self, rid):
        with rooms_lock:
            if self.round_id == rid and self.state == "question":
                self.do_reveal()

    def answer(self, pid, choice):
        if self.state != "question" or pid in self.answers:
            return False
        elapsed = time.time() - self.q_started
        if self.q_lim and elapsed > self.q_lim + GRACE:
            return False
        self.answers[pid] = (choice, elapsed)
        online = [k for k, p in self.players.items() if p["online"]]
        if all(k in self.answers for k in online):
            if self.q_lim:                      # 有計時:全班答完就直接公布
                self.do_reveal()
            else:                               # 手動控題:等主持人按,但人數要立刻更新
                self.bump()
        else:
            self.bump_soft()
        return True

    def ranking(self):
        return sorted(self.players.items(), key=lambda kv: (-kv[1]["score"], kv[1]["joined"]))

    def team_board(self):
        """隊伍排名:以隊員平均分計算,人數不同也公平"""
        if self.mode != "team":
            return []
        rows = {t: {"team": t, "total": 0, "members": 0, "right": 0} for t in self.teams}
        for p in self.players.values():
            t = rows.get(p.get("team"))
            if t:
                t["total"] += p["score"]
                t["members"] += 1
                t["right"] += p["right"]
        for t in rows.values():
            t["avg"] = round(t["total"] / t["members"]) if t["members"] else 0
        return sorted(rows.values(), key=lambda t: (-t["avg"], t["team"]))

    def do_reveal(self):
        q = self.questions[self.qi]
        dist = [0] * len(q["options"])
        fastest = fastest_pid = None
        mult = 2 if self.is_double() else 1
        window = self.q_lim or MANUAL_WINDOW     # 計算題的窗口跟著放寬,速度分才公平
        for pid, p in self.players.items():
            choice, elapsed = self.answers.get(pid, (None, None))
            if choice is not None and 0 <= choice < len(dist):
                dist[choice] += 1
            if choice == q["answer"]:
                p["streak"] += 1
                p["right"] += 1
                frac = max(0.0, (window - elapsed) / window)
                bonus = 100 * min(p["streak"] - 1, 5)
                gained = round((500 + 500 * frac + bonus) * mult)
                p["score"] += gained
                p["last"] = {"correct": True, "gained": gained, "bonus": bonus * mult,
                             "choice": choice, "secs": round(elapsed, 1)}
                if fastest is None or elapsed < fastest[1]:
                    fastest = (p["name"], elapsed)
                    fastest_pid = pid
            else:
                p["streak"] = 0
                p["last"] = {"correct": False, "gained": 0, "bonus": 0,
                             "choice": choice, "secs": None if elapsed is None else round(elapsed, 1)}
        if fastest_pid:                       # 最快答對的人得到課堂加分
            self.players[fastest_pid]["bonus"] = round(self.players[fastest_pid]["bonus"] + BONUS, 2)
            self.players[fastest_pid]["last"]["bonus_point"] = BONUS
        ranks = {pid: i + 1 for i, (pid, _) in enumerate(self.ranking())}
        for pid, p in self.players.items():
            p["rank"] = ranks[pid]
            p["move"] = self.prev_rank.get(pid, ranks[pid]) - ranks[pid]   # 正數 = 名次上升
        self.prev_rank = ranks
        self.reveal = {"answer": q["answer"], "dist": dist,
                       "explanation": q.get("explanation", ""), "fun_fact": q.get("fun_fact", ""),
                       "fastest": {"name": fastest[0], "secs": round(fastest[1], 1),
                                   "bonus": BONUS} if fastest else None,
                       "answered": len(self.answers)}
        self.state = "reveal"
        self.bump()

    def finish(self):
        self.state = "final"
        self.bump()

    # ---------- 各角色看到的畫面資料 ----------
    def public_question(self, lang=i18n.DEFAULT):
        """學生看到的題目。一次只有當前這一題,不帶 id、不帶答案、不帶解析。
        lang='en' 時換成英文;這一題還沒翻的話自動退回中文,並用 shown_lang 標出來。"""
        q = self.questions[self.qi]
        out = {"index": self.qi, "total": len(self.questions),
               "question": i18n.pick(q, "question", lang),
               "options": i18n.pick(q, "options", lang),
               "category": i18n.pick(q, "unit_name", lang) or q.get("category", ""),
               "region": q.get("region", ""), "difficulty": q.get("difficulty", 1),
               "shown_lang": "en" if (lang == "en" and i18n.has_en(q)) else "zh",
               "double": self.is_double()}
        # 題組:共用前提每一題都要送,而且告訴學生這是第幾題之幾。
        # 一次只顯示一題、翻不回去,所以不能只在第一題給前提。
        if q.get("chain"):
            same = [x for x in self.questions if x.get("chain") == q["chain"]]
            out["chain_intro"] = i18n.pick(q, "chain_intro", lang) or ""
            out["chain_no"] = q.get("chain_no", 1)
            out["chain_len"] = len(same)
        return out

    def unit_label(self, lang=i18n.DEFAULT):
        """這一場的單元名稱。英文模式下從題目的 unit_name_en 組出來,
        組不出來就用老師在主持台填的那一份(中文)。"""
        if lang != "en" or not self.unit:
            return self.unit_name
        seen, out = set(), []
        for u in self.unit:
            for q in self.questions:
                if q.get("unit") == u and u not in seen:
                    seen.add(u)
                    out.append(q.get("unit_name_en") or q.get("unit_name") or u)
                    break
        return " / ".join(out) or self.unit_name

    def board(self, n=None, with_pid=False):
        rows = [{**({"pid": k} if with_pid else {}),
                 "name": p["name"], "score": p["score"], "move": p.get("move", 0),
                 "online": p["online"], "right": p["right"], "team": p.get("team", ""),
                 "sid": p.get("sid", ""), "bonus": p.get("bonus", 0)} for k, p in self.ranking()]
        return rows[:n] if n else rows

    def view(self, pid):
        # 主持台一律中文 —— 題目會投影在大螢幕上,那一面固定用中文。
        # 學生則各看各的:推播本來就是一人一份,所以同一場可以有人看中文、有人看英文。
        lang = i18n.DEFAULT if pid == "host" else self.players.get(pid, {}).get("lang", i18n.DEFAULT)
        cat_meta = categories.get(self.category, {})
        v = {"code": self.code, "state": "closed" if self.closed else self.state,
             "topic": self.category, "lang": lang,
             "category": ((cat_meta.get("name_en") if lang == "en" else None)
                          or cat_meta.get("name", self.category)),
             "region": self.region or "", "unit": list(self.unit or []),
             "unit_name": self.unit_label(lang),
             "mode": self.mode, "teams": self.teams,
             "class_code": self.class_code, "has_roster": bool(self.roster),
             "notice": self.notice, "count": self.count,
             "players": len(self.players), "limit": self.limit, "total": len(self.questions)}
        if self.state in ("question", "reveal"):
            v["q"] = self.public_question(lang)
            v["limit"] = self.q_lim or self.limit    # 逐題:計算題會比老師設定的更長
            v["calc"] = bool(self.questions[self.qi].get("calc"))
            v["remaining"] = max(0.0, round(self.deadline - time.time(), 2)) if self.q_lim else None
            v["elapsed"] = round(time.time() - self.q_started, 1)
            v["manual"] = not self.q_lim
            v["answered"] = len(self.answers)
        if self.state == "reveal":
            v["reveal"] = self.reveal
            if lang == "en" and self.reveal:
                q = self.questions[self.qi]
                v["reveal"] = {**self.reveal,
                               "explanation": i18n.pick(q, "explanation", lang) or "",
                               "fun_fact": i18n.pick(q, "fun_fact", lang) or ""}
            v["last_q"] = self.qi == len(self.questions) - 1
        if self.mode == "team" and self.state in ("lobby", "reveal", "final"):
            v["team_board"] = self.team_board()
        if pid == "host":
            v["role"] = "host"
            v["roster"] = self.board(with_pid=True)
            if self.roster:
                here = {p["sid"] for p in self.players.values() if p.get("sid")}
                v["missing"] = [r["name"] for r in self.roster if r["sid"] not in here]
                v["roster_size"] = len(self.roster)
            if self.state == "reveal":
                v["top"] = self.board(5, with_pid=True)
            if self.state == "final":
                v["final"] = self.board(with_pid=True)
                v["saved"] = self.saved
        else:
            p = self.players[pid]
            v.update(role="player", name=p["name"], score=p["score"], streak=p["streak"],
                     team=p.get("team", ""), sid=p.get("sid", ""), bonus=p.get("bonus", 0))
            if self.state == "question":
                a = self.answers.get(pid)
                v["my_answer"] = None if a is None else a[0]
            if self.state == "reveal":
                v["result"] = p["last"]
                v["rank"] = p.get("rank")
                v["move"] = p.get("move", 0)
            if self.state == "final":
                rank = next(i + 1 for i, (k, _) in enumerate(self.ranking()) if k == pid)
                v["rank"] = rank
                v["podium"] = self.board(3)
                v["right"] = p["right"]
        return v


# ================================================================ 工具
ENTRY_OK = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_"


def clean_entry(s):
    """固定入口代碼:只留英數與 - _,轉大寫,最多 24 個字。空的就是沒有設。"""
    s = str(s or "").strip().upper().replace(" ", "-")
    s = "".join(ch for ch in s if ch in ENTRY_OK)[:24]
    while "--" in s:
        s = s.replace("--", "-")
    return s.strip("-_")


def entry_from_class(code):
    """班級代碼可以直接當入口代碼,但只在它本來就是英數的時候。

    「程式設計-115-1」這種中文代碼濾完只剩「115-1」,不同課會撞在一起,
    那還不如不要自動帶,讓老師自己填一個。
    """
    raw = str(code or "").strip().upper().replace(" ", "-")
    auto = clean_entry(raw)
    return auto if len(auto) >= 3 and auto == raw.strip("-_") else ""


def room_of_entry(e):
    """這個入口代碼現在開著的考坊(有多間就給最新開的那一間)"""
    e = clean_entry(e)
    if not e:
        return None
    live = [r for r in rooms.values() if not r.closed and r.entry == e]
    return max(live, key=lambda r: r.created) if live else None


def _new_code():
    for _ in range(1000):
        code = f"{random.randint(0, 9999):04d}"
        if code not in rooms:
            return code
    raise RuntimeError("考場太多了")


def _cleanup():
    now = time.time()
    for code in [c for c, r in rooms.items() if now - r.touched > ROOM_TTL]:
        r = rooms.pop(code)
        r.closed = True
        r.bump()


def same_token(a, b):
    """比對通行碼。直接丟給 compare_digest 的話,對方傳中文進來會讓伺服器噴 500"""
    try:
        return secrets.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))
    except Exception:
        return False


def _body():
    return request.get_json(silent=True) or {}


def _host_room(b):
    r = rooms.get(str(b.get("code", "")))
    if not r or r.closed or not same_token(b.get("token", ""), r.host_token):
        return None
    return r


def _player(b):
    r = rooms.get(str(b.get("code", "")))
    if not r or r.closed:
        return None, None
    pid = str(b.get("pid", ""))
    p = r.players.get(pid)
    if not p or not same_token(b.get("token", ""), p["token"]):
        return r, None
    return r, pid


def _private(ip):
    return (ip.startswith("192.168.") or ip.startswith("10.")
            or (ip.startswith("172.") and ip.split(".")[1].isdigit() and 16 <= int(ip.split(".")[1]) <= 31))


def lan_ip():
    """這台電腦對外的主要區網 IP"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def lan_ips():
    """
    列出這台電腦所有可能的區網 IP。
    筆電常同時有 Wi-Fi、有線網路、VPN 等多張網卡，自動挑的那個不一定是手機連得到的，
    所以主持台會把全部列出來讓老師切換。
    """
    ips = []
    main = lan_ip()
    if _private(main):
        ips.append(main)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if _private(ip) and ip not in ips:
                ips.append(ip)
    except OSError:
        pass
    return ips or [main]


def err(msg, code=400):
    return jsonify(error=msg), code


# ================================================================ 主持人 API
@bp.post("/api/mp/create")
def create():
    b = _body()
    cat = b.get("category", "mix")
    if cat not in categories:
        return err("沒有這個主題")
    # 只堵「開考坊」這個動作。學生進來考試走的是 join/view,那條路不會經過這裡,
    # 所以老師開好房之後,學生的體驗跟以前一模一樣。
    # 不擋的話,學生自己開一間課程主題的房,就能一題一題把題庫翻完。
    if not gate.allow(cat, request):
        return err("課程題庫要先解鎖才能開考坊", 403)
    count, limit = int(b.get("count", 10)), int(b.get("time", 20))
    if count not in COUNTS or limit not in TIMES:
        return err("題數或秒數不在可選範圍內")
    region = b.get("region") or None
    unit = clean_units(b.get("unit"))          # 單元可以複選,最多 MAX_UNITS 個
    unit_name = str(b.get("unit_name", ""))[:80]
    mode = "team" if b.get("mode") == "team" else "solo"
    entry = clean_entry(b.get("entry", ""))

    # ---- 班級(選填):有填才會累積積分 ----
    class_code = classroom.clean_code(b.get("class_code", ""))
    admin_code = None
    roster = []
    if class_code:
        cls = classroom.get(class_code)
        if cls:
            if not classroom.check(class_code, b.get("admin_code", "")):
                return err("這個班級已經存在,請輸入管理碼", 403)
            roster = classroom.get_roster(class_code)
        else:
            admin_code = classroom.create(class_code)          # 新班級,產生管理碼
    # ---- 分組名單(選填):上傳後覆蓋班級名單 ----
    if b.get("roster_text"):
        roster = classroom.parse_roster(b["roster_text"])
        if not roster:
            return err("名單讀不到資料。每一行請寫「學號,姓名」,還沒分組的話組別那一欄留空或不寫都可以")
        if class_code:
            classroom.set_roster(class_code, roster)
    # ---- 隊伍 ----
    # 學期初常常還沒分組,名單只有學號與姓名。這種情況直接跑個人賽,
    # 不要硬生出「第一組、第二組」逼全班在手機上自己選隊。
    teams, note = [], ""
    if mode == "team":
        teams = classroom.teams_of(roster)
        if roster and not teams:
            mode, teams = "solo", []
            note = "這份名單沒有組別，這一場改用個人賽。等分組完成後，名單補上第三欄再開分組賽。"
        elif not teams:                        # 完全沒有名單:維持原本的「學生自己選隊」
            n = max(2, min(MAX_TEAMS, int(b.get("team_count", 4))))
            teams = [f"第{'一二三四五六七八'[i]}組" for i in range(n)]
        elif roster:
            missing = sum(1 for r in roster if not r["team"])
            if missing:
                note = f"名單裡有 {missing} 位還沒分組，他們加入後要自己在手機上選一隊。"

    with rooms_lock:
        _cleanup()
        code = _new_code()
        r = Room(code, cat, count, limit, region, mode, teams, class_code, roster, unit, unit_name,
                 entry=entry or entry_from_class(class_code))
        if not r.questions:
            return err("這個主題目前沒有可用的題目", 503)
        rooms[code] = r
    # 加入連結:自己的電腦要換成區網 IP,手機才連得到;部署在雲端時直接用網域
    host = request.host
    hostname = host.split(":")[0]
    port = host.split(":")[1] if ":" in host else ("443" if request.scheme == "https" else "80")
    local = hostname in ("127.0.0.1", "localhost") or _private(hostname)
    if hostname in ("127.0.0.1", "localhost"):
        host = f"{lan_ip()}:{port}"
    urls = [f"{request.scheme}://{host}/play?code={code}"]
    if local:                                  # 只有區網模式才需要列出其他網卡
        for ip in lan_ips():
            u = f"{request.scheme}://{ip}:{port}/play?code={code}"
            if u not in urls:
                urls.append(u)
    base = f"{request.scheme}://{host}"
    return jsonify(code=code, token=r.host_token, join_url=urls[0], join_urls=urls,
                   total=len(r.questions), teams=teams, roster_size=len(roster),
                   class_code=class_code, admin_code=admin_code,
                   entry=r.entry, entry_url=(f"{base}/j/{r.entry}" if r.entry else ""),
                   mode=mode, note=note)


@bp.post("/api/mp/roster")
def upload_roster():
    """開考場之後再上傳/更換分組名單"""
    b = _body()
    with rooms_lock:
        r = _host_room(b)
        if not r:
            return err("考場不存在或你不是主持人", 403)
        if r.state != "lobby":
            return err("遊戲已經開始,不能換名單")
        rows = classroom.parse_roster(b.get("roster_text", ""))
        if not rows:
            return err("名單讀不到資料,請確認格式為:學號,姓名,組別")
        r.roster = rows
        if r.class_code:
            classroom.set_roster(r.class_code, rows)
        if r.mode == "team":
            teams = classroom.teams_of(rows)
            if teams:
                r.teams = teams
                for p in r.players.values():                  # 已加入的人依名單重新歸隊
                    m = r.roster_of(p.get("sid", ""))
                    if m and m["team"]:
                        p["team"] = m["team"]
        r.bump()
    return jsonify(ok=True, teams=r.teams, roster_size=len(rows))


@bp.get("/api/mp/export")
def export_game():
    """匯出這一場的成績 CSV(不必存到班級也能下載)"""
    r = rooms.get(request.args.get("code", ""))
    if not r or not same_token(request.args.get("token", ""), r.host_token):
        return err("考場不存在或你不是主持人", 403)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["名次", "學號", "姓名", "組別", "分數", "答對題數", "總題數", "課堂加分"])
    for i, (_, p) in enumerate(r.ranking(), 1):
        w.writerow([i, p.get("sid", ""), p["name"], p.get("team", ""), p["score"],
                    p["right"], len(r.questions), p.get("bonus", 0)])
    name = f"{r.class_code or 'PULSE'}-{time.strftime('%m%d')}-成績.csv"
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition":
                             f"attachment; filename=quiz-scores.csv; filename*=UTF-8''{quote(name)}"})


@bp.post("/api/mp/save_class")
def save_class():
    """把這一場的成績存進班級累積積分"""
    b = _body()
    with rooms_lock:
        r = _host_room(b)
        if not r:
            return err("考場不存在或你不是主持人", 403)
        if not r.class_code:
            return err("這場沒有設定班級代碼")
        if r.state != "final":
            return err("等放榜後才能存入")
        if r.saved:
            return err("這場已經存過了")
        results = [{"sid": p.get("sid") or p["name"], "name": p["name"], "team": p.get("team", ""),
                    "points": p["score"], "correct": p["right"], "answered": len(r.questions),
                    "bonus": p.get("bonus", 0)}
                   for p in r.players.values()]
        topic = r.category + (f"・{r.unit_name}" if r.unit_name else "")
        classroom.save_game(r.class_code, topic, results, len(r.questions))
        r.saved = True
        r.bump()
    return jsonify(ok=True, saved=len(results))


@bp.post("/api/mp/start")
def start():
    b = _body()
    with rooms_lock:
        r = _host_room(b)
        if not r:
            return err("考場不存在或你不是主持人", 403)
        if r.state != "lobby":
            return err("遊戲已經開始了")
        if not r.players:
            return err("還沒有玩家加入")
        if r.mode == "team":
            no_team = [p["name"] for p in r.players.values() if not p.get("team")]
            if no_team:
                return err("還有人沒選隊:" + "、".join(no_team[:5]))
        r.start_question()
    return jsonify(ok=True)


@bp.post("/api/mp/reveal")
def reveal():
    with rooms_lock:
        r = _host_room(_body())
        if not r:
            return err("考場不存在或你不是主持人", 403)
        if r.state == "question":
            r.do_reveal()
    return jsonify(ok=True)


@bp.post("/api/mp/next")
def next_q():
    with rooms_lock:
        r = _host_room(_body())
        if not r:
            return err("考場不存在或你不是主持人", 403)
        if r.state == "reveal":
            r.start_question()
    return jsonify(ok=True)


@bp.post("/api/mp/again")
def again():
    with rooms_lock:
        r = _host_room(_body())
        if not r:
            return err("考場不存在或你不是主持人", 403)
        r.new_round()
        r.bump()
    return jsonify(ok=True)


@bp.post("/api/mp/abort")
def abort_game():
    """考到一半要中斷:回到等待畫面,學生留在原位,分數清零,題目重抽"""
    with rooms_lock:
        r = _host_room(_body())
        if not r:
            return err("考場不存在或你不是主持人", 403)
        if r.state == "lobby":
            return err("現在沒有進行中的考試")
        r.new_round()
        r.notice = "老師中斷了這一場，請稍等一下，等老師重新開始。"
        r.bump()
    return jsonify(ok=True)


@bp.post("/api/mp/reconfig")
def reconfig():
    """不關考坊、不趕人,直接換一套題目(主題、單元、題數、秒數)"""
    b = _body()
    with rooms_lock:
        r = _host_room(b)
        if not r:
            return err("考場不存在或你不是主持人", 403)
        if r.state != "lobby":
            return err("請先中斷目前這一場,再換題目")
        cat = b.get("category", r.category)
        if cat not in categories:
            return err("沒有這個主題")
        # 換題目也要過門禁。少了這一行,學生可以先開一間地理考坊,再用 reconfig
        # 把它換成課程主題,整個鎖就繞過去了。
        if not gate.allow(cat, request):
            return err("課程題庫要先解鎖", 403)
        count = int(b.get("count", r.count))
        limit = int(b.get("time", r.limit))
        if count not in COUNTS or limit not in TIMES:
            return err("題數或秒數不在可選範圍內")
        old = (r.category, r.region, r.unit, r.unit_name, r.count, r.limit)
        r.category = cat
        r.region = b.get("region") or None
        r.unit = clean_units(b.get("unit"))
        r.unit_name = str(b.get("unit_name", ""))[:80]
        r.count, r.limit = count, limit
        r.q_lim = limit            # 還沒出題,先跟老師設定一致;出題時 start_question 會逐題重算
        r.new_round()
        if not r.questions:                       # 抽不到題就整組還原
            (r.category, r.region, r.unit, r.unit_name, r.count, r.limit) = old
            r.new_round()
            return err("這個主題或單元目前沒有可用的題目", 503)
        r.notice = "老師換了一套題目，等老師開始。"
        r.bump()
    return jsonify(ok=True, total=len(r.questions),
                   category=categories.get(r.category, {}).get("name", r.category))


@bp.post("/api/mp/close")
def close():
    with rooms_lock:
        r = _host_room(_body())
        if r:
            r.closed = True
            rooms.pop(r.code, None)
            r.bump()
    return jsonify(ok=True)


# ================================================================ 玩家 API
@bp.get("/api/mp/entry")
def entry_lookup():
    """固定入口:這個代碼現在有沒有開著的考坊"""
    r = room_of_entry(request.args.get("e", ""))
    if not r:
        return jsonify(waiting=True)
    return jsonify(code=r.code, category=categories.get(r.category, {}).get("name", r.category),
                   players=len(r.players), state=r.state)


@bp.get("/api/health")
def health():
    """手機開這個網址如果看得到 ok,就表示連得到老師的電腦"""
    return jsonify(ok=True, ips=lan_ips(), rooms=len(rooms), time=time.strftime("%H:%M:%S"))


@bp.get("/api/mp/info")
def info():
    r = rooms.get(request.args.get("code", ""))
    if not r or r.closed:
        return jsonify(exists=False)
    return jsonify(exists=True, state=r.state, players=len(r.players), mode=r.mode,
                   teams=r.teams, has_roster=bool(r.roster), needs_sid=bool(r.roster or r.class_code),
                   category=categories.get(r.category, {}).get("name", r.category))


@bp.post("/api/mp/join")
def join():
    b = _body()
    with rooms_lock:
        r = rooms.get(str(b.get("code", "")))
        if not r or r.closed:
            return err("找不到這個房號,請再確認一次", 404)
        # 斷線重連:帶著原本的 pid + token 就回到原位
        _, pid = _player(b)
        if pid and pid in r.players and b.get("lang"):
            r.players[pid]["lang"] = i18n.clean(b.get("lang"))
        if pid:
            p = r.players[pid]
            return jsonify(pid=pid, token=p["token"], name=p["name"], team=p.get("team", ""))
        sid = classroom.clean_id(b.get("sid", ""))
        name = clean_name(b.get("name", ""))
        team = str(b.get("team", ""))[:10]

        def seat_of(match, need_offline=True):
            """找一個舊座位讓他接手,回傳 pid"""
            for k, p in r.players.items():
                if match(p) and (p["online"] is False or not need_offline):
                    return k
            return None

        if r.roster:                                   # 有名單:認學號,姓名與組別自動帶出
            if not sid:
                return err("請輸入學號")
            m = r.roster_of(sid)
            if not m:
                return err("名單上沒有這個學號,請確認或洽老師", 403)
            name, team = m["name"], m["team"] or team
        elif r.class_code and not sid:                 # 課堂但沒名單:至少要學號才對得上人
            return err("請輸入學號")
        if not name:
            return err("請輸入 1 到 12 個字的姓名或暱稱")
        # 換手機、清快取、重新掃 QR、手機剛剛沒電:同一個學號就直接接手原本的座位,分數留著。
        # (學號等於身分,所以不管舊裝置是不是還連著都讓他接手;舊裝置會被請回加入畫面。
        #  只有暱稱的場次沒有學號可以認,就只在舊的已離線時才接手。)
        old_pid = (seat_of(lambda p: p.get("sid") == sid, need_offline=False) if sid
                   else seat_of(lambda p: p["name"] == name))
        if old_pid:
            p = r.players[old_pid]
            p["token"] = secrets.token_urlsafe(12)         # 換一張新的,舊裝置就接不回去
            p["conn_gen"] = p.get("conn_gen", 0) + 1       # 舊裝置那條連線會自己收掉
            r.bump()
            return jsonify(pid=old_pid, token=p["token"], name=p["name"], team=p.get("team", ""))
        if any(p["name"] == name for p in r.players.values()):
            return err("這個名字已經有人用了,請加上學號後兩碼")
        if sid and any(p.get("sid") == sid for p in r.players.values()):
            return err("這個學號正在線上。如果是你自己,請回到原本那個分頁;不然請洽老師")
        if len(r.players) >= MAX_PLAYERS:
            return err("考場已滿")
        if r.mode == "team" and team not in r.teams:
            team = ""                                   # 之後在選隊畫面挑
        pid = secrets.token_hex(4)
        r.players[pid] = {"name": name, "sid": sid, "team": team, "token": secrets.token_urlsafe(12),
                          "lang": i18n.clean(b.get("lang")),   # 每個學生各看各的語言
                          "score": 0, "streak": 0, "right": 0, "bonus": 0.0, "last": None,
                          "online": False, "conns": 0, "conn_gen": 0, "joined": time.time()}
        r.bump()
    return jsonify(pid=pid, token=r.players[pid]["token"], name=name,
                   team=r.players[pid]["team"], lang=r.players[pid].get("lang", i18n.DEFAULT))


@bp.post("/api/mp/lang")
def set_lang():
    """學生中途換語言。只影響他自己 —— 答案存的是索引,兩種語言共用,
    所以計分、分布圖、排行榜都不受影響。"""
    b = _body()
    with rooms_lock:
        r, pid = _player(b)
        if not pid or pid == "host":
            return err("請重新加入考坊", 403)
        r.players[pid]["lang"] = i18n.clean(b.get("lang"))
        r.bump()                                  # 馬上推一份新的畫面給他
        return jsonify(ok=True, lang=r.players[pid]["lang"])


@bp.post("/api/mp/kick")
def kick():
    """主持人把某位考生移出考坊(例如學號打錯)"""
    b = _body()
    with rooms_lock:
        r = _host_room(b)
        if not r:
            return err("你不是主持人", 403)
        pid = str(b.get("pid", ""))
        p = r.players.pop(pid, None)
        if not p:
            return err("這個人已經不在考坊裡了", 404)
        r.answers.pop(pid, None)
        r.kicked[pid] = (p["name"], "kick")
        r.bump()
    return jsonify(ok=True, name=p["name"])


@bp.post("/api/mp/clear")
def clear_players():
    """把目前加入的人全部清掉,名單重來(例如測試完要正式開始,或上一班沒關就換班)"""
    b = _body()
    with rooms_lock:
        r = _host_room(b)
        if not r:
            return err("你不是主持人", 403)
        n = len(r.players)
        for pid, p in r.players.items():
            r.kicked[pid] = (p["name"], "clear")
        r.players.clear()
        r.answers.clear()
        r.prev_rank = {}
        r.bump()
    return jsonify(ok=True, cleared=n)


@bp.get("/api/mp/view")
def view_once():
    """即時連線(SSE)被擋住時的備援:每隔兩秒問一次現在該看什麼"""
    code = request.args.get("code", "")
    pid = request.args.get("pid", "")
    token = request.args.get("token", "")
    r = rooms.get(code)
    if not r:
        return jsonify(gone=True), 404
    if pid == "host":
        if not same_token(token, r.host_token):
            return err("你不是主持人", 403)
    elif pid in r.kicked:
        nm, why = r.kicked[pid]
        return jsonify(kicked=True, name=nm, reason=why)
    elif pid not in r.players or not same_token(token, r.players[pid]["token"]):
        return err("請重新加入考坊", 403)
    with rooms_lock:
        return jsonify(r.view(pid))


@bp.post("/api/mp/team")
def choose_team():
    """分組賽:玩家自己選隊(名單已指定組別的話不能改)"""
    b = _body()
    with rooms_lock:
        r, pid = _player(b)
        if not pid:
            return err("請重新加入考場", 403)
        if r.mode != "team":
            return err("這場不是分組賽")
        if r.state != "lobby":
            return err("遊戲已經開始,不能換隊")
        if r.roster_of(r.players[pid].get("sid", "")) and r.roster_of(r.players[pid]["sid"])["team"]:
            return err("你的組別由名單決定")
        team = str(b.get("team", ""))
        if team not in r.teams:
            return err("沒有這一隊")
        r.players[pid]["team"] = team
        r.bump()
    return jsonify(ok=True, team=team)


@bp.post("/api/mp/answer")
def answer():
    b = _body()
    with rooms_lock:
        r, pid = _player(b)
        if not pid:
            return err("請重新加入考場", 403)
        choice = b.get("choice")
        if not isinstance(choice, int):
            return err("答案格式錯誤")
        if int(b.get("index", -1)) != r.qi:
            return err("這題已經結束了", 409)
        ok = r.answer(pid, choice)
    return jsonify(ok=ok)


# ================================================================ 即時推播
@bp.get("/api/mp/stream")
def stream():
    code = request.args.get("code", "")
    pid = request.args.get("pid", "")
    token = request.args.get("token", "")
    r = rooms.get(code)
    if not r:
        return err("考場不存在", 404)
    if pid == "host":
        if not same_token(token, r.host_token):
            return err("你不是主持人", 403)
    elif pid in r.kicked:                       # 被移出的人重新連線:直接告訴他,不要一直重試
        nm, why = r.kicked[pid]
        msg = json.dumps({"kicked": True, "name": nm, "reason": why}, ensure_ascii=False)
        return Response(f"data: {msg}\n\n", mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
    elif pid not in r.players or not same_token(token, r.players[pid]["token"]):
        return err("請重新加入考坊", 403)

    def gen():
        last = -1
        mine = 0
        if pid != "host":
            p = r.players[pid]
            mine = p["conn_gen"] = p.get("conn_gen", 0) + 1   # 只有最新這一條算數
            p["conns"] += 1
            p["online"] = True
            r.bump()
        try:
            while True:
                with r.cond:
                    if r.version == last:
                        r.cond.wait(timeout=5)     # 每 5 秒一次心跳,手機才能及早發現斷線
                    changed = r.version != last
                    last = r.version
                if pid != "host" and pid not in r.players:      # 被主持人移出考坊:先通知本人
                    nm, why = r.kicked.get(pid, ("", "kick"))
                    msg = {"kicked": True, "name": nm, "reason": why}
                    yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                    return
                if pid != "host" and r.players[pid].get("conn_gen") != mine:
                    return                  # 這個人又開了新的連線,舊的就收掉
                if not changed:
                    # 心跳:除了避免連線被中間設備切斷,也讓手機知道「這條線還活著」
                    yield 'data: {"ping":1}\n\n'
                    continue
                with rooms_lock:
                    data = r.view(pid)
                yield f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                if r.closed:
                    return
        finally:
            if pid != "host" and pid in r.players:
                p = r.players[pid]
                p["conns"] = max(0, p["conns"] - 1)
                p["online"] = p["conns"] > 0 or p.get("conn_gen") != mine
                r.bump()

    return Response(gen(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

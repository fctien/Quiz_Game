"""
題目的中英雙語。

做法:英文放在同一筆題目裡,欄位名加 `_en` 後綴 ——
不另外開 `ai.en.json`。因為 `answer` 是**索引**,兩個檔會各自漂移:
哪天中文版調了選項順序而英文版沒跟著調,英文模式下的答案就是錯的,
而且不會有任何錯誤訊息。放同一筆裡,配對不可能跑掉。

```json
{
  "question": "……",        "question_en": "……",
  "options": ["甲","乙","丙","丁"],
  "options_en": ["A","B","C","D"],   ← 順序必須跟中文完全一樣
  "answer": 2,
  "explanation": "……",      "explanation_en": "……"
}
```

**沒有英文就自動退回中文。** 這一條是整件事能不能漸進進行的關鍵:
今天翻 W1–W4、明天翻 W5–W8,中間任何時候系統都是可用的。
沒有 fallback 就會變成「全部翻完才能上線」,而且以後每加一題都得兩種語言同時到位,
否則英文模式下某些單元會莫名其妙變少題。
"""

DEFAULT = "zh"
LANGS = ("zh", "en")

# 會跟著語言換的欄位
FIELDS = ("question", "options", "explanation", "fun_fact", "unit_name", "chain_intro")


def clean(v):
    """前端傳什麼都收,只認得出 en 就是英文,其餘一律中文"""
    return "en" if str(v or "").strip().lower().startswith("en") else "zh"


def has_en(q):
    """這一題翻好了沒。題幹和選項都有才算 —— 只翻題幹沒翻選項是半套,不能用。"""
    return bool(q.get("question_en")) and bool(q.get("options_en"))


def pick(q, field, lang=DEFAULT):
    """取一個欄位,英文缺就退回中文"""
    if lang == "en":
        v = q.get(field + "_en")
        if v:
            return v
    return q.get(field)


def localize(q, lang=DEFAULT):
    """把一題換成單一語言的樣子。`_en` 欄位不會留在結果裡,不會送兩份到前端。"""
    out = {k: v for k, v in q.items() if not k.endswith("_en")}
    if lang == "en":
        for f in FIELDS:
            v = q.get(f + "_en")
            if v:
                out[f] = v
        # 這一題實際顯示的是哪一種語言。還沒翻的題目前端可以標一下,
        # 免得外籍生以為是系統壞了。
        out["shown_lang"] = "en" if has_en(q) else "zh"
    return out


def audit(questions):
    """題庫健檢:回傳 (已翻題數, 問題清單)。

    最重要的是選項數量要一致 —— `answer` 是索引,數量不同就代表索引對不上,
    英文模式下會判到別的選項去。
    """
    done, bad = 0, []
    for q in questions:
        qid = q.get("id", "?")
        en_opts = q.get("options_en")
        if q.get("question_en") and not en_opts:
            bad.append(f"{qid}: 翻了題幹但沒翻選項")
        if en_opts and not q.get("question_en"):
            bad.append(f"{qid}: 翻了選項但沒翻題幹")
        if en_opts:
            if len(en_opts) != len(q.get("options", [])):
                bad.append(f"{qid}: 選項數不一樣(中 {len(q.get('options', []))} / 英 {len(en_opts)})"
                           " —— answer 是索引,這會判到別的選項")
            if any(not str(o).strip() for o in en_opts):
                bad.append(f"{qid}: 英文選項裡有空白的")
        if has_en(q):
            done += 1
    return done, bad

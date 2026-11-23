#!/usr/bin/env python3
"""每日產業新聞摘要：抓 RSS → Gemini 免費模型分析 → 寄 Email

用法：
  python main.py              # 正式執行：抓新聞、分析、寄信
  python main.py --dry-run    # 不寄信，把結果存成 preview.html
  python main.py --no-llm     # 不呼叫模型，只列出抓到的標題（測試抓取用）
"""
import argparse
import html
import os
import re
import smtplib
import sys
import time
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

import markdown
import requests
import yaml
import feedparser

TZ = ZoneInfo("Asia/Taipei")
UA = {"User-Agent": "Mozilla/5.0 (compatible; news-digest/1.0)"}
LOCALES = {
    "zh": "hl=zh-TW&gl=TW&ceid=TW:zh-Hant",
    "en": "hl=en-US&gl=US&ceid=US:en",
}
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


# ---------- 抓新聞 ----------

def fetch_feed(url):
    """抓一個 RSS，回傳 entries；失敗只印警告，不中斷整體流程。"""
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        return feedparser.parse(r.content).entries
    except Exception as e:  # noqa: BLE001
        print(f"[warn] 抓取失敗 {url[:80]}...: {e}", file=sys.stderr)
        return []


def google_news_url(query, lang, hours):
    q = quote_plus(f"{query} when:{hours}h")
    return f"https://news.google.com/rss/search?q={q}&{LOCALES[lang]}"


def to_item(entry):
    title = html.unescape(entry.get("title", "")).strip()
    source = ""
    src = entry.get("source")
    if src:
        source = src.get("title", "") if hasattr(src, "get") else str(src)
    # Google News 標題結尾會帶「 - 媒體名」，拆出來
    if source and title.endswith(f" - {source}"):
        title = title[: -len(source) - 3].strip()
    elif " - " in title:
        title, _, tail = title.rpartition(" - ")
        source = source or tail
    published = None
    if entry.get("published_parsed"):
        published = datetime(*entry.published_parsed[:6], tzinfo=timezone.utc)
    return {
        "title": title,
        "source": source.strip(),
        "link": entry.get("link", ""),
        "published": published,
    }


def collect_topic(topic, settings):
    hours = settings["window_hours"]
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
    urls = [g for g in topic.get("feeds", [])]
    urls += [google_news_url(q["q"], q.get("lang", "zh"), hours) for q in topic.get("queries", [])]

    items, seen = [], set()
    for url in urls:
        for entry in fetch_feed(url):
            it = to_item(entry)
            if not it["title"]:
                continue
            if it["published"] and it["published"] < cutoff:
                continue
            key = re.sub(r"\W+", "", it["title"].lower())[:40]
            if key in seen:
                continue
            seen.add(key)
            items.append(it)

    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    items.sort(key=lambda x: x["published"] or epoch, reverse=True)
    return items[: settings["max_items_per_topic"]]


# ---------- 模型分析 ----------

SYSTEM_PROMPT = """你是一位資深的產業與金融市場分析師，為一位關注半導體、金融市場與國際局勢的台灣投資人撰寫每日快報。
規則：
1. 全程使用繁體中文（台灣用語）。
2. 你只能根據我提供的新聞標題與來源做分析，不可捏造標題中沒有的數字、引述或細節。資訊不足時直接說「資訊有限」。
3. 多則標題指向同一事件時要合併，並標註來源編號，例如 [S3][S7]。
4. 區分「事實（新聞報導的內容）」與「推論（你的判讀）」，推論要明講是推論。
5. 這是資訊整理，不是投資建議；不要給買賣建議，也不要預測具體價格。
6. 精簡、不廢話，優先放對市場或產業有實質影響的事件。"""


def build_prompt(topics_data, edition, now):
    parts = [
        f"現在是台灣時間 {now:%Y-%m-%d %H:%M}（{edition}）。以下是各主題最近的新聞標題，格式：[編號] 標題（來源，時間）。\n"
    ]
    for t in topics_data:
        parts.append(f"\n## 主題：{t['name']}（關注面向：{t['focus']}）")
        if not t["items"]:
            parts.append("（這段時間沒有抓到相關新聞）")
        for i, it in enumerate(t["items"], 1):
            ts = it["published"].astimezone(TZ).strftime("%m/%d %H:%M") if it["published"] else "時間不明"
            parts.append(f"[{t['prefix']}{i}] {it['title']}（{it['source'] or '來源不明'}，{ts}）")

    parts.append(
        """
請輸出 Markdown，結構如下（標題文字照抄）：

## 今日總覽
用 2～3 句話講今天最重要的事，以及三個主題之間有沒有關聯。

然後針對每個主題各一個區塊：

## <主題名稱>
**重點事件**
- 3～5 點，每點一兩句，結尾標註來源編號

**對市場／產業的可能影響（推論）**
- 2～3 點，說明傳導路徑，語氣保持不確定性

**接下來值得追蹤**
- 1～3 點（即將公布的數據、會議、財報、政策期限等；標題中沒提到的就不要編）

如果某主題沒有新聞，該區塊只寫一句「這段時間沒有相關新聞」。"""
    )
    return "\n".join(parts)


def call_gemini(model, prompt, api_key, retries=3):
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.3, "maxOutputTokens": 8192},
    }
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    last_err = None
    for attempt in range(retries):
        try:
            r = requests.post(GEMINI_URL.format(model=model), json=body, headers=headers, timeout=120)
            if r.status_code in (429, 500, 503):
                last_err = f"HTTP {r.status_code}"
                time.sleep(15 * (attempt + 1))
                continue
            r.raise_for_status()
            data = r.json()
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text
            last_err = "模型回傳空內容"
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            time.sleep(5)
    raise RuntimeError(f"{model} 呼叫失敗：{last_err}")


def analyze(prompt, settings, api_key):
    for model in (settings["model"], settings.get("fallback_model")):
        if not model:
            continue
        try:
            print(f"[info] 使用模型 {model}")
            return call_gemini(model, prompt, api_key), model
        except RuntimeError as e:
            print(f"[warn] {e}", file=sys.stderr)
    return None, None


# ---------- 組信 ----------

CSS = """
body{font-family:-apple-system,'Segoe UI','Noto Sans TC',sans-serif;color:#1f2328;line-height:1.65;max-width:720px;margin:0 auto;padding:16px}
h1{font-size:20px;border-bottom:2px solid #1f2328;padding-bottom:8px}
h2{font-size:17px;margin-top:28px;border-left:4px solid #2563eb;padding-left:8px}
ul{padding-left:20px} li{margin:4px 0}
.src{font-size:13px;color:#57606a} .src a{color:#2563eb;text-decoration:none}
.note{font-size:12px;color:#8b949e;margin-top:32px;border-top:1px solid #d0d7de;padding-top:12px}
.warn{background:#fff8c5;border:1px solid #d4a72c;padding:8px 12px;border-radius:6px;font-size:14px}
"""


def sources_html(topics_data):
    out = ["<h2>原始新聞連結</h2>"]
    for t in topics_data:
        out.append(f"<p><strong>{html.escape(t['name'])}</strong></p><div class='src'><ol style='padding-left:0;list-style:none'>")
        for i, it in enumerate(t["items"], 1):
            out.append(
                f"<li>[{t['prefix']}{i}] <a href='{html.escape(it['link'])}'>{html.escape(it['title'])}</a>"
                f" <span>— {html.escape(it['source'])}</span></li>"
            )
        out.append("</ol></div>")
    return "\n".join(out)


def raw_list_html(topics_data):
    """模型失敗時的備援：直接列標題。"""
    return sources_html(topics_data)


def build_html(title, analysis_md, topics_data, model_used, warn=None):
    body = ""
    if warn:
        body += f"<p class='warn'>{html.escape(warn)}</p>"
    if analysis_md:
        body += markdown.markdown(analysis_md, extensions=["extra"])
    body += sources_html(topics_data)
    foot = "本信由程式自動產生，內容為新聞標題的資訊整理"
    foot += f"，分析模型：{model_used}" if model_used else ""
    foot += "。不構成任何投資建議。"
    return (
        f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}</style></head>"
        f"<body><h1>{html.escape(title)}</h1>{body}<p class='note'>{foot}</p></body></html>"
    )


def send_mail(subject, html_body, sender_name):
    user = os.environ["GMAIL_USER"]
    pwd = os.environ["GMAIL_APP_PASSWORD"].replace(" ", "")
    to = os.environ.get("MAIL_TO") or user
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = formataddr((sender_name, user))
    msg["To"] = to
    msg.attach(MIMEText("請使用支援 HTML 的信箱閱讀本信。", "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as s:
        s.login(user, pwd)
        s.sendmail(user, [a.strip() for a in to.split(",")], msg.as_string())
    print(f"[info] 已寄出 → {to}")


# ---------- 主流程 ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="不寄信，輸出 preview.html")
    ap.add_argument("--no-llm", action="store_true", help="不呼叫模型，只列出標題")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.yaml"))
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    settings = cfg["settings"]

    now = datetime.now(TZ)
    edition = "早報" if now.hour < 13 else "晚報"
    title = f"{settings.get('sender_name', '每日產業快報')} {edition}｜{now:%Y-%m-%d}"

    topics_data = []
    for idx, t in enumerate(cfg["topics"]):
        items = collect_topic(t, settings)
        print(f"[info] {t['name']}：{len(items)} 則")
        topics_data.append({"name": t["name"], "focus": t.get("focus", ""), "items": items, "prefix": f"S{idx + 1}-"})

    if not any(t["items"] for t in topics_data):
        print("[error] 所有主題都沒抓到新聞，可能是網路或來源問題。", file=sys.stderr)
        sys.exit(1)

    analysis, model_used, warn = None, None, None
    if args.no_llm:
        warn = "（--no-llm 模式）以下僅列出抓到的新聞標題。"
    else:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            print("[error] 缺少環境變數 GEMINI_API_KEY", file=sys.stderr)
            sys.exit(1)
        analysis, model_used = analyze(build_prompt(topics_data, edition, now), settings, api_key)
        if analysis is None:
            warn = "AI 分析這次失敗了（額度或服務暫時問題），以下先附上原始新聞標題。"

    html_body = build_html(title, analysis, topics_data, model_used, warn)

    if args.dry_run or args.no_llm:
        with open("preview.html", "w", encoding="utf-8") as f:
            f.write(html_body)
        print("[info] 已輸出 preview.html")
        return

    send_mail(title, html_body, settings.get("sender_name", "每日產業快報"))


if __name__ == "__main__":
    main()

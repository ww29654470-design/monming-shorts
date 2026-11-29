#!/usr/bin/env python3
# 莫名知道 v2：免費 RSS 研究 + Gemini 腳本 + 第二輪查核
import os, re, json, time, urllib.parse, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from html import unescape

OUT = "output"
os.makedirs(OUT, exist_ok=True)
API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash").strip()

# 依序嘗試備援模型；實際可用性及免費額度依 Google AI Studio 帳戶與地區而定。
FREE_FALLBACK_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]
MODEL_USED = {}

if not API_KEY:
    raise SystemExit("缺少 GEMINI_API_KEY。請在 GitHub Actions Secrets 設定 Gemini API Key。")


def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "MoMingShorts/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read()


def parse_rss(url, limit=12):
    try:
        root = ET.fromstring(fetch(url))
        found = []
        for item in root.findall(".//item")[:limit]:
            title = unescape((item.findtext("title") or "").strip())
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            source_el = item.find("source")
            publisher = ((source_el.text or "").strip()
                         if source_el is not None else "Google News")
            publisher_url = source_el.attrib.get("url", "") if source_el is not None else ""
            if not title or not link:
                continue
            try:
                published = parsedate_to_datetime(pub)
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) - published > timedelta(days=4):
                    continue
            except Exception:
                pass
            found.append({
                "title": title,
                "url": link,
                "published": pub,
                "publisher": publisher,
                "publisher_url": publisher_url
            })
        return found
    except Exception as exc:
        print("RSS unavailable:", str(exc)[:160])
        return []


def get_headlines():
    searches = ["台灣 今日 熱門新聞", "科技 AI 最新消息", "奇聞 趣聞 有趣事件", "台股 市場 今日"]
    items = []
    for query in searches:
        url = (
            "https://news.google.com/rss/search?q="
            + urllib.parse.quote(query)
            + "&hl=zh-TW&gl=TW&ceid=TW:zh-Hant"
        )
        items.extend(parse_rss(url, 10))

    items.extend(parse_rss("https://trends.google.com/trending/rss?geo=TW", 12))
    unique, result = set(), []
    for item in items:
        key = re.sub(r"\W+", "", item["title"].lower())
        if key and key not in unique:
            unique.add(key)
            result.append(item)
    return result[:36]


def get_stock_data():
    # Yahoo Finance 公開圖表資料；若端點不可用就略過股票題材，不捏造數字。
    symbols = {"^TWII": "台灣加權指數", "2330.TW": "台積電", "NVDA": "NVIDIA"}
    result = []
    for symbol, name in symbols.items():
        try:
            url = (
                "https://query1.finance.yahoo.com/v8/finance/chart/"
                + urllib.parse.quote(symbol, safe="")
                + "?range=5d&interval=1d"
            )
            data = json.loads(fetch(url).decode("utf-8"))["chart"]["result"][0]
            closes = data["indicators"]["quote"][0]["close"]
            stamps = data["timestamp"]
            values = [
                {
                    "date": datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d"),
                    "close": round(float(value), 2)
                }
                for ts, value in zip(stamps, closes) if value is not None
            ]
            if len(values) >= 2:
                change = round(
                    (values[-1]["close"] / values[-2]["close"] - 1) * 100, 2
                )
                result.append({
                    "symbol": symbol,
                    "name": name,
                    "values": values[-5:],
                    "change_pct": change,
                    "url": url,
                    "note": "Yahoo Finance 公開圖表資料；可能延遲，休市時為最近交易日。"
                })
        except Exception as exc:
            print("Skip market data", symbol, str(exc)[:120])
    return result


def get_channel_analytics():
    endpoint = os.environ.get("DRIVE_UPLOAD_URL", "").strip()
    token = os.environ.get("DRIVE_UPLOAD_TOKEN", "").strip()
    if not endpoint or not token:
        return {}
    try:
        sep = "&" if "?" in endpoint else "?"
        url = endpoint + sep + urllib.parse.urlencode({
            "action": "analytics",
            "token": token
        })
        data = json.loads(fetch(url, 35).decode("utf-8"))
        return data if data.get("success") else {}
    except Exception as exc:
        print(
            "Analytics endpoint not ready; continue without channel metrics:",
            str(exc)[:180]
        )
        return {}


def ask_gemini(prompt):
    models = [MODEL] + [m for m in FREE_FALLBACK_MODELS if m != MODEL]
    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.3,
            "responseMimeType": "application/json",
            "maxOutputTokens": 2200
        }
    }
    errors = []

    for model in models:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            + model
            + ":generateContent?key="
            + urllib.parse.quote(API_KEY)
        )

        # 每個模型最多嘗試 4 次；遇到暫時性錯誤採 30、60、120 秒退避。
        for attempt in range(1, 5):
            request = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            try:
                with urllib.request.urlopen(request, timeout=90) as response:
                    result = json.loads(response.read().decode("utf-8"))

                text = result["candidates"][0]["content"]["parts"][0]["text"].strip()
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
                parsed = json.loads(text)
                MODEL_USED["last"] = model
                print("成功使用 Gemini 模型：" + model)
                return parsed

            except urllib.error.HTTPError as exc:
                errors.append(model + ": HTTP " + str(exc.code))
                if exc.code in (401, 403):
                    raise RuntimeError("Gemini API 金鑰或權限錯誤：" + str(exc))
                if exc.code == 404:
                    print(model + " 不可用，切換備用模型。")
                    break
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    break
                if attempt < 4:
                    wait = 30 * (2 ** (attempt - 1))
                    print(
                        f"{model} 暫時失敗，等待 {wait} 秒，"
                        f"第 {attempt}/4 次"
                    )
                    time.sleep(wait)

            except (urllib.error.URLError, TimeoutError) as exc:
                errors.append(model + ": " + str(exc)[:150])
                if attempt < 4:
                    wait = 30 * (2 ** (attempt - 1))
                    print(f"網路異常，等待 {wait} 秒後重試")
                    time.sleep(wait)

            except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
                raise RuntimeError("Gemini 回傳格式錯誤：" + str(exc))

        print("切換下一個免費模型。")

    raise RuntimeError(
        "所有免費 Gemini 模型均失敗，不會使用付費服務："
        + "；".join(errors)
    )


def main():
    now_tw = datetime.now(timezone(timedelta(hours=8)))
    today = now_tw.strftime("%Y-%m-%d")
    headlines = get_headlines()
    stocks = get_stock_data()
    analytics = get_channel_analytics()

    prompt = f"""
你是台灣繁體中文 YouTube Shorts 主編。日期：{today}。
請選一個最值得做的題材，類型限：時事、熱門話題、爆笑短劇、冷知識、股票數據。
頻道目標：用清楚、節奏快、資訊正確的 20–30 秒短片吸引台灣觀眾。
優先參考本頻道成效資料，若資料為空不可假裝已分析。
時事/熱門話題必須新鮮且不可把未證實消息寫成事實。冷知識需有可靠依據。
爆笑短劇必須原創、明確虛構，不模仿特定創作者或既有迷因。
股票題材只能描述提供的行情，不得預測、推薦買賣或保證獲利；標示資料日期與延遲風險。
只能使用候選來源網址，不得自行編造網址、數字、引言或來源。
主要事實至少要有兩個不同出版者支持；若做不到，請選原創虛構短劇。
避免政治煽動、仇恨、歧視、霸凌、誹謗、危險挑戰、醫療誤導、侵犯隱私及侵權素材。
素材採自製動畫與圖表，不搬運新聞畫面或他人影片。
頻道分析資料：{json.dumps(analytics, ensure_ascii=False)[:8500]}
新聞與趨勢候選：{json.dumps(headlines, ensure_ascii=False)[:13500]}
行情資料：{json.dumps(stocks, ensure_ascii=False)[:5500]}
只輸出 JSON：
{{
 "category":"時事|熱門話題|爆笑短劇|冷知識|股票數據",
 "title":"繁體中文標題，最多38字",
 "scenes":[{{"text":"一段字幕，最多24個中文字","visual":"簡單自製圖形描述"}}],
 "description":"影片說明",
 "tags":["Shorts","莫名知道"],
 "sources":[{{"name":"來源名稱","url":"必須逐字使用候選資料中的網址","claim":"來源支持的事實"}}],
 "fact_checks":[{{"claim":"具體事實","source_names":["來源A","來源B"]}}],
 "fictional":false,"ticker":"","risk_notes":["風險或資料限制"]
}}
scenes 必須有 5 至 6 段，第一段就是吸睛開場，最後一段邀請留言或追蹤。
"""

    draft = ask_gemini(prompt)
    draft_model_used = MODEL_USED.get("last", MODEL)
    scenes = draft.get("scenes")
    if not isinstance(scenes, list) or not 5 <= len(scenes) <= 6:
        raise RuntimeError("腳本場景格式不合格，停止發布。")
    if len(draft.get("title", "")) > 38:
        raise RuntimeError("標題太長，停止發布。")

    category = draft.get("category", "")

    # 股票資料缺失或代號不符時，改做原創虛構短劇，不使用未查證行情。
    if category == "股票數據":
        ticker = draft.get("ticker", "")
        market = next((x for x in stocks if x["symbol"] == ticker), None)

        if not market:
            print("股票行情不可用或代號不符，改做原創虛構短劇。")
            fallback_prompt = """
你是台灣繁體中文 YouTube Shorts 編劇。
請只創作一則原創、明確虛構的爆笑短劇。
不得使用股票、金融、新聞或真實人物題材。
不得引用外部來源或捏造真實事件。
只輸出 JSON：
{
 "category":"爆笑短劇",
 "title":"繁體中文標題，最多38字",
 "scenes":[{"text":"字幕，最多24字","visual":"自製動畫描述"}],
 "description":"清楚標示為原創虛構短劇",
 "tags":["Shorts","莫名知道"],
 "sources":[],
 "fact_checks":[],
 "fictional":true,
 "ticker":"",
 "risk_notes":["原創虛構內容"]
}
必須有5至6段場景，第一段吸睛，最後一段邀請留言或追蹤。
"""
            draft = ask_gemini(fallback_prompt)
            draft_model_used = MODEL_USED.get("last", MODEL)
            category = draft.get("category", "")
            scenes = draft.get("scenes")

            if category != "爆笑短劇" or draft.get("fictional") is not True:
                raise RuntimeError("備援短劇未通過虛構內容檢查，停止發布。")
            if not isinstance(scenes, list) or not 5 <= len(scenes) <= 6:
                raise RuntimeError("備援短劇場景格式不合格，停止發布。")
            if len(draft.get("title", "")) > 38:
                raise RuntimeError("備援短劇標題太長，停止發布。")

    # 依最終題材進行來源與內容檢查。
    if category == "股票數據":
        ticker = draft.get("ticker", "")
        market = next((x for x in stocks if x["symbol"] == ticker), None)
        if not market:
            raise RuntimeError("股票行情檢查失敗，停止發布。")

        draft["chart_values"] = market["values"]
        draft["ticker_name"] = market["name"]
        draft["data_date"] = market["values"][-1]["date"]
        draft["change_pct"] = market["change_pct"]
        draft["sources"] = [{
            "name": "Yahoo Finance",
            "url": market["url"],
            "claim": "最近交易日收盤價"
        }]
        draft["description"] = draft.get("description", "") + (
            "\n行情來源：Yahoo Finance；資料可能延遲，"
            "僅供資訊參考，不構成投資建議。"
        )

    elif category == "爆笑短劇":
        if draft.get("fictional") is not True:
            raise RuntimeError("爆笑短劇未標示虛構，停止發布。")
        if draft.get("sources") not in ([], None):
            raise RuntimeError("虛構短劇不可附加未核實來源，停止發布。")

    else:
        allowed = {x["url"] for x in headlines}
        allowed.update(
            x["publisher_url"] for x in headlines if x.get("publisher_url")
        )
        for source in draft.get("sources", []):
            if source.get("url") not in allowed:
                raise RuntimeError("引用網址不在本次來源清單，停止發布。")

        source_names, source_domains = set(), set()
        for source in draft.get("sources", []):
            source_names.add(source.get("name", ""))
            match = next(
                (
                    x for x in headlines
                    if source.get("url") in (x.get("url"), x.get("publisher_url"))
                ),
                None
            )
            domain_url = (
                (match.get("publisher_url") or match.get("url"))
                if match else source.get("url", "")
            )
            host = urllib.parse.urlparse(domain_url).netloc.lower()
            if host:
                source_domains.add(host)

        if (
            len(source_names) < 2
            or len(source_domains) < 2
            or not draft.get("fact_checks")
        ):
            raise RuntimeError(
                "事實型內容缺少兩個不同來源網域或逐項查核，停止發布。"
            )

    review_prompt = f"""
你是第二位嚴格的查核編輯。逐句審查腳本中的事實、數字、日期、來源支持程度與平台安全。
不得因為第一位模型已寫好就放寬標準。若來源不足、主張不受支持、資料過期或有違法違規/侵權/投資誤導風險，approved 必須 false。
若是 fictional=true 的短劇，確認它明確是虛構且沒有影射真實人物。
只回 JSON：{{"approved":true,"issues":[],"checked_claims":["..."],"compliance":"..."}}。
新聞候選：{json.dumps(headlines, ensure_ascii=False)[:10000]}
股票候選：{json.dumps(stocks, ensure_ascii=False)[:4000]}
待審腳本：{json.dumps(draft, ensure_ascii=False)[:9000]}
"""

    review = ask_gemini(review_prompt)
    review_model_used = MODEL_USED.get("last", MODEL)
    if review.get("approved") is not True:
        raise RuntimeError(
            "第二輪事實/合規查核未通過，今天不發布："
            + json.dumps(review.get("issues", []), ensure_ascii=False)[:800]
        )

    draft["date"] = today
    draft["verification"] = {
        "draft_model": draft_model_used,
        "review_model": review_model_used,
        "review_passed": True,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "checked_claims": review.get("checked_claims", []),
        "compliance": review.get("compliance", "")
    }
    draft["analytics_used"] = bool(analytics.get("success"))

    with open(os.path.join(OUT, "content.json"), "w", encoding="utf-8") as f:
        json.dump(draft, f, ensure_ascii=False, indent=2)

    print("Content verified:", draft["title"], "|", category)


if __name__ == "__main__":
    main()

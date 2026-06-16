#!/usr/bin/env python3
"""
Поиск для навыка «Атлас»: Яндекс/Google через SerpAPI.

Зачем скрипт (а не WebFetch напрямую): он один раз инкапсулирует то, что иначе
пришлось бы собирать заново каждый прогон — секретный ключ (читается из окружения
или файла, не светится в URL), несколько формулировок одного запроса с пагинацией,
дедупликацию по канонической ссылке и запись прогона в logs/runs.jsonl. Скрипт
намеренно на чистой стандартной библиотеке (urllib), без сторонних зависимостей,
и написан так, чтобы его легко было заменить на вызов будущего бэкенда `/atlas/search`.

КЛЮЧ SerpAPI берётся в таком порядке:
  1. переменная окружения SERPAPI_API_KEY
  2. файл .serpapi_key рядом с каталогом навыка (одна строка с ключом)
Если ключа нет — печатает {"error": "no_api_key"} и выходит с кодом 2.
Навык в этом случае откатывается на встроенный WebSearch.

ПРИМЕРЫ:
  python scripts/atlas_search.py --engine yandex \
      --query "численность населения Мордовия 2024" \
      --query "Республика Мордовия население перепись" \
      --site rosstat.gov.ru --site fedstat.ru --max 30

  python scripts/atlas_search.py --engine google \
      --query "site:cyberleninka.ru демография Мордовия" --max 15

ВЫХОД (stdout, JSON):
  {
    "query_ids": [...],          # формулировки, что ушли в поиск
    "engine": "yandex",
    "count": 27,
    "results": [
      {"url": "...", "title": "...", "snippet": "...", "domain": "rosstat.gov.ru",
       "published_at": "2025-03-15" | null, "source_query": "...", "position": 3}
    ]
  }
Достоверность (A/B+/B/C/D) и финальная релевантность считаются НЕ здесь, а навыком
по справочнику references/domains.yaml — скрипт отдаёт сырую выдачу.
"""
import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(SKILL_DIR, "logs")
KEY_FILE = os.path.join(SKILL_DIR, ".serpapi_key")
SERPAPI_ENDPOINT = "https://serpapi.com/search.json"

# Параметры для отбрасывания при нормализации URL (трекинг, реферер и т.п.)
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "yclid", "gclid", "fbclid", "from", "ref", "_openstat",
}


def get_api_key():
    key = os.environ.get("SERPAPI_API_KEY", "").strip()
    if key:
        return key
    if os.path.isfile(KEY_FILE):
        with open(KEY_FILE, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def domain_of(url):
    try:
        host = urllib.parse.urlsplit(url).netloc.lower()
    except ValueError:
        return ""
    if host.startswith("www."):
        host = host[4:]
    return host


def canonical_url(url):
    """Нормализуем URL для дедупликации: схема/www/фрагмент/трекинг-параметры долой."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    query_pairs = [
        (k, v) for k, v in urllib.parse.parse_qsl(parts.query)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query = urllib.parse.urlencode(query_pairs)
    path = parts.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit(("", host, path, query, ""))


def serpapi_call(params):
    url = SERPAPI_ENDPOINT + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "atlas-skill/1.0"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def build_query_text(query, sites):
    """Добавляем site:-фильтры к формулировке, если заданы."""
    if not sites:
        return query
    site_expr = " OR ".join("site:{}".format(s) for s in sites)
    if len(sites) > 1:
        site_expr = "(" + site_expr + ")"
    return "{} {}".format(query, site_expr)


def search_one(engine, query, api_key, pages, yandex_domain):
    """Один запрос на N страниц. Возвращает список сырых результатов."""
    out = []
    for page in range(pages):
        if engine == "yandex":
            params = {
                "engine": "yandex",
                "text": query,
                "yandex_domain": yandex_domain,
                "p": page,            # Яндекс: страницы с 0
                "api_key": api_key,
            }
        else:  # google
            params = {
                "engine": "google",
                "q": query,
                "google_domain": "google.ru",
                "gl": "ru",
                "hl": "ru",
                "start": page * 10,   # Google: смещение
                "num": 10,
                "api_key": api_key,
            }
        try:
            data = serpapi_call(params)
        except Exception as exc:  # сеть/лимит/ключ — не валим весь прогон
            sys.stderr.write("serpapi error ({}, p{}): {}\n".format(engine, page, exc))
            break
        if data.get("error"):
            sys.stderr.write("serpapi error: {}\n".format(data["error"]))
            break
        organic = data.get("organic_results") or []
        if not organic:
            break
        out.extend(organic)
        if len(organic) < 8:  # последняя страница
            break
    return out


def normalize(raw, source_query):
    url = raw.get("link") or raw.get("url") or ""
    if not url:
        return None
    return {
        "url": url,
        "title": (raw.get("title") or "").strip(),
        "snippet": (raw.get("snippet") or raw.get("text") or "").strip(),
        "domain": domain_of(url),
        "published_at": raw.get("date") or None,
        "source_query": source_query,
        "position": raw.get("position"),
    }


def main():
    ap = argparse.ArgumentParser(description="Атлас — поиск через SerpAPI (Яндекс/Google)")
    ap.add_argument("--query", action="append", required=True,
                    help="формулировка запроса (можно повторять для нескольких)")
    ap.add_argument("--engine", choices=["yandex", "google"], default="yandex")
    ap.add_argument("--site", action="append", default=[],
                    help="ограничить домен (site:); можно повторять")
    ap.add_argument("--max", type=int, default=30, help="максимум результатов после дедупа")
    ap.add_argument("--pages", type=int, default=2, help="страниц на формулировку")
    ap.add_argument("--yandex-domain", default="yandex.ru")
    args = ap.parse_args()

    api_key = get_api_key()
    if not api_key:
        print(json.dumps({
            "error": "no_api_key",
            "hint": "Задай SERPAPI_API_KEY или положи ключ в файл .serpapi_key. "
                    "Навык: откатись на встроенный WebSearch.",
        }, ensure_ascii=False))
        return 2

    seen = set()
    results = []
    for q in args.query:
        text = build_query_text(q, args.site)
        for raw in search_one(args.engine, text, api_key, args.pages, args.yandex_domain):
            item = normalize(raw, q)
            if not item:
                continue
            key = canonical_url(item["url"])
            if key in seen:
                continue
            seen.add(key)
            results.append(item)
            if len(results) >= args.max:
                break
        if len(results) >= args.max:
            break

    payload = {
        "query_ids": args.query,
        "engine": args.engine,
        "sites": args.site,
        "count": len(results),
        "results": results,
    }

    # Лог прогона (answer 17): задел под сравнение выдач во времени.
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        top_domains = {}
        for r in results:
            top_domains[r["domain"]] = top_domains.get(r["domain"], 0) + 1
        top = sorted(top_domains.items(), key=lambda kv: -kv[1])[:8]
        log_line = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "engine": args.engine,
            "queries": args.query,
            "sites": args.site,
            "count": len(results),
            "top_domains": top,
        }
        with open(os.path.join(LOG_DIR, "runs.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(log_line, ensure_ascii=False) + "\n")
    except OSError as exc:
        sys.stderr.write("log write failed: {}\n".format(exc))

    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

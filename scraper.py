"""IFF Prototype: collects BFSI MARKETING news from RSS feeds (no keys needed)
and writes docs/data.json. A story must be about BFSI and have a marketing angle.
Trending = stories several sources cover, plus priority-source, marketing-strength and keyword signals."""
import os, re, json, datetime as dt, urllib.parse
from pathlib import Path
import yaml, feedparser

CFG = yaml.safe_load(open(os.environ.get("CONFIG", "config.yaml"), encoding="utf-8"))
NOW = dt.datetime.now(dt.timezone.utc)
AGENT = "Mozilla/5.0 (compatible; IFFPrototype/1.0)"
STOP = set("the a an of to in for on and or is are as at by with from how what why new this that it its be".split())
status = []


def has(blob, k):
    """True if keyword k appears in text. Short words (3 letters or less) must match as whole words."""
    k = k.lower()
    pat = r"\b" + re.escape(k) + (r"\b" if len(k) <= 3 else "")
    return re.search(pat, blob) is not None


def gnews(query, days=3):
    return "https://news.google.com/rss/search?q=" + urllib.parse.quote_plus(f"{query} when:{days}d") + "&hl=en-IN&gl=IN&ceid=IN:en"


def read_feed(name, url, limit=40, boost=0):
    try:
        d = feedparser.parse(url, agent=AGENT)
    except Exception as e:
        status.append(dict(name=name, ok=False, note=str(e)[:80])); return []
    entries = d.entries[:limit]
    if not entries:
        status.append(dict(name=name, ok=False, note="no entries (blocked or wrong link)")); return []
    status.append(dict(name=name, ok=True, note=f"{len(entries)} items"))
    rows = []
    for e in entries:
        ts = e.get("published_parsed") or e.get("updated_parsed")
        created = dt.datetime(*ts[:6], tzinfo=dt.timezone.utc) if ts else NOW
        title = re.sub(r"\s+-\s+[^-]{2,40}$", "", e.get("title", "")).strip()   # drop " - Publisher"
        src = name
        if "news.google" in url and e.get("source"):
            src = e["source"].get("title", name)
        rows.append(dict(title=title, url=e.get("link", ""), source=src, created=created, boost=boost,
                         text=re.sub("<[^>]+>", " ", e.get("summary", ""))[:500]))
    return rows


def tokens(t):
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if w not in STOP and len(w) > 1}


def marketing_counts(text):
    strong = sum(has(text, w) for w in CFG["marketing_strong"])
    weak = sum(has(text, w) for w in CFG["marketing_weak"])
    return strong, weak


def relevant(i):
    """Keep only stories that are about BFSI AND have a marketing angle."""
    blob = f"{i['title']} {i['text']}".lower()
    if not any(has(blob, w) for w in CFG["bfsi_words"]):
        return False
    strong, weak = marketing_counts(blob)
    return strong >= 1 or weak >= 2


items = []
for f in CFG.get("feeds", []):
    items += read_feed(f["name"], f["url"], boost=f.get("boost", 0))
for s in CFG.get("site_searches", []):
    items += read_feed(s["name"], gnews(s["query"], days=7), limit=20, boost=s.get("boost", 0))
for q in CFG.get("google_news_searches", []):
    items += read_feed(f"Google News: {q}", gnews(q), limit=15)

cutoff = NOW - dt.timedelta(days=CFG["max_age_days"])
items = [i for i in items if i["created"] >= cutoff and i["title"] and relevant(i)]

# group near-identical headlines into one story
stories = []
for it in sorted(items, key=lambda x: x["created"], reverse=True):
    tk = tokens(it["title"])
    for s in stories:
        if tk and s["tk"] and len(tk & s["tk"]) / len(tk | s["tk"]) >= 0.45:
            s["items"].append(it); break
    else:
        stories.append(dict(tk=tk, items=[it]))

SEC_THEMES = set(CFG.get("secondary_themes", []))
out_items = []
for s in stories:
    lead = max(s["items"], key=lambda x: (x["boost"], x["created"]))
    blob = " ".join(f"{i['title']} {i['text']}" for i in s["items"]).lower()
    seg_hits = {c: sum(has(blob, k) for k in kws) for c, kws in CFG["segments"].items()}
    seg_hits = {c: n for c, n in seg_hits.items() if n}
    category = max(seg_hits, key=seg_hits.get) if seg_hits else "Cross-industry"
    theme_hits = {t: sum(has(blob, k) for k in kws) for t, kws in CFG["themes"].items()}
    matched = [t for t, n in sorted(theme_hits.items(), key=lambda x: -x[1]) if n]
    themes = matched[:2]
    strong, weak = marketing_counts(blob)
    sources = sorted({i["source"] for i in s["items"]})
    boost = max(i["boost"] for i in s["items"])
    priority = sum(has(blob, w) for w in CFG["priority_words"])
    important = priority > 0 or any(t in SEC_THEMES for t in matched)
    age_h = max((NOW - lead["created"]).total_seconds() / 3600, 0)
    score = (10 * len(sources) + boost + 3 * sum(seg_hits.values()) + 3 * len(themes)
             + 6 * min(strong, 4) + 5 * priority) / (1 + age_h / 48)
    out_items.append(dict(title=lead["title"], url=lead["url"], sources=sources[:4], source_count=len(sources),
                          category=category, themes=themes, important=important,
                          age_hours=round(age_h), score=round(score, 1)))

out_items.sort(key=lambda x: -x["score"])
top = out_items[:CFG["top_count"]]
used = {i["url"] for i in top}

industry = {}
for cat in list(CFG["segments"]) + ["Cross-industry"]:
    rows = [i for i in out_items if i["category"] == cat and i["url"] not in used][:CFG["per_segment"]]
    industry[cat] = rows
    used |= {i["url"] for i in rows}

secondary = [i for i in out_items if i["url"] not in used and i["important"]][:CFG["secondary_count"]]

ist = NOW + dt.timedelta(hours=5, minutes=30)
Path("docs").mkdir(exist_ok=True)
Path("docs/data.json").write_text(json.dumps(dict(
    updated=ist.strftime("%d %b %Y, %I:%M %p IST"), top=top, industry=industry,
    secondary=secondary, feed_status=status), indent=1, ensure_ascii=False), encoding="utf-8")
print(f"Done: {len(out_items)} BFSI marketing stories; {sum(s['ok'] for s in status)}/{len(status)} feeds working")

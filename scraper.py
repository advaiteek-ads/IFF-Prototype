"""IFF Prototype: collects BFSI MARKETING news from RSS feeds (no keys needed)
and writes docs/data.json. A story must be about BFSI and have a marketing angle.
Trending = stories several sources cover, plus priority-source, marketing-strength and keyword signals."""
import os, re, json, html as H, datetime as dt, urllib.parse, urllib.request
from pathlib import Path
import yaml, feedparser

CFG = yaml.safe_load(open(os.environ.get("CONFIG", "config.yaml"), encoding="utf-8"))
NOW = dt.datetime.now(dt.timezone.utc)
AGENT = "Mozilla/5.0 (compatible; IFFPrototype/1.0)"
STOP = set("the a an of to in for on and or is are as at by with from how what why new this that it its be".split())
status = []
UA = {"User-Agent": "Mozilla/5.0 (compatible; IFFPrototype/1.0)", "Accept-Language": "en-IN,en;q=0.8"}


def get(url, limit=300000, timeout=12):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read(limit)


def domain(u):
    return urllib.parse.urlparse(u).netloc.replace("www.", "")


def favicon(u):
    d = domain(u)
    return f"https://www.google.com/s2/favicons?domain={d}&sz=128" if d and "google" not in d else ""


def entry_image(e):
    """Picture supplied by the feed itself (thumbnail, media, enclosure, or first <img>)."""
    for k in ("media_thumbnail", "media_content"):
        for m in e.get(k, []) or []:
            if m.get("url") and (k == "media_thumbnail" or "image" in m.get("type", "image") or m.get("medium") == "image"):
                return m["url"]
    for l in e.get("links", []):
        if "image" in l.get("type", "") and l.get("href"):
            return l["href"]
    blob = e.get("summary", "") + " ".join(c.get("value", "") for c in e.get("content", []) or [])
    m = re.search(r'<img[^>]+src=["\']([^"\']+)', blob)
    return m.group(1) if m and m.group(1).startswith("http") else ""


def og_image(url):
    """Fetch the article's social-preview picture (skipped for Google News redirect links)."""
    if not url or "news.google" in url:
        return ""
    try:
        page = get(url, 250000, 8).decode("utf-8", "ignore")
        for pat in (r'<meta[^>]+(?:property|name)=["\'](?:og|twitter):image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)',
                    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og|twitter):image'):
            m = re.search(pat, page, re.I)
            if m:
                return urllib.parse.urljoin(url, H.unescape(m.group(1)))
    except Exception:
        pass
    return ""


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
        site = (e.get("source") or {}).get("href", "") or e.get("link", "")
        rows.append(dict(title=title, url=e.get("link", ""), source=src, created=created, boost=boost,
                         image=entry_image(e), site=site,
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

def is_people(title):
    t = title.lower()
    return any(has(t, w) for w in CFG.get("people_words", []))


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
    img = next((i["image"] for i in sorted(s["items"], key=lambda x: -x["boost"]) if i["image"]), "")
    out_items.append(dict(title=lead["title"], url=lead["url"], image=img, logo=favicon(lead["site"]),
                          people=is_people(lead["title"]), sources=sources[:4], source_count=len(sources),
                          category=category, themes=themes, important=important,
                          age_hours=round(age_h), score=round(score, 1)))

out_items.sort(key=lambda x: -x["score"])
people = [i for i in out_items if i["people"]][:CFG.get("people_count", 8)]
out_items = [i for i in out_items if not i["people"]]
top = out_items[:CFG["top_count"]]
used = {i["url"] for i in top}

industry = {}
for cat in list(CFG["segments"]) + ["Cross-industry"]:
    rows = [i for i in out_items if i["category"] == cat and i["url"] not in used][:CFG["per_segment"]]
    industry[cat] = rows
    used |= {i["url"] for i in rows}

secondary = [i for i in out_items if i["url"] not in used and i["important"]][:CFG["secondary_count"]]

# ---- YouTube (views come from the channel feed) ----
def yt_id(ch):
    if ch.get("channel_id"):
        return ch["channel_id"]
    h = ch["handle"] if ch["handle"].startswith("@") else "@" + ch["handle"]
    page = get("https://www.youtube.com/" + h, 400000).decode("utf-8", "ignore")
    m = re.search(r'"channelId":"(UC[\w-]{22})"', page) or re.search(r'channel_id=(UC[\w-]{22})', page)
    return m.group(1) if m else None


def loose_relevant(text):
    t = text.lower()
    return any(has(t, w) for w in CFG["bfsi_words"] + CFG["marketing_strong"])


videos = []
for ch in CFG.get("youtube_channels", []):
    try:
        cid = yt_id(ch)
        if not cid:
            raise ValueError("channel not found")
        d = feedparser.parse(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", agent=AGENT)
        if not d.entries:
            raise ValueError("no videos in feed")
        n = 0
        for e in d.entries:
            ts = e.get("published_parsed")
            created = dt.datetime(*ts[:6], tzinfo=dt.timezone.utc) if ts else NOW
            age_d = (NOW - created).total_seconds() / 86400
            text = f"{e.get('title', '')} {e.get('summary', '')}"
            if age_d > CFG.get("video_max_age_days", 30) or not loose_relevant(text):
                continue
            views = int((e.get("media_statistics") or {}).get("views", 0) or 0)
            vid = e.get("yt_videoid", "")
            videos.append(dict(title=e.get("title", ""), url=e.get("link", ""), source=ch["name"], kind="video",
                               image=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg" if vid else "",
                               views=views, age_days=round(age_d), score=views / (1 + age_d)))
            n += 1
        status.append(dict(name=f"YouTube: {ch['name']}", ok=True, note=f"{n} relevant videos"))
    except Exception as ex:
        status.append(dict(name=f"YouTube: {ch.get('name')}", ok=False, note=str(ex)[:80]))
videos = sorted(videos, key=lambda x: -x["score"])[:CFG.get("video_count", 6)]

# ---- Podcasts (found through Apple Podcasts search, episodes read from each show's feed) ----
podcasts, seen_feeds = [], set()
for term in CFG.get("podcast_searches", []):
    try:
        res = json.loads(get("https://itunes.apple.com/search?media=podcast&limit=4&country=IN&term=" + urllib.parse.quote_plus(term)))["results"]
        ok = 0
        for r in res:
            fu = r.get("feedUrl")
            if not fu or fu in seen_feeds:
                continue
            seen_feeds.add(fu)
            d = feedparser.parse(fu, agent=AGENT)
            for e in d.entries[:3]:
                ts = e.get("published_parsed")
                created = dt.datetime(*ts[:6], tzinfo=dt.timezone.utc) if ts else None
                if not created or (NOW - created).days > CFG.get("podcast_max_age_days", 21):
                    continue
                text = f"{e.get('title', '')} {re.sub('<[^>]+>', ' ', e.get('summary', ''))[:400]}"
                if not loose_relevant(text):
                    continue
                img = (e.get("image") or {}).get("href") or r.get("artworkUrl600", "")
                podcasts.append(dict(title=e.get("title", ""), url=e.get("link") or r.get("collectionViewUrl", ""),
                                     source=r.get("collectionName", ""), kind="podcast", image=img,
                                     age_days=(NOW - created).days, score=-(NOW - created).total_seconds()))
                ok += 1
        status.append(dict(name=f"Podcasts: {term}", ok=True, note=f"{ok} recent episodes"))
    except Exception as ex:
        status.append(dict(name=f"Podcasts: {term}", ok=False, note=str(ex)[:80]))
podcasts = sorted(podcasts, key=lambda x: -x["score"])[:CFG.get("podcast_count", 6)]

# ---- fill missing pictures from the article's own preview image ----
for i in top + sum(industry.values(), []) + secondary + people:
    if not i["image"]:
        i["image"] = og_image(i["url"])
    i.pop("people", None)

ist = NOW + dt.timedelta(hours=5, minutes=30)
Path("docs").mkdir(exist_ok=True)
Path("docs/data.json").write_text(json.dumps(dict(
    updated=ist.strftime("%d %b %Y, %I:%M %p IST"), top=top, industry=industry,
    secondary=secondary, people=people, videos=videos, podcasts=podcasts, feed_status=status), indent=1, ensure_ascii=False), encoding="utf-8")
print(f"Done: {len(out_items)} stories, {len(people)} people moves, {len(videos)} videos, {len(podcasts)} podcast episodes; {sum(s['ok'] for s in status)}/{len(status)} feeds working")

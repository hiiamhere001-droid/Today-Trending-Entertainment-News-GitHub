"""Collect today's US entertainment stories, match Google Trends (US), write news.json.
Sites with an RSS feed use it. Sites without one (Yahoo, Jang English) are scraped:
the script reads the listing page, opens each article and reads its publish time.
Install: pip install feedparser requests beautifulsoup4
"""
import json, re, time, calendar, html as htmllib, datetime as dt
from urllib.parse import urljoin, urlparse, parse_qs
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo
import feedparser, requests
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}
US_TZ = ZoneInfo("America/New_York")

FEED_HINTS = {
    "usmagazine.com": ["https://www.usmagazine.com/feed/"],
    "collider.com": ["https://collider.com/feed/"],
    "news.meaww.com": ["https://news.meaww.com/feed"],
    # People's Entertainment feed (hosted by its publisher, Dotdash Meredith)
    "people.com": ["https://feeds-api.dotdashmeredith.com/v1/rss/google/cc522820-4870-4a9a-9d5a-4a08b7a572f8"],
}
# Sites with no RSS: listing pages to scan and the article-link pattern to keep.
SCRAPE = {
    "yahoo.com": {"lists": ["https://www.yahoo.com/entertainment/",
                            "https://www.yahoo.com/entertainment/celebrity/",
                            "https://www.yahoo.com/entertainment/music/"],
                  "pattern": r"^https://www\.yahoo\.com/entertainment/[^?#]+\.html$"},
    "profiles.yahoo.com": {"lists": ["https://profiles.yahoo.com/brands/us-weekly/"],
                           "pattern": r"^https://www\.yahoo\.com/[^?#]+\.html$"},
    "jang.com.pk": {"lists": ["https://jang.com.pk/en/", "https://jang.com.pk/en"],
                    "pattern": r"^https://jang\.com\.pk/en/\d+-[^?#]+$"},
}
# Used only if a site's RSS feed gives nothing recent.
FALLBACK_SCRAPE = {
    "people.com": {"lists": ["https://people.com/entertainment/"],
                   "pattern": r"^https://people\.com/[a-z0-9-]+-\d{7,9}/?$"},
}
ENT_ONLY = {"people.com", "usmagazine.com", "collider.com", "yahoo.com", "profiles.yahoo.com"}
MAX_ARTICLES = 30
KEEP_DAYS = 3     # calendar dates kept in news.json: today + the 2 before it
SITE_TZ = ZoneInfo("Asia/Dhaka")   # whose midnight starts a new date (same as TZ_HOURS in index.html)

def in_window(when, now):
    return (now.astimezone(SITE_TZ).date() - when.astimezone(SITE_TZ).date()).days < KEEP_DAYS

STRONG = re.compile(
    r"\b(movie|movies|film|films|trailer|box office|netflix|hulu|disney\+?|hbo|peacock|"
    r"prime video|apple tv|streaming|series|season|episode|sitcom|reality tv|bachelor|"
    r"singer|rapper|album|concert|tour|song|single|grammys?|oscars?|emmys?|golden globes?|"
    r"awards?|actor|actress|hollywood|red carpet|celebrity|celebs?|kardashian|"
    r"divorce|engaged|engagement|wedding|marries|dating|pregnant|baby|split|breakup|"
    r"spotted|premiere|cast|director|sequel|star wars|marvel|taylor swift|beyonc[eé]|"
    r"britney|royal|late[- ]night|talk show|snl|broadway|kate middleton|prince|princess)\b", re.I)
BLOCK = re.compile(
    r"\b(politic\w*|election|senate|congress|nfl|nba|mlb|nhl|stocks?|crypto|recipe|"
    r"shopping|deals?|amazon|walmart|bigfoot|ufo|weather|war|"
    r"classic books|reading list|novels?|gaming|video games?|tabletop|wrestling)\b", re.I)
CATEGORIES = [
    ("Awards", r"\b(awards?|oscars?|emmys?|grammys?|golden globes?|nominat\w*)\b"),
    ("Streaming", r"\b(netflix|hulu|disney\+?|hbo|peacock|prime video|apple tv|streaming|paramount\+)\b"),
    ("Movies", r"\b(movie|movies|film|films|box office|trailer|sequel|director)\b"),
    ("TV", r"\b(tv|series|season|episode|sitcom|reality|bachelor|talk show|snl)\b"),
    ("Music", r"\b(singer|rapper|album|concert|tour|song|single|band|music)\b"),
    ("Fashion", r"\b(fashion|red carpet|dress|outfit|met gala|style)\b"),
]

# "Most Work" = big, sudden, personal news: death, split, wedding, illness, accident, shock, big move.
MOST_WORK = [
    ("Death", r"\b(dead|dies|died|death|deaths|passes away|passed away|passing|killed|funeral|obituary|"
              r"mourn\w*|memorial|rest in peace|pays tribute|late (star|actor|actress|singer)|found dead|"
              r"life support|last words)\b"),
    ("Split", r"\b(divorce\w*|splits?|split up|breakup|breaks? up|broke up|separat\w*|calls it quits|"
              r"called it quits|ends? (their )?(engagement|marriage|relationship)|cheat\w*|files? for divorce)\b"),
    ("Wedding", r"\b(weddings?|weds?|wed|married|marries|marriage|engaged|engagement|gets engaged|"
                r"proposal|proposes|proposed|ties the knot|bride|groom|elope\w*|honeymoon)\b"),
    ("Illness", r"\b(cancer|diagnos\w*|illness|disease|hospitali[sz]ed|surgery|battle with|battling|"
                r"chemo\w*|tumou?rs?|stroke|heart attack|rehab|health scare|health crisis|infection|"
                r"dementia|alzheimer\w*|parkinson\w*|leukemia|overdose|medical emergency|intensive care|"
                r"rushed to (the )?(hospital|er))\b"),
    ("Accident", r"\b(accident\w*|crash\w*|injur\w*|collision|car wreck|wreck|plane|helicopter|"
                 r"explosion|house fire|wildfire|catches fire|burned|drown\w*|stabbed|shot dead|"
                 r"shooting|gunman|trapped|critically)\b"),
    ("Sudden", r"\b(shock\w*|stunning|sudden\w*|breaking|arrested|arrest|lawsuit|sues|sued|scandal|"
               r"fired|cancell?ed|postponed|banned|burglar\w*|break-in|missing|evacuat\w*|"
               r"leaked|exposed|rushed|emergency)\b"),
    ("Big move", r"\b(retire\w*|retirement|farewell|final (season|tour|episode|film|show)|comeback|reunion|"
                 r"reunite\w*|steps? down|steps? away|quits|quitting|leaving|signs? (a )?deal|biggest|"
                 r"historic|first time in history|world tour|set to (return|star|host|leave)|"
                 r"plans to|to leave|new baby|welcomes? (a )?(baby|child))\b"),
]

def most_work(text):
    return [name for name, pat in MOST_WORK if re.search(pat, text, re.I)]

# ---------- Category links (e.g. https://people.com/sports/) ----------
SECTION_CATS = {"celebrity": "Celebrity", "celebrities": "Celebrity", "celebrities-creators": "Celebrity", "movies": "Movies", "movie": "Movies", "music": "Music", "tv": "TV",
                "television": "TV", "streaming": "Streaming", "awards": "Awards", "awards-events": "Awards",
                "fashion": "Fashion", "style": "Fashion", "sports": "Sports", "sport": "Sports"}

# how a news article address looks on each site
SECTION_PATTERNS = {
    "pagesix.com": r"^https://(www\.)?pagesix\.com/\d{4}/\d{2}/\d{2}/([^/?#]+/)+$|^https://(www\.)?pagesix\.com/\d{4}/\d{2}/\d{2}/[^?#]+[^/?#]$",
    "justjared.com": r"^https://(www\.)?justjared\.com/\d{4}/\d{2}/\d{2}/[^/?#]+/?$",
    "usatoday.com": r"^https://(www\.)?usatoday\.com/story/(entertainment|life)/[^?#]*\d{6,}/?$",
    "ew.com": r"^https://ew\.com/[a-z0-9-]+-\d{7,9}/?$",
}

def site_host(u):
    return urlparse(u).netloc.replace("www.", "")

def is_section(u):
    """True for a category link that needs its own scan (not a home page or a built-in listing)."""
    path, host = urlparse(u).path.strip("/"), site_host(u)
    if not path or (host == "people.com" and path == "entertainment"):
        return False
    return u.rstrip("/") not in {x.rstrip("/") for x in SCRAPE.get(host, {}).get("lists", [])}

def find_image(soup, url):
    """Thumbnail for pages without og:image: image_src link, JSON-LD, then the first article picture."""
    l = soup.find("link", rel="image_src")
    if l and l.get("href"):
        return urljoin(url, l["href"])
    for sc in soup.find_all("script", type="application/ld+json"):
        m = re.search(r'"(?:image|thumbnailUrl)"\s*:\s*(?:\[\s*)?(?:\{[^{}]*?"url"\s*:\s*)?"(http[^"]+)"', sc.string or "")
        if m:
            return m.group(1).replace("\\/", "/")
    for i in soup.select("article img, .entry img, .post img, main img, img"):
        src = i.get("data-src") or i.get("data-lazy-src") or i.get("src") or ""
        if re.search(r"/(uploads|photos?)/.*\.(jpe?g|png|webp)", src, re.I) and not re.search("logo|avatar|icon", src, re.I):
            return urljoin(url, src)
    return None

def clean_title(t):
    """Drop the site name some pages put after the headline."""
    return re.split(r"\s+\|\s+(?=Just Jared|Celebrity News)", t or "")[0].strip()

def news_search(url):
    """For sites that refuse our requests: read the same section from public news search feeds."""
    p = urlparse(url)
    host, topic = site_host(url), p.path.strip("/").split("/")[-1].replace("-", " ")
    feeds = [("https://www.bing.com/news/search", {"q": f"site:{host} {topic}", "format": "rss", "mkt": "en-US"}),
             ("https://news.google.com/rss/search",
              {"q": f"site:{host}{p.path.rstrip('/') if host == 'usatoday.com' else ' ' + topic} when:3d",
               "hl": "en-US", "gl": "US", "ceid": "US:en"})]
    for feed, params in feeds:
        try:
            r = requests.get(feed, params=params, headers=UA, timeout=20)
            r.raise_for_status()
            root = ET.fromstring(r.content)
        except Exception as e:
            print("   search fail:", feed, str(e)[:80])
            continue
        out = []
        for item in root.iter("item"):
            d = {c.tag.split("}")[-1].lower(): (c.text or "").strip() for c in item}
            link = d.get("link", "")
            if "bing.com" in link:
                link = parse_qs(urlparse(link).query).get("url", [""])[0]
            if "news.google.com" not in link and site_host(link) != host:
                continue
            try:
                when = parsedate_to_datetime(d.get("pubdate", ""))
            except Exception:
                continue
            title = d.get("title", "")
            if "news.google.com" in link:
                title = title.rsplit(" - ", 1)[0]
            out.append({"title": title, "url": link, "when": when, "image": d.get("image"),
                        "tags": "", "summary": ""})
        if out:
            print("   from news search:", len(out))
            return out
    return []

def section_entries(url, known):
    host = site_host(url)
    cfg = SCRAPE.get(host) or FALLBACK_SCRAPE.get(host)
    # other sites: links on the same site whose last part looks like a headline
    pattern = SECTION_PATTERNS.get(host) or (cfg["pattern"] if cfg else None) or (r"^https?://(www\.)?" + re.escape(host)
                                          + r"/([^?#]*/)?[^/?#]*(-[^/?#-]+){3,}[^/?#]*/?$")
    found = listing_links({"lists": [url], "pattern": pattern})
    links = [u for u in found if norm_url(u) not in known]
    print("  ", url, "new links:", len(links))
    cat = next((SECTION_CATS[p] for p in reversed(urlparse(url).path.lower().split("/")) if p in SECTION_CATS), None)
    out = []
    for u in links:
        info = article_info(u)
        if info:
            info["section"], info["cat"] = True, cat
            out.append(info)
        time.sleep(0.3)
    if not any(x["when"] for x in out) and (not found or links):
        out = [dict(x, section=True, cat=cat) for x in news_search(url) if norm_url(x["url"]) not in known]
    return out

def get(url):
    try:
        r = requests.get(url, headers=UA, timeout=20)
        r.raise_for_status()
        return r
    except Exception as e:
        print("   fail:", url, str(e)[:80])
        return None

def parse_dt(s):
    try:
        d = dt.datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None

# ---------- RSS mode ----------
def candidate_feeds(site, host):
    out = list(FEED_HINTS.get(host, []))
    r = get(site)
    if r:
        soup = BeautifulSoup(r.text, "html.parser")
        for l in soup.find_all("link", rel="alternate"):
            t = (l.get("type") or "")
            if "rss" in t or "atom" in t:
                out.append(urljoin(site, l.get("href")))
    base = f"{urlparse(site).scheme}://{urlparse(site).netloc}"
    out += [base + p for p in ("/feed/", "/rss", "/rss.xml", "/feed")]
    seen, res = set(), []
    for f in out:
        if f not in seen:
            seen.add(f); res.append(f)
    return res

def entry_image(e):
    for k in ("media_content", "media_thumbnail"):
        for v in e.get(k) or []:
            if v.get("url") and not v.get("type", "").startswith("video") and v.get("medium") != "video":
                return v["url"]
    for l in e.get("links", []):
        if l.get("type", "").startswith("image"):
            return l.get("href")
    html = (e.get("summary") or "") + "".join(c.get("value", "") for c in e.get("content", []))
    m = re.search(r"""<img[^>]+?\ssrc=["']([^"']+)["']""", html)
    return htmllib.unescape(m.group(1)) if m else None

def rss_entries(site, host):
    for feed_url in candidate_feeds(site, host):
        r = get(feed_url)
        if not r:
            continue
        feed = feedparser.parse(r.content)
        if not feed.entries:
            continue
        out = []
        for e in feed.entries:
            t = e.get("published_parsed") or e.get("updated_parsed")
            when = dt.datetime.fromtimestamp(calendar.timegm(t), dt.timezone.utc) if t else None
            out.append({"title": e.get("title", "").strip(), "url": e.get("link"),
                        "when": when, "image": entry_image(e),
                        "tags": " ".join(x.get("term", "") for x in e.get("tags", [])),
                        "summary": e.get("summary", "")[:300]})
        return feed_url, out
    return None, []

# ---------- Scrape mode ----------
def listing_links(cfg):
    links = []
    for lp in cfg["lists"]:
        r = get(lp)
        if not r:
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        for a in soup.find_all("a", href=True):
            u = urljoin(lp, a["href"]).split("#")[0].split("?")[0]
            if re.search(cfg["pattern"], u) and u not in links:
                links.append(u)
    return links[:MAX_ARTICLES]

def article_info(url):
    r = get(url)
    if not r:
        return None
    soup = BeautifulSoup(r.text, "html.parser")
    def meta(*names):
        for n in names:
            t = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if t and t.get("content"):
                return t["content"]
    raw = meta("article:published_time", "og:article:published_time", "datePublished", "pubdate")
    if not raw:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', r.text)
        raw = m.group(1) if m else None
    if not raw:
        t = soup.find("time", attrs={"datetime": True})
        raw = t["datetime"] if t else None
    title = meta("og:title", "twitter:title") or (soup.title.string if soup.title else "")
    return {"title": clean_title(title), "url": url, "when": parse_dt(raw) if raw else None,
            "image": meta("og:image", "twitter:image", "twitter:image:src") or find_image(soup, url),
            "tags": meta("article:tag", "keywords") or "",
            "summary": (meta("og:description", "description") or "")[:300]}

def scrape_entries(cfg):
    links = listing_links(cfg)
    print("   listing links found:", len(links))
    out = []
    for u in links:
        info = article_info(u)
        if info:
            out.append(info)
        time.sleep(0.3)
    return "scraped", out

# ---------- Shared ----------
STOP = set("""the and but for from with that this these those his her their our your you they new newest
first last after before about over into out than then just now today tonight latest says say said reveals
reveal shares share show shows see watch here what why how who when where will would could should can may
might has have had does did get gets got more most all every any one two three star stars celebrity celebs
news big full inside everything know need things thing look looks back set sets takes take make makes made
going gone amid against via per""".split())

def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()

def toks(text):
    return {w for w in norm(text).split() if len(w) >= 3 and w not in STOP}

def overlap(a, b):
    """Two headlines are about the same story if they share 3+ key words (and half of the shorter one)."""
    if not a or not b:
        return False
    s = len(a & b)
    return s >= 3 and s / min(len(a), len(b)) >= 0.5

def traffic_num(txt):
    m = re.match(r"\s*(\d[\d,]*)\s*([KkMm]?)", txt or "")
    if not m:
        return 0
    n = int(m.group(1).replace(",", ""))
    return n * {"": 1, "k": 1000, "m": 1000000}[m.group(2).lower()]

def trends_us():
    """Google Trends (US): each trend has a term, approx. traffic and related news headlines."""
    r = get("https://trends.google.com/trending/rss?geo=US")
    out = []
    if not r:
        return out
    try:
        root = ET.fromstring(r.content)
    except Exception:
        return out
    for item in root.iter("item"):
        term, traffic, news = "", 0, []
        for ch in item:
            tag = ch.tag.split("}")[-1]
            if tag == "title":
                term = (ch.text or "").strip()
            elif tag == "approx_traffic":
                traffic = traffic_num(ch.text)
            elif tag == "news_item":
                for n in ch:
                    if n.tag.split("}")[-1] == "news_item_title" and n.text:
                        news.append(toks(n.text))
        if term:
            out.append({"term": term, "traffic": traffic, "low": norm(term),
                        "tokens": toks(term), "news": news})
    return out

def match_trend(text, tset, trends):
    """Best Google trend for a story: phrase match, all key words present, or same headline as a trend's news."""
    best = None
    padded = f" {text} "
    for t in trends:
        hit = False
        if len(t["low"]) > 3 and f" {t['low']} " in padded:
            hit = True
        elif len(t["tokens"]) >= 2 and t["tokens"] <= tset:
            hit = True
        elif len(t["tokens"]) == 1 and len(next(iter(t["tokens"]))) >= 5 and t["tokens"] <= tset:
            hit = True
        elif any(overlap(tset, n) for n in t["news"]):
            hit = True
        if hit and (best is None or t["traffic"] > best["traffic"]):
            best = t
    return best

def fam(source):
    return "yahoo.com" if source.endswith("yahoo.com") else source

def add_buzz(items):
    """it['buzz'] = number of different sites covering the same story."""
    sets = [toks(i["title"]) for i in items]
    for a, it in enumerate(items):
        srcs = {fam(it["source"])}
        for b, o in enumerate(items):
            if a != b and overlap(sets[a], sets[b]):
                srcs.add(fam(o["source"]))
        it["buzz"] = len(srcs)

def dedupe(items):
    """Same story on different sites -> keep only the one published FIRST, drop the later copies.
    Stories match if their headlines share 3+ key words (see overlap), or they use the same
    image and share 2+ key words. The kept story remembers the other sites in it['also']."""
    def when(i):
        return parse_dt(i.get("published", "")) or dt.datetime.max.replace(tzinfo=dt.timezone.utc)
    kept, dropped = [], 0
    for it in sorted(items, key=when):          # oldest first = first uploader wins
        t = toks(it["title"])
        twin = None
        for k in kept:
            if fam(k["source"]) == fam(it["source"]):
                continue                        # only compare across different websites
            kt = toks(k["title"])
            same_img = it.get("image") and it.get("image") == k.get("image") and len(t & kt) >= 2
            if overlap(t, kt) or same_img:
                twin = k
                break
        if twin is None:
            it.setdefault("also", [])
            kept.append(it)
        else:
            dropped += 1
            also = set(twin.get("also", [])) | set(it.get("also", [])) | {fam(it["source"])}
            twin["also"] = sorted(also - {fam(twin["source"])})
    print("duplicates removed:", dropped)
    return kept

def norm_url(u):
    q = urlparse(u or "")
    return (q.netloc.lower().replace("www.", "") + q.path.rstrip("/")).lower()

def classify(text):
    for name, pat in CATEGORIES:
        if re.search(pat, text, re.I):
            return name
    return "Celebrity"

def is_entertainment(host, title, tags, url):
    text = f"{title} {tags} {urlparse(url).path.replace('-', ' ').replace('/', ' ')}"
    if BLOCK.search(text):
        return False
    if host in ENT_ONLY:
        return True
    return bool(STRONG.search(text)) or "/entertainment/" in url

# ---------- Bangla titles ----------
# Free translators, tried in order. If one is blocked or out of quota, the next one is used.
def _gtx(text):
    r = requests.get("https://translate.googleapis.com/translate_a/single", headers=UA, timeout=15,
                     params={"client": "gtx", "sl": "auto", "tl": "bn", "dt": "t", "q": text})
    r.raise_for_status()
    return "".join(part[0] for part in r.json()[0] if part[0])

def _chrome(text):
    r = requests.get("https://clients5.google.com/translate_a/t", headers=UA, timeout=15,
                     params={"client": "dict-chrome-ex", "sl": "auto", "tl": "bn", "q": text})
    r.raise_for_status()
    first = r.json()[0]
    return first[0] if isinstance(first, list) else first

def _mobile(text):
    r = requests.get("https://translate.google.com/m", headers=UA, timeout=15,
                     params={"sl": "auto", "tl": "bn", "q": text})
    r.raise_for_status()
    box = BeautifulSoup(r.text, "html.parser").find(class_="result-container")
    return box.get_text() if box else ""

def _mymemory(text):
    r = requests.get("https://api.mymemory.translated.net/get", timeout=15,
                     params={"q": text[:480], "langpair": "en|bn"})
    r.raise_for_status()
    d = r.json()
    if str(d.get("responseStatus")) != "200":
        raise ValueError(str(d.get("responseDetails"))[:80])
    return htmllib.unescape(d["responseData"]["translatedText"])

ENGINES = [_gtx, _chrome, _mobile, _mymemory]
MAX_FAILS = 5      # an engine that fails this many times in a row is skipped for the rest of the run

def to_bangla(text, fails):
    """Returns the Bangla title, or None if every engine failed."""
    for engine in ENGINES:
        name = engine.__name__
        if fails.get(name, 0) >= MAX_FAILS:
            continue
        try:
            out = (engine(text) or "").strip()
            if re.search(r"[\u0980-\u09FF]", out):    # accept only if it really contains Bangla
                fails[name] = 0
                return out
            raise ValueError("no Bangla text in the answer")
        except Exception as e:
            fails[name] = fails.get(name, 0) + 1
            print("   translate fail:", name, str(e)[:80])
    return None

def translate_batch(titles):
    """Many titles in ONE request (one per line). Returns a list (None where it failed)."""
    try:
        r = requests.post("https://translate.googleapis.com/translate_a/single", headers=UA, timeout=30,
                          params={"client": "gtx", "sl": "auto", "tl": "bn", "dt": "t"},
                          data={"q": "\n".join(titles)})
        r.raise_for_status()
        lines = "".join(part[0] for part in r.json()[0] if part[0]).strip().split("\n")
        if len(lines) != len(titles):
            raise ValueError("line count does not match")
        return [x.strip() if re.search(r"[\u0980-\u09FF]", x) else None for x in lines]
    except Exception as e:
        print("   batch translate fail:", str(e)[:80])
        return [None] * len(titles)

def chunks(items, limit=1500):
    part, size = [], 0
    for it in items:
        n = len(it["title"]) + 1
        if part and size + n > limit:
            yield part
            part, size = [], 0
        part.append(it)
        size += n
    if part:
        yield part

def add_bangla(items):
    """Adds it['title_bn'], newest stories first. Saved translations are reused."""
    todo = [i for i in items if not i.get("title_bn")]
    todo.sort(key=lambda i: parse_dt(i.get("published", "")) or dt.datetime.min.replace(tzinfo=dt.timezone.utc),
              reverse=True)
    left = todo
    for attempt in range(3):              # 3 rounds, waiting longer before each retry
        if not left:
            break
        if attempt:
            time.sleep(30 * attempt)
        for part in chunks(left):
            for it, bn in zip(part, translate_batch([" ".join(i["title"].split()) for i in part])):
                if bn:
                    it["title_bn"] = bn
            time.sleep(1)
        left = [i for i in left if not i.get("title_bn")]
        fails = {}                        # one by one, with the other engines, for whatever is left
        for it in left:
            if all(fails.get(e.__name__, 0) >= MAX_FAILS for e in ENGINES):
                break
            bn = to_bangla(it["title"], fails)
            if bn:
                it["title_bn"] = bn
            time.sleep(0.5)
        left = [i for i in left if not i.get("title_bn")]
    print("titles translated:", len(todo) - len(left), "| still in English:", len(left))

def main():
    sites = json.load(open("sites.json"))
    trends = trends_us()
    print("trending terms:", len(trends))
    today = dt.datetime.now(US_TZ).date()
    now = dt.datetime.now(dt.timezone.utc)
    items, status, seen_urls = [], {}, set()
    try:
        old_items = json.load(open("news.json", encoding="utf-8")).get("items", [])
    except Exception:
        old_items = []
    old_bn = {o.get("title"): o["title_bn"] for o in old_items if o.get("title_bn")}
    old_cats = {norm_url(o.get("url")): o["section_cat"] for o in old_items if o.get("section_cat")}
    old_images = {norm_url(o.get("url")): o["image"] for o in old_items if o.get("image")}
    hosts = {}
    for site in sites:
        if isinstance(site, dict):
            site = site["url"]
        hosts.setdefault(site_host(site), []).append(site)
    known = {norm_url(o.get("url")) for o in old_items}
    for host, links in hosts.items():
        main_links = [u for u in links if not is_section(u)]
        used, entries = "category links", []
        if main_links and host in SCRAPE:
            used, entries = scrape_entries(SCRAPE[host])
        elif main_links:
            used, entries = rss_entries(main_links[0], host)
            if host in FALLBACK_SCRAPE and not any(x["when"] and in_window(x["when"], now) for x in entries):
                used, entries = scrape_entries(FALLBACK_SCRAPE[host])
        # category links go first, so their category wins over the guessed one
        extra = []
        for u in links:
            if is_section(u):
                extra += section_entries(u, known)
        entries = extra + entries
        kept = dated = 0
        for e in entries:
            when = e["when"]
            if not when:
                continue
            dated += 1
            # Only today and the two dates before it.
            if not in_window(when, now) or when > now + dt.timedelta(hours=1):
                continue
            url = e["url"]
            if not url or norm_url(url) in seen_urls or not e["title"]:
                continue
            if e.get("section"):
                # you chose this category yourself; only off-topic words are blocked (never for Sports)
                if e["cat"] != "Sports" and BLOCK.search(f"{e['title']} {e['tags']}"):
                    continue
            elif not is_entertainment(host, e["title"], e["tags"], url):
                continue
            seen_urls.add(norm_url(url))
            # People: if the feed has no thumbnail, reuse the saved one or read the article's og:image.
            if host in FALLBACK_SCRAPE and not e["image"]:
                e["image"] = old_images.get(norm_url(url))
                if not e["image"]:
                    e["image"] = (article_info(url) or {}).get("image")
                    time.sleep(0.3)
            items.append({"title": e["title"], "url": url, "source": host,
                          "category": e.get("cat") or old_cats.get(norm_url(url)) or classify(f"{e['title']} {e['tags']} {url}"),
                          "section_cat": e.get("cat") or old_cats.get(norm_url(url)),
                          "image": e["image"], "published": when.isoformat(),
                          "trending": False, "trend_term": None, "_s": e["summary"]})
            kept += 1
        status[host] = kept
        print(f"{host}: source={used} entries={len(entries)} with_date={dated} kept_today={kept}")
    # Saved stories from a website that is no longer in sites.json are removed.
    old_items = [o for o in old_items if o.get("source") in status]
    for o in old_items:
        o["also"] = [x for x in o.get("also", []) if x in {fam(h) for h in status}]
    # Keep stories saved by earlier runs (feeds only show the newest posts), drop older dates.
    for o in old_items:
        w = parse_dt(o.get("published", ""))
        if not w or not o.get("url") or norm_url(o["url"]) in seen_urls:
            continue
        if not in_window(w, now):
            continue
        seen_urls.add(norm_url(o["url"]))
        items.append(o)
    items = dedupe(items)   # same story on 2 sites: only the earliest-published copy stays
    # Trending = matches a Google Trends (US) topic, OR the same story is covered by 2+ of our sites.
    for it in items:
        was = (it.get("trending"), it.get("trend_term"))
        text = norm(f"{it['title']} {it.get('_s', '')}")
        t = match_trend(text, toks(text), trends)
        it["trending"], it["trend_term"], it["trend_score"] = False, None, 0
        if t:
            it["trending"], it["trend_term"], it["trend_score"] = True, t["term"], t["traffic"]
        elif was[0] and was[1] and not str(was[1]).startswith("covered by"):
            old_term = re.sub(r"(\s*·\s*covered by \d+ sites)+$", "", str(was[1]))
            it["trending"], it["trend_term"] = True, old_term   # was trending in an earlier run, keep it
    for it in items:
        n = 1 + len(it.get("also", []))      # this site + the other sites that had the same story
        if n >= 2:
            it["trend_score"] = it.get("trend_score", 0) + n * 1000
            label = f"covered by {n} sites"
            it["trend_term"] = f"{it['trend_term']} · {label}" if it["trending"] else label
            it["trending"] = True
    for it in items:
        if "mw" not in it:            # computed once, then remembered in news.json
            it["mw"] = most_work(f"{it['title']} {it.get('_s', '')}")
        it.pop("_s", None)
    # repair stories saved earlier: site name in the title, missing thumbnail
    repaired = 0
    for it in items:
        t = clean_title(it["title"])
        if t != it["title"]:
            it["title"] = t
            it.pop("title_bn", None)
        if not it.get("image") and "news.google.com" not in it["url"] and repaired < 60:
            it["image"] = (article_info(it["url"]) or {}).get("image")
            repaired += 1
            time.sleep(0.3)
    for it in items:
        if it["title"] in old_bn:
            it["title_bn"] = old_bn[it["title"]]
    add_bangla(items)
    # Newest first, oldest last (trending stories are no longer pushed to the top).
    items.sort(key=lambda i: parse_dt(i["published"]) or dt.datetime.min.replace(tzinfo=dt.timezone.utc), reverse=True)
    print("trending stories:", sum(1 for i in items if i["trending"]))
    out = {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
           "date_us": str(today), "per_site": status, "items": items}
    json.dump(out, open("news.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("saved", len(items), "stories")

if __name__ == "__main__":
    main()

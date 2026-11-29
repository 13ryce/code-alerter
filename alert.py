"""Code alerter: HSR, ZZZ, WuWa, NIKKE, BD2 -> push to phone via ntfy.sh.
Run on a schedule (GitHub Actions). `python alert.py --test` prints what each source yields, sends nothing."""
import datetime, json, os, re, sys
import xml.etree.ElementTree as ET
import requests
from bs4 import BeautifulSoup

PT = "https://www.pockettactics.com/{}/codes"
AT = "https://allthings.how/{}/"
PW = "https://www.prydwen.gg/{}/codes"
G8 = "https://game8.co/games/{}/archives/{}"
def wiki(host, page):  # rendered HTML of a Fandom page
    return f"https://{host}/api.php?action=parse&page={page}&prop=text&format=json&redirects=1"

# (url, mode)  mode: list = codes in list items/bold/tables, exact = code alone in its own element,
#                    game8 = "Redeem CODE Here" links + list
SOURCES = {
    "HSR": [(PT.format("honkai-star-rail"), "list"), (wiki("honkai-star-rail.fandom.com", "Redemption_Code"), "list"),
            (PW.format("star-rail"), "exact"), (G8.format("Honkai-Star-Rail", 410296), "game8")],
    "ZZZ": [(PT.format("zenless-zone-zero"), "list"), (wiki("zenless-zone-zero.fandom.com", "Redemption_Code"), "list"),
            (PW.format("zenless"), "exact"), (G8.format("Zenless-Zone-Zero", 435683), "game8")],
    "WuWa": [(PT.format("wuthering-waves"), "list"), (AT.format("wuthering-waves-codes"), "list"),
             (PW.format("wuthering-waves"), "exact"), (G8.format("Wuthering-Waves", 453149), "game8")],
    "NIKKE": [(PT.format("nikke"), "list"), (AT.format("goddess-of-victory-nikke-codes"), "list"),
              (PW.format("nikke"), "exact")],
    "BD2": [(PT.format("brown-dust-2"), "list"), (AT.format("brown-dust-2-codes"), "list")],
}
SUBREDDITS = {"HSR": "HonkaiStarRail", "ZZZ": "ZZZ_Official", "WuWa": "WutheringWaves", "NIKKE": "NikkeMobile", "BD2": "BrownDust2"}
POST_RE = re.compile(r"\b(codes?|redeem\w*|cd-?keys?|coupons?)\b", re.I)
HOW = {
    "HSR": "Redeem: hsr.hoyoverse.com/gift or in-game",
    "ZZZ": "Redeem: zenless.hoyoverse.com/redemption or in-game",
    "WuWa": "Redeem in-game: Settings > Other Settings > Redemption Code",
    "NIKKE": "Redeem in-game: Notice tab > CD-Key",
    "BD2": "Redeem in-game (ETC > Register Coupon) or on the BD2 website",
}
STOP = {"NIKKE", "ZENLESS", "HONKAI", "WUTHERING", "ASTRITE", "EXPIRED", "ACTIVE", "REDEEM", "REWARDS", "ANDROID", "FACEBOOK", "TWITTER", "DISCORD", "YOUTUBE", "INSTAGRAM"}
TOKEN = re.compile(r"\b[A-Z0-9]{6,24}\b")
G8_RE = re.compile(r"Redeem\s+([A-Za-z0-9]{6,24})\s+Here")
NTFY = os.environ.get("NTFY_TOPIC", "")
STATE = "seen.json"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) code-alerter/1.0"}

def fetch(url):
    r = requests.get(url, headers=UA, timeout=25); r.raise_for_status()
    return r.json()["parse"]["text"]["*"] if "api.php" in url else r.text

def ok(tok): return bool(re.search(r"[A-Z]", tok)) and tok not in STOP

def tokens(html, mode="list"):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "nav", "footer", "header", "aside"]): t.decompose()
    found = set()
    if mode in ("list", "game8"):
        for el in soup.find_all(["li", "strong", "b", "code", "td"]):
            found |= {m for m in TOKEN.findall(el.get_text(" ")) if ok(m)}
    if mode == "exact":
        for el in soup.find_all(True):
            if el.find(True): continue            # leaf elements only
            txt = el.get_text(strip=True)
            if TOKEN.fullmatch(txt) and ok(txt): found.add(txt)
    if mode == "game8":
        found |= {m for m in G8_RE.findall(soup.get_text(" ")) if re.search(r"[A-Za-z]", m)}
    return found

def reddit_url(sub):
    return f"https://www.reddit.com/r/{sub}/search.rss?q=code+OR+redeem&restrict_sr=1&sort=new&t=week"

def reddit_posts(url):
    r = requests.get(url, headers={"User-Agent": "code-alerter/1.0 (personal notifier)"}, timeout=25); r.raise_for_status()
    ns, out = {"a": "http://www.w3.org/2005/Atom"}, {}
    for e in ET.fromstring(r.content).findall("a:entry", ns):
        title, link = e.findtext("a:title", "", ns), e.find("a:link", ns).get("href")
        if POST_RE.search(title): out[e.findtext("a:id", "", ns)] = (title, link)
    return out

def push(title, body, click=None, prio="default"):
    if not NTFY: print("PUSH:", title, "|", body); return
    h = {"Title": title, "Priority": prio, "Tags": "gift"}
    if click: h["Click"] = click
    requests.post(f"https://ntfy.sh/{NTFY}", data=body.encode(), headers=h, timeout=15)

def main(test):
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    seen, fails = state.setdefault("seen", {}), state.setdefault("fails", {})
    based = set(state.get("based", []))      # sources already recorded silently
    new_sources = []

    def got(url, label):                      # run a fetch with failure tracking
        def wrap(fn):
            try:
                res = fn(); fails[url] = 0; return res
            except Exception as e:
                fails[url] = fails.get(url, 0) + 1
                print(f"[{label}] {url} failed: {e}")
                if fails[url] == 8 and not test: push("Alerter: source failing", f"{label}: {url}\n{e}\nRemove it from SOURCES if it stays broken.")
                return None
        return wrap

    for game in SOURCES:
        for url, mode in SOURCES[game]:
            toks = got(url, game)(lambda: tokens(fetch(url), mode))
            if toks is None: continue
            if test: print(f"[{game}] {url} ({mode})\n   {sorted(toks)}"); continue
            known = set(seen.get(game, []))
            fresh = {c for c in toks if c not in known}
            seen[game] = sorted(known | toks)
            first = url not in based; based.add(url)
            if first: new_sources.append(f"{game}:{url.split('/')[2]}"); continue
            host = url.split("/")[2]
            if len(fresh) > 8:                # probably a page redesign, not real codes
                push(f"{game}: page changed", f"{len(fresh)} new strings on {host}. Check the page.", url)
            else:
                for c in sorted(fresh):
                    push(f"New {game} code", f"{c}\n{HOW[game]}\nUnverified, from {host}", url, "high")

        # Reddit: alert on new posts that mention codes (titles only, no code extraction)
        url = reddit_url(SUBREDDITS[game])
        posts = got(url, f"{game} reddit")(lambda: reddit_posts(url))
        if posts is None: continue
        if test: print(f"[{game}] reddit\n   {[t for t, _ in posts.values()]}"); continue
        key = f"reddit:{game}"
        known = set(seen.get(key, [])); seen[key] = sorted(known | set(posts))[-200:]
        first = url not in based; based.add(url)
        if first: new_sources.append(f"{game}:reddit"); continue
        for pid, (title, link) in posts.items():
            if pid not in known:
                push(f"Reddit {game}: possible code", title, link)

    if test: return
    if new_sources: push("Alerter is running", f"Now watching {len(new_sources)} new sources. Existing codes were recorded silently.")
    state["based"] = sorted(based)
    state["heartbeat"] = datetime.date.today().isoformat()   # one commit a day keeps GitHub from pausing the schedule
    json.dump(state, open(STATE, "w"), indent=1, sort_keys=True)

if __name__ == "__main__":
    main("--test" in sys.argv)

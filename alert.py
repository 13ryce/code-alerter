"""Code alerter: HSR, ZZZ, WuWa, NIKKE, BD2 -> push to phone via ntfy.sh.
Run on a schedule (GitHub Actions). `python alert.py --test` prints what each source yields, sends nothing."""
import datetime, json, os, re, sys, time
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
HOYO = {
    "HSR": dict(biz="hkrpg_global", api="https://sg-hkrpg-api.hoyoverse.com/common/apicdkey/api/webExchangeCdkeyHyl",
                regions={"prod_official_usa", "prod_official_eur", "prod_official_asia", "prod_official_cht"}),
    "ZZZ": dict(biz="nap_global", api="https://public-operation-nap.hoyoverse.com/common/apicdkey/api/webExchangeCdkeyHyl",
                regions={"prod_gf_us", "prod_gf_eu", "prod_gf_jp", "prod_gf_sg"}),
}
BD2_API = "https://loj2urwaua.execute-api.ap-northeast-1.amazonaws.com/prod/coupon"
RUN_BUDGET = 8      # max redeem attempts per account per run (keeps the job well under its time limit)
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

# ---------------- auto-redeem (HSR, ZZZ, BD2) ----------------
def load_accounts():
    accts = []
    try: raw = json.loads(os.environ.get("HOYO_ACCOUNTS") or "[]")
    except Exception: print("HOYO_ACCOUNTS is not valid JSON, skipping HoYoverse accounts"); raw = []
    for a in raw:
        g = str(a.get("game", "")).upper()
        if g in HOYO and a.get("uid") and a.get("cookie"):
            if a.get("region") not in HOYO[g]["regions"]: print(f"{g} {a['uid']}: unknown region {a.get('region')!r}")
            accts.append(dict(game=g, kind="hoyo", id=f"{g}:{a['uid']}", uid=str(a["uid"]), region=a.get("region", ""),
                              cookie=a["cookie"], label=a.get("label") or f"{g} {a['uid']}"))
    for nick in [n.strip() for n in os.environ.get("BD2_NICKNAME", "").split(",") if n.strip()]:
        accts.append(dict(game="BD2", kind="bd2", id=f"BD2:{nick}", nick=nick, label=f"BD2 {nick}"))
    return accts

def hoyo_try(acc, code):
    g = HOYO[acc["game"]]
    for _ in range(2):
        try:
            r = requests.get(g["api"], timeout=20, headers={"Cookie": acc["cookie"], "User-Agent": UA["User-Agent"]},
                             params=dict(t=int(time.time() * 1000), lang="en", game_biz=g["biz"], uid=acc["uid"], region=acc["region"], cdkey=code))
            j = r.json()
        except Exception as e: return "retry", str(e)[:80]
        ret, msg = j.get("retcode"), j.get("message", "")
        if ret == -2016: time.sleep(8); continue          # redeeming too fast
        break
    known = {0: "success", -2017: "already", -2001: "expired", -2003: "invalid"}
    if ret in known: return known[ret], msg
    if ret in (-1071, -1073, -100): return "auth", msg
    if ret == -2016: return "retry", msg
    return "unknown", f"retcode {ret}: {msg}"

def bd2_try(acc, code):
    try:
        r = requests.post(BD2_API, json={"appId": "bd2-live", "userId": acc["nick"], "code": code}, headers=UA, timeout=20)
    except Exception as e: return "retry", str(e)[:80]
    text = r.text.strip()[:200]
    if r.status_code >= 500: return "retry", f"HTTP {r.status_code}"
    t = text.lower()
    if re.search(r"expire", t): return "expired", text
    if re.search(r"already|duplicate|has been used|been redeemed", t): return "already", text
    if re.search(r"invalid|not exist|not found|incorrect|wrong|no such|nickname", t): return "invalid", text
    if re.search(r"success|complete|\"ok\"|redeemed", t): return "success", text
    return "unknown", f"HTTP {r.status_code}: {text}"

def auto_redeem(state, fresh_codes, accounts, manual=()):
    pending, done = state.setdefault("pending", {}), state.setdefault("done", {})
    notified = state.setdefault("auth_notified", {})
    today = datetime.date.today().isoformat()
    for acc in accounts:
        g = acc["game"]
        queue = list(dict.fromkeys(pending.get(g, []) + sorted(fresh_codes.get(g, []))))
        pending[g] = queue[-30:]
        todo = [c for c in queue if c not in done.get(acc["id"], [])][:RUN_BUDGET]
        for code in todo:
            kind, text = (hoyo_try if acc["kind"] == "hoyo" else bd2_try)(acc, code)
            print(f"[{acc['label']}] {code}: {kind} {text}")
            if kind == "retry":
                if (g, code) in manual: push("Manual redeem result", f"{code} on {acc['label']}: could not reach server, will retry\n{text}")
                break
            if kind == "auth":
                if notified.get(acc["id"]) != today or (g, code) in manual:
                    push("Cookie expired", f"{acc['label']}: paste fresh cookies into the HOYO_ACCOUNTS secret.\n{text}", prio="high")
                    notified[acc["id"]] = today
                break
            done.setdefault(acc["id"], []).append(code)
            done[acc["id"]] = done[acc["id"]][-300:]
            if kind == "success": push("Redeemed", f"{code} on {acc['label']}", prio="high")
            elif kind == "unknown": push("Redeem result unclear", f"{acc['label']} {code}\n{text}")
            elif (g, code) in manual: push("Manual redeem result", f"{code} on {acc['label']}: {kind}\n{text}")
            time.sleep(6 if acc["kind"] == "hoyo" else 1)
    for g in list(pending):                    # drop codes every account of that game has handled
        accs = [a for a in accounts if a["game"] == g]
        if accs: pending[g] = [c for c in pending[g] if any(c not in done.get(a["id"], []) for a in accs)]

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
    fresh_codes = {}   # game -> codes to auto-redeem this run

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
                fresh_codes.setdefault(game, set()).update(fresh)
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
    for item in os.environ.get("EXTRA_CODES", "").split():   # manual run: GAME:CODE GAME:CODE
        g, _, c = item.partition(":")
        if g.upper() in ("HSR", "ZZZ", "BD2") and c: fresh_codes.setdefault(g.upper(), set()).add(c.strip())
    manual = set()
    for item in os.environ.get("EXTRA_CODES", "").split():
        g, _, c = item.partition(":")
        if g.upper() in ("HSR", "ZZZ", "BD2") and c: manual.add((g.upper(), c.strip()))
    accounts = load_accounts()
    if manual and not accounts:
        push("Manual redeem: no accounts", "No accounts found. Check the HOYO_ACCOUNTS and BD2_NICKNAME secrets and that the workflow file passes them in.")
    for g, c in sorted(manual):
        if accounts and not any(a["game"] == g for a in accounts): push("Manual redeem: skipped", f"No {g} account is configured, so {c} was not tried.")
    if accounts: auto_redeem(state, fresh_codes, accounts, manual)
    if new_sources: push("Alerter is running", f"Now watching {len(new_sources)} new sources. Existing codes were recorded silently.")
    state["based"] = sorted(based)
    state["heartbeat"] = datetime.date.today().isoformat()   # one commit a day keeps GitHub from pausing the schedule
    json.dump(state, open(STATE, "w"), indent=1, sort_keys=True)

if __name__ == "__main__":
    main("--test" in sys.argv)

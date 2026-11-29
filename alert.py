"""Code alerter: HSR, ZZZ, WuWa, NIKKE, BD2 -> push to phone via ntfy.sh.
Run on a schedule (GitHub Actions). `python alert.py --test` prints what each source yields, sends nothing."""
import datetime, json, os, re, sys
import requests
from bs4 import BeautifulSoup

PT = "https://www.pockettactics.com/{}/codes"
AT = "https://allthings.how/{}/"
def wiki(host, page):  # rendered HTML of a Fandom page
    return f"https://{host}/api.php?action=parse&page={page}&prop=text&format=json&redirects=1"

SOURCES = {
    "HSR":   [PT.format("honkai-star-rail"), wiki("honkai-star-rail.fandom.com", "Redemption_Code")],
    "ZZZ":   [PT.format("zenless-zone-zero"), wiki("zenless-zone-zero.fandom.com", "Redemption_Code")],
    "WuWa":  [PT.format("wuthering-waves"), AT.format("wuthering-waves-codes")],
    "NIKKE": [PT.format("nikke"), AT.format("goddess-of-victory-nikke-codes")],
    "BD2":   [PT.format("brown-dust-2"), AT.format("brown-dust-2-codes")],
}
HOW = {
    "HSR": "Redeem: hsr.hoyoverse.com/gift or in-game",
    "ZZZ": "Redeem: zenless.hoyoverse.com/redemption or in-game",
    "WuWa": "Redeem in-game: Settings > Other Settings > Redemption Code",
    "NIKKE": "Redeem in-game: Notice tab > CD-Key",
    "BD2": "Redeem in-game (ETC > Register Coupon) or on the BD2 website",
}
STOP = {"NIKKE", "ZENLESS", "HONKAI", "WUTHERING", "ASTRITE", "EXPIRED", "ACTIVE", "REDEEM", "REWARDS", "ANDROID", "FACEBOOK", "TWITTER", "DISCORD", "YOUTUBE", "INSTAGRAM"}
TOKEN = re.compile(r"\b[A-Z0-9]{6,24}\b")
NTFY = os.environ.get("NTFY_TOPIC", "")
STATE = "seen.json"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) code-alerter/1.0"}

def fetch(url):
    r = requests.get(url, headers=UA, timeout=25); r.raise_for_status()
    return r.json()["parse"]["text"]["*"] if "api.php" in url else r.text

def tokens(html):
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "nav", "footer", "header", "aside"]): t.decompose()
    found = set()
    for el in soup.find_all(["li", "strong", "b", "code", "td"]):
        for m in TOKEN.findall(el.get_text(" ")):
            if re.search(r"[A-Z]", m) and m not in STOP: found.add(m)
    return found

def push(title, body, click=None, prio="default"):
    if not NTFY: print("PUSH:", title, "|", body); return
    h = {"Title": title, "Priority": prio, "Tags": "gift"}
    if click: h["Click"] = click
    requests.post(f"https://ntfy.sh/{NTFY}", data=body.encode(), headers=h, timeout=15)

def main(test):
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    seen, fails = state.setdefault("seen", {}), state.setdefault("fails", {})
    baselined = []
    for game, urls in SOURCES.items():
        found, ok = {}, False
        for url in urls:
            try:
                toks = tokens(fetch(url)); ok = True; fails[url] = 0
            except Exception as e:
                fails[url] = fails.get(url, 0) + 1
                print(f"[{game}] {url} failed: {e}")
                if fails[url] == 8 and not test: push("Alerter: source failing", f"{game}: {url}\n{e}")
                continue
            if test: print(f"[{game}] {url}\n   {sorted(toks)}")
            for c in toks: found.setdefault(c, url)
        if test or not ok: continue
        first = game not in seen
        known = set(seen.get(game, []))
        fresh = {c: u for c, u in found.items() if c not in known}
        seen[game] = sorted(known | set(found))
        if first: baselined.append(f"{game} ({len(found)})")
        elif len(fresh) > 8:   # probably a page redesign, not real codes
            push(f"{game}: page changed", f"{len(fresh)} new strings appeared. Check the page.", next(iter(fresh.values())))
        else:
            for c, u in fresh.items():
                push(f"New {game} code", f"{c}\n{HOW[game]}\nUnverified, from {u.split('/')[2]}", u, "high")
    if test: return
    if baselined: push("Alerter is running", "Watching: " + ", ".join(baselined) + ". Existing codes were recorded silently.")
    state["heartbeat"] = datetime.date.today().isoformat()   # one commit a day keeps GitHub from pausing the schedule
    json.dump(state, open(STATE, "w"), indent=1, sort_keys=True)

if __name__ == "__main__":
    main("--test" in sys.argv)

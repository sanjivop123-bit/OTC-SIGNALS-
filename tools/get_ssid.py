"""Phone/PC helper: logs in to Quotex and prints a ready-to-paste QX_SSID.
Nothing is saved to disk. Password is typed hidden. Run:  python tools/get_ssid.py
Needs:  pip install cloudscraper beautifulsoup4 requests
"""
import getpass
import json
import re
import sys

import cloudscraper
from bs4 import BeautifulSoup

BASE = "https://qxbroker.com"


def try_pin(s, loc):
    """Quotex may ask for an email PIN (field keep_code) on a new device. Returns True if the PIN step succeeded."""
    url = loc if loc.startswith("http") else BASE + loc
    pg = s.get(url, timeout=30)
    soup = BeautifulSoup(pg.text, "html.parser")
    inp = soup.select_one('input[name="keep_code"]')
    if not inp:
        return False
    form = inp.find_parent("form")
    print("\nQuotex sent a PIN code to your email. Open Gmail, find the Quotex mail, read the code.")
    pin = input("PIN code: ").strip()
    data = {i.get("name"): i.get("value", "") for i in (form.select("input[name]") if form else []) if i.get("type") != "password"}
    data["keep_code"] = pin
    action = (form.get("action") if form else "") or url
    r = s.post(action if action.startswith("http") else BASE + action, data=data, headers={"Referer": url},
               timeout=30, allow_redirects=False)
    nxt = r.headers.get("Location", "")
    if r.status_code in (301, 302, 303, 307, 308) and nxt and "sign-in" not in nxt:
        s.get(nxt if nxt.startswith("http") else BASE + nxt, timeout=30)
        return True
    return False


def diag(s, url, status):
    """Explain WHY login did not complete (password is not necessarily wrong)."""
    try:
        t = s.get(url if url.startswith("http") else BASE + url, timeout=30).text.lower()
    except Exception:
        t = ""
    keys = ("pin", "captcha", "verification", "verify", "incorrect", "invalid", "wrong", "too many", "blocked")
    flags = [k for k in keys if k in t]
    print("\nLOGIN NOT COMPLETED. HTTP", status, "->", url.split("?")[0])
    print("Page hints:", ", ".join(flags) or "none")
    print("pin/verify/captcha = Quotex wants a code or robot check (password may be fine).")
    print("incorrect/invalid/wrong = email or password rejected.")
    sys.exit("Send me the 3 lines above.")


def main():
    email = input("Quotex email: ").strip()
    password = getpass.getpass("Quotex password (hidden): ")
    demo = input("Use DEMO account? [Y/n]: ").strip().lower() != "n"
    login_url = f"{BASE}/en/sign-in/"
    target = f"{BASE}/en/demo-trade" if demo else f"{BASE}/en/trade"

    s = cloudscraper.create_scraper()
    r = s.get(login_url, timeout=30)
    if r.status_code != 200:
        sys.exit(f"Could not open login page (HTTP {r.status_code}). Try again later or use WiFi/other network.")
    form = BeautifulSoup(r.text, "html.parser").select_one('#tab-1 form[action$="/sign-in/"] input[name="_token"]')
    if not form or not form.get("value"):
        sys.exit("Login form/CSRF token not found (Quotex page changed or blocked this request).")

    r2 = s.post(login_url, data={"_token": form["value"], "email": email, "password": password, "remember": "1"},
                headers={"Referer": login_url}, timeout=30, allow_redirects=False)
    loc = r2.headers.get("Location", "")
    if "sign-in" in loc:
        if not try_pin(s, loc):
            diag(s, loc, r2.status_code)
    if r2.status_code in (301, 302, 303, 307, 308) and loc:
        s.get(loc if loc.startswith("http") else BASE + loc, timeout=30)
    elif r2.status_code == 200:
        sys.exit("Login was not accepted. Wrong email/password, or Quotex wants an email PIN / captcha. "
                 "Log in once in your phone browser first, then retry.")
    r3 = s.get(target, timeout=30, headers={"Referer": login_url})
    if "pin" in r3.url.lower() or "two-factor" in r3.url.lower():
        sys.exit("Quotex asks for an email PIN. Cannot continue from this script.")

    if "sign-in" in r3.url:
        diag(s, r3.url, r3.status_code)
    cookies = s.cookies.get_dict()
    cookie_val = next((v for k, v in cookies.items() if k.lower() in ("session", "ssid", "qx_session") and v), None)
    token = None
    m = re.search(r'window\.settings\s*=\s*(\{.*?\});', r3.text, re.S) or re.search(r'"token"\s*:\s*"([^"]+)"', r3.text)
    if m:
        g = m.group(1)
        if g.startswith("{"):
            try:
                token = json.loads(g).get("token")
            except Exception:
                mm = re.search(r'"token"\s*:\s*"([^"]+)"', g)
                token = mm.group(1) if mm else None
        else:
            token = g
    if not token:
        sys.exit("LOGIN FAILED: no account token on the trade page. Wrong Quotex password, or Quotex blocked this request.")

    def frame(v):
        return '42["authorization",' + json.dumps({"session": v, "isDemo": 1 if demo else 0, "tournamentId": 0}, separators=(",", ":")) + "]"

    print("\nQX_DEMO=" + ("1" if demo else "0"))
    if token:
        print("\n=== OPTION A (token, try this first) - copy the WHOLE line ===")
        print(frame(token))
    if cookie_val and cookie_val != token:
        print("\n=== OPTION B (cookie) ===")
        print(frame(cookie_val))
    print("\nEach line must END with }] . Keep it secret.")


if __name__ == "__main__":
    main()

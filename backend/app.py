"""SM Number Bot Mini App backend API (stdlib only).

Secrets come ONLY from environment variables:
  BOT_TOKEN, ZENEX_API_KEY, IVAS_API_KEY
Provider names are never returned to the frontend (LIVE / PREMIUM only).
"""
import hashlib, hmac, json, os, random, re, threading, time
import urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, parse_qsl

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
ZENEX_API_KEY = os.getenv("ZENEX_API_KEY", "")
IVAS_API_KEY = os.getenv("IVAS_API_KEY", "")
ZENEX_BASE = os.getenv("ZENEX_API_BASE", "https://api.zenexnetwork.com/v1")
IVAS_BASE = os.getenv("IVAS_BASE_URL", "https://www.ivasms.com/api/v1")
ALLOWED_ORIGINS = {
    "https://sumon572914.github.io",
    "http://localhost:8000", "http://127.0.0.1:8000",
}
PORT = int(os.getenv("PORT", "10000"))

# dial code -> (name, flag); longest-prefix match
DIAL = {
 "880":("Bangladesh","🇧🇩"),"91":("India","🇮🇳"),"62":("Indonesia","🇮🇩"),
 "84":("Vietnam","🇻🇳"),"92":("Pakistan","🇵🇰"),"63":("Philippines","🇵🇭"),
 "234":("Nigeria","🇳🇬"),"95":("Myanmar","🇲🇲"),"254":("Kenya","🇰🇪"),
 "229":("Benin","🇧🇯"),"93":("Afghanistan","🇦🇫"),"380":("Ukraine","🇺🇦"),
 "7":("Russia","🇷🇺"),"1":("USA","🇺🇸"),"44":("UK","🇬🇧"),"966":("Saudi Arabia","🇸🇦"),
 "58":("Venezuela","🇻🇪"),"266":("Lesotho","🇱🇸"),"224":("Guinea","🇬🇳"),
 "94":("Sri Lanka","🇱🇰"),"244":("Angola","🇦🇴"),"237":("Cameroon","🇨🇲"),
 "20":("Egypt","🇪🇬"),"212":("Morocco","🇲🇦"),"213":("Algeria","🇩🇿"),
 "964":("Iraq","🇮🇶"),"98":("Iran","🇮🇷"),"90":("Turkey","🇹🇷"),"66":("Thailand","🇹🇭"),
 "60":("Malaysia","🇲🇾"),"65":("Singapore","🇸🇬"),"855":("Cambodia","🇰🇭"),
 "856":("Laos","🇱🇦"),"977":("Nepal","🇳🇵"),"975":("Bhutan","🇧🇹"),
 "251":("Ethiopia","🇪🇹"),"255":("Tanzania","🇹🇿"),"256":("Uganda","🇺🇬"),
 "233":("Ghana","🇬🇭"),"225":("Ivory Coast","🇨🇮"),"258":("Mozambique","🇲🇿"),
 "260":("Zambia","🇿🇲"),"263":("Zimbabwe","🇿🇼"),"27":("South Africa","🇿🇦"),
}

_cache = {}          # key -> (ts, data)
_lock = threading.Lock()
_allocated = {}      # digits -> (user_id, ts)  premium duplicate guard + OTP ownership

def digits_of(s): return re.sub(r"\D", "", str(s or ""))

def country_of(prefix):
    p = digits_of(prefix)
    for n in (3, 2, 1):
        if p[:n] in DIAL:
            name, flag = DIAL[p[:n]]
            return name, flag, p[:n]
    return "Country +" + p[:3], "🌍", p[:3]

def http_json(method, url, headers=None, body=None, timeout=20):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except Exception:
        return 0, {}

def cached(key, ttl, fn):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    data = fn()
    if data is not None:
        with _lock:
            _cache[key] = (now, data)
    return data

# ---------------- providers (names hidden from API responses) ----------------
def live_ranges():
    """[{range, hits}] from LIVE active ranges."""
    def fetch():
        if not ZENEX_API_KEY: return []
        st, payload = http_json("GET", f"{ZENEX_BASE}/active-ranges",
                                {"mapikey": ZENEX_API_KEY})
        if st != 200: return None
        out = {}
        for item in ((payload.get("data") or {}).get("active_ranges") or []):
            rng = str(item.get("range") or "").strip().upper()
            if not re.match(r"^\d+X*$", rng): continue
            prefix = rng.rstrip("X")
            if len(prefix) < 3: continue
            out[prefix] = out.get(prefix, 0) + int(item.get("hits", 0) or 0)
        return [{"range": k, "hits": v} for k, v in sorted(out.items())]
    return cached("live_ranges", 180, fetch) or []

def premium_numbers():
    """Cached portal numbers [{number, country}] (rate-limit friendly)."""
    def fetch():
        if not IVAS_API_KEY: return []
        items, page = [], 1
        while page <= 20:
            st, payload = http_json(
                "GET", f"{IVAS_BASE}/numbers?per_page=100&page={page}",
                {"Authorization": f"Bearer {IVAS_API_KEY}"})
            if st != 200: break
            batch = payload.get("data") or []
            if isinstance(batch, dict): batch = batch.get("data") or []
            if not batch: break
            for it in batch:
                if not isinstance(it, dict): continue
                num = digits_of(it.get("number"))
                if not num: continue
                rng = it.get("range") or {}
                items.append({"number": num,
                              "country": str(rng.get("country") or "")})
            if len(batch) < 100: break
            page += 1
        return items or None
    return cached("premium_numbers", 120, fetch) or []

def premium_ranges():
    groups = {}
    for it in premium_numbers():
        prefix = it["number"][:7]
        g = groups.setdefault(prefix, {"range": prefix, "hits": 0,
                                       "country": it["country"]})
        g["hits"] += 1
    return sorted(groups.values(), key=lambda x: x["range"])

def fetch_live_number(prefix):
    if not ZENEX_API_KEY: return None
    st, payload = http_json("POST", f"{ZENEX_BASE}/getnum",
        {"mapikey": ZENEX_API_KEY, "Content-Type": "application/json"},
        {"range": prefix, "is_national": False, "remove_plus": False})
    if st != 200: return None
    d = payload.get("data") or {}
    num = digits_of(d.get("full_number") or d.get("number") or d.get("copy"))
    return num or None

def allocate(kind, prefix, user_id, count=3):
    """3 distinct numbers, ALL starting with prefix (range-lock)."""
    prefix = digits_of(prefix)
    if len(prefix) < 3: return []
    got, seen = [], set()
    if kind == "premium":
        now = time.time()
        with _lock:
            pool = [it["number"] for it in premium_numbers()
                    if it["number"].startswith(prefix)
                    and it["number"] not in _allocated]
        random.shuffle(pool)
        got = pool[:count]
    else:
        for _ in range(count * 6):
            if len(got) >= count: break
            num = fetch_live_number(prefix)
            if not num or num in seen: continue
            if not num.startswith(prefix): continue  # other range: reject
            seen.add(num); got.append(num)
    with _lock:
        for n in got:
            _allocated[n] = (user_id, time.time())
    return ["+" + n for n in got]

def find_otp(kind, number, user_id):
    num = digits_of(number)
    with _lock:
        owner = _allocated.get(num)
    if owner and owner[0] != user_id:
        return None
    if kind == "premium":
        if not IVAS_API_KEY: return None
        st, payload = http_json("GET", f"{IVAS_BASE}/messages?limit=50",
                                {"Authorization": f"Bearer {IVAS_API_KEY}"})
        if st != 200: return None
        for it in (payload.get("data") or []):
            if not isinstance(it, dict): continue
            if digits_of(it.get("number")) == num:
                body = str(it.get("body") or it.get("message") or "")
                m = re.search(r"\b(\d{4,8})\b", body)
                return {"otp": m.group(1) if m else body, "message": body}
        return None
    if not ZENEX_API_KEY: return None
    st, payload = http_json("GET", f"{ZENEX_BASE}/numsuccess/info",
                            {"mapikey": ZENEX_API_KEY})
    if st != 200: return None
    for it in ((payload.get("data") or {}).get("otps") or []):
        if digits_of(it.get("number")) == num:
            msg = str(it.get("otp") or "")
            m = re.search(r"\b(\d{4,8})\b", msg)
            return {"otp": m.group(1) if m else msg, "message": msg}
    return None

def countries_payload(kind):
    ranges = premium_ranges() if kind == "premium" else live_ranges()
    by = {}
    for r in ranges:
        name, flag, dial = country_of(r["range"])
        if kind == "premium" and r.get("country"):
            name = r["country"]
        c = by.setdefault(dial, {"name": name, "flag": flag, "dial": dial,
                                 "ranges": []})
        hits = int(r.get("hits", 0) or 0)
        level = "high" if hits >= 50 else ("med" if hits >= 10 else "low")
        c["ranges"].append({"range": r["range"], "stock": hits,
                            "traffic": level})
    out = sorted(by.values(), key=lambda c: c["name"])
    for c in out:
        c["stock"] = sum(r["stock"] for r in c["ranges"])
    return out

# ---------------- Telegram initData auth ----------------
def verify_init_data(init_data):
    """Return user dict or None. HMAC per Telegram WebApp docs."""
    if not BOT_TOKEN or not init_data:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        given = pairs.pop("hash", "")
        if not given: return None
        check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(),
                          hashlib.sha256).digest()
        expect = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expect, given):
            return None
        if abs(time.time() - int(pairs.get("auth_date", 0))) > 86400:
            return None
        return json.loads(pairs.get("user") or "{}")
    except Exception:
        return None

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _cors(self):
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, X-Telegram-Init-Data")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code); self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)
    def do_OPTIONS(self):
        self.send_response(204); self._cors(); self.end_headers()
    def _user(self):
        return verify_init_data(self.headers.get("X-Telegram-Init-Data", ""))
    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path == "/health":
            return self._send(200, {"ok": True})
        user = self._user()
        if not user:
            return self._send(401, {"error": "unauthorized"})
        kind = (q.get("type") or ["live"])[0]
        kind = "premium" if kind == "premium" else "live"
        if u.path == "/api/countries":
            return self._send(200, {"type": kind,
                                    "countries": countries_payload(kind)})
        if u.path == "/api/ranges":
            dial = digits_of((q.get("country") or [""])[0])
            for c in countries_payload(kind):
                if c["dial"] == dial:
                    return self._send(200, {"country": c["name"],
                        "dial": dial, "ranges": c["ranges"]})
            return self._send(200, {"country": "", "dial": dial, "ranges": []})
        if u.path == "/api/otp":
            number = (q.get("number") or [""])[0]
            found = find_otp(kind, number, user.get("id"))
            return self._send(200, {"number": number,
                                    "otp": found["otp"] if found else None,
                                    "message": found["message"] if found else None})
        return self._send(404, {"error": "not found"})
    def do_POST(self):
        u = urlparse(self.path)
        user = self._user()
        if not user:
            return self._send(401, {"error": "unauthorized"})
        try:
            body = json.loads(self.rfile.read(
                int(self.headers.get("Content-Length", 0))) or b"{}")
        except Exception:
            body = {}
        kind = "premium" if body.get("type") == "premium" else "live"
        if u.path in ("/api/allocate", "/api/change"):
            prefix = digits_of(body.get("range"))
            numbers = allocate(kind, prefix, user.get("id"), 3)
            if not numbers:
                return self._send(200, {"numbers": [], "range": prefix,
                    "message": "This range is busy / out of stock now. "
                               "No other range was given."})
            return self._send(200, {"numbers": numbers, "range": prefix,
                "message": None if len(numbers) == 3 else
                           f"Only {len(numbers)} number(s) left in this range."})
        return self._send(404, {"error": "not found"})

if __name__ == "__main__":
    print(f"Mini App API on :{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

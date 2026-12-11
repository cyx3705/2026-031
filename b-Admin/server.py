"""Read-only dashboard; Nginx authenticates /admin/, backend listens on loopback."""
import collections
import datetime as dt
import glob
import gzip
import json
import os
import pathlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

LOG_PATTERN = os.environ.get('OHSITE_LOG_PATTERN', '/var/log/nginx/onehistory.access.log*')
VISIT_FILE = os.environ.get('OHSITE_VISIT_FILE', '/var/lib/onehistory/visits.jsonl')
TZ = dt.timezone(dt.timedelta(hours=8))
LOCK = threading.Lock()
CACHE = (0, None)
BOT_TOKENS = (
    'bot', 'spider', 'crawler', 'curl/', 'python-', 'headless', 'wget/',
    'censys', 'xpanse', 'palo alto', 'infrawatch', 'zgrab', 'forestengine',
    'cyberconvoy', 'internetmeasurement', 'internet-measurement',
    'nuclei', 'masscan', 'nmap', 'nikto', 'sqlmap', 'gobuster', 'dirbuster',
    'httpx', 'go-http-client', 'okhttp/', 'java/', 'axios/', 'node-fetch',
    'undici', 'ruby', 'perl', 'asus_x00td', 'chrome/359.',
    'criminalip', 'research-scanner',
)
PROBE_PREFIXES = ('/.env', '/.git', '/.aws', '/.anthropic', '/.ds_store', '/wp-admin', '/wp-login', '/geoserver', '/cwbase', '/bin/screenconnect')
PROBE_EXACT = ('/config.json', '/v1/models', '/v1/completions', '/v1/embeddings', '/get', '/explicit_not_exist_path', '/dr0v', '/remote/info', '/ws')
CORE_ASSET_PATHS = (
    '/assets/site.css',
    '/assets/onehistory-colors.css',
    '/assets/onehistory-typography.css',
)
# Known headless-rendering crawler subnets (e.g. 59.82.83.* / 59.82.135.*).
CRAWLER_IP_PREFIXES = ('59.82.',)


def is_bot_agent(agent):
    """Return True if the User-Agent is empty or matches known bots/scanners."""
    low = (agent or '').strip().lower()
    if not low or low in ('mozilla/5.0', 'mozilla/5.0 (compatible)') or low.endswith(') chrome/126'):
        return True
    return any(token in low for token in BOT_TOKENS)


def is_crawler_ip(ip):
    """Return True if IP belongs to a known headless-rendering crawler subnet."""
    return (ip or '').startswith(CRAWLER_IP_PREFIXES)


def is_probe_path(path, status):
    """Return True if a 403/404/405 request targets a known scanner/vulnerability path."""
    low = (path or '').lower()
    if status == 403 and low.startswith('/admin'):
        return True
    if status not in (403, 404, 405):
        return False
    return low.startswith(PROBE_PREFIXES) or low in PROBE_EXACT


def is_core_asset(path):
    """Return True if path is a core stylesheet loaded by real browsers."""
    return (path or '').lower() in CORE_ASSET_PATHS


def summarize(pattern, count=14, today=None):
    today = today or dt.datetime.now(TZ).date()
    dates = [(today - dt.timedelta(days=i)).isoformat() for i in reversed(range(count))]
    days = {d: {'views': 0, 'ips': set(), 'bots': 0} for d in dates}
    pages, sources, browsers, recent = collections.Counter(), collections.Counter(), collections.Counter(), []
    ips = set()
    scanner_ips = set()
    asset_ips = set()
    candidates = []
    for filename in glob.glob(pattern) + [VISIT_FILE]:
        from_collect = filename == VISIT_FILE
        opener = gzip.open if filename.endswith('.gz') else open
        try:
            with opener(filename, 'rt', encoding='utf-8', errors='replace') as stream:
                for line in stream:
                    try:
                        row = json.loads(line)
                        day = dt.datetime.fromisoformat(row['time']).astimezone(TZ).date().isoformat()
                        path = urlsplit(row['path']).path
                        if day not in days:
                            continue
                        ip = row['ip']
                        method = row.get('method')
                        status = int(row.get('status', 0))
                        if is_probe_path(path, status):
                            scanner_ips.add((day, ip))
                        if method != 'GET' or status not in (200, 304):
                            continue
                        if not from_collect and is_core_asset(path):
                            asset_ips.add((day, ip))
                        if path.startswith(('/admin', '/assets/', '/.')) or pathlib.PurePosixPath(path).suffix not in ('', '.html'):
                            continue
                        source = urlsplit(row.get('referer', '')).hostname or '直接访问'
                        candidates.append((day, ip, path, row.get('agent', ''), source, row['time'], from_collect))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
        except (FileNotFoundError, OSError, EOFError):
            continue
    for day, ip, path, raw_agent, source, timestamp, from_collect in candidates:
        agent = raw_agent.lower()
        if is_bot_agent(raw_agent) or is_crawler_ip(ip) or (day, ip) in scanner_ips or (not from_collect and (day, ip) not in asset_ips):
            days[day]['bots'] += 1
            continue
        days[day]['views'] += 1
        days[day]['ips'].add(ip)
        ips.add(ip)
        pages[path] += 1
        sources[source] += 1
        browser = next((name for key, name in [('edg/', 'Edge'), ('firefox/', 'Firefox'), ('chrome/', 'Chrome'), ('safari/', 'Safari')] if key in agent), '其他')
        browsers[browser] += 1
        recent.append({'time': timestamp, 'path': path, 'browser': browser})
    daily = [{'date': d, 'views': v['views'], 'ips': len(v['ips']), 'bots': v['bots']} for d, v in days.items()]
    return {'updated': dt.datetime.now(TZ).isoformat(), 'daily': daily,
            'totals': {'views': sum(d['views'] for d in daily), 'ips': len(ips), 'bots': sum(d['bots'] for d in daily)},
            'pages': pages.most_common(15), 'sources': sources.most_common(15), 'browsers': browsers.most_common(),
            'recent': sorted(recent, key=lambda r: r['time'], reverse=True)[:20]}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if urlsplit(self.path).path != '/stats/collect' or self.headers.get('Origin') != 'https://cyx3705.github.io':
            self.send_error(403); return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > 2048: raise ValueError()
            body = json.loads(self.rfile.read(length)); path = body['path']
            if not isinstance(path, str) or not path.startswith('/2026-031/') or '?' in path or '#' in path or len(path) > 500: raise ValueError()
            if pathlib.PurePosixPath(path).suffix not in ('', '.html') or path.startswith('/2026-031/admin'): raise ValueError()
            ua = self.headers.get('User-Agent', '')
            if is_bot_agent(ua):
                self.send_response(204); self.end_headers(); return
            row = {'time': dt.datetime.now(TZ).isoformat(), 'ip': self.client_address[0], 'method': 'GET', 'status': 200, 'path': path, 'referer': body.get('referrer', ''), 'agent': ua}
            os.makedirs(os.path.dirname(VISIT_FILE), exist_ok=True)
            with LOCK:
                with open(VISIT_FILE, 'a', encoding='utf8') as stream: stream.write(json.dumps(row, ensure_ascii=False) + '\n')
            self.send_response(204); self.send_header('Access-Control-Allow-Origin', 'https://cyx3705.github.io'); self.end_headers()
        except (ValueError, KeyError, json.JSONDecodeError): self.send_error(400)

    def do_OPTIONS(self):
        if urlsplit(self.path).path == '/stats/collect':
            self.send_response(204); self.send_header('Access-Control-Allow-Origin', 'https://cyx3705.github.io'); self.send_header('Access-Control-Allow-Methods', 'POST'); self.send_header('Access-Control-Allow-Headers', 'Content-Type'); self.end_headers(); return
        self.send_error(404)

    def do_GET(self):
        global CACHE
        url = urlsplit(self.path)
        if url.path in ('/admin/', '/admin/index.html'):
            body = pathlib.Path(__file__).with_name('index.html').read_bytes()
            kind = 'text/html; charset=utf-8'
        elif url.path == '/admin/api/stats':
            try:
                count = int(parse_qs(url.query).get('days', ['14'])[0])
                if count not in (7, 14, 30):
                    raise ValueError()
            except ValueError:
                self.send_error(400)
                return
            with LOCK:
                if time.monotonic() - CACHE[0] > 30 or CACHE[1] is None:
                    CACHE = (time.monotonic(), {n: summarize(LOG_PATTERN, n) for n in (7, 14, 30)})
                body = json.dumps(CACHE[1][count], ensure_ascii=False).encode()
            kind = 'application/json; charset=utf-8'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        for k, v in {'Content-Type': kind, 'Content-Length': str(len(body)), 'Cache-Control': 'no-store',
                     'X-Content-Type-Options': 'nosniff', 'X-Frame-Options': 'DENY',
                     'Content-Security-Policy': "default-src 'none'; script-src 'self' 'unsafe-inline' https://onehistory.exc0.top; style-src 'self' 'unsafe-inline' https://onehistory.exc0.top https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' https://onehistory.exc0.top; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)


if __name__ == '__main__':
    ThreadingHTTPServer((os.environ.get('OHSITE_BIND_HOST', '127.0.0.1'), 18731), Handler).serve_forever()

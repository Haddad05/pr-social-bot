#!/usr/bin/env python3
"""PR.social Worker Bot v1 — otomasi penuh, dijalankan di Termux (Android).

Bot mengambil tugas Like/Follow dari PR.social Worker API dan
mengeksekusinya otomatis di Instagram memakai library instagrapi dengan
session login lokal kamu. Kamu hanya menyalakan/mematikan bot:

    python bot.py            # nyalakan
    Ctrl+C                   # matikan

Login Instagram dilakukan SEKALI secara manual olehmu:

    python bot.py --login digitalstoreee.id

Password diminta lewat getpass (tidak ditampilkan, tidak disimpan).
Yang disimpan hanya file session lokal session_<username>.json.
TIDAK ada password di kode, .env, atau repo.

PERINGATAN RISIKO: otomasi like/follow melanggar ketentuan Instagram
dan berisiko checkpoint, pembatasan aksi, sampai banned — apalagi
digitalstoreee.id juga akun toko. Bot ini memakai batas aman internal
yang rendah dan berhenti total bila Instagram memberi challenge, tapi
risiko tidak pernah nol. Kamu menjalankan bot ini atas risiko sendiri.
Sangat disarankan memakai akun khusus tugas, bukan akun toko utama.

Alur:
  1. Cek /accounts/confirm dan /accounts/limits.
  2. Akun belum terkonfirmasi dilewati otomatis.
  3. Ambil order Like (service_id 2) lalu Follow (service_id 1).
  4. Eksekusi otomatis via instagrapi (atau manual bila
     AUTO_EXECUTE=false: kamu like/follow sendiri lalu tekan Enter).
  5. Jeda acak wajar, lalu POST /report.
  6. Cooldown empty/flood dihormati; jam istirahat malam bot berhenti
     mengambil tugas.

Mode demo tanpa API/Instagram sungguhan:
    python bot.py --dry-run
"""

import argparse
import getpass
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from collections import deque
from datetime import datetime

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None

BASE_URL = "https://api.pr.social/api/v1"
SERVICE_FOLLOW = 1
SERVICE_LIKE = 2
SERVICE_NAMES = {SERVICE_FOLLOW: "Follow", SERVICE_LIKE: "Like"}
ASSIGNMENT_TTL = 600  # detik
TASK_DELAY = 15  # detik antar pengambilan tugas

# Cloudflare memblokir User-Agent default python/urllib (error 1010),
# jadi setiap request wajib memakai User-Agent browser.
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_FILE = os.path.join(SCRIPT_DIR, "bot.log")


# ----------------------------------------------------------------------
# Utilitas
# ----------------------------------------------------------------------

def log(message):
    """Log bertimestamp ke stdout dan bot.log. Token/password tidak
    pernah diteruskan ke fungsi ini."""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = "[%s] %s" % (stamp, message)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def load_env(path=".env"):
    """Parser .env sederhana (KEY=value), tanpa dependensi tambahan."""
    env = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                env[key.strip()] = value.strip().strip('"').strip("'")
    # Variabel lingkungan asli menang atas file .env, dan tetap dibaca
    # walaupun file .env tidak ada.
    known_keys = (
        "PR_SOCIAL_API_TOKEN", "ACCOUNTS", "AUTO_EXECUTE", "POLL_INTERVAL",
        "MAX_LIKE_PER_HOUR", "MAX_FOLLOW_PER_HOUR", "ACTION_DELAY_MIN",
        "ACTION_DELAY_MAX", "REPORT_DELAY_MIN", "REPORT_DELAY_MAX",
        "QUIET_HOURS", "QUIET_START_HOUR", "QUIET_END_HOUR",
    )
    for key in known_keys:
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def env_bool(env, key, default):
    value = env.get(key)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "ya", "on")


def env_int(env, key, default):
    try:
        return int(env.get(key, default))
    except (TypeError, ValueError):
        return default


def notify(title, text):
    """Notifikasi Termux bila termux-notification tersedia; abaikan gagal."""
    exe = shutil.which("termux-notification")
    if not exe:
        return
    try:
        subprocess.run(
            [exe, "--title", title, "--content", text],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except Exception:
        pass


def sleep_interruptible(seconds, reason=""):
    if seconds <= 0:
        return
    if reason:
        log("Menunggu %d detik (%s)..." % (seconds, reason))
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(min(1.0, end - time.time()))


class Config:
    """Konfigurasi bot dari .env dengan default aman."""

    def __init__(self, env):
        self.accounts = [
            a.strip()
            for a in env.get("ACCOUNTS", "digitalstoreee.id").split(",")
            if a.strip()
        ]
        self.poll_interval = env_int(env, "POLL_INTERVAL", 60)
        self.auto_execute = env_bool(env, "AUTO_EXECUTE", True)
        # Batas aman internal: sengaja LEBIH RENDAH dari batas PR.social.
        self.max_like_per_hour = env_int(env, "MAX_LIKE_PER_HOUR", 20)
        self.max_follow_per_hour = env_int(env, "MAX_FOLLOW_PER_HOUR", 10)
        self.action_delay_min = env_int(env, "ACTION_DELAY_MIN", 45)
        self.action_delay_max = env_int(env, "ACTION_DELAY_MAX", 180)
        self.report_delay_min = env_int(env, "REPORT_DELAY_MIN", 20)
        self.report_delay_max = env_int(env, "REPORT_DELAY_MAX", 60)
        self.quiet_hours_enabled = env_bool(env, "QUIET_HOURS", True)
        self.quiet_start = env_int(env, "QUIET_START_HOUR", 23)
        self.quiet_end = env_int(env, "QUIET_END_HOUR", 6)


def in_quiet_hours(cfg, now=None):
    """Jam istirahat malam (waktu lokal HP; di Indonesia = WIB)."""
    if not cfg.quiet_hours_enabled:
        return False
    hour = (now or datetime.now()).hour
    if cfg.quiet_start <= cfg.quiet_end:
        return cfg.quiet_start <= hour < cfg.quiet_end
    return hour >= cfg.quiet_start or hour < cfg.quiet_end


# ----------------------------------------------------------------------
# Klien PR.social API
# ----------------------------------------------------------------------

class PrSocialClient:
    """Klien PR.social Worker API. Auth: query param api_token."""

    def __init__(self, token):
        self._token = token
        self._session = requests.Session() if requests else None

    def _call(self, method, path, json_body=None):
        url = BASE_URL + path
        params = {"api_token": self._token}
        try:
            resp = self._session.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=HEADERS,
                timeout=30,
            )
        except requests.RequestException as exc:
            log("Gagal koneksi ke API: %s" % exc)
            return None
        try:
            return resp.json()
        except ValueError:
            log("Respons API bukan JSON (HTTP %s)" % resp.status_code)
            return None

    def limits(self):
        return self._call("GET", "/accounts/limits")

    def confirm(self):
        return self._call("GET", "/accounts/confirm")

    def get_orders(self, service_id, count):
        return self._call(
            "POST", "/getOrders", {"service_id": service_id, "count": count}
        )

    def report(self, order_id, account):
        return self._call(
            "POST",
            "/report",
            {"reports": [{"order_id": int(order_id), "account": account}]},
        )


class DryRunClient:
    """Klien contoh untuk --dry-run: tidak memanggil API sungguhan."""

    def __init__(self):
        self._like_taken = False
        self._follow_taken = False
        self._rewards = {4021429: 0.00036, 3938713: 0.00144}

    def limits(self):
        return {
            "accounts": [
                {
                    "username": "digitalstoreee.id",
                    "warmup": True,
                    "like": {"hour": 0, "hour_limit": 50, "day": 2, "day_limit": 250},
                    "follow": {"hour": 0, "hour_limit": 25, "day": 1, "day_limit": 75},
                    "wait": 0,
                }
            ]
        }

    def confirm(self):
        # Contoh: imusxxz1 belum terkonfirmasi -> dilewati bot.
        return {
            "accounts": [
                {"username": "imusxxz1", "state": "none", "how": "like_task"}
            ]
        }

    def get_orders(self, service_id, count):
        if service_id == SERVICE_LIKE and not self._like_taken:
            self._like_taken = True
            return {
                "assignments": [
                    {
                        "order_id": 4021429,
                        "account": "digitalstoreee.id",
                        "link": "https://www.instagram.com/reel/CONTOH123/",
                        "reward": 0.00036,
                        "ttl": ASSIGNMENT_TTL,
                    }
                ]
            }
        if service_id == SERVICE_FOLLOW and not self._follow_taken:
            self._follow_taken = True
            return {
                "assignments": [
                    {
                        "order_id": 3938713,
                        "account": "digitalstoreee.id",
                        "link": "https://www.instagram.com/contohakun/",
                        "reward": 0.00144,
                        "ttl": ASSIGNMENT_TTL,
                    }
                ]
            }
        return {"error": "empty", "retry_after": 60}

    def report(self, order_id, account):
        return {
            "ok": True,
            "settled": 1,
            "results": [
                {
                    "order_id": int(order_id),
                    "account": account,
                    "ok": True,
                    "reward": self._rewards.get(int(order_id), 0.00036),
                    "status": "on_check",
                }
            ],
        }


# ----------------------------------------------------------------------
# Parsing respons (defensif terhadap variasi bentuk)
# ----------------------------------------------------------------------

def extract_list(payload, keys=("accounts", "assignments", "orders", "data", "items", "results")):
    if isinstance(payload, list):
        return [a for a in payload if isinstance(a, dict)]
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return [a for a in value if isinstance(a, dict)]
        if payload.get("order_id") is not None:
            return [payload]
    return []


def account_name(account):
    for key in ("username", "account", "name", "login"):
        value = account.get(key)
        if value:
            return str(value)
    return None


def assignment_link(assignment):
    for key in ("link", "url", "target", "post_url", "profile_url"):
        value = assignment.get(key)
        if value:
            return str(value)
    return None


# ----------------------------------------------------------------------
# Eksekutor Instagram otomatis (instagrapi)
# ----------------------------------------------------------------------

class AccountBlocked(Exception):
    """Instagram memberi challenge/checkpoint/rate-limit: bot harus
    berhenti total, tidak boleh mencoba login ulang otomatis."""


BLOCKED_MARKERS = (
    "challenge",
    "checkpoint",
    "ratelimit",
    "rate_limit",
    "feedback_required",
    "feedbackrequired",
    "login_required",
    "loginrequired",
    "pleasewait",
    "please_wait",
    "sentry_block",
    "action_blocked",
)


def _is_blocked_error(exc):
    text = (type(exc).__name__ + " " + str(exc)).lower()
    return any(marker in text for marker in BLOCKED_MARKERS)


def _is_network_error(exc):
    name = type(exc).__name__.lower()
    return any(
        marker in name
        for marker in ("connection", "timeout", "network", "temporarily")
    )


def session_path(username):
    return os.path.join(SCRIPT_DIR, "session_%s.json" % username)


def login_instagram(username):
    """Login sekali secara manual; simpan session lokal saja."""
    try:
        from instagrapi import Client
    except ImportError:
        print(
            "Modul 'instagrapi' belum terpasang. Jalankan: "
            "pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 2
    print("Login Instagram sebagai %s" % username)
    print("Password tidak ditampilkan dan TIDAK disimpan;")
    print("yang disimpan hanya file session lokal.")
    password = getpass.getpass("Password Instagram: ")
    if not password:
        print("Password kosong, dibatalkan.", file=sys.stderr)
        return 2
    client = Client()
    # Jeda sopan antar request instagrapi.
    client.delay_range = [2, 5]
    try:
        client.login(username, password)
    except Exception as exc:
        # Jangan cetak password; hanya jenis errornya.
        print("Login gagal: %s" % type(exc).__name__, file=sys.stderr)
        if _is_blocked_error(exc):
            print(
                "Instagram meminta verifikasi/challenge. Selesaikan dulu "
                "di aplikasi Instagram resmi, lalu coba lagi nanti. "
                "Jangan memaksa login berulang.",
                file=sys.stderr,
            )
        return 1
    finally:
        password = None
    path = session_path(username)
    client.dump_settings(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    print("Login berhasil. Session tersimpan di %s" % os.path.basename(path))
    print("JANGAN bagikan/commit file session itu ke mana pun.")
    return 0


class InstagramExecutor:
    """Eksekusi like/follow memakai session instagrapi per akun."""

    def __init__(self, cfg):
        self.cfg = cfg
        self._clients = {}
        self._action_times = {SERVICE_LIKE: deque(), SERVICE_FOLLOW: deque()}
        self._last_action_at = 0.0

    def _client_for(self, username):
        if username in self._clients:
            return self._clients[username]
        path = session_path(username)
        if not os.path.exists(path):
            raise AccountBlocked(
                "Session %s belum ada. Jalankan dulu: "
                "python bot.py --login %s" % (username, username)
            )
        try:
            from instagrapi import Client
        except ImportError:
            raise AccountBlocked(
                "Modul 'instagrapi' belum terpasang. Jalankan: "
                "pip install -r requirements.txt"
            )
        client = Client()
        client.delay_range = [2, 5]
        client.load_settings(path)
        # Validasi session tanpa login ulang memakai password.
        try:
            client.get_timeline_feed()
        except Exception as exc:
            if _is_blocked_error(exc):
                raise AccountBlocked(
                    "Session %s ditolak Instagram (%s). Bot berhenti; "
                    "cek akun di aplikasi resmi, jangan login paksa."
                    % (username, type(exc).__name__)
                )
            log(
                "Peringatan: validasi session %s gagal (%s), "
                "tetap mencoba eksekusi." % (username, type(exc).__name__)
            )
        self._clients[username] = client
        return client

    def _respect_rate_limit(self, service_id):
        """Batas aman internal per jam + jeda acak antar aksi."""
        limit = (
            self.cfg.max_like_per_hour
            if service_id == SERVICE_LIKE
            else self.cfg.max_follow_per_hour
        )
        times = self._action_times[service_id]
        now = time.time()
        while times and now - times[0] > 3600:
            times.popleft()
        if len(times) >= limit:
            wait = int(3600 - (now - times[0])) + 1
            log(
                "Batas aman internal %s tercapai (%d/jam). "
                "Menunggu %d detik."
                % (SERVICE_NAMES[service_id], limit, wait)
            )
            sleep_interruptible(wait, "batas aman internal")
            times.clear()
        # Jeda acak antar aksi agar tidak seperti robot.
        if self._last_action_at:
            delay = random.randint(
                self.cfg.action_delay_min, self.cfg.action_delay_max
            )
            elapsed = time.time() - self._last_action_at
            if elapsed < delay:
                sleep_interruptible(
                    int(delay - elapsed), "jeda acak antar aksi"
                )

    def _record_action(self, service_id):
        self._action_times[service_id].append(time.time())
        self._last_action_at = time.time()

    def execute(self, service_id, account, link):
        """Lakukan like/follow. Mengembalikan True bila berhasil.

        Mengangkat AccountBlocked bila Instagram memberi
        challenge/checkpoint/rate-limit — pemanggil harus menghentikan
        bot total. Error jaringan dicoba ulang maks. 1 kali.
        """
        client = self._client_for(account)
        self._respect_rate_limit(service_id)
        attempts = 0
        while True:
            attempts += 1
            try:
                if service_id == SERVICE_LIKE:
                    media_pk = client.media_pk_from_url(link)
                    media_id = client.media_id(media_pk)
                    client.media_like(media_id)
                else:
                    username = username_from_profile_url(link)
                    if not username:
                        log("Tidak bisa membaca username dari link: %s" % link)
                        return False
                    user_id = client.user_id_from_username(username)
                    client.user_follow(user_id)
                self._record_action(service_id)
                return True
            except AccountBlocked:
                raise
            except Exception as exc:
                if _is_blocked_error(exc):
                    raise AccountBlocked(
                        "Instagram memblokir aksi %s pada akun %s (%s). "
                        "Bot berhenti total. Cek akun di aplikasi resmi; "
                        "jangan login ulang otomatis."
                        % (
                            SERVICE_NAMES[service_id],
                            account,
                            type(exc).__name__,
                        )
                    )
                if _is_network_error(exc) and attempts <= 1:
                    log(
                        "Error jaringan saat %s (%s), coba sekali lagi "
                        "setelah jeda..." % (SERVICE_NAMES[service_id], type(exc).__name__)
                    )
                    sleep_interruptible(random.randint(20, 40), "retry jaringan")
                    continue
                log(
                    "Aksi %s gagal (%s: %s). Tidak di-retry."
                    % (SERVICE_NAMES[service_id], type(exc).__name__, exc)
                )
                return False


def username_from_profile_url(url):
    if not url:
        return None
    match = re.search(r"instagram\.com/([A-Za-z0-9._]+)/?", url)
    if not match:
        return None
    username = match.group(1)
    if username in ("p", "reel", "reels", "stories", "explore", "tv"):
        return None
    return username


class DryRunExecutor:
    """Simulasi eksekusi otomatis untuk --dry-run."""

    def execute(self, service_id, account, link):
        log(
            "[dry-run] Simulasi %s otomatis: akun %s -> %s"
            % (SERVICE_NAMES[service_id], account, link)
        )
        time.sleep(1)
        log("[dry-run] Simulasi %s berhasil." % SERVICE_NAMES[service_id])
        return True


# ----------------------------------------------------------------------
# Alur tugas
# ----------------------------------------------------------------------

def show_assignment(assignment, service_id):
    order_id = assignment.get("order_id")
    account = assignment.get("account") or assignment.get("username") or "?"
    link = assignment_link(assignment) or "(link tidak tersedia)"
    reward = assignment.get("reward", "?")
    ttl = int(assignment.get("ttl") or ASSIGNMENT_TTL)
    kind = SERVICE_NAMES.get(service_id, str(service_id))
    print()
    print("=" * 56)
    print("TUGAS BARU: %s" % kind.upper())
    print("  Akun    : %s" % account)
    print("  Order   : %s" % order_id)
    print("  Link    : %s" % link)
    print("  Reward  : $%s" % reward)
    print("  Batas   : %d detik sejak diambil" % ttl)
    print("=" * 56)
    log(
        "Assignment %s untuk %s (order %s, reward $%s)"
        % (kind, account, order_id, reward)
    )
    notify(
        "PR.social: tugas %s" % kind,
        "%s -> %s (reward $%s)" % (account, link, reward),
    )
    return order_id, account, link, ttl


def report_assignment(client, order_id, account):
    result = client.report(order_id, account)
    if not result:
        log("Report order %s gagal terkirim (lihat log di atas)." % order_id)
        return
    if isinstance(result, dict) and result.get("error"):
        log("Report order %s ditolak: %s" % (order_id, result["error"]))
        return
    results = extract_list(result, keys=("results",))
    if results:
        item = results[0]
        log(
            "Report order %s: status=%s reward=$%s"
            % (order_id, item.get("status", "?"), item.get("reward", "?"))
        )
    else:
        log("Report order %s terkirim: %s" % (order_id, json.dumps(result)))


def handle_assignment(client, executor, cfg, assignment, service_id, taken_at, dry_run):
    order_id, account, link, ttl = show_assignment(assignment, service_id)

    if cfg.auto_execute:
        # Otomasi penuh: eksekusi, jeda acak wajar, lalu report.
        ok = executor.execute(service_id, account, link)
        if not ok:
            log(
                "Eksekusi order %s gagal; tidak dilaporkan "
                "(assignment dibiarkan kedaluwarsa)." % order_id
            )
            return
        if dry_run:
            delay = 1
        else:
            delay = random.randint(cfg.report_delay_min, cfg.report_delay_max)
        remaining = ttl - int(time.time() - taken_at)
        delay = max(0, min(delay, remaining - 5))
        sleep_interruptible(delay, "jeda wajar sebelum report")
        report_assignment(client, order_id, account)
        return

    # Mode manual: user eksekusi sendiri, Enter untuk report, s = skip.
    print(
        "Lakukan %s manual di aplikasi Instagram (akun %s), lalu:"
        % (SERVICE_NAMES[service_id].lower(), account)
    )
    print("  Enter        = sudah dilakukan, laporkan ke PR.social")
    print("  s lalu Enter = skip (assignment dibiarkan kedaluwarsa)")
    while True:
        remaining = ttl - int(time.time() - taken_at)
        if remaining <= 0:
            log("Assignment %s kedaluwarsa sebelum dilaporkan." % order_id)
            return
        try:
            answer = input(
                "Pilihanmu (sisa waktu ~%d detik): " % remaining
            ).strip().lower()
        except EOFError:
            answer = "s"
        if answer == "s":
            log("Assignment %s di-skip oleh user." % order_id)
            return
        if answer == "":
            break
        print('Ketik Enter saja, atau "s" untuk skip.')
    report_assignment(client, order_id, account)


def run_cycle(client, executor, cfg, dry_run):
    """Satu putaran. Mengembalikan cooldown server (detik)."""
    confirm_payload = client.confirm()
    unconfirmed = set()
    for account in extract_list(confirm_payload):
        name = account_name(account)
        if name:
            unconfirmed.add(name)

    ready = [a for a in cfg.accounts if a not in unconfirmed]
    skipped = [a for a in cfg.accounts if a in unconfirmed]
    if skipped:
        log("Melewati akun belum terkonfirmasi: %s" % ", ".join(skipped))
    if not ready:
        log("Tidak ada akun terkonfirmasi yang siap. Menunggu putaran berikut.")
        return 0

    limits_payload = client.limits()
    for account in extract_list(limits_payload):
        name = account_name(account)
        if name in ready:
            log("Limits %s: %s" % (name, json.dumps(account)))

    cooldown = 0
    for service_id in (SERVICE_LIKE, SERVICE_FOLLOW):
        payload = client.get_orders(service_id, len(ready))
        if not payload:
            continue
        if isinstance(payload, dict) and payload.get("error"):
            error = payload["error"]
            retry_after = int(payload.get("retry_after") or 60)
            if error in ("empty", "flood"):
                log(
                    "Order %s: %s, cooldown %d detik."
                    % (SERVICE_NAMES[service_id], error, retry_after)
                )
                cooldown = max(cooldown, retry_after)
            elif error == "account_not_confirmed":
                log(
                    "Order %s ditolak: account_not_confirmed "
                    "(ada akun belum terkonfirmasi)." % SERVICE_NAMES[service_id]
                )
            else:
                log("Order %s error: %s" % (SERVICE_NAMES[service_id], error))
            continue

        assignments = extract_list(payload)
        if not assignments:
            log(
                "Order %s: tidak ada assignment pada respons."
                % SERVICE_NAMES[service_id]
            )
            continue
        taken_at = time.time()
        for assignment in assignments:
            handle_assignment(
                client, executor, cfg, assignment, service_id, taken_at, dry_run
            )
        sleep_interruptible(
            1 if dry_run else TASK_DELAY, "delay antar tugas"
        )
    return cooldown


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="PR.social Worker Bot v1 (Termux), otomasi penuh "
        "like/follow via instagrapi. Baca peringatan risiko di README."
    )
    parser.add_argument(
        "--login",
        metavar="USERNAME",
        help="login Instagram sekali (password via getpass) dan simpan session",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="demo alur dengan respons contoh, tanpa API/Instagram sungguhan",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="jalankan satu putaran saja lalu keluar",
    )
    args = parser.parse_args(argv)

    if args.login:
        return login_instagram(args.login)

    env = load_env()
    cfg = Config(env)

    if args.dry_run:
        client = DryRunClient()
        executor = DryRunExecutor()
        if "imusxxz1" not in cfg.accounts:
            cfg.accounts.append("imusxxz1")
        log("Mode DRY-RUN: respons contoh + simulasi eksekusi otomatis.")
    else:
        token = env.get("PR_SOCIAL_API_TOKEN", "").strip()
        if not token:
            print(
                "PR_SOCIAL_API_TOKEN kosong. Salin .env.example menjadi "
                ".env lalu isi token PR.social kamu.",
                file=sys.stderr,
            )
            return 2
        if requests is None:
            print(
                "Modul 'requests' belum terpasang. Jalankan: "
                "pip install -r requirements.txt",
                file=sys.stderr,
            )
            return 2
        client = PrSocialClient(token)
        executor = InstagramExecutor(cfg) if cfg.auto_execute else None

    log(
        "Bot mulai. Akun: %s. Mode: %s. Interval polling: %d detik."
        % (
            ", ".join(cfg.accounts),
            "OTOMATIS (instagrapi)" if cfg.auto_execute else "MANUAL (Enter)",
            cfg.poll_interval,
        )
    )
    if cfg.auto_execute:
        log(
            "Batas aman internal: maks %d like/jam, %d follow/jam, "
            "jeda aksi %d-%d detik, jam istirahat %02d.00-%02d.00."
            % (
                cfg.max_like_per_hour,
                cfg.max_follow_per_hour,
                cfg.action_delay_min,
                cfg.action_delay_max,
                cfg.quiet_start,
                cfg.quiet_end,
            )
        )
        log(
            "PERINGATAN: otomasi like/follow berisiko checkpoint/banned. "
            "Bot berhenti total bila Instagram memberi challenge."
        )
    log("Tekan Ctrl+C untuk berhenti.")

    try:
        while True:
            if not args.dry_run and in_quiet_hours(cfg):
                log(
                    "Jam istirahat malam (%02d.00-%02d.00). "
                    "Bot tidak mengambil tugas; cek lagi tiap 5 menit."
                    % (cfg.quiet_start, cfg.quiet_end)
                )
                sleep_interruptible(300, "jam istirahat")
                continue
            cooldown = run_cycle(client, executor, cfg, args.dry_run)
            if args.once or args.dry_run:
                log("Satu putaran selesai. Bot berhenti (--once/--dry-run).")
                return 0
            wait = max(cfg.poll_interval, cooldown)
            sleep_interruptible(wait, "menunggu putaran berikut")
    except AccountBlocked as exc:
        print()
        log("BOT BERHENTI TOTAL: %s" % exc)
        notify("PR.social bot berhenti", str(exc)[:180])
        return 1
    except KeyboardInterrupt:
        print()
        log("Bot dihentikan oleh user (Ctrl+C). Sampai jumpa!")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())

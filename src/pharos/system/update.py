"""Self-update: looks for a newer release, checks its checksum and hands the installation to a separate unit."""
import json
import os
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from . import in_container

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPO = os.environ.get("PHAROS_UPDATE_REPO") or "project-pharos/Pharos"
DIR = CONFIG_FILE = STATUS_FILE = REQUEST_FILE = ""


def use_directory(path):
    """Where settings, status and the request for the update worker are kept."""
    global DIR, CONFIG_FILE, STATUS_FILE, REQUEST_FILE
    DIR = path
    CONFIG_FILE = os.path.join(path, "config.json")
    STATUS_FILE = os.path.join(path, "status.json")
    REQUEST_FILE = os.path.join(path, "request.json")


use_directory(os.environ.get("PHAROS_UPDATE_DIR") or "/var/lib/pharos/update")
TOKEN_FILE = os.environ.get("PHAROS_GITHUB_TOKEN_FILE") or "/etc/pharos/github-token"
UNIT = "pharos-selfupdate.service"
API = os.environ.get("PHAROS_UPDATE_API") or "https://api.github.com"
UA = "pharos-selfupdate"
DEB_ASSET = "pharos_latest_all.deb"
SUMS_ASSET = "SHA256SUMS"
NIGHTLY_TAG = "nightly"
CHANNELS = ("stable", "nightly", "off")

DEFAULT_CONFIG = {"channel": "stable", "auto": False, "check_interval_h": 6}

_CACHE_TTL = 900.0
_cache = {"t": 0.0, "data": None}
_lock = threading.RLock()


def current_version():
    try:
        with open(os.path.join(ROOT, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        from pharos import __version__
        return __version__


def _base(v):
    v = (v or "").strip().lstrip("vV")
    for sep in ("+", "-", "~"):
        v = v.split(sep, 1)[0]
    return v


def _pre(v):
    import re
    m = re.match(r"[vV]?\d+(?:\.\d+)*[-~.]?(alpha|beta|rc|a|b)[.-]?(\d+)", (v or "").strip())
    return ({"a": 0, "b": 1, "r": 2}[m.group(1)[0]], int(m.group(2))) if m else (3, 0)


def _tuple(v):
    import re
    return tuple(int(re.match(r"\d*", p).group() or 0) for p in _base(v).split("."))


def version_newer(latest, current):
    a, b = _tuple(latest), _tuple(current)
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return (a, _pre(latest)) > (b, _pre(current))


def _short_sha(v):
    import re
    m = re.search(r"\.g([0-9a-f]{7,40})", v or "")
    return m.group(1)[:7] if m else ""


def read_token():
    tok = os.environ.get("PHAROS_GITHUB_TOKEN")
    if tok:
        return tok.strip()
    try:
        with open(TOKEN_FILE) as f:
            return f.readline().strip()
    except OSError:
        return ""


def _http_json(url, timeout=8):
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    tok = read_token()
    if tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(url, headers=headers, method="GET")
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _valid(cfg):
    out = dict(DEFAULT_CONFIG)
    if cfg.get("channel") in CHANNELS:
        out["channel"] = cfg["channel"]
    out["auto"] = bool(cfg.get("auto", out["auto"]))
    try:
        h = int(cfg.get("check_interval_h", out["check_interval_h"]))
        out["check_interval_h"] = min(168, max(1, h))
    except (TypeError, ValueError):
        pass
    return out


def load_config():
    try:
        with open(CONFIG_FILE) as f:
            return _valid(json.load(f))
    except (OSError, ValueError):
        return dict(DEFAULT_CONFIG)


def save_config(patch):
    p = patch or {}
    with _lock:
        cfg = load_config()
        if p.get("channel") in CHANNELS:
            cfg["channel"] = p["channel"]
        if "auto" in p:
            cfg["auto"] = bool(p["auto"])
        if "check_interval_h" in p:
            try:
                cfg["check_interval_h"] = min(168, max(1, int(p["check_interval_h"])))
            except (TypeError, ValueError):
                pass
        cfg = _valid(cfg)
        _write_json(CONFIG_FILE, cfg)
        _cache["t"] = 0.0
    return cfg


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _pick(releases, channel):
    rels = [r for r in releases if not r.get("draft")]
    if channel == "nightly":
        for r in rels:
            if r.get("tag_name") == NIGHTLY_TAG:
                return r
        return None
    best = None
    for r in rels:
        tag = r.get("tag_name") or ""
        if r.get("prerelease") or not tag.startswith("v") or not tag[1:2].isdigit():
            continue
        if best is None or version_newer(tag, best.get("tag_name")):
            best = r
    return best


def _available(rel, channel, cur):
    if channel == "nightly":
        sha = (rel.get("target_commitish") or "")[:7]
        cur_sha = _short_sha(cur)
        if sha and cur_sha:
            return sha != cur_sha
        return True
    return version_newer(rel.get("tag_name"), cur)


def check(force=False, timeout=8):
    cfg = load_config()
    cur = current_version()
    if cfg["channel"] == "off":
        return {"enabled": False, "channel": "off", "current": cur}
    now = time.time()
    with _lock:
        if not force and _cache["data"] is not None and now - _cache["t"] < _CACHE_TTL:
            return _cache["data"]
    try:
        rels = _http_json("%s/repos/%s/releases?per_page=30" % (API, REPO), timeout=timeout)
        if not isinstance(rels, list):
            rels = []
    except urllib.error.HTTPError as e:
        kind = "auth" if e.code in (401, 403) else ("private_or_missing" if e.code == 404 else "http")
        return {"enabled": True, "channel": cfg["channel"], "current": cur,
                "error": kind, "detail": "HTTP %s" % e.code, "repo": REPO,
                "has_token": bool(read_token())}
    except (urllib.error.URLError, OSError, ssl.SSLError, ValueError) as e:
        return {"enabled": True, "channel": cfg["channel"], "current": cur,
                "error": "network", "detail": str(e)[:200], "repo": REPO}

    rel = _pick(rels, cfg["channel"])
    if rel is None:
        data = {"enabled": True, "channel": cfg["channel"], "current": cur,
                "available": False, "latest": None, "detail": "kein passendes Release"}
    else:
        avail = _available(rel, cfg["channel"], cur)
        notes = (rel.get("body") or "").strip()
        data = {"enabled": True, "channel": cfg["channel"], "current": cur,
                "available": bool(avail),
                "latest": _base(rel.get("tag_name")) if cfg["channel"] != "nightly" else "nightly",
                "latest_tag": rel.get("tag_name"), "html_url": rel.get("html_url"),
                "published_at": rel.get("published_at"),
                "notes": notes[:1500], "repo": REPO}
    data["checked_at"] = now
    with _lock:
        _cache["t"] = now
        _cache["data"] = data
    return data


def status():
    try:
        with open(STATUS_FILE) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {"state": "idle"}
    st["current"] = current_version()
    return st


def overview(do_check=True):
    out = {"config": load_config(), "status": status(), "container": in_container()}
    if do_check and load_config()["channel"] != "off":
        out["check"] = check(force=False)
    else:
        out["check"] = {"enabled": load_config()["channel"] != "off",
                        "channel": load_config()["channel"], "current": current_version()}
    return out


def apply(tag=None, timeout=8):
    if in_container():
        return {"ok": False, "error": "container", "detail": "a container is updated by pulling the new image"}
    cfg = load_config()
    if cfg["channel"] == "off":
        return {"ok": False, "error": "channel_off"}
    if not tag:
        c = check(force=True, timeout=timeout)
        if c.get("error"):
            return {"ok": False, "error": c["error"], "detail": c.get("detail")}
        tag = c.get("latest_tag")
    if not tag:
        return {"ok": False, "error": "no_target"}
    st = status()
    if st.get("state") in ("starting", "downloading", "verifying", "installing"):
        return {"ok": False, "error": "already_running", "state": st.get("state")}

    _write_json(REQUEST_FILE, {"repo": REPO, "tag": tag, "deb": DEB_ASSET, "sums": SUMS_ASSET,
                               "token_file": TOKEN_FILE, "requested_at": time.time()})
    _write_json(STATUS_FILE, {"state": "starting", "tag": tag, "ts": time.time()})
    try:
        if _is_root() and not _has_unit():
            env = dict(os.environ)
            env["PYTHONPATH"] = ROOT
            subprocess.Popen([sys.executable, "-m", "pharos.system.update_worker"],
                             cwd=ROOT, env=env, start_new_session=True,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            r = subprocess.run(["systemctl", "start", "--no-block", UNIT],
                               capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                msg = (r.stderr or r.stdout).strip()[:300] or "systemctl failed"
                _write_json(STATUS_FILE, {"state": "failed", "tag": tag, "error": msg, "ts": time.time()})
                return {"ok": False, "error": "start_failed", "detail": msg}
    except (OSError, subprocess.SubprocessError) as e:
        _write_json(STATUS_FILE, {"state": "failed", "tag": tag, "error": str(e)[:300], "ts": time.time()})
        return {"ok": False, "error": "start_failed", "detail": str(e)[:300]}
    return {"ok": True, "started": True, "tag": tag}


def _has_unit():
    return any(os.path.exists(os.path.join(d, UNIT)) for d in ("/lib/systemd/system", "/etc/systemd/system"))


def _is_root():
    try:
        return os.geteuid() == 0
    except AttributeError:
        return False


class UpdateChecker:

    def __init__(self, sleep=time.sleep):
        self._sleep = sleep
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="selfupdate")
            self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def _run(self):
        self._stop.wait(120)
        while not self._stop.is_set():
            cfg = load_config()
            if cfg["channel"] != "off":
                try:
                    c = check(force=True)
                    if cfg["auto"] and not c.get("error") and c.get("available"):
                        apply(c.get("latest_tag"))
                except Exception:
                    pass
            self._stop.wait(max(3600, load_config()["check_interval_h"] * 3600))

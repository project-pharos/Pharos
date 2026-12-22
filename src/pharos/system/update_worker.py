"""Installs a downloaded release.  Runs as its own systemd unit because the package restarts the service."""
import hashlib
import json
import os
import ssl
import subprocess
import time
import urllib.error
import urllib.request

from pharos.system import update as su


def _status(state, **kw):
    kw["state"] = state
    kw["ts"] = time.time()
    su._write_json(su.STATUS_FILE, kw)


def _token(req):
    tok = os.environ.get("PHAROS_GITHUB_TOKEN")
    if tok:
        return tok.strip()
    try:
        with open(req.get("token_file") or su.TOKEN_FILE) as f:
            return f.readline().strip()
    except OSError:
        return ""


def _release(repo, tag, token, timeout=15):
    headers = {"User-Agent": su.UA, "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = "Bearer " + token
    url = "%s/repos/%s/releases/tags/%s" % (su.API, repo, tag)
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _download(asset, token, dest, timeout=120):
    if token:
        url = asset["url"]
        accept = "application/octet-stream"
    else:
        url = asset["browser_download_url"]
        accept = "*/*"
    headers = {"User-Agent": su.UA, "Accept": accept}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r, \
            open(dest, "wb") as out:
        while True:
            chunk = r.read(65536)
            if not chunk:
                break
            out.write(chunk)


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sum_for(sums_path, name):
    with open(sums_path) as f:
        for line in f:
            parts = line.split()
            if len(parts) == 2 and os.path.basename(parts[1].lstrip("*")) == name:
                return parts[0].lower()
    return None


def _install(deb_path):
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    conf = ["--force-confdef", "--force-confold"]
    apt_conf = ["-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"]
    if _have("apt-get"):
        r = subprocess.run(["apt-get", "-y", "--allow-downgrades", *apt_conf, "install", deb_path],
                           capture_output=True, text=True, env=env, timeout=600)
        if r.returncode == 0:
            return True, ""
        out = (r.stderr or r.stdout)
    else:
        out = ""
    r = subprocess.run(["dpkg", "-i", *conf, deb_path], capture_output=True, text=True, env=env, timeout=600)
    if r.returncode != 0 and _have("apt-get"):
        subprocess.run(["apt-get", "-y", "-f", *apt_conf, "install"], capture_output=True, text=True, env=env, timeout=600)
        r = subprocess.run(["dpkg", "-i", *conf, deb_path], capture_output=True, text=True, env=env, timeout=600)
    return r.returncode == 0, (out + "\n" + (r.stderr or r.stdout)).strip()[-500:]


def _have(cmd):
    from shutil import which
    return which(cmd) is not None


def run():
    try:
        with open(su.REQUEST_FILE) as f:
            req = json.load(f)
    except (OSError, ValueError) as e:
        _status("failed", error="keine Anfrage: %s" % e)
        return 1

    tag = req.get("tag")
    repo = req.get("repo") or su.REPO
    token = _token(req)
    dl = os.path.join(su.DIR, "dl")
    os.makedirs(dl, exist_ok=True)
    deb_name, sums_name = req.get("deb") or su.DEB_ASSET, req.get("sums") or su.SUMS_ASSET

    try:
        _status("downloading", tag=tag)
        rel = _release(repo, tag, token)
        assets = {a.get("name"): a for a in rel.get("assets", [])}
        if deb_name not in assets or sums_name not in assets:
            _status("failed", tag=tag, error="Release %s hat %s/%s nicht" % (tag, deb_name, sums_name))
            return 1
        deb_path = os.path.join(dl, deb_name)
        sums_path = os.path.join(dl, sums_name)
        _download(assets[sums_name], token, sums_path)
        _download(assets[deb_name], token, deb_path)

        _status("verifying", tag=tag)
        want = _sum_for(sums_path, deb_name)
        got = _sha256(deb_path)
        if not want or want != got:
            _status("failed", tag=tag, error="Pruefsumme passt nicht (%s)" % deb_name)
            return 1

        _status("installing", tag=tag)
        ok, out = _install(deb_path)
        if not ok:
            _status("failed", tag=tag, error="Installation fehlgeschlagen: %s" % out)
            return 1
    except urllib.error.HTTPError as e:
        _status("failed", tag=tag, error="HTTP %s beim Laden" % e.code)
        return 1
    except (urllib.error.URLError, OSError, ssl.SSLError, ValueError) as e:
        _status("failed", tag=tag, error=str(e)[:300])
        return 1

    try:
        with open(os.path.join(su.ROOT, "VERSION")) as f:
            newv = f.read().strip()
    except OSError:
        newv = ""
    _status("done", tag=tag, installed=newv, finished_at=time.time())
    return 0


if __name__ == "__main__":
    raise SystemExit(run())

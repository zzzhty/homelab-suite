"""Check instance-owned application logins without changing database or vault accounts."""
import base64
import getpass
from http.client import HTTPConnection, HTTPException
import json
import subprocess
import sys
import time
from urllib.parse import urlencode
import warnings

from effective_plan import HIDDEN_BINDS, PORT
from instance_config import PASSWORD_FILES, read_password

LOGINS = ("copyparty", "smb", "libretv", "qbittorrent")
PROBE_ERRORS = (OSError, HTTPException, subprocess.TimeoutExpired, ValueError, RecursionError)


def targets(selected, requested):
    if set(requested) - set(selected):
        raise ValueError("requested service is not selected in private.toml")
    if set(requested) - set(LOGINS):
        raise ValueError("select an application login: " + ", ".join(LOGINS))
    names = tuple(name for name in LOGINS if name in (requested or selected))
    if not names:
        raise ValueError("no supported application logins selected")
    return names


def passwords(instance, names):
    desired = {}
    for name in names:
        filename = PASSWORD_FILES[name]
        try:
            desired[name] = read_password(instance / filename)
        except OSError:
            raise ValueError(f"{name}: cannot open {filename} as a private login file") from None
    return desired


def require_baseline(record, snapshot):
    if record["pending"] is not None:
        raise ValueError("incomplete apply; recover the pending selection before checking credentials")
    for name, settings in snapshot.items():
        if record["successful"].get(name) != settings:
            raise ValueError(f"{name}: credentials require a successful apply with the same ports and storage")


def endpoints(snapshot, images, containers):
    """Only use a published port after matching it to the inspected project container."""
    targets = {}
    for name, settings in snapshot.items():
        row = containers.get(name, {})
        if row.get("running") is not True or row.get("image") != images[name]:
            raise ValueError(f"{name}: expected the running service from this checkout; inspect status and plan")
        mounts = {mount["Destination"] for mount in row["mounts"] or [] if mount["Type"] == "bind"}
        if HIDDEN_BINDS.get(name, {}).keys() - mounts:
            raise ValueError(f"{name}: missing private credential mount")
        ports = settings["ports"]
        if len(ports) != 1 or not ports[0].startswith("127.0.0.1:") or not ports[0].endswith("/tcp"):
            raise ValueError(f"{name}: expected one loopback TCP port")
        host, target = PORT.fullmatch(ports[0]).groups()
        live = row.get("ports")
        expected = {target + "/tcp": [{"HostIp": "127.0.0.1", "HostPort": host}]}
        if not isinstance(live, dict) or {k: v for k, v in live.items() if v is not None} != expected:
            raise ValueError(f"{name}: live port differs from the selected loopback binding")
        targets[name] = (row["id"], int(host))
    return targets


def request(port, method, path, *, headers=None, body=None):
    # Never follow redirects, inherit a proxy or forward a session to another origin.
    conn = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        return response.status, response.getheader("Set-Cookie", ""), response.read(16384)
    finally:
        conn.close()


def session_cookie(header):
    pair = header.split(";", 1)[0]
    if not pair.partition("=")[2] or not pair.isprintable():
        raise ValueError("missing login session")
    return pair


def qb_request(port, action, data, cookie=None):
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Referer": f"http://127.0.0.1:{port}/"}
    if cookie:
        headers["Cookie"] = cookie
    return request(port, "POST", "/api/v2/" + action, headers=headers, body=urlencode(data))


def qb_login(port, password):
    status, cookie, _ = qb_request(port, "auth/login", {"username": "admin", "password": password})
    # qBittorrent also returns 401 for an invalid Host header, including on the public login page.
    if status == 401 and request(port, "GET", "/")[0] == 200:
        return None
    if status != 204:
        raise ValueError("unexpected qBittorrent login response")
    return session_cookie(cookie)


def current_admin(from_stdin):
    if from_stdin:
        if sys.stdin.isatty():
            raise ValueError("redirect the current password or omit --qbittorrent-current-stdin for a hidden prompt")
        password = sys.stdin.readline(4098).rstrip("\r\n")
    else:
        if not sys.stdin.isatty():
            raise ValueError("qBittorrent needs the current admin password; use a terminal or --qbittorrent-current-stdin")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                password = getpass.getpass("Current qBittorrent admin password: ")
        except (getpass.GetPassWarning, EOFError, OSError):
            raise ValueError("cannot read the current admin password privately") from None
    if not password or len(password) > 4096 or "\x00" in password:
        raise ValueError("invalid current admin password input")
    return password


def change_qb_password(port, current, desired):
    try:
        cookie = qb_login(port, current)
    except PROBE_ERRORS:
        raise ValueError("qbittorrent: cannot authorize the current admin session") from None
    if not cookie:
        raise ValueError("qbittorrent: current admin password rejected; no reset attempted")
    try:
        try:
            data = {"json": json.dumps({"web_ui_password": desired})}
            status, _, _ = qb_request(port, "app/setPreferences", data, cookie)
        finally:
            qb_request(port, "auth/logout", {}, cookie)
        if status not in (200, 204) or not web_login("qbittorrent", port, desired):
            raise ValueError("unconfirmed login")
    except PROBE_ERRORS:
        raise ValueError("qbittorrent: change not confirmed; run credentials --check before retrying") from None


def web_login(name, port, password):
    if name == "qbittorrent":
        cookie = qb_login(port, password)
        if not cookie:
            return False
        qb_request(port, "auth/logout", {}, cookie)
        return True
    if name == "copyparty":
        token = base64.b64encode(f"operator:{password}".encode()).decode()
        status, _, _ = request(port, "PROPFIND", "/", headers={"Depth": "0", "Authorization": "Basic " + token})
        if status == 207:
            return True
    elif name == "libretv":
        status, cookie, body = request(port, "POST", "/api/auth", headers={"Content-Type": "application/json"},
                                       body=json.dumps({"password": password}))
        if status == 200:
            login = json.loads(body)
            if not isinstance(login, dict) or login.get("success") is not True:
                raise ValueError("invalid LibreTV login")
            status, _, body = request(port, "GET", "/api/status", headers={"Cookie": session_cookie(cookie)})
            result = json.loads(body)
            if (status == 200 and isinstance(result, dict) and result.get("passwordRequired") is True
                    and result.get("verified") is True):
                return True
            raise ValueError("invalid LibreTV session")
    else:
        raise ValueError("unsupported login")
    if status == 401:
        return False
    raise ValueError("unexpected login response")


def smb_login(container, password, env):
    result = subprocess.run(
        ["docker", "exec", "-i", container, "smbclient", "//127.0.0.1/share",
         "--client-protection=encrypt", "-A", "/dev/stdin", "-c", "pwd"],
        input=f"username = homelab\npassword = {password}\n".encode(),
        env=env, capture_output=True, timeout=15)
    if result.returncode == 0 and b"Current directory is" in result.stdout:
        return True
    if result.returncode and b"NT_STATUS_LOGON_FAILURE" in result.stdout + result.stderr:
        return False
    raise ValueError("could not confirm access to the SMB share")


def wait_for_web(name, port):
    # Wait without a password. Failed login attempts can count toward an IP ban.
    deadline = time.monotonic() + 45
    while True:
        try:
            status, _, _ = request(port, "GET", "/api/status" if name == "libretv" else "/")
            if status in (200, 401):
                return
        except (OSError, HTTPException):
            pass
        if time.monotonic() >= deadline:
            raise ValueError("application did not become ready")
        time.sleep(1)


def check(targets, desired, env, *, after_restart=False):
    mismatches = []
    for name, (container, port) in targets.items():
        try:
            if name == "smb":
                matched = smb_login(container, desired[name], env)
            else:
                if after_restart:
                    wait_for_web(name, port)
                matched = web_login(name, port, desired[name])
        except PROBE_ERRORS:
            raise ValueError(f"{name}: login could not be verified; check service health and access policy") from None
        print(f"{name}: {'matched' if matched else 'mismatch'}", flush=True)
        if not matched:
            mismatches.append(name)
    return mismatches

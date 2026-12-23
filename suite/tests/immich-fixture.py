"""Create and verify one synthetic photo through the pinned Immich API."""

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import secrets
import struct
import sys
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
import zlib

API = "http://127.0.0.1:2283/api"
ALBUM = "Synthetic restore acceptance"
IMAGE = "acceptance.png"
opener = build_opener(ProxyHandler({}))


def request(path, *, method="GET", token=None, payload=None, body=None, headers=None):
    headers = {} if headers is None else dict(headers)
    if token:
        headers["Authorization"] = "Bearer " + token
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    with opener.open(Request(API + path, data=body, headers=headers, method=method), timeout=10) as response:
        return response.read()


def data(path, **kwargs):
    return json.loads(request(path, **kwargs))


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def fixture_image():
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">2I5B", 32, 32, 8, 2, 0, 0, 0))
            + png_chunk(b"IDAT", zlib.compress((b"\0" + b"\xab\x9b\x4f" * 32) * 32))
            + png_chunk(b"IEND", b""))


def upload(token, photo):
    boundary = "fixture-" + secrets.token_hex(12)
    fields = {"fileCreatedAt": "2025-01-02T03:04:05Z",
              "fileModifiedAt": "2025-01-02T03:04:05Z"}
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields.items()
    ]
    parts.extend([
        (f'--{boundary}\r\nContent-Disposition: form-data; name="assetData"; filename="{IMAGE}"\r\n'
         'Content-Type: image/png\r\n\r\n').encode(),
        photo, f"\r\n--{boundary}--\r\n".encode(),
    ])
    return data("/assets", method="POST", token=token, body=b"".join(parts),
                headers={"Content-Type": "multipart/form-data; boundary=" + boundary})["id"]


def login(credentials):
    return data("/auth/login", method="POST", payload=credentials)["accessToken"]


def verify(token, receipt, *, missing=False):
    assert data("/server/ping") == {"res": "pong"}
    album_id = receipt["album"]
    asset_id = receipt["asset"]
    album = data(f"/albums/{album_id}", token=token)
    memberships = data(f"/albums?assetId={asset_id}", token=token)
    asset = data(f"/assets/{receipt['asset']}", token=token)
    assert album["id"] == album_id and album["albumName"] == ALBUM and album["assetCount"] == 1
    assert [entry["id"] for entry in memberships] == [album_id]
    assert asset["id"] == asset_id
    assert asset["originalFileName"] == IMAGE and asset["type"] == "IMAGE"
    assert {k: asset[k] for k in receipt["metadata"]} == receipt["metadata"]
    try:
        body = request(f"/assets/{receipt['asset']}/original", token=token)
    except HTTPError as exc:
        if not missing or exc.code != 404:
            raise
        # Match the missing-file status only; reject transport, auth and generic server errors.
        # The harness restores exactly that file and re-verifies the original afterward.
        print("Negative control: metadata survived; original API returned HTTP 404.")
    else:
        assert not missing, "The original API still returned bytes after removing the original"
        assert hashlib.sha256(body).hexdigest() == receipt["sha256"]
        print("Album membership, asset metadata and original SHA-256 match.")


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        sys.exit("This synthetic fixture only runs on a GitHub-hosted Actions runner.")
    mode, path = sys.argv[1:]
    receipt_path = Path(path)
    if mode == "seed":
        credentials = {"email": "restore-test@example.invalid", "password": secrets.token_hex(20)}
        data("/auth/admin-sign-up", method="POST", payload={**credentials, "name": "Restore test"})
        token = login(credentials)
        photo = fixture_image()
        asset = upload(token, photo)
        album = data("/albums", method="POST", token=token,
                     payload={"albumName": ALBUM, "assetIds": [asset]})["id"]
        metadata = data(f"/assets/{asset}", token=token)
        receipt = {"credentials": credentials, "asset": asset, "album": album,
                   "metadata": {k: metadata[k] for k in ("fileCreatedAt", "ownerId", "checksum")},
                   "sha256": hashlib.sha256(photo).hexdigest()}
        verify(token, receipt)
        receipt_path.write_text(json.dumps(receipt))
    else:
        assert mode in ("verify", "original-path", "missing")
        receipt = json.loads(receipt_path.read_text())
        token = login(receipt["credentials"])
        if mode == "original-path":
            asset = data(f"/assets/{receipt['asset']}", token=token)
            path = PurePosixPath(asset["originalPath"])
            assert (path.parts[:3] in (("/", "data", "upload"), ("/", "data", "library"))
                    and ".." not in path.parts and len(path.parts) > 4
                    and path.suffix.lower() == ".png")
            print(path)
        else:
            verify(token, receipt, missing=mode == "missing")


if __name__ == "__main__":
    main()

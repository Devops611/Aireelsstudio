"""Private local delivery with optional S3 artifact archiving.

The state volume is still shared by gateway, publisher and render workers. S3 is
an immutable archive and authenticated download fallback, not a shared scratch
filesystem. No public ACLs or user-supplied object keys are accepted.
"""
import argparse
import hashlib
import json
import mimetypes
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

import projects

ASSETS = ("video.mp4", "captions.srt", "scene-manifest.json", "project.json")


def driver():
    value = os.getenv("STORAGE_DRIVER", "local")
    if value not in ("local", "s3"):
        raise ValueError("STORAGE_DRIVER must be local or s3")
    return value


def init(db):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute("""CREATE TABLE IF NOT EXISTS asset_archives(
            uid TEXT NOT NULL, project TEXT NOT NULL, name TEXT NOT NULL,
            object_key TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
            status TEXT NOT NULL, updated INTEGER NOT NULL, error TEXT NOT NULL,
            PRIMARY KEY(uid,project,name))""")


def client():
    import boto3
    from botocore.config import Config
    endpoint = os.getenv("S3_ENDPOINT_URL") or None
    if endpoint:
        url = urlsplit(endpoint)
        if url.username or url.password or url.query or url.fragment:
            raise ValueError("Invalid S3 endpoint configuration")
        if url.scheme != "https" and url.hostname not in ("localhost", "127.0.0.1", "minio"):
            raise ValueError("Use HTTPS for remote S3 endpoints")
    return boto3.client("s3", endpoint_url=endpoint,
                        region_name=os.getenv("AWS_REGION", "us-east-1"),
                        config=Config(signature_version="s3v4", connect_timeout=10,
                                      read_timeout=30, retries={"max_attempts": 3},
                                      s3={"addressing_style": "path" if endpoint else "auto"}))


def bucket():
    value = os.getenv("S3_BUCKET", "").strip()
    if not value or "/" in value:
        raise ValueError("Configure S3_BUCKET before using S3 storage")
    return value


def _record(db, uid, pid, name, key, digest, size, status, error=""):
    with db() as c:
        c.execute("""INSERT INTO asset_archives VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(uid,project,name) DO UPDATE SET
            object_key=excluded.object_key,sha256=excluded.sha256,bytes=excluded.bytes,
            status=excluded.status,updated=excluded.updated,error=excluded.error""",
                  (uid, pid, name, key, digest, size, status, int(time.time()), error))


def sync_project(db, root, uid, pid):
    projects.valid_id(uid)
    projects.valid_id(pid)
    init(db)
    if driver() == "local":
        return {"driver": "local", "uploaded": 0}
    if not projects.ready(db, root, uid, pid):
        raise ValueError("Only completed projects can be archived")
    folder = projects.workspace(root, uid) / "projects" / pid
    uploaded = 0
    for name in ASSETS:
        path = folder / name
        if not path.is_file() or path.is_symlink():
            continue
        size = path.stat().st_size
        checksum = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                checksum.update(chunk)
        digest = checksum.hexdigest()
        key = f"reels/{uid}/{pid}/{digest}/{name}"
        with db() as c:
            row = c.execute("SELECT sha256,status FROM asset_archives WHERE uid=? AND project=? AND name=?",
                            (uid, pid, name)).fetchone()
        if row == (digest, "archived"):
            continue
        _record(db, uid, pid, name, key, digest, size, "pending")
        try:
            options = {"ContentType": mimetypes.guess_type(name)[0] or "application/octet-stream",
                       "Metadata": {"sha256": digest}, "ServerSideEncryption": "AES256"}
            api = client()
            api.upload_file(str(path), bucket(), key, ExtraArgs=options)
            check = api.head_object(Bucket=bucket(), Key=key)
            if check.get("ContentLength") != size or check.get("Metadata", {}).get("sha256") != digest:
                raise RuntimeError("S3 archive verification failed")
            _record(db, uid, pid, name, key, digest, size, "archived")
            uploaded += 1
        except Exception:
            _record(db, uid, pid, name, key, digest, size, "failed",
                    "Archive failed. Local output is retained; inspect storage configuration and retry sync.")
            raise
    return {"driver": "s3", "uploaded": uploaded}


def download_url(db, root, uid, pid, name):
    projects.valid_id(uid)
    projects.valid_id(pid)
    if name not in ASSETS or not projects.ready(db, root, uid, pid):
        raise ValueError("Artifact is unavailable")
    if driver() != "s3":
        return None
    with db() as c:
        row = c.execute("SELECT object_key,status FROM asset_archives WHERE uid=? AND project=? AND name=?",
                        (uid, pid, name)).fetchone()
    if not row or row[1] != "archived":
        return None
    return client().generate_presigned_url("get_object", Params={"Bucket": bucket(), "Key": row[0]},
                                          ExpiresIn=60, HttpMethod="GET")


def summary(db, uid=None):
    with db() as c:
        rows = c.execute("SELECT status,count(*),COALESCE(sum(bytes),0) FROM asset_archives" +
                         (" WHERE uid=?" if uid else "") + " GROUP BY status", (uid,) if uid else ()).fetchall()
    return {"driver": driver(), "artifacts": {r[0]: {"count": int(r[1]), "bytes": int(r[2])} for r in rows},
            "shared_state_required": True, "s3_configured": bool(os.getenv("S3_BUCKET"))}


if __name__ == "__main__":
    import database
    parser = argparse.ArgumentParser(description="Retry a completed project's S3 archive; retains local files.")
    parser.add_argument("uid")
    parser.add_argument("project")
    args = parser.parse_args()
    print(json.dumps(sync_project(database.connect, database.state_root(), args.uid, args.project)))

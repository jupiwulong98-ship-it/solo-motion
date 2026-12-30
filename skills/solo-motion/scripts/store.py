"""本地项目。文件按内容保存，数据库只记相对路径，方便整体迁移。"""

import hashlib
import json
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit


def require(ok, message):
    if not ok:
        raise ValueError(message)


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def today():
    return date.today().isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def check_day(value):
    value = value or today()
    require(date.fromisoformat(value).isoformat() == value, "日期格式为 YYYY-MM-DD")
    return value


def grant(until):
    if until:
        require(check_day(until) >= today(), "授权已过期")
    return until


def clean(text):
    text = text.strip()
    require(text and len(text) <= 4000, "文本不能为空或超过 4000 字")
    return text


def source_link(url):
    parts = urlsplit(url.strip())
    require(
        parts.scheme == "https" and parts.hostname and not parts.username and not parts.password,
        "只登记公开 HTTPS 分享链接",
    )
    # 不记录短期签名、查询串或片段。登记后仍需取得可使用的本地视频。
    return parts._replace(query="", fragment="").geturl()


def new_id():
    return uuid.uuid4().hex[:16]


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
 id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, role TEXT, traits TEXT,
 ref TEXT, ref_sha TEXT, expires TEXT, active INTEGER DEFAULT 1, revoked INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS sources(
 id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS motions(
 id INTEGER PRIMARY KEY, label TEXT, source_id INTEGER REFERENCES sources,
 file TEXT, sha TEXT, start REAL, seconds REAL, preview TEXT, expires TEXT,
 revoked INTEGER DEFAULT 0, UNIQUE(sha,start,seconds));
CREATE TABLE IF NOT EXISTS jobs(
 id INTEGER PRIMARY KEY, account INTEGER REFERENCES accounts, day TEXT,
 slot INTEGER, revision INTEGER, parent INTEGER REFERENCES jobs, reason TEXT,
 motion INTEGER REFERENCES motions, mode TEXT, state TEXT, scene TEXT, folder TEXT,
 image_sha TEXT, video_sha TEXT, expires TEXT, revoked INTEGER DEFAULT 0,
 provider TEXT, remote_id TEXT, raw TEXT, raw_sha TEXT, created TEXT,
 UNIQUE(account,day,slot,revision), UNIQUE(provider,remote_id));
CREATE TABLE IF NOT EXISTS quotes(
 id TEXT PRIMARY KEY, spec TEXT, created TEXT, cap INTEGER);
CREATE TABLE IF NOT EXISTS charges(
 job INTEGER PRIMARY KEY REFERENCES jobs, quote TEXT REFERENCES quotes,
 estimate INTEGER, actual INTEGER);
CREATE TABLE IF NOT EXISTS renders(
 job INTEGER REFERENCES jobs, version INTEGER, folder TEXT, hashes TEXT, settings TEXT, verdict TEXT,
 note TEXT, delivery TEXT, PRIMARY KEY(job,version));
CREATE TABLE IF NOT EXISTS events(
 at TEXT, job INTEGER, action TEXT, detail TEXT);
"""


class Project:
    def __init__(self, home, create=False):
        self.root = Path(home).expanduser().resolve()
        skill = Path(__file__).resolve().parents[1]
        require(self.root != skill and skill not in self.root.parents, "项目数据请放在 Skill 目录外")
        file = self.root / "motion.sqlite"
        require(create or file.is_file(), "先在同一数据目录运行 init")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(file, timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        if create:
            self.db.executescript(SCHEMA)
            (self.root / "inbox").mkdir(exist_ok=True)

    @contextmanager
    def write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def run(self, sql, *args):
        return self.db.execute(sql, args)

    def rows(self, sql, *args):
        return [dict(r) for r in self.run(sql, *args)]

    def one(self, sql, *args):
        row = self.run(sql, *args).fetchone()
        require(row is not None, "找不到该编号或对应记录")
        return dict(row)

    def event(self, job, action, detail=""):
        self.run("INSERT INTO events VALUES(?,?,?,?)", now(), job, action, detail)

    def path(self, rel):
        target = (self.root / rel).resolve()
        require(self.root in target.parents, "文件不在项目内")
        return target

    def import_file(self, src, kind):
        src = Path(src).expanduser()
        ext = src.suffix.lower()
        allow = {".jpg", ".jpeg", ".png", ".webp"} if kind == "image" else {".mp4", ".mov", ".avi"}
        require(src.is_file() and ext in allow, f"请选择本地 {kind} 文件")
        sha = digest(src)
        rel = f"assets/{sha}{ext}"
        out = self.path(rel)
        out.parent.mkdir(exist_ok=True)
        if not out.exists():
            tmp = out.with_name(new_id() + ext)
            shutil.copyfile(src, tmp)
            require(digest(tmp) == sha, "复制时文件发生变化")
            tmp.replace(out)
        require(digest(out) == sha, "素材库文件损坏，停止复用")
        return rel, sha

    def job(self, job_id):
        return self.one("SELECT * FROM jobs WHERE id=?", job_id)

    def check(self, job, files=False, raw=False):
        profile = self.one("SELECT * FROM accounts WHERE id=?", job["account"])
        move = self.one("SELECT * FROM motions WHERE id=?", job["motion"])
        for item in (profile, move, job):
            require(not item["revoked"], "该作品关联授权已撤回")
            grant(item["expires"])
        if job["folder"]:
            require(
                not self.rows("SELECT id FROM jobs WHERE folder=? AND revoked=1", job["folder"]),
                "复用的底图授权已撤回",
            )
        if files:
            for name, key in (("image.jpg", "image_sha"), ("motion.mp4", "video_sha")):
                require(
                    job["folder"] and digest(self.path(job["folder"]) / name) == job[key],
                    "底图或动作内容已变化，停止提交，请重新准备并报价",
                )
        if raw:
            require(job["raw"] and digest(self.path(job["raw"])) == job["raw_sha"], "原片缺失或已改变")
        return profile, move

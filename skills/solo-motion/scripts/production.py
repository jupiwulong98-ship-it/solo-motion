"""账号、选段、日计划和交付。模型判断与文案由 Codex 完成。"""

import json
import math
import shutil
from pathlib import Path

import media
from store import check_day, clean, digest, encode, grant, new_id, now, require, source_link, today


def account(p, a):
    require(media.probe(Path(a.image).expanduser())["kind"] == "image", "人物档案需使用静态图片")
    file, sha = p.import_file(a.image, "image")
    with p.write():
        existing = p.rows("SELECT name FROM accounts WHERE ref_sha=?", sha)
        require(not existing, "另一账号已绑定相同人物图，请为新账号创建独立人物")
        key = p.run(
            "INSERT INTO accounts(name,role,traits,ref,ref_sha,expires) VALUES(?,?,?,?,?,?)",
            clean(a.name),
            clean(a.role),
            clean(a.traits),
            file,
            sha,
            grant(a.until),
        ).lastrowid
        p.event(None, "account", str(key))
    return {"account": key, "reference": file}


def source(p, a):
    url = source_link(a.url)
    p.run("INSERT OR IGNORE INTO sources(url,note) VALUES(?,?)", url, a.note)
    return p.one("SELECT * FROM sources WHERE url=?", url)


def motion(p, a):
    require(math.isfinite(a.start) and a.start >= 0 and 2 <= a.seconds <= 30, "选段应为 2～30 秒")
    if a.source:
        p.one("SELECT id FROM sources WHERE id=?", a.source)
    require(media.probe(Path(a.file).expanduser())["kind"] == "video", "需要动作视频")
    file, sha = p.import_file(a.file, "video")
    old = p.rows(
        "SELECT id,preview,revoked,expires FROM motions WHERE sha=? AND start=? AND seconds=?",
        sha,
        a.start,
        a.seconds,
    )
    if old:
        return {**old[0], "reused": True}
    # 先生成无声选段。跨账号只复用这个动作，底图逐条生成。
    folder = "moves/" + new_id()
    base = p.path(folder)
    base.mkdir(parents=True)
    media.prepare_motion(p.path(file), base / "clip.mp4", a.start, a.seconds)
    media.preview(base / "clip.mp4", base / "preview.jpg")
    preview = folder + "/preview.jpg"
    with p.write():
        key = p.run(
            """INSERT INTO motions(label,source_id,file,sha,start,seconds,preview,expires)
                       VALUES(?,?,?,?,?,?,?,?)""",
            clean(a.label),
            a.source,
            file,
            sha,
            a.start,
            a.seconds,
            preview,
            grant(a.until),
        ).lastrowid
        p.event(None, "motion", str(key))
    return {"id": key, "preview": preview, "reused": False}


def list_items(p, a):
    if a.what == "jobs":
        query = """SELECT j.*,a.name,m.label FROM jobs j JOIN accounts a ON j.account=a.id
                   JOIN motions m ON j.motion=m.id WHERE (? IS NULL OR j.account=?)
                   AND (? IS NULL OR day=?) ORDER BY j.id DESC"""
        return p.rows(query, a.account, a.account, a.day, a.day)
    if a.what == "sources":
        return p.rows("SELECT s.*,m.id motion FROM sources s LEFT JOIN motions m ON m.source_id=s.id")
    return p.rows("SELECT * FROM " + a.what)


def show(p, a):
    j = p.job(a.job)
    renders = p.rows("SELECT * FROM renders WHERE job=? ORDER BY version", a.job)
    for r in renders:
        r["settings"] = json.loads(r["settings"])
        r["hashes"] = json.loads(r["hashes"])
    return {
        "job": j,
        "profile": p.one("SELECT * FROM accounts WHERE id=?", j["account"]),
        "motion": p.one("SELECT * FROM motions WHERE id=?", j["motion"]),
        "renders": renders,
        "events": p.rows("SELECT * FROM events WHERE job=? ORDER BY rowid", a.job),
        "charge": p.rows("SELECT * FROM charges WHERE job=?", a.job),
    }


def pick(p, account_id, explicit=None, exclude=None):
    moves = p.rows(
        """SELECT m.id,m.label,m.preview,COUNT(j.id) AS used,MAX(j.id) AS last_use,
                     (SELECT count(*) FROM jobs all_jobs WHERE all_jobs.motion=m.id) AS shared_uses
                     FROM motions m LEFT JOIN jobs j ON j.motion=m.id AND j.account=?
                     WHERE m.revoked=0 AND (m.expires IS NULL OR m.expires>=?)
                     AND (? IS NULL OR m.id=?) AND (? IS NULL OR m.id<>?)
                     GROUP BY m.id ORDER BY used,last_use,shared_uses,m.id LIMIT 1""",
        account_id,
        today(),
        explicit,
        explicit,
        exclude,
        exclude,
    )
    require(moves, "没有符合条件的有效动作，请补充有授权的本地动作片段")
    return moves[0]


def plan(p, a):
    day = check_day(a.day)
    require(1 <= a.count <= 100, "每账号数量范围 1～100")
    ids = []
    with p.write():
        users = p.rows(
            """SELECT id FROM accounts WHERE active=1 AND revoked=0
                          AND (expires IS NULL OR expires>=?) AND (? IS NULL OR id=?) ORDER BY id""",
            today(),
            a.account,
            a.account,
        )
        require(users, "请先创建有效账号，或检查该账号是否暂停、过期")
        for user in users:
            for slot in range(1, a.count + 1):
                old = p.rows(
                    """SELECT * FROM jobs WHERE account=? AND day=? AND slot=?
                                ORDER BY revision DESC LIMIT 1""",
                    user["id"],
                    day,
                    slot,
                )
                if old:
                    ids.append(old[0]["id"])
                    continue
                choice = pick(p, user["id"], a.motion)
                key = p.run(
                    """INSERT INTO jobs(account,day,slot,revision,motion,mode,state,created)
                               VALUES(?,?,?,1,?,?,'planned',?)""",
                    user["id"],
                    day,
                    slot,
                    choice["id"],
                    a.mode,
                    now(),
                ).lastrowid
                p.event(key, "planned")
                ids.append(key)
    return p.rows(
        """SELECT j.id,j.account,a.name,j.day,j.slot,j.revision,j.state,j.mode,
                    m.id AS motion,m.label,m.preview,a.ref FROM jobs j
                    JOIN accounts a ON a.id=j.account JOIN motions m ON m.id=j.motion
                    WHERE j.id IN ("""
        + ",".join("?" for _ in ids)
        + ") ORDER BY j.id",
        *ids,
    )


def redo(p, a):
    with p.write():
        j = p.job(a.job)
        preflight = j["state"] in ("planned", "selecting", "ready")
        require(
            (preflight and a.change in ("motion", "scene"))
            or j["state"] in ("raw", "review", "approved", "rejected", "failed"),
            "待核对或进行中的任务不能重投，未生成作品用 stage 重新准备",
        )
        require(not p.rows("SELECT id FROM jobs WHERE parent=?", a.job), "请从该作品最新一版发起")
        profile = p.one("SELECT * FROM accounts WHERE id=?", j["account"])
        require(not profile["revoked"] and profile["active"], "账号被停用或撤权")
        grant(profile["expires"])
        move = (
            pick(p, j["account"], a.motion, j["motion"])["id"] if a.change == "motion" else j["motion"]
        )
        if a.change != "motion":
            pick(p, j["account"], j["motion"])
        if preflight:
            p.run("UPDATE jobs SET state='superseded' WHERE id=?", a.job)
        require(not a.motion or a.change == "motion", "--motion 配合 --change motion 使用")
        key = p.run(
            """INSERT INTO jobs(account,day,slot,revision,parent,reason,motion,mode,state,created)
                       VALUES(?,?,?,?,?,?,?,?,'planned',?)""",
            j["account"],
            j["day"],
            j["slot"],
            j["revision"] + 1,
            a.job,
            clean(a.reason),
            move,
            j["mode"],
            now(),
        ).lastrowid
        if a.change == "generation":
            p.check(j, files=True)
            p.run(
                """UPDATE jobs SET state='ready',folder=?,image_sha=?,video_sha=?,scene=?,expires=?
                     WHERE id=?""",
                j["folder"],
                j["image_sha"],
                j["video_sha"],
                j["scene"],
                j["expires"],
                key,
            )
        p.event(key, "redo", a.change)
    return p.job(key)


def stage(p, a):
    j = p.job(a.job)
    profile, move = p.check(j)
    require(j["state"] in ("planned", "selecting", "ready"), "该任务已提交，请先核对状态")
    require(digest(p.path(profile["ref"])) == profile["ref_sha"], "人物档案图已被替换")
    rel = f"jobs/{a.job}/{new_id()}"
    dest = p.path(rel)
    dest.mkdir(parents=True)
    media.prepare_image(Path(a.image), dest / "image.jpg")
    # 从只读源片重新取同一时间区间，避免缓存选段被改后误提交。
    require(digest(p.path(move["file"])) == move["sha"], "源动作已被替换")
    media.prepare_motion(p.path(move["file"]), dest / "motion.mp4", move["start"], move["seconds"])
    image, video = digest(dest / "image.jpg"), digest(dest / "motion.mp4")
    state = "selecting" if j["mode"] == "select" else "ready"
    with p.write():
        current = p.job(a.job)
        require(current == j, "作品状态已变化")
        require(
            not p.rows("SELECT id FROM jobs WHERE image_sha=? AND id<>?", image, a.job),
            "该底图已经使用过，请为新作品更换场景底图",
        )
        p.run(
            """UPDATE jobs SET folder=?,scene=?,image_sha=?,video_sha=?,state=?,expires=? WHERE id=?""",
            rel,
            clean(a.scene),
            image,
            video,
            state,
            grant(a.until),
            a.job,
        )
        p.event(a.job, "stage", rel)
    return p.job(a.job)


def choose(p, a):
    with p.write():
        j = p.job(a.job)
        p.check(j, files=True)
        require(
            j["state"] == "selecting" and j["image_sha"].startswith(a.sha) and len(a.sha) >= 12,
            "请确认当前候选底图及其摘要",
        )
        p.run("UPDATE jobs SET state='ready' WHERE id=?", a.job)
        p.event(a.job, "choose", j["image_sha"])
    return p.job(a.job)


def save_raw(p, job_id, file, expected, origin):
    info = media.check_video(Path(file))
    rel, sha = p.import_file(file, "video")
    sample = f"jobs/{job_id}/preview-{new_id()}.jpg"
    p.path(sample).parent.mkdir(parents=True, exist_ok=True)
    media.preview(p.path(rel), p.path(sample))
    with p.write():
        j = p.job(job_id)
        require(j["state"] == expected and not j["raw"], "请核对已有原片")
        p.run(
            """UPDATE jobs SET raw=?,raw_sha=?,state='raw',provider=COALESCE(provider,?) WHERE id=?""",
            rel,
            sha,
            origin,
            job_id,
        )
        p.event(job_id, "raw", sample)
    return {"job": job_id, "raw": rel, "preview": sample, "info": info, "state": "raw"}


def manual(p, a):
    j = p.job(a.job)
    p.check(j, files=True)
    if j["state"] in ("download", "running"):
        require(a.remote and a.remote == j["remote_id"], "需要指定并确认原任务号，禁止另行生成")
    else:
        require(j["state"] == "ready" and not a.remote, "须先准备并选定底图，已完成任务不能重复导入")
    return save_raw(p, a.job, Path(a.file), j["state"], "manual")


def finish(p, a):
    j = p.job(a.job)
    p.check(j, raw=True)
    require(j["state"] in ("raw", "review", "rejected", "approved"), "先取得有效原片")
    previous = p.rows("SELECT * FROM renders WHERE job=? ORDER BY version DESC LIMIT 1", a.job)
    old = json.loads(previous[0]["settings"]) if previous else {}
    options = {"profile": "2k", "effects": "natural", "at": None, **old}
    for key in ("title", "body", "tags", "profile", "effects", "at"):
        if getattr(a, key) is not None:
            options[key] = getattr(a, key)
    fields = [clean(options.get(key, "")) for key in ("title", "body", "tags")]
    fields.append("发布提醒｜请勾选平台的 AI 内容声明。")
    rel = f"jobs/{a.job}/render-{new_id()}"
    dest = p.path(rel)
    dest.mkdir(parents=True)
    video = dest / "video.mp4"
    if previous and all(old[k] == options[k] for k in ("profile", "effects")):
        prior = previous[0]
        shutil.copyfile(p.path(prior["folder"]) / "video.mp4", video)
        require(digest(video) == json.loads(prior["hashes"])["video.mp4"], "上版视频已改变，停止复用")
        meta = media.check_video(video)
    else:
        meta = media.render(p.path(j["raw"]), video, options["profile"], options["effects"])
    media.cover(video, dest / "cover.jpg", options["at"])
    (dest / "copy.txt").write_text("\n\n".join(fields) + "\n", encoding="utf-8")
    hashes = {name: digest(dest / name) for name in ("video.mp4", "cover.jpg", "copy.txt")}
    with p.write():
        p.check(p.job(a.job), raw=True)
        version = p.one("SELECT COALESCE(MAX(version),0)+1 v FROM renders WHERE job=?", a.job)["v"]
        require(version == (previous[0]["version"] + 1 if previous else 1), "已有新版本，请先核对")
        p.run(
            "INSERT INTO renders(job,version,folder,hashes,settings,verdict) VALUES(?,?,?,?,?,'review')",
            a.job,
            version,
            rel,
            encode(hashes),
            encode(options),
        )
        p.run("UPDATE jobs SET state='review' WHERE id=?", a.job)
        p.event(a.job, "render", str(version))
    return {"job": a.job, "version": version, "folder": rel, "media": meta, "state": "review"}


def review(p, a):
    with p.write():
        j = p.job(a.job)
        p.check(j, raw=True)
        clean(a.note)
        r = p.one("SELECT * FROM renders WHERE job=? ORDER BY version DESC LIMIT 1", a.job)
        require(j["state"] == "review" and r["version"] == a.version, "只可审核当前待审版本")
        src = p.path(r["folder"])
        hashes = json.loads(r["hashes"])
        for name, expected in hashes.items():
            require(digest(src / name) == expected, "成片、封面或文案有变化，需要重新导出并审核")
        rel = None
        if a.verdict == "approved":
            rel = f"deliveries/{j['account']}/{j['day']}/{a.job}-R{a.version}"
            final = p.path(rel)
            final.parent.mkdir(parents=True, exist_ok=True)
            tmp = final.with_name(".pending-" + new_id())
            tmp.mkdir()
            for name, expected in hashes.items():
                shutil.copyfile(src / name, tmp / name)
                require(digest(tmp / name) == expected, "交付文件校验未通过")
            manifest = {
                k: j[k]
                for k in (
                    "id",
                    "day",
                    "account",
                    "motion",
                    "provider",
                    "raw_sha",
                    "image_sha",
                    "video_sha",
                )
            }
            manifest.update(version=a.version, reviewed_at=now(), files=hashes, audio=False)
            (tmp / "manifest.json").write_text(encode(manifest) + "\n", encoding="utf-8")
            tmp.rename(final)
        p.run(
            "UPDATE renders SET verdict=?,note=?,delivery=? WHERE job=? AND version=?",
            a.verdict,
            clean(a.note),
            rel,
            a.job,
            a.version,
        )
        p.run("UPDATE jobs SET state=? WHERE id=?", a.verdict, a.job)
        p.event(a.job, a.verdict, str(a.version))
    return {"job": a.job, "state": a.verdict, "delivery": rel}

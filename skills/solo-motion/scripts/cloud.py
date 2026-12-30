"""一次授权只绑定一张报价单。数据库事务和网络操作分离。"""

import json
import re
import time
from decimal import Decimal, InvalidOperation

import providers
from production import save_raw
from store import encode, new_id, now, require


def amount(text, zero=False):
    try:
        value = Decimal(str(text)) * 100
    except InvalidOperation:
        raise ValueError("金额格式不正确") from None
    require(
        value.is_finite() and 0 <= value <= 10**12 and value == int(value) and (zero or value > 0),
        "请输入正确金额，最多两位小数",
    )
    return int(value)


def config(p):
    f = p.path("v9.json")
    if not f.exists():
        return {}
    cfg = json.loads(f.read_text(encoding="utf-8-sig"))
    require(
        isinstance(cfg, dict) and set(cfg) <= {"v9_image", "v9_video", "v9_params"},
        "v9.json 只允许 v9_image、v9_video 和 v9_params，密钥通过环境变量配置",
    )
    providers.validate_config(cfg)
    return cfg


def snapshot(p, j, provider):
    require(j["state"] in ("ready", "reserved"), "需要未提交且已确认底图的作品")
    profile, move = p.check(j, files=True)
    require(profile["active"], "账号已暂停")
    require(not p.rows("SELECT id FROM jobs WHERE parent=?", j["id"]), "仅可提交最新修订")
    if provider == "kling":
        require(move["seconds"] >= 3, "可灵动作片段至少 3 秒")
    return {
        "job": j["id"],
        "account": j["account"],
        "name": profile["name"],
        "scene": j["scene"],
        "motion": move["label"],
        "seconds": move["seconds"],
        "folder": j["folder"],
        "image": j["image_sha"],
        "video": j["video_sha"],
    }


def quote(p, a):
    require(len(set(a.jobs)) == len(a.jobs), "请移除报价中的重复作品")
    prices = [amount(v) for v in a.cost]
    if len(prices) == 1:
        prices *= len(a.jobs)
    require(len(prices) == len(a.jobs), "提供统一单价或按编号给出每条估价")
    cfg = config(p) if a.provider == "v9" else {}
    rows = []
    for key, price in zip(a.jobs, prices):
        job = p.job(key)
        require(job["state"] == "ready", f"作品 {key} 不可报价，请检查选图和任务状态")
        item = snapshot(p, job, a.provider)
        if a.provider == "v9" and any("1080" in str(v) for v in cfg.get("v9_params", {}).values()):
            require(item["seconds"] <= 12, "V9 的 1080P 档需控制在 12 秒内")
        rows.append(dict(item, cost=price))
    token = new_id()
    spec = {
        "provider": a.provider,
        "currency": a.currency,
        "items": rows,
        "settings": cfg,
        "total": sum(prices),
    }
    p.run("INSERT INTO quotes(id,spec,created) VALUES(?,?,?)", token, encode(spec), now())
    return {
        "quote": token,
        "provider": a.provider,
        "currency": a.currency,
        "items": [{**r, "cost": f"{r['cost'] / 100:.2f}"} for r in rows],
        "total": f"{sum(prices) / 100:.2f}",
        "settings": cfg,
        "configuration": providers.doctor(a.provider, cfg),
        "upload": False,
    }


def verify_item(p, spec, item):
    j = p.job(item["job"])
    current = snapshot(p, j, spec["provider"])
    require(dict(current, cost=item["cost"]) == item, "素材或任务有变，报价失效")
    if spec["provider"] == "v9":
        require(config(p) == spec["settings"], "V9 参数已变化，需重新核价")
    return j


def check_batch(p, token, cap):
    stats = p.one(
        """SELECT SUM(COALESCE(c.actual,c.estimate)) cost,
                    SUM(j.state IN ('unknown','submitting')) blocked FROM charges c
                    JOIN jobs j ON c.job=j.id WHERE c.quote=?""",
        token,
    )
    require(not stats["blocked"], "本批有任务仍在提交或回执不明，请先核对")
    require((stats["cost"] or 0) <= cap, "实际开支超出预留，已暂停后续提交")


def submit(p, a):
    cap = amount(a.cap)
    require(a.limit >= 1, "本次提交数量必须大于零")
    with p.write():
        q = p.one("SELECT * FROM quotes WHERE id=?", a.quote)
        spec = json.loads(q["spec"])
        provider, cfg = spec["provider"], spec["settings"]
        require(spec["currency"] == a.currency, "预算单位必须和报价相同")
        require(cap >= spec["total"], "本次授权预算不足，不提交任何任务")
        require(providers.doctor(provider, cfg)["ready"], "本机配置不完整，请先运行 doctor")
        if q["cap"] is None:
            for item in spec["items"]:
                j = verify_item(p, spec, item)
                require(j["state"] == "ready", "已有报价占用此任务，不重复提交")
                p.run(
                    "INSERT INTO charges(job,quote,estimate) VALUES(?,?,?)",
                    j["id"],
                    a.quote,
                    item["cost"],
                )
                p.run("UPDATE jobs SET state='reserved',provider=? WHERE id=?", provider, j["id"])
                p.event(j["id"], "reserved", a.quote)
            p.run("UPDATE quotes SET cap=? WHERE id=?", cap, a.quote)
        else:
            require(cap == q["cap"], "续办时不能更改已确认预算")
    submitted = []
    for item in spec["items"]:
        if len(submitted) >= a.limit:
            break
        key = item["job"]
        if not p.rows(
            """SELECT 1 FROM charges c JOIN jobs j ON c.job=j.id WHERE
                      c.job=? AND c.quote=? AND j.state='reserved'""",
            key,
            a.quote,
        ):
            continue
        check_batch(p, a.quote, cap)
        j = verify_item(p, spec, item)
        folder = p.path(j["folder"])
        prepared = providers.prepare(provider, cfg, folder / "image.jpg", folder / "motion.mp4")
        with p.write():
            # 即使两个进程同时上传成功，也只有一个能够领取付费创建权。
            if p.job(key)["state"] != "reserved":
                continue
            verify_item(p, spec, item)
            check_batch(p, a.quote, cap)
            claimed = p.run(
                """UPDATE jobs SET state='submitting' WHERE id=? AND state='reserved'
                              AND EXISTS(SELECT 1 FROM charges WHERE job=? AND quote=?)""",
                key,
                key,
                a.quote,
            ).rowcount
            if not claimed:
                continue
            p.event(key, "submitting")
        try:
            remote = providers.submit(provider, cfg, prepared)
            with p.write():
                changed = p.run(
                    """UPDATE jobs SET remote_id=?,state='running'
                                WHERE id=? AND state='submitting'""",
                    remote,
                    key,
                ).rowcount
                require(changed, "回执需要人工核对")
                p.event(key, "running")
        except Exception:  # noqa: BLE001  任何异常都不能把已发出的付费请求变回可重试。
            with p.write():
                p.run("UPDATE jobs SET state='unknown' WHERE id=? AND state='submitting'", key)
                p.event(key, "unknown")
            raise RuntimeError(
                f"作品 {key} 创建回执不明，请在平台核对，禁止重投。已有任务用 status 查看"
            ) from None
        submitted.append(key)
    return {"submitted": submitted, "jobs": batch(p, a.quote)}


def batch(p, token):
    spec = json.loads(p.one("SELECT spec FROM quotes WHERE id=?", token)["spec"])
    return p.rows(
        """SELECT j.id,j.state,j.provider,j.remote_id,c.estimate,c.actual,? currency
                     FROM jobs j JOIN charges c ON j.id=c.job WHERE c.quote=? ORDER BY j.id""",
        spec["currency"],
        token,
    )


def cancel(p, a):
    with p.write():
        rows = batch(p, a.quote)
        released = []
        for r in rows:
            if r["state"] == "reserved":
                p.run("DELETE FROM charges WHERE job=?", r["id"])
                p.run("UPDATE jobs SET provider=NULL,state='ready' WHERE id=?", r["id"])
                p.event(r["id"], "cancel-reservation", a.quote)
                released.append(r["id"])
    return {"released": released, "other_jobs": batch(p, a.quote)}


def resolve(p, a):
    with p.write():
        j = p.job(a.job)
        require(j["state"] in ("unknown", "submitting"), "仅处理创建回执不明的作品")
        if a.remote:
            require(re.fullmatch(r"[a-zA-Z0-9_-]{1,150}", a.remote), "请检查远端任务号")
            p.run("UPDATE jobs SET remote_id=?,state='running' WHERE id=?", a.remote, a.job)
        else:
            require(a.not_created, "请先到原平台核对")
            p.run("UPDATE jobs SET state='failed' WHERE id=?", a.job)
            p.run("UPDATE charges SET actual=0 WHERE job=?", a.job)
        p.event(a.job, "manual-reconciliation")
    return p.job(a.job)


def settle(p, a):
    cost = amount(a.cost, zero=True)
    with p.write():
        require(
            p.job(a.job)["state"] not in ("reserved", "submitting", "unknown", "running"),
            "请先核实生成终态",
        )
        row = p.one("SELECT * FROM charges WHERE job=?", a.job)
        spec = json.loads(p.one("SELECT spec FROM quotes WHERE id=?", row["quote"])["spec"])
        require(spec["currency"] == a.currency, "账单单位不符")
        require(row["actual"] in (None, cost), "实际费用已登记，禁止覆盖")
        p.run("UPDATE charges SET actual=? WHERE job=?", cost, a.job)
        p.event(a.job, "settle", str(cost))
    return {"job": a.job, "currency": a.currency, "actual": f"{cost / 100:.2f}"}


def poll(p, a):
    require(0 <= a.wait <= 86400, "等待秒数超出范围")
    end = time.monotonic() + a.wait
    while True:
        j = p.job(a.job)
        if j["raw"]:
            return j
        require(
            j["state"] in ("running", "download") and j["remote_id"],
            "没有可查询的原任务号，创建回执未知时需人工核对",
        )
        out = p.path(f"jobs/{a.job}/remote.mp4")
        out.parent.mkdir(parents=True, exist_ok=True)
        if j["state"] == "download" and out.is_file():
            break
        result = providers.poll(j["provider"], {}, j["remote_id"])
        status = result["status"]
        if status == "succeeded":
            with p.write():
                if p.job(a.job)["state"] not in ("running", "download"):
                    return p.job(a.job)
                p.run("UPDATE jobs SET state='download' WHERE id=?", a.job)
                p.event(a.job, "download", encode(result.get("usage", {})))
            providers.download(result["url"], out)
            break
        if status == "failed" and j["state"] == "running":
            p.run("UPDATE jobs SET state='failed' WHERE id=? AND state='running'", a.job)
            p.event(a.job, "failed")
            return p.job(a.job)
        if status != "pending" or time.monotonic() >= end:
            return {"job": a.job, "state": j["state"], "remote_status": status, "resubmit": False}
        time.sleep(min(15, max(0, end - time.monotonic())))
    try:
        return save_raw(p, a.job, out, "download", j["provider"])
    except Exception:
        # 损坏文件单独保留，下次仍只查旧号。
        if out.is_file() and p.job(a.job)["state"] == "download":
            out.rename(out.with_name("unverified-" + new_id() + ".mp4"))
        raise

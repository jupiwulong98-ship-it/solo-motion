"""单人动作短片 CLI。所有操作返回 UTF-8 JSON。"""

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

import cloud
import media
import production
import providers
from store import Project, encode, require


def starter_guides(p, a):
    from starter import make

    folder = p.path("guides")
    folder.mkdir(exist_ok=True)
    return make(folder)


def availability(p, a):
    with p.write():
        table = {"account": "accounts", "motion": "motions", "job": "jobs"}[a.kind]
        p.one(f"SELECT id FROM {table} WHERE id=?", a.id)
        if a.action == "revoke":
            p.run(f"UPDATE {table} SET revoked=1 WHERE id=?", a.id)
        else:
            require(a.kind == "account", "只有账号支持暂停和恢复")
            p.run("UPDATE accounts SET active=? WHERE id=?", int(a.action == "resume"), a.id)
        p.event(None, a.action, f"{a.kind} {a.id}")
    return {"kind": a.kind, "id": a.id, "action": a.action}


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument(
        "--home", type=Path, default=os.getenv("SOLO_MOTION_HOME") or Path.home() / "SoloMotion"
    )
    cmds = root.add_subparsers(dest="cmd", required=True)

    def cmd(name, help_text, handler=None, job=False):
        parser = cmds.add_parser(name, help=help_text)
        parser.set_defaults(handler=handler)
        if job:
            parser.add_argument("job", type=int)
        return parser

    def positive(parser, flag, hint):
        parser.add_argument("--" + flag, action="store_true", required=True, help=hint)

    def rights(parser):
        positive(parser, "authorized", "已确认素材的相应用途授权")
        parser.add_argument("--until", help="授权最后有效日期 YYYY-MM-DD")

    def currency(parser):
        parser.add_argument("--currency", required=True, choices=("CNY", "RH"), help="元或平台点数")

    cmd("init", "初始化本地目录")
    cmd("doctor", "本地工具及配置检查，不联网")
    cmd("demo", "隔离临时目录的合成离线演练")
    cmd("starters", "制作三段离线动作草图供自录参考", starter_guides)
    cmd("schema", "向 RunningHub 读取 V9 可修改字段")
    c = cmd("account", "建立固定人物档案", production.account)
    for field in ("name", "role", "traits", "image"):
        c.add_argument("--" + field, required=True)
    rights(c)
    c = cmd("source", "登记分享链接，不下载", production.source)
    c.add_argument("url")
    c.add_argument("--note", default="")
    c = cmd("motion", "登记可复用的本地动作选段", production.motion)
    c.add_argument("file")
    c.add_argument("--label", required=True)
    c.add_argument("--start", type=float, default=0)
    c.add_argument("--seconds", type=float, default=10)
    c.add_argument("--source", type=int)
    rights(c)
    c = cmd("manage", "暂停或恢复排产，撤回素材授权", availability)
    c.add_argument("action", choices=["pause", "resume", "revoke"])
    c.add_argument("kind", choices=["account", "motion", "job"])
    c.add_argument("id", type=int)
    c = cmd("list", "查询本地档案及历史", production.list_items)
    c.add_argument("what", choices=["accounts", "motions", "sources", "jobs"])
    c.add_argument("--account", type=int)
    c.add_argument("--day")
    cmd("show", "查看作品、回执及版本记录", production.show, True)
    c = cmd("plan", "安排当天任务，默认每个启用账号一条", production.plan)
    c.add_argument("--day")
    c.add_argument("--account", type=int)
    c.add_argument("--count", type=int, default=1, help="每账号该日目标总数")
    c.add_argument("--motion", type=int)
    c.add_argument("--mode", choices=["auto", "select"], default="auto")
    c = cmd("stage", "准备底图和无声动作副本", production.stage, True)
    c.add_argument("--image", required=True)
    c.add_argument("--scene", required=True)
    rights(c)
    c = cmd("choose", "确认当前候选底图", production.choose, True)
    c.add_argument("--sha", required=True)
    c = cmd("manual", "导入手工或网页生成的原片", production.manual, True)
    c.add_argument("--file", required=True)
    c.add_argument("--remote", help="手工恢复已有云端任务时核对原任务号")
    positive(c, "authorized", "已确认原片使用权和任务归属")
    c = cmd("quote", "按提供的最新价格冻结估算，不联网", cloud.quote)
    c.add_argument("jobs", type=int, nargs="+")
    c.add_argument("--provider", required=True, choices=["wan", "kling", "v9"])
    c.add_argument("--cost", required=True, nargs="+", help="统一每条金额或每条分别给出")
    currency(c)
    c = cmd("submit", "确认授权与上限后上传并创建付费任务", cloud.submit)
    c.add_argument("quote")
    currency(c)
    c.add_argument("--cap", required=True)
    c.add_argument("--limit", type=int, default=1, help="本次最多新提交多少条")
    positive(c, "approve", "用户已同意所选服务上传、计费及本批总上限")
    c = cmd("cancel", "撤销报价中尚未开始创建的预留", cloud.cancel)
    c.add_argument("quote")
    c = cmd("status", "查询报价对应批次的本地账本", lambda p, a: cloud.batch(p, a.quote))
    c.add_argument("quote")
    c = cmd("poll", "查询已有 ID 并下载原片", cloud.poll, True)
    c.add_argument("--wait", type=int, default=0, help="最长轮询等待秒数")
    c = cmd("resolve", "人工核实断线时的创建结果", cloud.resolve, True)
    g = c.add_mutually_exclusive_group(required=True)
    g.add_argument("--remote")
    g.add_argument("--not-created", action="store_true")
    positive(c, "confirmed", "已从原平台核实创建结果及任务归属")
    c = cmd("settle", "按服务账单登记实际费用", cloud.settle, True)
    c.add_argument("--cost", required=True)
    currency(c)
    c = cmd("finish", "导出新版本和发布资料，等待人工验收", production.finish, True)
    for field in ("title", "body", "tags"):
        c.add_argument("--" + field)
    c.add_argument("--at", type=float, help="封面时间点，单位秒")
    c.add_argument("--profile", choices=["1080p", "2k"])
    c.add_argument("--effects", choices=["none", "natural"])
    c = cmd("review", "记录客户对某版成片的结论，通过后打包", production.review, True)
    c.add_argument("--version", type=int, required=True)
    c.add_argument("--verdict", choices=["approved", "rejected"], required=True)
    c.add_argument("--note", required=True)
    c = cmd("redo", "仅按客户明确要求新增一次制作", production.redo, True)
    c.add_argument("--reason", required=True)
    c.add_argument("--change", choices=["scene", "motion", "generation"], required=True)
    c.add_argument("--motion", type=int)
    return root


def execute(argv):
    a = parser().parse_args(argv)
    if a.cmd == "demo":
        from rehearsal import demo

        return demo()
    if a.cmd == "schema":
        return providers.schema({})
    if a.cmd == "doctor":
        f = a.home.expanduser() / "v9.json"
        cfg = json.loads(f.read_text(encoding="utf-8-sig")) if f.is_file() else {}
        require(isinstance(cfg, dict), "v9.json 应为 JSON 对象")
        return {
            "home": str(a.home.expanduser().resolve()),
            "python": sys.version.split()[0],
            "media": media.doctor(),
            "cloud": [providers.doctor(k, cfg) for k in ("wan", "v9", "kling")],
            "initialized": (f.parent / "motion.sqlite").is_file(),
            "network_checked": False,
        }
    project = Project(a.home, create=a.cmd == "init")
    try:
        if a.cmd == "init":
            return {"home": str(project.root), "inbox": str(project.path("inbox"))}
        return a.handler(project, a)
    finally:
        project.db.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        print(encode(execute(sys.argv[1:])))
    except (ValueError, RuntimeError, sqlite3.Error, OSError, TypeError, KeyError) as err:
        message = (
            str(err)
            if isinstance(err, (ValueError, RuntimeError, sqlite3.Error))
            else "请核对文件、权限或参数格式"
        )
        print(encode({"error": message, "type": type(err).__name__}))
        raise SystemExit(1)

"""三条单人动作生成路线。prepare 只上传，submit 只提交一次。"""

import json
import math
import os
import re
import uuid
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from motion_http import ProviderError, download, request, upload

__all__ = [
    "ProviderError",
    "doctor",
    "download",
    "poll",
    "prepare",
    "schema",
    "submit",
    "validate_config",
]

RH = "https://www.runninghub.cn"
APP = "1975951975441412098"
WAN = "wan2.2-animate-move"
RH_KEY = "RUNNINGHUB_API_KEY"
WAN_KEY = "DASHSCOPE_API_KEY"
SPACE = "DASHSCOPE_WORKSPACE_ID"


def _is_field(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[\w.:-]{1,100}:[\w.-]{1,100}", value))


def validate_config(config):
    """在报价输出和持久化之前阻止误填的链接和凭证。空配置允许离线报价。"""
    if not isinstance(config, dict) or set(config) - {"v9_image", "v9_video", "v9_params"}:
        raise ProviderError("V9 只接受素材映射和节点参数")
    encoded = json.dumps(config, ensure_ascii=False)
    forbidden = (
        r"(?i)://|api[_-]?key|secret|access[_-]?token|signature|authorization|bearer |[a-z0-9_-]{32,}"
    )
    if re.search(forbidden, encoded) or any(
        len(_env(name)) >= 8 and _env(name) in encoded for name in (RH_KEY, WAN_KEY)
    ):
        raise ProviderError("V9 配置中包含链接或疑似凭证，请移除后再试")
    if config:
        _mappings(config)


def _mappings(config):
    image = config.get("v9_image")
    video = config.get("v9_video")
    params = config.get("v9_params", {})
    if not _is_field(image) or not _is_field(video) or image == video:
        raise ProviderError("请分别设置 v9_image 和 v9_video，格式为 nodeId:fieldName")
    if not isinstance(params, dict):
        raise ProviderError("v9_params 必须是 JSON 对象")
    for field, value in params.items():
        if not _is_field(field) or field in (image, video):
            raise ProviderError("V9 参数包含无效或重复的映射")
        if (
            not isinstance(value, (str, bool, int, float))
            or len(str(value)) > 256
            or (isinstance(value, float) and not math.isfinite(value))
        ):
            raise ProviderError("V9 参数只接受字符串、布尔值和有限数字")
    return image, video, params


def doctor(provider, config):
    """离线检查。ready 只说明参数齐备，不代表云端权限或余额。"""
    if provider not in ("wan", "v9", "kling"):
        raise ProviderError("不支持的云端渠道")
    key = WAN_KEY if provider == "wan" else RH_KEY
    missing = [] if _env(key) else [key]
    if provider == "wan" and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", _env(SPACE)):
        missing.append(SPACE)
    if provider == "v9":
        try:
            validate_config(config)
            if not config:
                raise ProviderError("请配置 v9_image 和 v9_video")
        except ProviderError as exc:
            missing.append(str(exc))
    return {"provider": provider, "ready": not missing, "missing": missing}


def _env(name):
    value = os.environ.get(name, "").strip()
    return value if value.isascii() and value.isprintable() else ""


def _key(provider):
    if provider not in ("wan", "v9", "kling"):
        raise ProviderError("不支持的云端渠道")
    key = _env(WAN_KEY if provider == "wan" else RH_KEY)
    if not key:
        raise ProviderError("当前终端缺少有效的云端密钥")
    return key


def _require(provider, config):
    info = doctor(provider, config)
    if not info["ready"]:
        raise ProviderError("配置不完整：" + "，".join(info["missing"]))


def _rh_data(reply):
    if str(reply.get("code")) != "0" or not isinstance(reply.get("data"), dict):
        code = str(reply.get("code", ""))
        hint = code if re.fullmatch(r"\d{1,8}", code) else "未知"
        raise ProviderError(f"RunningHub 未返回可用数据，业务码 {hint}，请核对权限和参数")
    return reply["data"]


def _v9_nodes():
    key = _key("v9")
    # 此接口官方要求使用查询参数，不将原始请求/原始 curl 样例输出或写盘。
    query = urlencode({"webappId": APP, "apiKey": key})
    data = _rh_data(request("GET", RH + "/api/webapp/apiCallDemo?" + query, key))
    nodes = data.get("nodeInfoList")
    if not nodes and isinstance(data.get("curl"), str):
        # 部分版本只提供调用示例，作为 JSON 读取，绝不执行返回的命令。
        demo = data["curl"]
        match = re.search(r'"nodeInfoList"\s*:\s*\[', demo)
        if match:
            try:
                nodes, _ = json.JSONDecoder().raw_decode(demo, match.end() - 1)
            except (ValueError, RecursionError):
                pass
    if isinstance(nodes, str):
        try:
            nodes = json.loads(nodes)
        except (ValueError, RecursionError):
            nodes = None
    if not isinstance(nodes, list) or not nodes:
        raise ProviderError("没有读取到 V9 可修改节点，请检查应用权限或改用网页试片")
    result = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise ProviderError("V9 节点格式未知")
        field = f"{node.get('nodeId', '')}:{node.get('fieldName', '')}"
        if not _is_field(field) or field in result or key in field:
            raise ProviderError("V9 节点映射存在异常或重名")
        result[field] = node
    return result


def _safe_label(value, key):
    label = "" if value is None else str(value)
    if key in label or re.search(r"(?i)https?:|www\.|secret|token|api.?key|signature|[?&=]", label):
        return ""
    return " ".join(label.split())[:100]


def schema(config):
    fields = []
    key = _key("v9")
    for field, node in _v9_nodes().items():
        meta = {
            "field": field,
            "type": _safe_label(node.get("fieldType"), key),
            "description": _safe_label(node.get("description"), key),
        }
        options = node.get("fieldData")
        if isinstance(options, str):
            try:
                options = json.loads(options)
            except (ValueError, RecursionError):
                options = None
        if isinstance(options, list):
            meta["options"] = [
                {"index": _safe_label(opt["index"], key), "name": _safe_label(opt.get("name", ""), key)}
                for opt in options[:60]
                if isinstance(opt, dict) and "index" in opt
            ]
        fields.append(meta)
    return {"app_id": APP, "fields": fields}


def _v9_values(config):
    image, video, params = _mappings(config)
    nodes = _v9_nodes()
    if not {image, video, *params}.issubset(nodes):
        raise ProviderError("V9 字段已变动，请重新读取 schema 并确认映射")
    for name, field in (("IMAGE", image), ("VIDEO", video)):
        actual = str(nodes[field].get("fieldType", "")).upper()
        if actual in ("IMAGE", "VIDEO", "AUDIO") and actual != name:
            raise ProviderError("V9 文件节点类型与映射不符")
    values = {}
    for field, node in nodes.items():
        if field in (image, video):
            continue
        if str(node.get("fieldType", "")).upper() in ("IMAGE", "VIDEO", "AUDIO", "FILE"):
            raise ProviderError("V9 出现其他文件输入，请重新核对应用")
        if field in params:
            values[field] = params[field]
    return values


def _file_name(path):
    return uuid.uuid4().hex + path.suffix.lower()


def _rh_upload(provider, path):
    data = _rh_data(
        upload(RH + "/openapi/v2/media/upload/binary", path, _file_name(path), key=_key(provider))
    )
    field = "fileName" if provider == "v9" else "download_url"
    result = data.get(field)
    if not isinstance(result, str) or not result:
        raise ProviderError("RunningHub 上传结果缺少文件字段")
    if provider == "kling" and not result.startswith("https://"):
        raise ProviderError("RunningHub 上传返回的临时链接不可用")
    return result


def _wan_upload(path):
    body = request(
        "GET",
        "https://dashscope.aliyuncs.com/api/v1/uploads?action=getPolicy&model=" + WAN,
        _key("wan"),
    )
    p = body.get("data")
    required = (
        "upload_host",
        "upload_dir",
        "oss_access_key_id",
        "signature",
        "policy",
        "x_oss_object_acl",
        "x_oss_forbid_overwrite",
    )
    if not isinstance(p, dict) or not all(p.get(k) for k in required):
        raise ProviderError("百炼未返回完整临时上传凭证，请检查北京地域及模型权限")
    name = _file_name(path)
    object_key = p["upload_dir"].rstrip("/") + "/" + name
    fields = {
        "OSSAccessKeyId": p["oss_access_key_id"],
        "Signature": p["signature"],
        "policy": p["policy"],
        "x-oss-object-acl": p["x_oss_object_acl"],
        "x-oss-forbid-overwrite": p["x_oss_forbid_overwrite"],
        "key": object_key,
        "success_action_status": "200",
    }
    upload(p["upload_host"], path, name, fields=fields)
    return "oss://" + object_key


def prepare(provider, config, image: Path, video: Path):
    """只在素材、授权和报价均确认后调用。临时上传结果不得持久化。"""
    _require(provider, config)
    if image.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp") or video.suffix.lower() != ".mp4":
        raise ProviderError("请使用 JPG、PNG 或 WEBP 底图与 MP4 静音动作片段")
    for path, mb in ((image, 5 if provider == "wan" else 20), (video, 200)):
        if not path.is_file() or not 0 < path.stat().st_size <= mb * 1024 * 1024:
            raise ProviderError(f"上传文件不存在、为空或超过 {mb} MiB")
    if provider == "wan":
        return {
            "model": WAN,
            "input": {
                "image_url": _wan_upload(image),
                "video_url": _wan_upload(video),
                "watermark": True,
            },
            "parameters": {"mode": "wan-pro", "check_image": True},
        }
    if provider == "kling":
        return {
            "imageUrl": _rh_upload(provider, image),
            "videoUrl": _rh_upload(provider, video),
            "characterOrientation": "video",
            "keepOriginalSound": False,
        }
    params = _v9_values(config)
    params[config["v9_image"]] = _rh_upload(provider, image)
    params[config["v9_video"]] = _rh_upload(provider, video)
    nodes = []
    for field, value in params.items():
        node_id, name = field.rsplit(":", 1)
        nodes.append({"nodeId": node_id, "fieldName": name, "fieldValue": value})
    return {"webappId": APP, "nodeInfoList": nodes}


def _wan_host():
    _require("wan", {})
    return "https://" + _env(SPACE) + ".cn-beijing.maas.aliyuncs.com/api/v1"


def _task(value):
    if (
        not isinstance(value, (int, str))
        or isinstance(value, bool)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,150}", str(value))
    ):
        raise ProviderError("未收到有效的任务编号，请人工核对，不要再次提交")
    return str(value)


def submit(provider, config, prepared):
    """发一次创建请求。出错也不能自动重投。"""
    key = _key(provider)
    if provider == "v9":
        resp = request("POST", RH + "/task/openapi/ai-app/run", key, {**prepared, "apiKey": key})
        task = _rh_data(resp).get("taskId")
    elif provider == "kling":
        resp = request("POST", RH + "/openapi/v2/kling-v3.0-pro/motion-control", key, prepared)
        task = resp.get("taskId")
    else:
        resp = request(
            "POST",
            _wan_host() + "/services/aigc/image2video/video-synthesis",
            key,
            prepared,
            {"X-DashScope-Async": "enable", "X-DashScope-OssResourceResolve": "enable"},
        )
        out = resp.get("output")
        task = out.get("task_id") if isinstance(out, dict) else None
    if isinstance(task, str) and key in task:
        raise ProviderError("任务编号异常，请人工核对")
    return _task(task)


def _success(url, usage):
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        return {"status": "unknown"}
    safe = {}
    if isinstance(usage, dict):
        for name in (
            "video_duration",
            "video_ratio",
            "consumeCoins",
            "consumeMoney",
            "thirdPartyConsumeMoney",
            "taskCostTime",
            "rmbCost",
            "coinCost",
            "chargedPoint",
        ):
            value = usage.get(name)
            if re.fullmatch(r"(?:[0-9.]{1,24}|standard|pro)", str(value)):
                safe[name] = value
    return {"status": "succeeded", "url": url, "usage": safe}


def _rh_result(rows, url_key, type_key, usage):
    candidates = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get(url_key), str):
            continue
        tag = str(row.get(type_key, "")).lower()
        try:
            mp4 = urlsplit(row[url_key]).path.lower().endswith(".mp4")
        except ValueError:
            continue
        if tag in ("video", "mp4", "video/mp4") or mp4:
            candidates.append(row)
    if len(candidates) != 1:
        return {"status": "unknown"}
    return _success(candidates[0][url_key], usage or candidates[0])


def poll(provider, config, remote_id):
    """只查询一次指定 ID。成功时 url 仅供调用方立即下载，切勿记录或回显。"""
    task = _task(remote_id)
    key = _key(provider)
    if provider == "v9":
        resp = request("POST", RH + "/task/openapi/outputs", key, {"apiKey": key, "taskId": task})
        code = str(resp.get("code"))
        if code == "0":
            return _rh_result(resp.get("data"), "fileUrl", "fileType", None)
        status = {"804": "pending", "813": "pending", "805": "failed"}.get(code, "unknown")
        return {"status": status}
    if provider == "wan":
        resp = request("GET", _wan_host() + "/tasks/" + task, key)
        out = resp.get("output") or {}
        if not isinstance(out, dict) or str(out.get("task_id")) != task:
            return {"status": "unknown"}
        status = out.get("task_status")
        if status == "SUCCEEDED":
            results = out.get("results")
            url = results.get("video_url") if isinstance(results, dict) else None
            return _success(url, resp.get("usage"))
    else:
        resp = request("POST", RH + "/openapi/v2/query", key, {"taskId": task})
        if str(resp.get("taskId")) != task:
            return {"status": "unknown"}
        status = resp.get("status")
        if status == "SUCCESS":
            return _rh_result(resp.get("results"), "url", "outputType", resp.get("usage"))
    if status in ("PENDING", "RUNNING", "QUEUED", "WAITING", "CREATE"):
        return {"status": "pending"}
    if status in ("FAILED", "CANCELED", "CANCELLED"):
        return {"status": "failed"}
    return {"status": "unknown"}

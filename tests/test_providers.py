"""截断 HTTPS 连接，仅用模拟回执验证请求格式与失败边界。"""

import io
import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "solo-motion" / "scripts"))
import motion_http as http
import providers as api


class Reply(io.BytesIO):
    def __init__(self, obj, status=200, **headers):
        super().__init__(obj if isinstance(obj, bytes) else json.dumps(obj).encode())
        self.status = status
        self.headers = headers

    def getheader(self, name, default=None):
        return self.headers.get(name, default)


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enter_dir())
        self.image = self.root / "临时人物.jpg"
        self.video = self.root / "动作片段.mp4"
        self.image.write_bytes(b"sample-photo")
        self.video.write_bytes(b"sample-video")
        self.requests = []
        self.replies = []
        self.config = {"v9_image": "1:image", "v9_video": "2:video", "v9_params": {"3:fps": 30}}
        self.env = {
            "RUNNINGHUB_API_KEY": "dummy-rh-secret",
            "DASHSCOPE_API_KEY": "dummy-wan-secret",
            "DASHSCOPE_WORKSPACE_ID": "fake-workspace",
        }
        for item in (
            patch.dict(os.environ, self.env, clear=True),
            patch.object(http, "_connection", side_effect=self.connect),
        ):
            item.start()
            self.addCleanup(item.stop)

    def enter_dir(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return tmp.name

    def connect(self, host):
        class Connection:
            def request(_, method, target, body, headers):
                data = body if body is None or isinstance(body, bytes) else b"".join(body)
                if headers.get("Content-Length"):
                    self.assertEqual(int(headers["Content-Length"]), len(data))
                self.requests.append((host, method, target, headers, data))

            def getresponse(_):
                result = self.replies.pop(0)
                if isinstance(result, Exception):
                    raise result
                return result if isinstance(result, Reply) else Reply(result)

            def close(_):
                pass

        return Connection()

    def test_doctor_local_only(self):
        self.assertTrue(api.doctor("v9", self.config)["ready"])
        self.assertFalse(api.doctor("v9", {})["ready"])
        os.environ["DASHSCOPE_WORKSPACE_ID"] = "invalid/url"
        self.assertFalse(api.doctor("wan", {})["ready"])
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(api.doctor("kling", {})["ready"])
        self.assertFalse(self.requests)

    def test_config_keeps_secrets_out(self):
        self.assertIsNone(api.validate_config({}))
        self.assertIsNone(api.validate_config(self.config))
        for value in (
            "https://example.org/key",
            self.env["RUNNINGHUB_API_KEY"],
            self.env["DASHSCOPE_API_KEY"],
            "a" * 32,
        ):
            with self.assertRaises(api.ProviderError):
                api.validate_config({**self.config, "v9_params": {"3:fps": value}})

    def test_wan(self):
        policy = {
            "data": {
                "upload_host": "https://example.aliyuncs.com",
                "upload_dir": "in",
                "oss_access_key_id": "mock",
                "policy": "opaque",
                "signature": "sig",
                "x_oss_object_acl": "private",
                "x_oss_forbid_overwrite": "true",
            }
        }
        self.replies.extend(
            [
                policy,
                Reply(b""),
                policy,
                Reply(b""),
                {"output": {"task_id": "wan-123"}},
                {"output": {"task_id": "wan-123", "task_status": "PENDING"}},
                {
                    "output": {
                        "task_id": "wan-123",
                        "task_status": "SUCCEEDED",
                        "results": {"video_url": "https://example.org/x.mp4"},
                    },
                    "usage": {"video_duration": 10.0, "video_ratio": "pro", "ignored": "x"},
                },
            ]
        )
        payload = api.prepare("wan", {}, self.image, self.video)
        self.assertEqual(len(self.requests), 4)
        for req in self.requests[1::2]:
            self.assertNotIn("Authorization", req[3])
            self.assertNotIn(b"dummy-wan-secret", req[4])
            self.assertIn(b'filename="', req[4])
        self.assertTrue(payload["input"]["video_url"].startswith("oss://in/"))
        self.assertTrue(payload["input"]["watermark"])
        self.assertEqual(payload["parameters"]["mode"], "wan-pro")
        task = api.submit("wan", {}, payload)
        self.assertEqual(self.requests[-1][3]["X-DashScope-OssResourceResolve"], "enable")
        self.assertIn("fake-workspace.cn-beijing.maas.aliyuncs.com", self.requests[-1][0])
        self.assertEqual(api.poll("wan", {}, task)["status"], "pending")
        res = api.poll("wan", {}, task)
        self.assertEqual(res["usage"], {"video_duration": 10.0, "video_ratio": "pro"})
        self.assertTrue(self.requests[-1][2].endswith("/tasks/wan-123"))

    def test_v9(self):
        nodes = [
            {"nodeId": 1, "fieldName": "image", "fieldType": "IMAGE"},
            {"nodeId": "2", "fieldName": "video", "fieldType": "VIDEO"},
            {
                "nodeId": "3",
                "fieldName": "fps",
                "fieldType": "INT",
                "fieldValue": 24,
                "description": "dummy-rh-secret",
            },
        ]
        demo = "curl --data-raw '" + json.dumps({"nodeInfoList": nodes}) + "'"
        self.replies.extend(
            [
                {"code": 0, "data": {"curl": demo}},
                {"code": 0, "data": {"nodeInfoList": nodes}},
                {"code": 0, "data": {"fileName": "in/ref.jpg"}},
                {"code": 0, "data": {"fileName": "in/clip.mp4"}},
                {"code": 0, "data": {"taskId": "v9-1"}},
                {"code": 813},
                {"code": 804},
                {
                    "code": 0,
                    "data": [
                        {"fileType": "png", "fileUrl": "https://example.org/x.png"},
                        {"fileType": "mp4", "fileUrl": "https://example.org/x.mp4"},
                    ],
                },
            ]
        )
        schema = api.schema({})
        self.assertNotIn("dummy-rh-secret", str(schema))
        self.assertEqual([f["field"] for f in schema["fields"]], ["1:image", "2:video", "3:fps"])
        payload = api.prepare("v9", self.config, self.image, self.video)
        self.assertEqual(
            {f["fieldName"]: f["fieldValue"] for f in payload["nodeInfoList"]},
            {"fps": 30, "image": "in/ref.jpg", "video": "in/clip.mp4"},
        )
        self.assertNotIn("dummy-rh-secret", str(payload))
        task = api.submit("v9", self.config, payload)
        self.assertEqual(task, "v9-1")
        for state in ("pending", "pending", "succeeded"):
            res = api.poll("v9", self.config, task)
            self.assertEqual(res["status"], state)
        self.assertTrue(res["url"].endswith("x.mp4"))

    def test_kling(self):
        self.replies.extend(
            [
                {"code": 0, "data": {"download_url": "https://example.org/x.jpg"}},
                {"code": 0, "data": {"download_url": "https://example.org/x.mp4"}},
                {"taskId": "k1", "status": "RUNNING"},
                {
                    "taskId": "k1",
                    "status": "SUCCESS",
                    "results": [{"outputType": "mp4", "url": "https://example.org/output.mp4"}],
                },
            ]
        )
        payload = api.prepare("kling", {}, self.image, self.video)
        self.assertIs(payload["keepOriginalSound"], False)
        self.assertEqual(payload["characterOrientation"], "video")
        task = api.submit("kling", {}, payload)
        self.assertTrue(self.requests[-1][2].endswith("/kling-v3.0-pro/motion-control"))
        self.assertEqual(api.poll("kling", {}, task)["url"], "https://example.org/output.mp4")

    def test_invalid_map_never_uploads(self):
        self.replies.append(
            {"code": 0, "data": {"nodeInfoList": [{"nodeId": "2", "fieldName": "wrong"}]}}
        )
        with self.assertRaises(api.ProviderError):
            api.prepare("v9", self.config, self.image, self.video)
        self.assertEqual([r[1] for r in self.requests], ["GET"])

    def test_untrusted_oss_target(self):
        self.replies.append(
            {
                "data": {
                    "upload_host": "https://example.org",
                    "upload_dir": "in",
                    "oss_access_key_id": "mock",
                    "policy": "opaque",
                    "signature": "sig",
                    "x_oss_object_acl": "private",
                    "x_oss_forbid_overwrite": "true",
                }
            }
        )
        with self.assertRaises(api.ProviderError):
            api.prepare("wan", {}, self.image, self.video)
        self.assertEqual(len(self.requests), 1)

    def test_timeout_and_redaction(self):
        self.replies.extend([TimeoutError("dummy-rh-secret"), Reply(b"dummy-rh-secret", 403)])
        with self.assertRaises(api.ProviderError) as exc:
            api.submit("kling", {}, {})
        self.assertNotIn("dummy-rh-secret", str(exc.exception))
        self.assertEqual(len(self.requests), 1)
        with self.assertRaises(api.ProviderError) as exc:
            api.schema({})
        self.assertNotIn("dummy-rh-secret", str(exc.exception))

    def test_download(self):
        dest = self.root / "raw.mp4"
        blob = b"\0\0\0\x20ftypisom" + b"0" * 1024
        for reply in (Reply(blob, 302), Reply(b"error"), Reply(blob, **{"Content-Length": "2000"})):
            self.replies.append(reply)
            with self.assertRaises(api.ProviderError):
                api.download("https://example.org/r?sig=x", dest)
            self.assertFalse(dest.exists())
            self.assertFalse(list(self.root.glob("*.part")))
        self.replies.append(Reply(blob))
        api.download("https://example.org/r?sig=x", dest)
        with self.assertRaises(api.ProviderError):
            api.download("https://example.org/r?sig=y", dest)
        self.assertEqual(dest.read_bytes(), blob)
        self.assertEqual(self.requests[-1][3], {})

    def test_wrong_id_or_unexpected_receipt(self):
        self.replies.extend([{"taskId": "else", "status": "SUCCESS"}, {"code": 805}, {"code": 1234}])
        self.assertEqual(api.poll("kling", {}, "k1")["status"], "unknown")
        self.assertEqual(api.poll("v9", {}, "r1")["status"], "failed")
        self.assertEqual(api.poll("v9", {}, "r1")["status"], "unknown")


class NetworkSafety(unittest.TestCase):
    def test_pinned_https_address(self):
        resolved = [(None, ("93.184.216.34", 443))]
        with (
            patch.object(socket, "getaddrinfo", return_value=resolved),
            patch.object(socket, "create_connection") as connect,
        ):
            conn = http._connection("example.org")
            self.assertEqual(conn.host, "example.org")
            conn._create_connection(("example.org", 443), 90, None)
            connect.assert_called_once_with(("93.184.216.34", 443), 90, None)
            conn._create_connection(("example.org", 443), timeout=90, source_address=None)
            connect.assert_called_with(("93.184.216.34", 443), timeout=90, source_address=None)
            conn.close()

    def test_local_destination(self):
        for addr in ("127.0.0.1", "::1", "192.168.0.2", "169.254.169.254", "::ffff:127.0.0.1"):
            with (
                patch.object(socket, "getaddrinfo", return_value=[(None, (addr, 443))]),
                self.assertRaises(api.ProviderError),
            ):
                http._connection("example.org")


if __name__ == "__main__":
    unittest.main()

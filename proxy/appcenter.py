"""custom: 通过飞牛应用中心本机接口升级 fnmedia-ext（应用中心显示的版本随之更新）。

走应用中心 root-only Unix Socket（/var/run/com.trim.app.center.sock）：
download/task 暂存安装包 → download/status 等待并核对应用名/版本 →
update/info 读取安装卷与签名校验结果 → update/task 提交升级 → common/status 轮询。

fnOS 1.2.1202 起 update/info 返回 packageVerification
{status: verified|unsigned|invalid|unavailable, fingerprint}。不是 verified 时必须把
fingerprint 作为 systemParameters.signatureConfirmation 一起提交（等同网页端「继续安装」），
否则应用中心丢弃任务并返回 10900。凭据会过期：每次提交前都重新读取，10900 时刷新重试。

调用前安装包已通过 Release 的 SHA-256 校验；这里再核对应用中心识别出的应用名与版本。
接口不可用（旧系统、socket 不存在、10030）时抛 Unavailable，由调用方回退到热替换。
"""
from __future__ import annotations

import http.client
import json
import re
import socket
import time
from pathlib import Path

SOCKET = "/var/run/com.trim.app.center.sock"
APPID = "fnmedia-ext"
ROUTES = {"/rpc/v1/update/info", "/rpc/v1/download/task", "/rpc/v1/download/status",
          "/rpc/v1/update/task", "/rpc/v1/common/status"}
VERIFICATION_EXPIRED = 10900
NOT_SUPPORTED = 10030
VERIFICATION_TEXT = {"unsigned": "未签名", "invalid": "签名未通过平台校验",
                     "unavailable": "暂时无法校验签名"}


class AppCenterError(RuntimeError):
    """应用中心明确返回的错误码（任务未执行或已失败，可以重新发起）。"""

    def __init__(self, code: int, message: str = ""):
        if not message and code == VERIFICATION_EXPIRED:
            message = "安装包校验已过期，飞牛要求重新确认；请稍后重试，或在应用中心手动安装一次"
        self.code = code
        super().__init__(f"飞牛应用中心错误 {code}" + (f"：{message}" if message else ""))


class Unavailable(RuntimeError):
    """本机没有可用的应用中心升级接口：调用方应回退到热替换。"""


def manifest_version(release_version: str) -> str:
    """Release 版本 → 安装包 manifest 版本（与 custom/build_local_fpk.py 同一编码）。

    1.4.1-custom.63 → 1.4.1063；无 custom 修订号时原样取三段数字。"""
    m = re.match(r"v?(\d+)\.(\d+)\.(\d+)(?:-custom\.(\d+))?", str(release_version or ""))
    if not m:
        raise ValueError(f"无法解析版本号：{release_version}")
    major, minor, patch = (int(x) for x in m.groups()[:3])
    rev = m.group(4)
    if rev is None:
        return f"{major}.{minor}.{patch}"
    return f"{major}.{minor}.{patch * 1000 + int(rev)}"


class _Conn(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(15)
        self.sock.connect(SOCKET)


def _call(route: str, payload: dict):
    if route not in ROUTES:
        raise RuntimeError("不支持的应用中心操作")
    conn = _Conn("localhost", timeout=15)
    try:
        conn.request("POST", route, body=json.dumps(payload).encode(),
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read(4 * 1024 * 1024 + 1)
        if resp.status != 200 or len(raw) > 4 * 1024 * 1024:
            raise RuntimeError("飞牛应用中心响应异常")
        result = json.loads(raw)
        if type(result.get("code")) is not int:
            raise RuntimeError("飞牛应用中心未返回状态码")
        if result["code"] != 0:
            raise AppCenterError(result["code"], str(result.get("msg") or "")[:400])
        return result.get("data")
    finally:
        conn.close()


class AppCenter:
    def __init__(self, call=None, sleep=time.sleep, clock=time.monotonic):
        self.call = call or _call
        self.sleep = sleep
        self.clock = clock

    def available(self) -> None:
        if call_is_default(self.call) and not Path(SOCKET).exists():
            raise Unavailable("本机没有飞牛应用中心升级接口")
        try:
            self.call("/rpc/v1/update/info", {})
        except AppCenterError as exc:
            if exc.code == NOT_SUPPORTED:  # 空参数被拒 = 接口存在
                return
            raise Unavailable(f"应用中心升级接口不可用（{exc.code}）") from exc
        except Exception as exc:  # noqa: BLE001
            raise Unavailable(f"连接飞牛应用中心失败：{exc}") from exc
        raise Unavailable("当前飞牛未提供可确认的本机升级接口")

    def prepare(self, payload: dict, on_progress=None) -> dict:
        """每次提交前重新读取安装卷与签名校验结果（凭据会过期，不缓存）。"""
        details = self.call("/rpc/v1/update/info", payload) or {}
        wizard = details.get("wizardInfo") or {}
        volume = wizard.get("installedVolumeID")
        if type(volume) is not int or volume <= 0:
            raise Unavailable("无法确认原安装卷")
        if wizard.get("hasWizard"):
            raise Unavailable("此版本需要填写升级向导")
        system = {"agreedToProtocol": True, "installVolumeID": volume,
                  "dataVolumeId": volume, "immediateStart": True}
        pv = details.get("packageVerification")
        if isinstance(pv, dict):
            status = str(pv.get("status") or "")
            fp = pv.get("fingerprint")
            if status and status != "verified":
                if not isinstance(fp, str) or not fp:
                    raise AppCenterError(-1, "飞牛未返回安装包确认信息（"
                                         + VERIFICATION_TEXT.get(status, status)
                                         + "），请在应用中心手动安装")
                system["signatureConfirmation"] = fp
                if on_progress:
                    on_progress("安装包" + VERIFICATION_TEXT.get(status, status)
                                + "，已按飞牛要求确认")
        return system

    def stage(self, package: Path, target_manifest: str) -> dict:
        staged = self.call("/rpc/v1/download/task",
                           {"packageSourceType": "file", "path": str(package)})
        dl_id = (staged or {}).get("downloadTaskId")
        if not dl_id:
            raise Unavailable("飞牛未返回安装包暂存任务")
        deadline = self.clock() + 180
        failures = 0
        while True:
            try:
                info = self.call("/rpc/v1/download/status", {"downloadTaskId": dl_id})
                failures = 0
                if not isinstance(info, dict):
                    raise Unavailable("安装包暂存信息无效")
                if info.get("status") == 2:
                    break
                if info.get("status") != 1:
                    raise Unavailable("安装包暂存失败："
                                      + str(info.get("message") or info.get("status")))
            except AppCenterError as exc:
                if exc.code != 10050:
                    raise Unavailable(f"安装包暂存失败（{exc.code}）") from exc
                failures += 1
                if failures >= 5:
                    raise Unavailable("无法确认安装包暂存状态") from exc
            if self.clock() >= deadline:
                raise Unavailable("安装包暂存超时")
            self.sleep(1)
        if info.get("appName") != APPID or \
                str(info.get("version", "")).lstrip("v") != target_manifest:
            raise Unavailable("飞牛识别的应用或版本与已校验安装包不匹配")
        if info.get("installed") is not True:
            raise Unavailable("飞牛未将更新识别为已安装应用的升级")
        ptype = info.get("packageType")
        if not isinstance(ptype, str) or not ptype or ptype.strip() != ptype:
            raise Unavailable("飞牛未返回有效安装包类型")
        return {"appName": APPID, "updateVersion": target_manifest,
                "packageType": ptype, "language": "zh-CN"}

    def submit(self, payload: dict, on_progress=None) -> str:
        for attempt in range(1, 4):
            system = self.prepare(payload, on_progress)
            try:
                res = self.call("/rpc/v1/update/task",
                                dict(payload, systemParameters=system, customParameters=[]))
            except AppCenterError as exc:
                # 10900：提交前确认已过期 → 重新读取凭据再提交
                if exc.code != VERIFICATION_EXPIRED or attempt == 3:
                    raise
                self.sleep(2)
                continue
            task_id = (res or {}).get("taskId")
            if not task_id:
                raise AppCenterError(-1, "飞牛未返回升级任务编号，请在应用中心检查")
            return str(task_id)
        raise AppCenterError(VERIFICATION_EXPIRED)

    def wait(self, payload: dict, task_id: str, on_progress=None, on_task=None,
             timeout: float = 900) -> int:
        """轮询升级任务。升级会停掉本服务，正常情况下本进程在这里被结束，
        结果由重启后的版本核对确认。返回最终状态码（2/5 为完成）。"""
        deadline = self.clock() + timeout
        resubmitted = False
        outage = None
        while True:
            try:
                task = self.call("/rpc/v1/common/status", {"taskId": task_id})
                outage = None
            except AppCenterError as exc:
                # 任务因确认失效被丢弃（未安装任何东西）：刷新凭据只重提一次
                if exc.code != VERIFICATION_EXPIRED or resubmitted:
                    raise
                resubmitted = True
                self.sleep(2)
                task_id = self.submit(payload, on_progress)
                if on_task:
                    on_task(task_id)
                continue
            except Exception:  # noqa: BLE001 - 连不上：可能正在被升级停服
                outage = outage or self.clock()
                if self.clock() - outage > 90:
                    raise
                self.sleep(1)
                continue
            if not isinstance(task, dict):
                raise AppCenterError(-1, "飞牛升级任务状态无效")
            state = task.get("status")
            if on_progress:
                on_progress(str(task.get("message") or "飞牛应用中心正在升级"))
            if state in (2, 5):
                return state
            if state != 1:
                raise AppCenterError(
                    state if isinstance(state, int) else -1,
                    str(task.get("message") or task.get("outputText") or "升级未成功")[:400])
            if self.clock() >= deadline:
                raise AppCenterError(-1, "升级任务长时间未完成，请在应用中心检查")
            self.sleep(1)


def call_is_default(call) -> bool:
    return call is _call

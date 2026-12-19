#!/usr/bin/env python3
"""红果 hongguo-web 容器的一键部署与健康状态（非 Android）。移植自上游 1.4.82。

只执行固定的 Docker Compose 配置，不接收任意命令。容器和命名卷可重复复用；
健康后由 app 层回调完成 media-resolver 检查、源登记与媒体库路由刷新。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urljoin

import httpx

# 容器映射到 NAS 本机的端口（容器内部仍是 8787）。8787 常被其它程序占用，
# 默认改用 38787；可用环境变量 HONGGUO_PORT 覆盖。
HOST_PORT = int(os.environ.get("HONGGUO_PORT", "38787"))
CONTAINER_BASE = os.environ.get("HONGGUO_BASE", f"http://127.0.0.1:{HOST_PORT}")
# 登记到资源站列表时的显示名（sourcechoice 用它把显示名前缀的线路映射回源 id）。
HONGGUO_SOURCE_NAME = "红果短剧"
# 旧显示名：早期登记/线路前缀用过它，仍需映射回同一个源（别名、改名迁移）。
LEGACY_SOURCE_NAMES = ("红果短剧(Web容器)",)
# custom: 默认镜像改用 Docker Hub（走 NAS 上 Docker 自身配置的加速源）
IMAGE = os.environ.get("HONGGUO_IMAGE", "kid941005/hongguo-web:latest")
# 早期默认镜像；已部署的 compose 若仍用它，启动时自动切到 IMAGE
LEGACY_IMAGES = ("ghcr.io/kid941005/hongguo-web:latest",
                 "ghcr.io/kid941005/hongguo-web")
# ghcr.io 在部分网络（尤其中国大陆）不可达或极慢，导致一键部署卡在拉镜像。
# 依次尝试候选镜像源：先可达性快探测跳过被墙 registry，再逐个 docker pull，
# 成功后 docker tag 回 compose 使用的规范镜像名。可用 HONGGUO_IMAGE_MIRRORS
# （逗号分隔）覆盖；自定义镜像（HONGGUO_IMAGE 或部署入参）优先按用户给定地址拉取。
DEFAULT_IMAGE_MIRRORS = "ghcr.nju.edu.cn"
HOME = Path(os.environ.get(
    "HONGGUO_HOME",
    str(Path(__file__).resolve().parent.parent / "state" / "hongguo-web")))
COMPOSE = HOME / "compose.yaml"
LOG = HOME / "deploy.log"
RESOLVER_API = os.environ.get(
    "HONGGUO_RESOLVER_API",
    "http://127.0.0.1:18821/s/hongguo_web/provide/vod/at/json")
# 仅用于迁移历史错误默认值，绝不再作为新部署地址。
LEGACY_RESOLVER_API = "http://192.168.31.168:18821/s/hongguo_web/provide/vod/at/json"
# custom: 默认不再指向上游作者本机目录；已有 media-resolver 服务时仍以其
# WorkingDirectory 为准（见 _existing_service_home）。
RESOLVER_HOME = Path(os.environ.get(
    "MEDIA_RESOLVER_HOME", str(HOME / "resolver-runtime")))
ASSETS = Path(__file__).resolve().parent / "assets" / "hongguo-resolver"
SYSTEMD_DIR = Path(os.environ.get("HONGGUO_SYSTEMD_DIR", "/etc/systemd/system"))

_LOCK = threading.Lock()
_JOB = {"running": False, "stage": "idle", "error": "",
        "started_at": 0.0, "finished_at": 0.0}


def _run(args: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True,
                          timeout=timeout, check=False)


# custom: 固定容器名（compose 默认会生成 hongguo-web-hongguo-web-1）
CONTAINER_NAME = "hongguo-web"


def _compose_uses_legacy_image() -> bool:
    try:
        txt = COMPOSE.read_text(encoding="utf-8")
    except OSError:
        return False
    return any(f"image: {old}\n" in txt for old in LEGACY_IMAGES)


def ensure_container_name() -> bool:
    """custom: 已部署的红果容器自动对齐当前约定（数据卷保留）：
    - 容器名仍是 compose 默认名 → 改为固定名 hongguo-web；
    - compose 仍用早期默认镜像（ghcr.io）→ 先拉新默认镜像，成功后切换。
    返回是否执行了重建。"""
    if not COMPOSE.is_file() or not shutil.which("docker"):
        return False
    st = container_status()
    if not st.get("exists"):
        return False
    need_name = st.get("name") != CONTAINER_NAME
    need_image = _compose_uses_legacy_image()
    if not (need_name or need_image):
        return False
    if need_image:
        HOME.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as log:
            log.write(f"[迁移] 切换红果镜像为 {IMAGE}\n")
            try:
                _ok = bool(_pull_image(log, IMAGE))
            except Exception as exc:  # noqa: BLE001
                log.write(f"[迁移] {exc}\n")
                _ok = False
            if not _ok:
                log.write("[迁移] 新镜像拉取失败，保留原镜像\n")
                if not need_name:
                    return False
                need_image = False
    if need_image:
        _write_compose()
    else:
        # 只改名：沿用现有镜像
        try:
            old = next((o for o in LEGACY_IMAGES
                        if f"image: {o}\n" in COMPOSE.read_text(encoding="utf-8")), None)
        except OSError:
            old = None
        _write_compose(old) if old else _write_compose()
    r = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "up", "-d",
                        "--remove-orphans"], cwd=HOME, capture_output=True,
                       text=True, timeout=300, check=False)
    return r.returncode == 0


def _compose_text(image: str | None = None) -> str:
    token = os.environ.get("HONGGUO_TOKEN", "")
    token_line = f'      TOKEN: "{token}"\n' if token else ""
    return (
        "services:\n"
        "  hongguo-web:\n"
        f"    container_name: {CONTAINER_NAME}\n"
        f"    image: {image or IMAGE}\n"
        "    ports:\n"
        f"      - \"127.0.0.1:{HOST_PORT}:8787\"\n"
        "    environment:\n"
        "      TZ: Asia/Shanghai\n"
        f"{token_line}"
        "    volumes:\n"
        "      - hongguo-data:/app/data\n"
        "    restart: unless-stopped\n\n"
        "volumes:\n"
        "  hongguo-data:\n")


def _write_compose(image: str | None = None) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    tmp = COMPOSE.with_suffix(".tmp")
    tmp.write_text(_compose_text(image), encoding="utf-8")
    tmp.replace(COMPOSE)


def _registry_of(ref: str) -> str:
    """镜像引用的 registry：首段含 . 或 : 或为 localhost 才是 registry，
    否则（如 kid941005/hongguo-web）是 Docker Hub。"""
    first = ref.split("/", 1)[0] if "/" in ref else ""
    if first and ("." in first or ":" in first or first == "localhost"):
        return first
    return "docker.io"


def _image_candidates(image: str) -> list[str]:
    """规范镜像 + 镜像源候选（仅对 ghcr.io 追加镜像回退；自定义镜像按原样）。"""
    cands = [image]
    registry = _registry_of(image)
    if registry == "ghcr.io":
        repo = image.split("/", 1)[1]
        mirrors = os.environ.get("HONGGUO_IMAGE_MIRRORS", DEFAULT_IMAGE_MIRRORS)
        for m in mirrors.split(","):
            m = m.strip().rstrip("/")
            if not m:
                continue
            ref = f"{m}/{repo}"
            if ref not in cands:
                cands.append(ref)
    return cands


def _registry_reachable(registry: str) -> bool:
    """快探测 registry 是否可达（401=需认证但可达）；被墙/超时快速跳过。"""
    try:
        r = httpx.get(f"https://{registry}/v2/", timeout=6.0,
                      trust_env=False, follow_redirects=True)
        return r.status_code in (200, 401, 403)
    except Exception:
        return False


def _pull_image(log, image: str) -> str:
    """按候选顺序拉取镜像；成功者 tag 回 image 供 compose 使用。返回实际源。"""
    last = ""
    for ref in _image_candidates(image):
        registry = _registry_of(ref)
        # Docker Hub 交给 docker 守护进程自己的加速源（registry-mirrors）拉取，
        # 本机直连探测在国内常失败，不能据此跳过。
        if registry != "docker.io" and not _registry_reachable(registry):
            log.write(f"[镜像] {registry} 不可达，跳过 {ref}\n")
            log.flush()
            continue
        log.write(f"[镜像] 尝试拉取 {ref}\n")
        log.flush()
        try:
            r = subprocess.run(["docker", "pull", ref], stdout=log,
                               stderr=subprocess.STDOUT, text=True,
                               timeout=900, check=False)
        except subprocess.TimeoutExpired:
            last = f"{ref} 拉取超时"
            log.write(f"[镜像] {last}\n")
            log.flush()
            continue
        if r.returncode == 0:
            if ref != image:
                subprocess.run(["docker", "tag", ref, image], stdout=log,
                               stderr=subprocess.STDOUT, text=True,
                               timeout=60, check=False)
            log.write(f"[镜像] 拉取成功：{ref}\n")
            log.flush()
            return ref
        last = f"{ref} 拉取失败(rc={r.returncode})"
        log.write(f"[镜像] {last}\n")
        log.flush()
    raise RuntimeError(
        "镜像拉取失败：所有镜像源均不可用。"
        + (f"最后错误：{last}。" if last else "")
        + "可稍后重试、在部署时填写自定义镜像地址，或检查 Docker 与网络。")


def docker_preflight() -> dict:
    """部署前置检测：Docker 二进制 / 守护进程 / compose 插件，附安装引导。"""
    if not shutil.which("docker"):
        return {"ok": False, "stage": "docker_missing",
                "message": "未检测到 Docker。请先安装 Docker（飞牛可在应用中心安装 Docker/Container Manager），再回来一键部署。",
                "docker": False, "daemon": False, "compose": False}
    daemon = False
    try:
        daemon = _run(["docker", "info", "--format", "{{.ServerVersion}}"],
                      timeout=15).returncode == 0
    except Exception:
        daemon = False
    if not daemon:
        return {"ok": False, "stage": "daemon_down",
                "message": "Docker 已安装但守护进程未运行。请启动 Docker 服务（systemctl start docker）后重试。",
                "docker": True, "daemon": False, "compose": False}
    compose = False
    try:
        compose = _run(["docker", "compose", "version"], timeout=15).returncode == 0
    except Exception:
        compose = False
    if not compose:
        return {"ok": False, "stage": "compose_missing",
                "message": "Docker 正常但缺少 compose 插件。请安装 docker-compose-plugin（或 Docker Compose v2）后重试。",
                "docker": True, "daemon": True, "compose": False}
    return {"ok": True, "stage": "ready", "message": "Docker 与 compose 就绪",
            "docker": True, "daemon": True, "compose": True}


def _service_active(name: str) -> bool:
    try:
        return _run(["systemctl", "is-active", "--quiet", name], timeout=8).returncode == 0
    except Exception:
        return False


def _service_exists(name: str) -> bool:
    try:
        return _run(["systemctl", "cat", name], timeout=8).returncode == 0
    except Exception:
        return False


def resolver_ready() -> tuple[bool, str]:
    configs = [RESOLVER_HOME / "sites" / "hongguo_web.json",
               HOME / "resolver-runtime" / "sites" / "hongguo_web.json"]
    if any(cfg.is_file() for cfg in configs) and (
            _service_active("media-resolver") or _service_active("hongguo-resolver")):
        return True, ""
    if ASSETS.is_dir():
        return False, "红果解析驱动将在一键部署时自动安装"
    return False, "插件包缺少红果解析驱动资产"


def _cms_health() -> tuple[bool, str]:
    try:
        r = httpx.get(RESOLVER_API, params={"ac": "list", "pg": 1},
                      timeout=4.0, trust_env=False)
        data = r.json()
        if r.status_code == 200 and data.get("code") in (1, "1") and data.get("class"):
            return True, ""
        return False, f"CMS 响应异常 HTTP {r.status_code}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:100]}"


def _install_runtime(target: Path, *, standalone: bool = False) -> None:
    """安装兼容运行文件；已有其它站点配置保持不动。standalone 仅启用红果，
    避免独立环境因无条件导入 dx150 而强制依赖 cryptography。"""
    if not (ASSETS / "resolver" / "drivers" / "hongguo_web.py").is_file():
        raise RuntimeError("插件包缺少 hongguo_web 驱动")
    target.mkdir(parents=True, exist_ok=True)
    if (target / "server.py").exists() or (target / "resolver").exists():
        backup = HOME / "backups" / f"resolver-{int(time.time())}"
        backup.mkdir(parents=True, exist_ok=True)
        if (target / "server.py").exists():
            shutil.copy2(target / "server.py", backup / "server.py")
        if (target / "resolver").exists():
            shutil.copytree(target / "resolver", backup / "resolver", dirs_exist_ok=True)
    shutil.copy2(ASSETS / "server.py", target / "server.py")
    shutil.copytree(ASSETS / "resolver", target / "resolver", dirs_exist_ok=True)
    if standalone:
        shutil.copy2(ASSETS / "resolver" / "registry_standalone.py",
                     target / "resolver" / "registry.py")
    (target / "sites").mkdir(parents=True, exist_ok=True)
    # 站点配置里的容器地址跟随 HOST_PORT 写入
    conf = json.loads((ASSETS / "sites" / "hongguo_web.json").read_text(encoding="utf-8"))
    conf["base"] = CONTAINER_BASE
    conf["name"] = HONGGUO_SOURCE_NAME
    (target / "sites" / "hongguo_web.json").write_text(
        json.dumps(conf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_dynamic_url_dropin() -> None:
    """清空历史 MR_PUBLIC_BASE，改由 resolver 按请求 Host 生成媒体地址。"""
    dropin = SYSTEMD_DIR / "media-resolver.service.d"
    dropin.mkdir(parents=True, exist_ok=True)
    (dropin / "hongguo-dynamic-url.conf").write_text(
        "[Service]\nEnvironment=MR_PUBLIC_BASE=\n", encoding="utf-8")


def _standalone_unit(target: Path) -> str:
    python = Path(__file__).resolve().parent.parent / ".venv" / "bin" / "python"
    if not python.is_file():
        python = Path(shutil.which("python3") or "/usr/bin/python3")
    return (
        "[Unit]\nDescription=fnmedia Hongguo resolver (native MP4 CMS)\n"
        "After=network-online.target\nWants=network-online.target\n\n"
        "[Service]\nType=simple\n"
        f"WorkingDirectory={target}\n"
        "Environment=PYTHONUNBUFFERED=1\n"
        "Environment=MR_HOST=127.0.0.1\nEnvironment=MR_PORT=18821\n"
        "Environment=MR_PUBLIC_BASE=\n"
        "Environment=MR_DEFAULT_SITE=hongguo_web\n"
        f"ExecStart={python} {target / 'server.py'}\n"
        "Restart=always\nRestartSec=3\nNoNewPrivileges=true\nPrivateTmp=true\n\n"
        "[Install]\nWantedBy=multi-user.target\n")


def _existing_service_home() -> Path | None:
    """已有 media-resolver 的实际 WorkingDirectory；目录不存在也会由安装器补建。"""
    if not _service_exists("media-resolver"):
        return None
    home = RESOLVER_HOME
    try:
        r = _run(["systemctl", "show", "media-resolver", "-p",
                  "WorkingDirectory", "--value"], timeout=8)
        wd = (r.stdout or "").strip()
        if wd:
            home = Path(wd)
    except Exception:
        pass
    return home


def ensure_resolver() -> None:
    """一键安装/更新随包驱动；无现有服务时创建独立 resolver 服务。"""
    existing_home = _existing_service_home()
    if existing_home is not None:
        _install_runtime(existing_home)
        _write_dynamic_url_dropin()
        _run(["systemctl", "daemon-reload"], timeout=30)
        result = _run(["systemctl", "restart", "media-resolver"], timeout=45)
        if result.returncode != 0:
            raise RuntimeError("media-resolver 重启失败")
    else:
        target = HOME / "resolver-runtime"
        _install_runtime(target, standalone=True)
        SYSTEMD_DIR.mkdir(parents=True, exist_ok=True)
        unit = SYSTEMD_DIR / "hongguo-resolver.service"
        unit.write_text(_standalone_unit(target), encoding="utf-8")
        for args in (["systemctl", "daemon-reload"],
                     ["systemctl", "enable", "--now", "hongguo-resolver"],
                     ["systemctl", "restart", "hongguo-resolver"]):
            result = _run(args, timeout=45)
            if result.returncode != 0:
                raise RuntimeError(f"红果解析服务启动失败：{' '.join(args)}")
    deadline = time.time() + 30
    while time.time() < deadline:
        ok, _msg = _cms_health()
        if ok:
            return
        time.sleep(1)
    raise RuntimeError("红果解析驱动安装后健康检查超时")


def container_status() -> dict:
    if not shutil.which("docker"):
        return {"exists": False, "running": False, "healthy": False, "status": "Docker 不可用"}
    try:
        r = _run(["docker", "ps", "-a", "--filter", "name=hongguo-web",
                  "--format", "{{.Names}}\t{{.Status}}"], timeout=10)
        line = next((x for x in (r.stdout or "").splitlines()
                     if "hongguo-web" in x), "")
        if not line:
            return {"exists": False, "running": False, "healthy": False, "status": "未部署"}
        name, status = line.split("\t", 1)
        running = status.lower().startswith("up ")
        healthy = "healthy" in status.lower() and "unhealthy" not in status.lower()
        return {"exists": True, "running": running, "healthy": healthy,
                "status": status, "name": name}
    except Exception as exc:
        return {"exists": False, "running": False, "healthy": False,
                "status": f"状态读取失败：{type(exc).__name__}"}


def _health() -> tuple[bool, str]:
    try:
        params = {}
        token = os.environ.get("HONGGUO_TOKEN", "")
        if token:
            params["at"] = token
        r = httpx.get(f"{CONTAINER_BASE}/health", params=params,
                      timeout=3.0, trust_env=False)
        data = r.json()
        if r.status_code == 200 and data.get("ok"):
            return True, f"HTTP 200 · v{data.get('version') or '未知'}"
        return False, f"HTTP {r.status_code}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {str(exc)[:100]}"


def status() -> dict:
    with _LOCK:
        job = dict(_JOB)
    container = container_status()
    healthy, health_msg = _health() if container.get("running") else (False, "")
    resolver_ok, resolver_msg = resolver_ready()
    if resolver_ok:
        # 配置和进程存在不代表协议已接通，状态必须与部署健康检查同口径。
        resolver_ok, resolver_msg = _cms_health()
    available = bool(shutil.which("docker") and COMPOSE.is_file())
    docker_bin = bool(shutil.which("docker"))
    return {
        "available": available or docker_bin,
        "docker_available": docker_bin,
        "preflight_message": "" if docker_bin else docker_preflight()["message"],
        "home": str(HOME), "image": IMAGE, "compose_exists": COMPOSE.is_file(),
        "container": container, "healthy": healthy, "health_message": health_msg,
        "resolver_ready": resolver_ok, "resolver_message": resolver_msg,
        "resolver_api": RESOLVER_API,
        "deploy": job,
    }


def _stage(name: str, error: str = "") -> None:
    with _LOCK:
        _JOB["stage"] = name
        _JOB["error"] = error


def _deploy_work(ensure_source, image: str | None = None) -> None:
    try:
        _stage("prepare")
        pre = docker_preflight()
        if not pre["ok"]:
            raise RuntimeError(pre["message"])
        img = (image or IMAGE).strip()
        _write_compose(img)
        existing = container_status()
        if not existing.get("healthy"):
            _stage("pulling")
            with LOG.open("w", encoding="utf-8") as log:
                _pull_image(log, img)
                _stage("starting")
                up = subprocess.run(
                    ["docker", "compose", "-f", str(COMPOSE), "up", "-d"],
                    cwd=HOME, stdout=log, stderr=subprocess.STDOUT,
                    text=True, timeout=300, check=False)
                if up.returncode != 0:
                    raise RuntimeError("容器启动失败，请查看 deploy.log")
            _stage("waiting_health")
            deadline = time.time() + 90
            while time.time() < deadline:
                ok, _msg = _health()
                if ok:
                    break
                time.sleep(2)
            else:
                raise RuntimeError("容器健康检查超时")
        _stage("installing_resolver")
        ensure_resolver()
        _stage("registering")
        ensure_source()
        _stage("ready")
    except Exception as exc:  # noqa: BLE001
        _stage("error", str(exc)[:300])
    finally:
        with _LOCK:
            _JOB["running"] = False
            _JOB["finished_at"] = time.time()


def start_deploy(ensure_source, image: str | None = None) -> dict:
    with _LOCK:
        if _JOB["running"]:
            return dict(_JOB)
        _JOB.update({"running": True, "stage": "prepare", "error": "",
                     "started_at": time.time(), "finished_at": 0.0})
        thread = threading.Thread(target=_deploy_work,
                                  args=(ensure_source, image),
                                  name="hongguo-deploy", daemon=True)
        thread.start()
        return dict(_JOB)


def _repair_work(ensure_source) -> None:
    """一键修复：不重新拉镜像，按诊断结果修复容器/解析/登记/建库。"""
    try:
        _stage("prepare")
        pre = docker_preflight()
        if not pre["ok"]:
            raise RuntimeError(pre["message"])
        _write_compose()
        container = container_status()
        if not container.get("exists"):
            # 容器不存在：仍需镜像；若本地已有镜像则直接 up，否则走拉取。
            have_image = _run(["docker", "image", "inspect", IMAGE],
                              timeout=20).returncode == 0
            if not have_image:
                _stage("pulling")
                with LOG.open("w", encoding="utf-8") as log:
                    _pull_image(log, IMAGE)
            _stage("starting")
            with LOG.open("a", encoding="utf-8") as log:
                up = subprocess.run(
                    ["docker", "compose", "-f", str(COMPOSE), "up", "-d"],
                    cwd=HOME, stdout=log, stderr=subprocess.STDOUT,
                    text=True, timeout=300, check=False)
            if up.returncode != 0:
                raise RuntimeError("容器启动失败，请查看 deploy.log")
        elif (not container.get("running") or not container.get("healthy")
              or container.get("name") != CONTAINER_NAME):
            _stage("starting")
            # up -d 会按新的 compose（例如端口改动、固定容器名）重建容器；数据卷保留。
            with LOG.open("a", encoding="utf-8") as log:
                subprocess.run(["docker", "compose", "-f", str(COMPOSE),
                                "up", "-d"], cwd=HOME, stdout=log,
                               stderr=subprocess.STDOUT, text=True,
                               timeout=300, check=False)
        _stage("waiting_health")
        deadline = time.time() + 60
        while time.time() < deadline:
            ok, _msg = _health()
            if ok:
                break
            time.sleep(2)
        else:
            raise RuntimeError("容器健康检查超时：容器未就绪，请查看 deploy.log 或容器日志")
        _stage("installing_resolver")
        ensure_resolver()
        _stage("registering")
        ensure_source()
        _stage("ready")
    except Exception as exc:  # noqa: BLE001
        _stage("error", str(exc)[:300])
    finally:
        with _LOCK:
            _JOB["running"] = False
            _JOB["finished_at"] = time.time()


def start_repair(ensure_source) -> dict:
    with _LOCK:
        if _JOB["running"]:
            return dict(_JOB)
        _JOB.update({"running": True, "stage": "prepare", "error": "",
                     "started_at": time.time(), "finished_at": 0.0})
        thread = threading.Thread(target=_repair_work, args=(ensure_source,),
                                  name="hongguo-repair", daemon=True)
        thread.start()
        return dict(_JOB)


def _hls_seg_url(text: str, base_url: str) -> str:
    """从 m3u8 文本里找出第一层的子清单或分片地址（最多跟随由调用方控制）。"""
    lines = [ln.strip() for ln in (text or "").splitlines()]
    variant = ""
    for i, ln in enumerate(lines):
        if not ln.startswith("#EXT-X-STREAM-INF"):
            continue
        for nxt in lines[i + 1:]:
            if nxt and not nxt.startswith("#"):
                variant = nxt
                break
        if variant:
            break
    if variant:
        return urljoin(base_url, variant)
    for ln in lines:
        if ln and not ln.startswith("#"):
            return urljoin(base_url, ln)
    return ""


def _is_video_ctype(ctype: str) -> bool:
    return ("video" in ctype or "mp4" in ctype
            or "octet-stream" in ctype or "mp2t" in ctype)


def playback_selfcheck() -> tuple[bool, str]:
    """部署后播放自检：真实解析一条内容并取流，确认“能看”而非仅“部署成功”。

    走 resolver CMS list → vod_play_url → GET。红果容器 /api/stream 常返回
    m3u8 清单而非分片字节，此时需跟随 master/子清单直到分片再校验，不能把
    HTTP 200 + application/vnd.apple.mpegurl 误判为失败。
    """
    try:
        # ac=list 返回分类浏览条目（含 vod_play_url）；ac=detail 需 t/ids，
        # 无参时为空，不能用作“有无内容”的判据。
        r = httpx.get(RESOLVER_API, params={"ac": "list", "pg": 1},
                      timeout=8.0, trust_env=False)
        data = r.json()
        lst = data.get("list") or []
        if not lst:
            return False, "解析服务无内容（可能 token/风控/源失效），媒体库将为空"
        play_url = ""
        for vod in lst:
            raw = vod.get("vod_play_url") or ""
            for seg in raw.split("#"):
                if "$" in seg:
                    u = seg.split("$", 1)[1].strip()
                    if u.startswith("http"):
                        play_url = u
                        break
            if play_url:
                break
        if not play_url:
            return False, "解析返回缺少播放地址"
        pr = httpx.get(play_url, headers={"Range": "bytes=0-2047"},
                       timeout=12.0, trust_env=False, follow_redirects=True)
        ctype = (pr.headers.get("content-type") or "").lower()
        if pr.status_code in (200, 206) and _is_video_ctype(ctype):
            return True, f"播放自检通过 HTTP {pr.status_code} · {ctype.split(';')[0]}"
        if pr.status_code == 200 and (
                "mpegurl" in ctype or "#EXTM3U" in (pr.text or "")[:64]):
            # 清单可达，继续跟随到分片验证真实字节
            cur_url, cur_text = str(pr.url), pr.text or ""
            for _ in range(3):
                nxt = _hls_seg_url(cur_text, cur_url)
                if not nxt:
                    return False, "播放自检失败 HLS 清单内无可用地址"
                try:
                    sr = httpx.get(nxt, headers={"Range": "bytes=0-2047"},
                                   timeout=10.0, trust_env=False,
                                   follow_redirects=True)
                except Exception as exc:
                    return False, f"播放自检失败 HLS 取流异常 {type(exc).__name__}"
                sctype = (sr.headers.get("content-type") or "").lower()
                if sr.status_code in (200, 206) and _is_video_ctype(sctype):
                    return True, (f"播放自检通过 HLS 分片 HTTP {sr.status_code} · "
                                  f"{sctype.split(';')[0]}")
                if sr.status_code == 200 and (
                        "mpegurl" in sctype or "#EXTM3U" in (sr.text or "")[:64]):
                    cur_url, cur_text = str(sr.url), sr.text or ""
                    continue
                return False, (f"播放自检失败 HLS 分片 HTTP {sr.status_code} · "
                               f"{sctype or '无类型'}")
            return False, "播放自检失败 HLS 层级过深或分片不可取"
        return False, f"播放自检失败 HTTP {pr.status_code} · {ctype or '无类型'}"
    except Exception as exc:
        return False, f"播放自检异常 {type(exc).__name__}: {str(exc)[:80]}"


def diagnose() -> dict:
    """分阶段诊断：Docker→容器→健康→解析→CMS→播放，逐项给出状态与建议。"""
    steps = []
    pre = docker_preflight()
    steps.append({"key": "docker", "name": "Docker 环境",
                  "ok": pre["ok"], "message": pre["message"]})
    if not pre["ok"]:
        return {"ok": False, "steps": steps,
                "summary": "Docker 环境未就绪，请先按提示安装/启动 Docker。"}
    container = container_status()
    steps.append({"key": "container", "name": "容器",
                  "ok": bool(container.get("running")),
                  "message": container.get("status", "未部署")})
    healthy, health_msg = _health() if container.get("running") else (False, "容器未运行")
    steps.append({"key": "health", "name": "容器健康",
                  "ok": healthy, "message": health_msg or "未检测"})
    resolver_ok, resolver_msg = resolver_ready()
    if resolver_ok:
        resolver_ok, resolver_msg = _cms_health()
    steps.append({"key": "resolver", "name": "解析服务",
                  "ok": resolver_ok, "message": resolver_msg or "就绪"})
    play_ok, play_msg = playback_selfcheck() if resolver_ok else (False, "解析未就绪，跳过")
    steps.append({"key": "playback", "name": "播放自检",
                  "ok": play_ok, "message": play_msg})
    ok = all(s["ok"] for s in steps)
    if ok:
        summary = "容器、解析与播放均正常，可观看。"
    else:
        bad = next(s for s in steps if not s["ok"])
        summary = f"异常环节：{bad['name']} — {bad['message']}。可点击一键修复。"
    return {"ok": ok, "steps": steps, "summary": summary}

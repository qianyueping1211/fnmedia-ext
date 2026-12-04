#!/usr/bin/env python3
"""本地 FPK 打包（不依赖 rsync / fnpack）：仓库工作树 → dist/fnmedia-ext-<版本>.fpk

与 packaging/fpk/build.sh 的暂存规则保持一致（同样的排除列表、manifest、cmd/config/
wizard/ui 骨架），只是用 Python 完成归档，产物结构与官方 FPK 相同：

    外层 tar.gz: manifest  app.tgz  cmd/  config/  wizard/  ICON.PNG  ICON_256.PNG
    app.tgz    : repo/  ui/  config/
    manifest.checksum = md5(app.tgz)

版本号 = 上游 VERSION + "-custom.<custom/REVISION>"，只写入暂存副本，不改工作树，
因此以后 rebase 上游时 VERSION 永远不会冲突。manifest 版本见 manifest_version()：
飞牛只比较它，必须每次发布都递增，所以 REVISION 是全局计数器、永不归零。

用法：python3 custom/build_local_fpk.py [--out dist] [--revision N]
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import io
import os
import re
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FPK = ROOT / "packaging" / "fpk"

# 与 build.sh 的 rsync --exclude 对齐（前导 / 表示仅匹配仓库根相对路径）。
EXCLUDES = [
    ".venv/", "__pycache__/", "*.pyc", ".git/", "dist/", "logs/", "state/",
    "packaging/fpk/.build/", ".release/", ".agents/", "*.fpk", ".DS_Store",
    "/spider-runner/android/", "/spider-runner/no_android/",
    "/proxy/no_android_router.py", "/proxy/assets/guard/", "/proxy/assets/spiders/",
    "/proxy/assets/guard-engine/", "/jar/", "/FORUM_POST.md",
    "/FORUM_POST_CHANGELOG.md", "/FORUM_RELEASE_*.md", "/RELEASING.md", "*.apk",
    # 本分支维护工具与文档不进安装包
    "/custom/", ".git", ".github/",
]
# 运行时私有文件，绝不进包（凭据、缓存、维护者本地配置）
FORBIDDEN = [re.compile(p) for p in (
    r"(^|/)state/", r"tmdb-artwork\.json$", r"episode-art-cache\.sqlite",
    r"(^|/)proxy/[^/]*local\.json$",
)]


def _excluded(rel: str, is_dir: bool) -> bool:
    name = rel.rsplit("/", 1)[-1]
    for pat in EXCLUDES:
        anchored = pat.startswith("/")
        p = pat.lstrip("/")
        dir_pat = p.endswith("/")
        p = p.rstrip("/")
        if dir_pat and not is_dir:
            # 目录规则也要排除其下所有文件
            if anchored and (rel == p or rel.startswith(p + "/")):
                return True
            if not anchored and any(part == p for part in rel.split("/")[:-1]):
                return True
            continue
        if anchored:
            if fnmatch.fnmatch(rel, p) or rel.startswith(p + "/"):
                return True
        elif fnmatch.fnmatch(name, p):
            return True
    return False


def stage_repo(dst: Path) -> None:
    for dirpath, dirnames, filenames in os.walk(ROOT):
        reldir = os.path.relpath(dirpath, ROOT)
        reld = "" if reldir == "." else reldir.replace(os.sep, "/")
        keep = []
        for d in dirnames:
            rel = f"{reld}/{d}" if reld else d
            if not _excluded(rel, True):
                keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            rel = f"{reld}/{f}" if reld else f
            if _excluded(rel, False):
                continue
            out = dst / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(os.path.join(dirpath, f), out)
    for local in (dst / "proxy").glob("*local.json"):
        local.unlink()


def _tar_dir(tf: tarfile.TarFile, base: Path, arc_prefix: str = "") -> None:
    for p in sorted(base.rglob("*")):
        rel = p.relative_to(base).as_posix()
        arc = f"{arc_prefix}{rel}"
        info = tf.gettarinfo(str(p), arcname=arc)
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        if p.is_file():
            with open(p, "rb") as fh:
                tf.addfile(info, fh)
        else:
            tf.addfile(info)


def manifest_version(upstream_ver: str, rev: str) -> str:
    """飞牛应用中心只比较 manifest 的 version（三段数字），必须每次递增。

    编码：主.次.(补丁×1000 + 修订号)，修订号 custom/REVISION 为全局递增计数器（迁移上游
    版本时也不归零，范围 1–999）。例：1.4.1 + 修订 5 → 1.4.1005；之后上游 1.4.2 + 修订 6
    → 1.4.2006；上游 1.5.0 + 修订 7 → 1.5.7。beta 转正式（1.4.1-beta.1 → 1.4.1）也因修订
    号递增而递增。"""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", upstream_ver)
    if not m:
        raise SystemExit(f"无法解析上游版本号：{upstream_ver}")
    n = int(rev)
    if not 1 <= n <= 999:
        raise SystemExit(f"custom/REVISION 必须在 1–999 之间：{rev}")
    major, minor, patch = (int(x) for x in m.groups())
    return f"{major}.{minor}.{patch * 1000 + n}"


def _build_with_fnpack(args, work: Path, app: Path, version: str, manifest_ver: str) -> int:
    """官方 fnpack 打包：项目目录 = manifest + app/ + cmd/ config/ wizard/ + 图标。
    有 --key/--cert 时签名；否则 --nosign（仅调试用）。"""
    import subprocess
    proj = work / "proj"
    proj.mkdir()
    shutil.move(str(app), str(proj / "app"))
    manifest = (FPK / "manifest.in").read_text(encoding="utf-8").replace("@VERSION@", manifest_ver)
    (proj / "manifest").write_text(manifest.rstrip("\n") + "\n", encoding="utf-8")
    for name in ("ICON.PNG", "ICON_256.PNG"):
        if (FPK / name).exists():
            shutil.copy2(FPK / name, proj / name)
    for d in ("cmd", "config", "wizard"):
        if (FPK / d).exists():
            shutil.copytree(FPK / d, proj / d)
    for f in (proj / "cmd").iterdir():
        f.chmod(0o755)
    cmd = [str(Path(args.fnpack).resolve()), "build", "-d", str(proj)]
    signed = bool(args.key and args.cert)
    if signed:
        cmd += ["--key", str(Path(args.key).resolve()), "--cert", str(Path(args.cert).resolve())]
    else:
        cmd += ["--nosign"]
    outdir = work / "fnpack-out"
    outdir.mkdir()
    r = subprocess.run(cmd, cwd=outdir, capture_output=True, text=True)
    # 不回显 stdout/stderr 里可能出现的路径之外的内容；失败时打印供排错（不含密钥内容）
    if r.returncode != 0:
        print("fnpack failed:", (r.stdout + r.stderr)[-2000:], file=sys.stderr)
        return 3
    fpks = list(outdir.rglob("*.fpk")) + list(proj.rglob("*.fpk")) + list(proj.parent.glob("*.fpk"))
    if not fpks:
        print("fnpack produced no .fpk:", (r.stdout + r.stderr)[-2000:], file=sys.stderr)
        return 4
    # 插件内「版本更新」用 `tar xzf PKG app.tgz` 解包：签名包也必须保持这个结构，
    # 否则宁可构建失败，也不能发出更新不了的包。
    r2 = subprocess.run(["tar", "xzf", str(fpks[0]), "-O", "app.tgz"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if r2.returncode != 0:
        print("fnpack 产物无法按更新器方式解出 app.tgz:", r2.stderr[-500:], file=sys.stderr)
        return 5
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    final = out_dir / f"fnmedia-ext-{version}.fpk"
    shutil.copy2(fpks[0], final)
    sha = hashlib.sha256(final.read_bytes()).hexdigest()
    (out_dir / (final.name + ".sha256")).write_text(f"{sha}  {final.name}\n")
    print(f"[fpk] fnpack {'signed' if signed else 'nosign'} version={version} manifest={manifest_ver}")
    print(f"[fpk] {final} ({final.stat().st_size/1048576:.1f} MiB)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--revision", default=None, help="覆盖 custom/REVISION")
    ap.add_argument("--fnpack", default=None,
                    help="用官方 fnpack 打包（可签名）；不给则用内置打包（未签名）")
    ap.add_argument("--key", default=None, help="开发者私钥（配合 --fnpack 签名）")
    ap.add_argument("--cert", default=None, help="开发者证书（配合 --fnpack 签名）")
    args = ap.parse_args()

    upstream_ver = (ROOT / "VERSION").read_text(encoding="utf-8").split()[0]
    rev = args.revision or (ROOT / "custom" / "REVISION").read_text().strip() or "1"
    version = f"{upstream_ver}-custom.{rev}"
    manifest_ver = manifest_version(upstream_ver, rev)

    work = Path(tempfile.mkdtemp(prefix="fnmedia-fpk-"))
    try:
        app = work / "app"
        stage_repo(app / "repo")
        (app / "repo" / "VERSION").write_text(version + "\n", encoding="utf-8")
        shutil.copytree(FPK / "app" / "ui", app / "ui")
        shutil.copytree(FPK / "config", app / "config")

        # 安全检查：运行时状态/凭据不得进包
        bad = [p.relative_to(app).as_posix() for p in app.rglob("*")
               if any(r.search(p.relative_to(app).as_posix()) for r in FORBIDDEN)]
        if bad:
            print("ERROR: 包内出现运行时私有文件:", bad[:10], file=sys.stderr)
            return 2

        if args.fnpack:
            return _build_with_fnpack(args, work, app, version, manifest_ver)

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=6) as tf:
            _tar_dir(tf, app)
        app_tgz = buf.getvalue()
        checksum = hashlib.md5(app_tgz).hexdigest()

        manifest = (FPK / "manifest.in").read_text(encoding="utf-8").replace("@VERSION@", manifest_ver)
        manifest = manifest.rstrip("\n") + f"\nchecksum              = {checksum}\n"

        outer = work / "outer"
        outer.mkdir()
        (outer / "app.tgz").write_bytes(app_tgz)
        (outer / "manifest").write_text(manifest, encoding="utf-8")
        for name in ("ICON.PNG", "ICON_256.PNG"):
            if (FPK / name).exists():
                shutil.copy2(FPK / name, outer / name)
        for d in ("cmd", "config", "wizard"):
            if (FPK / d).exists():
                shutil.copytree(FPK / d, outer / d)
        for f in (outer / "cmd").iterdir():
            f.chmod(0o755)

        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        final = out_dir / f"fnmedia-ext-{version}.fpk"
        with tarfile.open(final, mode="w:gz", compresslevel=6) as tf:
            for name in ("app.tgz", "cmd", "config", "ICON.PNG", "ICON_256.PNG", "manifest", "wizard"):
                p = outer / name
                if not p.exists():
                    continue
                info = tf.gettarinfo(str(p), arcname=name)
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                if p.is_dir():
                    tf.addfile(info)
                    _tar_dir(tf, p, name + "/")
                else:
                    with open(p, "rb") as fh:
                        tf.addfile(info, fh)
        sha = hashlib.sha256(final.read_bytes()).hexdigest()
        (out_dir / (final.name + ".sha256")).write_text(f"{sha}  {final.name}\n")
        print(f"[fpk] version={version} manifest={manifest_ver} app.tgz md5={checksum}")
        print(f"[fpk] {final} ({final.stat().st_size/1048576:.1f} MiB)")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
dx150-edge-v1 协议客户端（与具体站点业务无关的通用加密传输层）
=================================================================
逆向自 HGhub 官方 Web 前端 edge-api-crypto.js：
  ECDH P-256 握手 -> HKDF-SHA256 派生 req/res AES-256-GCM 密钥 -> 加密信封
任何采用该协议的站点都可复用本类，只需提供 base 域名与 scope/路径映射。
"""
from __future__ import annotations

import base64
import json
import threading
import time
import urllib.request

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

PROTOCOL = "dx150-edge-v1"
MAX_SEQ = 16384
DEFAULT_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def b64url_dec(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def http_post_json(url: str, obj: dict, timeout: float = 12.0) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(obj).encode(), method="POST",
        headers={"Content-Type": "application/json", "User-Agent": DEFAULT_UA,
                 "Referer": url.split("/api/")[0] + "/"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def http_get_bytes(url: str, timeout: float = 20.0, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


class Dx150Session:
    """单 (base, scope) 的一条 ECDH/AES-GCM 会话，过期自动重握手。"""

    def __init__(self, base: str, scope: str, timeout: float = 12.0):
        self.base, self.scope, self.timeout = base.rstrip("/"), scope, timeout
        self.endpoint = f"{self.base}/api/{scope}/request"
        self.info = self.kid = self.sid = None
        self.clock_offset = 0
        self.expires_at = 0.0
        self.seq = 0
        self.req_key = self.res_key = None
        self.priv = None
        # 同一 (base, scope) 的 hello、seq、nonce 和响应 AAD 必须作为整体串行，
        # 否则线程池并发下会互相覆盖会话状态，造成序号重复或解密失败。
        self._lock = threading.RLock()

    def _fresh(self) -> bool:
        return (self.req_key is not None and self.seq < MAX_SEQ
                and self.expires_at > time.time() + 5)

    def hello(self):
        self.priv = ec.generate_private_key(ec.SECP256R1())
        client_pub = self.priv.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        h = http_post_json(self.endpoint,
                           {"v": 1, "type": "hello", "client_pub": b64url(client_pub)},
                           self.timeout)
        if h.get("type") != "hello":
            raise RuntimeError(f"dx150 握手失败: {h}")
        self.kid, self.sid = h["kid"], h["sid"]
        server_pub = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), b64url_dec(h["server_pub"]))
        shared = self.priv.exchange(ec.ECDH(), server_pub)
        salt = b64url_dec(h["salt"])
        self.info = "\n".join([PROTOCOL, self.scope, h["site"], self.kid, self.sid])

        def derive(direction: str) -> bytes:
            return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                        info=(self.info + "\n" + direction).encode()).derive(shared)

        self.req_key, self.res_key = derive("req"), derive("res")
        local = time.time()
        self.clock_offset = int(h["server_time"]) - int(local)
        self.expires_at = local + (int(h["expires_at"]) - int(h["server_time"]))
        self.seq = 0

    @staticmethod
    def _nonce(seq: int) -> bytes:
        iv = bytearray(12)
        iv[8:12] = seq.to_bytes(4, "big")
        return bytes(iv)

    def call(self, method: str, path: str, body: bytes = b"", token: str = "") -> dict:
        # RLock 允许 session_expired 分支在本线程内重握手并重试。
        with self._lock:
            return self._call_locked(method, path, body, token)

    def _call_locked(self, method: str, path: str, body: bytes = b"", token: str = "") -> dict:
        if not self._fresh():
            self.hello()
        self.seq += 1
        seq, ts, nonce = self.seq, int(time.time()) + self.clock_offset, self._nonce(self.seq)
        packet = {"request": {"method": method, "path": path,
                              "body": base64.b64encode(body).decode(), "content_type": ""}}
        if token:
            packet["authorization"] = "Bearer " + token
        aad_req = "\n".join([self.info, "req", str(seq), str(ts)]).encode()
        ct = AESGCM(self.req_key).encrypt(nonce, json.dumps(packet).encode(), aad_req)
        out = http_post_json(self.endpoint, {"v": 1, "type": "call", "kid": self.kid,
                                             "sid": self.sid, "seq": seq, "ts": ts,
                                             "ciphertext": b64url(ct)}, self.timeout)
        if out.get("error") == "session_expired":
            self.hello()
            return self.call(method, path, body, token)
        if out.get("type") != "result" or out.get("seq") != seq:
            raise RuntimeError(f"dx150 响应不匹配: {str(out)[:120]}")
        aad_res = "\n".join([self.info, "res", str(seq), str(ts)]).encode()
        plain = AESGCM(self.res_key).decrypt(nonce, b64url_dec(out["ciphertext"]), aad_res)
        inner = json.loads(plain.decode())
        raw = base64.b64decode(inner["body"]) if inner.get("body") else b""
        return {"http_status": inner["status"],
                "json": json.loads(raw.decode()) if raw else None}


class Dx150Client:
    """多 base 故障转移 + (base,scope) 会话缓存。线程安全。"""

    def __init__(self, bases: list[str], timeout: float = 12.0):
        if not bases:
            raise ValueError("bases 不能为空")
        self.bases = bases
        self.timeout = timeout
        self._sessions: dict[str, Dx150Session] = {}
        self._good_base: str | None = None
        # 仅保护注册表与首选镜像，不在此锁内执行网络 IO；真正的会话调用
        # 由每个 Dx150Session 自己的锁串行，避免不同 scope 互相阻塞。
        self._lock = threading.RLock()

    def call(self, scope: str, method: str, path: str, *, retries: int = 1) -> dict:
        import urllib.error
        with self._lock:
            good = self._good_base
        order = ([good] if good in self.bases else []) + \
                [b for b in self.bases if b != good]
        last_exc = None
        for base in order:
            key = f"{base}|{scope}"
            sess = None
            try:
                with self._lock:
                    sess = self._sessions.get(key)
                    if sess is None:
                        sess = Dx150Session(base, scope, self.timeout)
                        self._sessions[key] = sess
                r = sess.call(method, path)
                with self._lock:
                    self._good_base = base
                return r
            except (urllib.error.URLError, TimeoutError, ConnectionError,
                    RuntimeError, OSError) as e:
                last_exc = e
                with self._lock:
                    # 只淘汰本次创建的会话，避免清掉另一线程刚重建的新会话。
                    if sess is not None and self._sessions.get(key) is sess:
                        self._sessions.pop(key, None)
                time.sleep(0.4)
        raise RuntimeError(f"dx150 全部镜像失败: {last_exc}")

"""后台管理入口的鉴权。

设计要点（对应"页面可能公网分享，必须保证管理入口安全"）：

* 密码以 **PBKDF2-HMAC-SHA256 加盐哈希** 存放在数据库 `app_settings`
  （键 `admin.password_hash`），不写进代码、不写进镜像；备份文件里带的是哈希，
  不是明文。哈希值里带算法与迭代次数，方便以后升级参数时平滑迁移。
* 环境变量 `BYD_ADMIN_PASSWORD` 只在「数据库里还没有密码」时做**一次性初始化**。
  之后以在后台修改的密码为准 —— 这样容器重启、数据库恢复后密码都还在。
* 登录成功后签发一个不透明令牌，存在**服务端内存**里：
  - 不落盘，容器重启即失效（重启后需要重新登录，符合预期）；
  - 带过期时间，默认 2 小时；
  - 用 `secrets.compare_digest` 做常数时间比较，避免计时侧信道。
* 密码校验带失败计数与冷却，防止被暴力猜。
"""

from __future__ import annotations

import hashlib
import ipaddress
import secrets
import threading
import time
from dataclasses import dataclass

from sqlalchemy.orm import Session

from .. import config
from . import settings_store

# 令牌有效期（秒）
TOKEN_TTL = 2 * 60 * 60
# 连续失败多少次后锁定
MAX_FAILURES = 5
# 锁定时长（秒）
LOCK_SECONDS = 5 * 60
# 不同来源连续失败达到上限时短暂冻结登录，挡住换 IP 拖垮 PBKDF2 的请求。
GLOBAL_MAX_FAILURES = 100
GLOBAL_LOCK_SECONDS = 30
# 内存里的来源桶上限；超过后清掉最久未活动的未锁定桶。
MAX_CLIENT_BUCKETS = 4096

# 密码哈希参数
PBKDF2_ALGO = "pbkdf2_sha256"
PBKDF2_ROUNDS = 240_000
SALT_BYTES = 16
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 200

PASSWORD_HASH_KEY = "admin.password_hash"


@dataclass
class _Session:
    expires_at: float


@dataclass
class _Throttle:
    failures: int = 0
    locked_until: float = 0.0
    last_seen: float = 0.0
    in_flight: int = 0


_tokens: dict[str, _Session] = {}
_throttle = _Throttle()
_clients: dict[str, _Throttle] = {}
_lock = threading.RLock()
_auth_generation = 0
#: PBKDF2 校验的并发闸门；全局状态锁只保护短临界区，不包住哈希计算。
_verify_slots = threading.BoundedSemaphore(4)


def client_key(request) -> str:
    """按真实来源分桶；仅部署在自己的反向代理后才能信任转发头。

    Lucky 等反向代理必须覆盖（而不是透传）客户端自带的转发头，或在代理后
    追加真实来源。取最后一个合法地址：它是离应用最近的可信代理写入的值。
    不信任代理时忽略 X-Forwarded-For，否则任何人都能伪造它绕过限速。
    """
    host = ""
    if config.trust_proxy_headers():
        forwarded = request.headers.get("x-forwarded-for", "")
        for part in reversed(forwarded.split(",")):
            try:
                host = str(ipaddress.ip_address(part.strip()))
                break
            except ValueError:
                continue
    if not host:
        host = request.client.host if request.client else "unknown"
    return hashlib.sha256(host.encode("utf-8")).hexdigest()[:24]


# --------------------------------------------------------------------------
# 密码哈希
# --------------------------------------------------------------------------


def _derive(password: str, salt: bytes, rounds: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, rounds)


def hash_password(password: str) -> str:
    """生成 `pbkdf2_sha256$轮数$盐$摘要` 形式的哈希串。"""
    salt = secrets.token_bytes(SALT_BYTES)
    digest = _derive(password, salt, PBKDF2_ROUNDS)
    return f"{PBKDF2_ALGO}${PBKDF2_ROUNDS}${salt.hex()}${digest.hex()}"


def verify_password_hash(password: str, stored: str | None) -> bool:
    """校验密码与已存储的哈希是否匹配（常数时间比较）。"""
    if not stored:
        return False
    try:
        algo, rounds_text, salt_hex, digest_hex = stored.split("$")
        if algo != PBKDF2_ALGO:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        rounds = int(rounds_text)
    except (ValueError, AttributeError):
        return False
    candidate = _derive(password, salt, rounds)
    return secrets.compare_digest(candidate, expected)


# --------------------------------------------------------------------------
# 初始化 / 状态
# --------------------------------------------------------------------------


def stored_hash(session: Session) -> str | None:
    return settings_store.get(session, PASSWORD_HASH_KEY)


def configured(session: Session) -> bool:
    """后台管理是否已具备可用的密码（数据库哈希，或尚未初始化的环境变量种子）。"""
    if stored_hash(session):
        return True
    return config.admin_password() is not None


def ensure_bootstrap(session: Session) -> str | None:
    """首次启动时把环境变量里的密码转成哈希存进数据库。

    返回一句日志文案；不需要初始化时返回 None。
    """
    if stored_hash(session):
        return None
    seed = config.admin_password()
    if not seed:
        return None
    settings_store.set(session, PASSWORD_HASH_KEY, hash_password(seed))
    session.commit()
    return "已用环境变量 BYD_ADMIN_PASSWORD 初始化后台管理密码（后续改动请到后台「系统设置」）"


def password_matches(session: Session, password: str) -> bool:
    """校验密码：优先数据库哈希；数据库还没哈希时退回环境变量种子。"""
    stored = stored_hash(session)
    if stored:
        return verify_password_hash(password, stored)
    seed = config.admin_password()
    if seed is None:
        return False
    return secrets.compare_digest(password or "", seed)


# --------------------------------------------------------------------------
# 登录 / 令牌
# --------------------------------------------------------------------------


def _prune() -> None:
    now = time.time()
    for token in [key for key, session in _tokens.items() if session.expires_at <= now]:
        _tokens.pop(token, None)


def locked_seconds_left() -> int:
    """全局保护剩余秒数（未锁定时为 0）。"""
    with _lock:
        remaining = _throttle.locked_until - time.time()
        return int(remaining) if remaining > 0 else 0


def _client_wait(key: str, now: float) -> int:
    state = _clients.get(key)
    if not state:
        return 0
    if state.locked_until > now:
        return int(state.locked_until - now) or 1
    if state.locked_until:
        # 一个完整冷却期过去后才重新计数，避免永久封锁一个来源。
        state.locked_until = 0.0
        state.failures = 0
    return 0


def _prune_clients(now: float) -> None:
    if len(_clients) <= MAX_CLIENT_BUCKETS:
        return
    # 先清最久未活动的未锁定桶；极端情况下仍超限时也要限制内存占用。
    ordered = sorted(
        _clients.items(),
        key=lambda item: (item[1].locked_until > now, item[1].last_seen),
    )
    for key, _ in ordered[:len(_clients) - MAX_CLIENT_BUCKETS]:
        _clients.pop(key, None)


def client_locked_seconds(key: str) -> int:
    with _lock:
        return _client_wait(key, time.time())


def login(session: Session, password: str, client_key: str = "local") -> dict:
    """校验密码并签发令牌。

    返回 {"ok": bool, "token": str|None, "message": str, "retry_after": int}
    """
    if not configured(session):
        return {
            "ok": False,
            "token": None,
            "message": "后台管理入口未启用（数据库与环境变量都没有配置密码）",
            "retry_after": 0,
        }

    with _lock:
        now = time.time()
        _prune_clients(now)
        state = _clients.setdefault(client_key, _Throttle(last_seen=now))
        state.last_seen = now
        wait = locked_seconds_left() or _client_wait(client_key, now)
        if wait:
            return {
                "ok": False,
                "token": None,
                "message": f"密码错误次数过多，请 {wait} 秒后再试",
                "retry_after": wait,
            }
        # 给正在校验的并发请求预留名额，防止无限并发同时通过“尚未失败”的预检查。
        if state.failures + state.in_flight >= MAX_FAILURES:
            return {
                "ok": False,
                "token": None,
                "message": f"密码错误次数过多，请 {LOCK_SECONDS} 秒后再试",
                "retry_after": LOCK_SECONDS,
            }
        state.in_flight += 1
        generation = _auth_generation

    try:
        # PBKDF2 在全局状态锁外执行；并发闸门限制资源占用。
        with _verify_slots:
            password_ok = password_matches(session, password or "")
    except BaseException:
        with _lock:
            state.in_flight = max(0, state.in_flight - 1)
        raise

    with _lock:
        state.in_flight = max(0, state.in_flight - 1)
        # 校验期间若密码已变更/测试重置，不能再用旧凭据签发新令牌。
        if generation != _auth_generation or _clients.get(client_key) is not state:
            return {
                "ok": False, "token": None,
                "message": "登录状态已变化，请重新登录", "retry_after": 0,
            }
        now = time.time()
        if not password_ok:
            state.failures += 1
            _throttle.failures += 1
            if _throttle.failures >= GLOBAL_MAX_FAILURES:
                _throttle.locked_until = now + GLOBAL_LOCK_SECONDS
                _throttle.failures = 0
            if state.failures >= MAX_FAILURES:
                state.locked_until = now + LOCK_SECONDS
                state.failures = 0
                return {
                    "ok": False,
                    "token": None,
                    "message": f"密码错误次数过多，已锁定 {LOCK_SECONDS // 60} 分钟",
                    "retry_after": LOCK_SECONDS,
                }
            left = MAX_FAILURES - state.failures
            return {"ok": False, "token": None, "message": f"密码错误（还可尝试 {left} 次）", "retry_after": 0}

        state.failures = 0
        state.locked_until = 0.0
        _throttle.failures = 0
        _throttle.locked_until = 0.0
        _prune()
        token = secrets.token_urlsafe(32)
        _tokens[token] = _Session(expires_at=now + TOKEN_TTL)
        return {"ok": True, "token": token, "message": "登录成功", "retry_after": 0}


def change_password(session: Session, old_password: str, new_password: str) -> str:
    """修改后台管理密码（写入数据库哈希，立即生效）。

    成功后把现有令牌全部作废，避免旧会话继续持有权限。
    """
    global _auth_generation
    with _lock:
        if not configured(session):
            raise ValueError("后台管理入口未启用（未配置密码）")
        if not password_matches(session, old_password or ""):
            raise ValueError("当前密码不正确")

        cleaned = (new_password or "").strip()
        if len(cleaned) < MIN_PASSWORD_LEN:
            raise ValueError(f"新密码至少 {MIN_PASSWORD_LEN} 位")
        if len(cleaned) > MAX_PASSWORD_LEN:
            raise ValueError(f"新密码最长 {MAX_PASSWORD_LEN} 位")
        if secrets.compare_digest(cleaned, old_password or ""):
            raise ValueError("新密码不能与当前密码相同")

        settings_store.set(session, PASSWORD_HASH_KEY, hash_password(cleaned))
        session.commit()
        _tokens.clear()
        _clients.clear()
        _throttle.failures = 0
        _throttle.locked_until = 0.0
        _auth_generation += 1
    return "密码已更新，请用新密码重新登录"


def revoke_all_sessions() -> None:
    """立即使全部内存管理员令牌失效（恢复数据库等高危操作后调用）。"""
    with _lock:
        _tokens.clear()


def verify(token: str | None) -> bool:
    """校验令牌是否有效。"""
    if not token:
        return False
    with _lock:
        session = _tokens.get(token)
        if session is None:
            return False
        if session.expires_at <= time.time():
            _tokens.pop(token, None)
            return False
        return True


def logout(token: str | None) -> None:
    if token:
        with _lock:
            _tokens.pop(token, None)


def status(session: Session, token: str | None) -> dict:
    """给前端判断当前状态用。"""
    return {
        "enabled": configured(session),
        "authenticated": verify(token),
        "token_ttl": TOKEN_TTL,
        "locked_seconds": locked_seconds_left(),
        "min_password_len": MIN_PASSWORD_LEN,
    }


def reset_for_tests() -> None:
    """清空内存状态（仅测试用）。"""
    global _auth_generation
    _tokens.clear()
    _clients.clear()
    _throttle.failures = 0
    _throttle.last_seen = 0.0
    _throttle.locked_until = 0.0
    _auth_generation += 1

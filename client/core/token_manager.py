"""线程安全的访问/刷新令牌管理：临近过期主动续期，401 单飞刷新。"""
import base64
import json
import threading
import time
from typing import Callable, Optional, Tuple

from core import api
from util import credentials
from util.device import get_device_id


def _access_expiry(token: str) -> Optional[float]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        payload = parts[1] + "=" * (-len(parts[1]) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        exp = data.get("exp")
        return float(exp) if exp is not None else None
    except Exception:
        return None


class TokenManager:
    REFRESH_MARGIN_SECONDS = 120

    def __init__(self, on_auth_expired: Optional[Callable[[], None]] = None,
                 remember_provider: Optional[Callable[[], bool]] = None,
                 device_id_provider: Optional[Callable[[], str]] = None,
                 on_tokens_updated: Optional[Callable[[Optional[str]], None]] = None):
        self._lock = threading.RLock()
        self._access_token = None
        self._refresh_token = None
        self._username = None
        self._on_auth_expired = on_auth_expired
        self._remember_provider = remember_provider
        self._device_id_provider = device_id_provider or get_device_id
        self._on_tokens_updated = on_tokens_updated

    def _notify(self):
        if self._on_tokens_updated is not None:
            try:
                self._on_tokens_updated(self._access_token)
            except Exception:
                pass

    @property
    def access_token(self) -> Optional[str]:
        with self._lock:
            return self._access_token

    @property
    def refresh_token(self) -> Optional[str]:
        with self._lock:
            return self._refresh_token

    @property
    def username(self) -> Optional[str]:
        with self._lock:
            return self._username

    def _persist(self, refresh_token: Optional[str]) -> None:
        username = self._username
        if not username:
            return
        remember = (self._remember_provider() if self._remember_provider
                    else credentials.is_auto_login())
        if remember and refresh_token:
            credentials.save_refresh_token(username, refresh_token)
        else:
            credentials.clear_refresh_token(username)

    def set_tokens(self, access_token: str, refresh_token: Optional[str],
                   username: str = None, remember: Optional[bool] = None) -> None:
        with self._lock:
            self._access_token = access_token
            self._refresh_token = refresh_token or self._refresh_token
            if username:
                self._username = username
            if remember is None:
                self._persist(self._refresh_token)
            elif remember and self._refresh_token:
                credentials.save_refresh_token(self._username, self._refresh_token)
            elif self._username:
                credentials.clear_refresh_token(self._username)
        self._notify()

    def load_persisted(self, username: str) -> bool:
        token = credentials.get_refresh_token(username)
        with self._lock:
            if not token:
                return False
            self._username = username
            self._refresh_token = token
            return True

    def clear(self, revoke: bool = False) -> None:
        with self._lock:
            access = self._access_token
            refresh = self._refresh_token
            username = self._username
            self._access_token = None
            self._refresh_token = None
            self._username = None
        self._notify()
        if username:
            credentials.clear_refresh_token(username)
        if revoke and access:
            api.api_logout(access, refresh, self._device_id_provider())

    def _needs_refresh(self) -> bool:
        if not self._access_token:
            return bool(self._refresh_token)
        exp = _access_expiry(self._access_token)
        return exp is not None and exp - time.time() <= self.REFRESH_MARGIN_SECONDS

    def refresh(self) -> Optional[str]:
        """主动刷新；失败清空状态并触发登录过期回调。"""
        with self._lock:
            raw = self._refresh_token
            if not raw:
                return None
            ok, access, refreshed = api.api_refresh(raw, self._device_id_provider())
            if ok and access:
                self._access_token = access
                if refreshed:
                    self._refresh_token = refreshed
                    self._persist(refreshed)
                self._notify()
                return access
            self._access_token = None
            self._refresh_token = None
            username = self._username
            self._username = None
        if username:
            credentials.clear_refresh_token(username)
        if self._on_auth_expired is not None:
            try:
                self._on_auth_expired()
            except Exception:
                pass
        return None

    def get_access_token(self) -> Optional[str]:
        with self._lock:
            token = self._access_token
            needs = self._needs_refresh()
        if needs:
            return self.refresh()
        return token

    def handle_401(self, failed_token: str = None, force: bool = False) -> Optional[str]:
        """401 时单飞刷新；只有失败令牌仍是当前令牌才刷新。"""
        with self._lock:
            if not force and failed_token and self._access_token != failed_token:
                return self._access_token
            if not self._refresh_token:
                self._access_token = None
                username = self._username
                self._username = None
                if username:
                    credentials.clear_refresh_token(username)
                if self._on_auth_expired is not None:
                    try:
                        self._on_auth_expired()
                    except Exception:
                        pass
                return None
        return self.refresh()

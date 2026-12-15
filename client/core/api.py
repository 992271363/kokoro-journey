import os
import sys
import time
from pathlib import Path
import requests
from dotenv import load_dotenv
from typing import List, Dict, Any, Optional, Tuple
from enum import Enum
from core.http_client import get_session

if getattr(sys, "frozen", False):
    # 冻结版唯一正式配置：安装目录下的 .env。
    # 不再读取/生成 %LOCALAPPDATA%\Kokoro Journey\.env，避免旧的错误配置覆盖随包配置。
    _env_path = Path(sys.executable).resolve().parent / ".env"
else:
    _env_path = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(_env_path)
BASE_URL = os.getenv("BASE_URL", "http://127.0.0.1").rstrip('/')
print(f"[Config] BASE_URL={BASE_URL} (env={_env_path if _env_path.exists() else '未找到，使用默认'})")
API_URL = f"{BASE_URL}/api"

LOGIN_RETRY_ATTEMPTS = 3
SYNC_RETRY_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = (0.5, 1.5)


#定义一个清晰的登录状态枚举
class LoginStatus(Enum):
    SUCCESS = 0
    INVALID_CREDENTIALS = 1 # 用户名或密码无效
    NETWORK_ERROR = 2       # 网络问题，如无法连接、超时
    UNKNOWN_ERROR = 3       # 其他未知错误


def _pause_before_retry(attempt: int) -> None:
    if attempt < len(RETRY_BACKOFF_SECONDS):
        time.sleep(RETRY_BACKOFF_SECONDS[attempt])


def api_login(username: str, password: str) -> Tuple[LoginStatus, Optional[str]]:
    """
    调用后端接口进行登录，并返回详细的状态。

    Returns:
        一个元组 (LoginStatus, token)，其中 token 只在成功时有效。
    """
    login_url = f"{API_URL}/auth/token"

    for attempt in range(LOGIN_RETRY_ATTEMPTS):
        try:
            response = get_session().post(
                login_url,
                data={"username": username, "password": password},
                timeout=10
            )
        except requests.exceptions.RequestException as e:
            if attempt + 1 < LOGIN_RETRY_ATTEMPTS:
                _pause_before_retry(attempt)
                continue
            print(f"登录API请求失败，底层网络错误: {e}")
            return (LoginStatus.NETWORK_ERROR, None)

        status = response.status_code
        if status in (400, 401):
            return (LoginStatus.INVALID_CREDENTIALS, None)
        if status >= 500:
            if attempt + 1 < LOGIN_RETRY_ATTEMPTS:
                _pause_before_retry(attempt)
                continue
            print(f"登录API请求失败，服务器错误: HTTP {status}")
            return (LoginStatus.NETWORK_ERROR, None)

        try:
            response.raise_for_status()
        except requests.exceptions.HTTPError as e:
            print(f"登录API请求失败，HTTP 错误: {e}")
            return (LoginStatus.NETWORK_ERROR, None)

        try:
            payload = response.json()
        except ValueError:
            print("登录API响应不是合法 JSON")
            return (LoginStatus.UNKNOWN_ERROR, None)
        if not isinstance(payload, dict):
            print("登录API响应格式不正确")
            return (LoginStatus.UNKNOWN_ERROR, None)

        access_token = payload.get("access_token")
        if access_token:
            return (LoginStatus.SUCCESS, access_token)

        # 成功响应但没有 token，视为未知错误
        print(f"登录API响应成功，但响应体中缺少 'access_token': {response.text}")
        return (LoginStatus.UNKNOWN_ERROR, None)

    return (LoginStatus.NETWORK_ERROR, None)


def send_data_to_api(data_list: List[Dict[str, Any]], endpoint: str, token: str,
                     timeout: int = 30, on_auth_expired=None,
                     device_id: Optional[str] = None) -> bool:
    if not data_list:
        return True

    target_url = f"{API_URL}/{endpoint.lstrip('/')}"
    headers = {"Authorization": f"Bearer {token}"}
    if device_id:
        headers["X-Device-Id"] = device_id

    for attempt in range(SYNC_RETRY_ATTEMPTS):
        try:
            response = get_session().post(
                target_url, json=data_list, headers=headers, timeout=timeout)
        except requests.exceptions.RequestException as e:
            if attempt + 1 < SYNC_RETRY_ATTEMPTS:
                _pause_before_retry(attempt)
                continue
            print(f"发送数据到 {endpoint} 失败: {e}")
            return False

        if response.status_code == 401:
            if on_auth_expired is not None:
                try:
                    on_auth_expired()
                except Exception:
                    pass
            print(f"发送数据到 {endpoint} 失败: 登录已过期")
            return False
        if response.status_code >= 500:
            if attempt + 1 < SYNC_RETRY_ATTEMPTS:
                _pause_before_retry(attempt)
                continue
            print(f"发送数据到 {endpoint} 失败: HTTP {response.status_code}")
            return False
        if response.status_code >= 400:
            print(f"发送数据到 {endpoint} 失败: HTTP {response.status_code}")
            return False

        print(f"成功发送 {len(data_list)} 条数据到 {endpoint}")
        return True

    return False


def get_data_from_api(endpoint: str, token: str,
                      params: Optional[Dict[str, Any]] = None,
                      timeout: int = 30, on_auth_expired=None,
                      device_id: Optional[str] = None
                      ) -> Tuple[bool, Any, int]:
    target_url = f"{API_URL}/{endpoint.lstrip('/')}"
    headers = {"Authorization": f"Bearer {token}"}
    if device_id:
        headers["X-Device-Id"] = device_id

    last_status = 0
    for attempt in range(SYNC_RETRY_ATTEMPTS):
        try:
            response = get_session().get(
                target_url, params=params, headers=headers, timeout=timeout)
        except requests.exceptions.RequestException as e:
            if attempt + 1 < SYNC_RETRY_ATTEMPTS:
                _pause_before_retry(attempt)
                continue
            print(f"从 {endpoint} 获取数据失败: {e}")
            return False, None, last_status

        last_status = response.status_code
        if response.status_code == 401:
            if on_auth_expired is not None:
                try:
                    on_auth_expired()
                except Exception:
                    pass
            print(f"从 {endpoint} 获取数据失败: 登录已过期")
            return False, None, last_status
        if response.status_code >= 500:
            if attempt + 1 < SYNC_RETRY_ATTEMPTS:
                _pause_before_retry(attempt)
                continue
            return False, None, last_status
        if response.status_code >= 400:
            return False, None, last_status

        try:
            return True, response.json(), last_status
        except ValueError:
            return False, None, last_status

    return False, None, last_status

"""Telegram login service used by the web admin.

Supports the classic phone + code flow and Telegram's official QR login flow
(auth.exportLoginToken / auth.importLoginToken).
"""

import asyncio
import base64
import os
import sqlite3
import time
from typing import Any, Dict, Optional

import pyrogram
from loguru import logger
from pyrogram import raw
from pyrogram.errors import (
    BadRequest,
    FloodWait,
    PhoneMigrate,
    SessionPasswordNeeded,
    UserMigrate,
)


class AuthService:
    """Manage Telegram authorization without interactive terminal input."""

    SESSION_NAME = "media_downloader"

    def __init__(self, app):
        self.app = app
        self.loop = app.loop
        self._client: Optional[pyrogram.Client] = None
        self._lock = asyncio.Lock()
        self._phone_number: Optional[str] = None
        self._phone_code_hash: Optional[str] = None
        self._qr_state: Dict[str, Any] = {}
        self._last_user: Optional[Dict[str, Any]] = None
        # None = not checked yet, True = Telegram accepted the session,
        # False = session data exists but Telegram rejected it.
        self._account_valid: Optional[bool] = None
        self._invalid_reason: str = ""

    # ------------------------------------------------------------------
    # session state
    # ------------------------------------------------------------------
    def _session_path(self) -> str:
        return os.path.join(self.app.session_file_path, self.SESSION_NAME + ".session")

    def session_info(self) -> Dict[str, Any]:
        """Read session authorization state directly from SQLite."""
        path = self._session_path()
        if not os.path.exists(path):
            return {"authorized": False, "reason": "no_session"}
        try:
            conn = sqlite3.connect(path)
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT dc_id, api_id, user_id, is_bot FROM sessions LIMIT 1"
            ).fetchone()
            conn.close()
        except Exception as exc:  # pragma: no cover - corrupted session file
            return {"authorized": False, "reason": str(exc)}

        if not row or not row["user_id"]:
            return {"authorized": False, "reason": "not_authorized"}
        return {
            "authorized": True,
            "user_id": row["user_id"],
            "is_bot": bool(row["is_bot"]),
            "dc_id": row["dc_id"],
        }

    def is_authorized(self) -> bool:
        return bool(self.session_info().get("authorized"))

    @classmethod
    def clear_session_files(cls, app) -> None:
        """Remove local Telegram user session files."""
        for suffix in ("", "-journal", "-wal", "-shm"):
            path = os.path.join(
                app.session_file_path, cls.SESSION_NAME + ".session" + suffix
            )
            if os.path.exists(path):
                try:
                    os.remove(path)
                    logger.info(f"Removed session file: {path}")
                except OSError as exc:
                    logger.warning(f"Could not remove session file {path}: {exc}")

    def status(self) -> Dict[str, Any]:
        info = self.session_info()
        # A session file alone is not proof of authorization: Telegram may have
        # revoked it. Once rejected, keep reporting the invalid state until a
        # fresh login succeeds.
        if self._account_valid is False:
            info["authorized"] = False
            info["reason"] = self._invalid_reason or "session_expired"
        if info.get("authorized") and self._last_user:
            info["user"] = self._last_user
        # account_valid reflects whether Telegram actually accepted the session
        # at startup. Before the client connects it is unknown (None); if the
        # session file has data but Telegram rejects it, it becomes False.
        info["account_valid"] = self._account_valid
        info["invalid_reason"] = self._invalid_reason
        info["qr_active"] = bool(self._qr_state.get("url"))
        return info

    def set_account(self, user, valid: bool = True) -> None:
        """Record the account returned by Telegram after a live validation."""
        self._account_valid = bool(valid)
        if user is not None:
            self._last_user = self._user_dict(user)

    def invalidate_account(self, reason: str = "session_expired") -> None:
        """Mark the stored session as rejected by Telegram."""
        self._account_valid = False
        self._last_user = None
        self._invalid_reason = reason

    # ------------------------------------------------------------------
    # client management
    # ------------------------------------------------------------------
    def _make_client(self) -> pyrogram.Client:
        return pyrogram.Client(
            self.SESSION_NAME,
            api_id=self.app.api_id,
            api_hash=self.app.api_hash,
            proxy=self.app.proxy,
            workdir=self.app.session_file_path,
            no_updates=True,
        )

    async def _get_client(self) -> pyrogram.Client:
        async with self._lock:
            if self._client is None:
                self._client = self._make_client()
                await self._client.connect()
            return self._client

    async def close(self) -> None:
        async with self._lock:
            if self._client is not None:
                try:
                    await self._client.terminate()
                except Exception:
                    pass
                self._client = None
            self._qr_state.clear()

    async def wait_for_authorization(self, poll_interval: int = 2) -> Dict[str, Any]:
        """Block until a web login completes or the app is stopped."""
        while self.app.is_running and not self.is_authorized():
            await asyncio.sleep(poll_interval)
        return self.status()

    @staticmethod
    def _user_dict(user) -> Dict[str, Any]:
        return {
            "id": getattr(user, "id", None),
            "first_name": getattr(user, "first_name", ""),
            "last_name": getattr(user, "last_name", ""),
            "username": getattr(user, "username", ""),
            "phone": getattr(user, "phone_number", ""),
            "is_bot": bool(getattr(user, "is_bot", False)),
        }

    async def _finish_login(self, client: pyrogram.Client, user) -> Dict[str, Any]:
        user_id = getattr(user, "id", None)
        if not user_id:
            raise RuntimeError("Telegram did not return an authorized user")

        await client.storage.user_id(user_id)
        await client.storage.is_bot(False)
        self._last_user = self._user_dict(user)
        self._account_valid = True
        self._invalid_reason = ""
        self._qr_state.clear()
        self._phone_number = None
        self._phone_code_hash = None
        logger.success(f"Telegram login succeeded: user_id={user_id}")
        return {"authorized": True, "user": self._last_user}

    # ------------------------------------------------------------------
    # phone + code
    # ------------------------------------------------------------------
    async def phone_send_code(self, phone_number: str) -> Dict[str, Any]:
        phone_number = (phone_number or "").strip()
        if not phone_number:
            raise ValueError("phone_number is required")

        client = await self._get_client()
        try:
            sent = await client.send_code(phone_number)
        except (PhoneMigrate, UserMigrate) as exc:
            raise RuntimeError("账号所在数据中心已迁移，请重试") from exc
        except FloodWait as exc:
            raise RuntimeError(f"操作过于频繁，请 {exc.value} 秒后重试") from exc

        self._phone_number = phone_number
        self._phone_code_hash = sent.phone_code_hash
        return {
            "sent": True,
            "type": str(sent.type),
            "hint": getattr(sent, "hint", "") or "",
        }

    async def phone_verify(
        self, code: str, password: Optional[str] = None
    ) -> Dict[str, Any]:
        if not self._phone_number or not self._phone_code_hash:
            raise RuntimeError("请先请求验证码")

        client = await self._get_client()
        user = None
        try:
            try:
                user = await client.sign_in(
                    self._phone_number, self._phone_code_hash, str(code).strip()
                )
            except SessionPasswordNeeded:
                if not password:
                    return {"need_password": True, "hint": await client.get_password_hint()}
                user = await client.check_password(password)
        except FloodWait as exc:
            raise RuntimeError(f"操作过于频繁，请 {exc.value} 秒后重试") from exc
        except BadRequest as exc:
            raise RuntimeError(f"验证码错误或已过期：{exc.MESSAGE}") from exc

        if user is False or not hasattr(user, "id"):
            raise RuntimeError("该手机号尚未注册 Telegram，请先在手机端注册")

        return await self._finish_login(client, user)

    # ------------------------------------------------------------------
    # official QR login
    # ------------------------------------------------------------------
    async def _export_token(self, client: pyrogram.Client):
        return await client.invoke(
            raw.functions.auth.ExportLoginToken(
                api_id=int(self.app.api_id),
                api_hash=str(self.app.api_hash),
                except_ids=[],
            )
        )

    async def qr_start(self) -> Dict[str, Any]:
        client = await self._get_client()

        for attempt in range(3):
            try:
                result = await self._export_token(client)
            except FloodWait as exc:
                raise RuntimeError(f"操作过于频繁，请 {exc.value} 秒后重试") from exc
            except BadRequest as exc:
                raise RuntimeError(f"二维码登录失败：{exc.MESSAGE}") from exc

            if isinstance(result, raw.types.auth.LoginTokenSuccess):
                return await self._finish_login(client, result.authorization.user)

            if isinstance(result, raw.types.auth.LoginTokenMigrateTo):
                raise RuntimeError(
                    f"二维码登录需要切换到 DC{result.dc_id}，请重试"
                )

            if isinstance(result, raw.types.auth.LoginToken):
                token_b64 = base64.urlsafe_b64encode(result.token).decode().rstrip("=")
                self._qr_state = {
                    "url": f"tg://login?token={token_b64}",
                    "web_url": f"https://t.me/login/{token_b64}",
                    "expires_at": result.expires,
                    "updated_at": time.time(),
                    "status": "waiting",
                }
                return {
                    "url": self._qr_state["url"],
                    "web_url": self._qr_state["web_url"],
                    "expires_at": result.expires,
                    "status": "waiting",
                }

        raise RuntimeError("无法获取二维码登录令牌")

    async def qr_status(self) -> Dict[str, Any]:
        if not self._qr_state:
            return {"status": "none"}

        client = await self._get_client()
        try:
            result = await self._export_token(client)
        except FloodWait:
            return {"status": "waiting"}
        except BadRequest as exc:
            return {"status": "error", "message": exc.MESSAGE}

        if isinstance(result, raw.types.auth.LoginTokenSuccess):
            return await self._finish_login(client, result.authorization.user)

        if isinstance(result, raw.types.auth.LoginTokenMigrateTo):
            return {"status": "error", "message": f"需要切换到 DC{result.dc_id}，请重试"}

        if isinstance(result, raw.types.auth.LoginToken):
            token_b64 = base64.urlsafe_b64encode(result.token).decode().rstrip("=")
            if token_b64 not in self._qr_state.get("web_url", ""):
                self._qr_state.update(
                    {
                        "url": f"tg://login?token={token_b64}",
                        "web_url": f"https://t.me/login/{token_b64}",
                        "expires_at": result.expires,
                        "updated_at": time.time(),
                    }
                )
            return {
                "status": "waiting",
                "url": self._qr_state["url"],
                "web_url": self._qr_state["web_url"],
                "expires_at": result.expires,
            }

        return {"status": "waiting"}

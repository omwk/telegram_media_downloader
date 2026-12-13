"""Telegram login service used by the web admin.

Supports the classic phone + code flow and Telegram's official QR login flow
(auth.exportLoginToken / auth.importLoginToken).
"""

import asyncio
import base64
import os
import shutil
import sqlite3
import time
from typing import Any, Dict, Optional

import pyrogram
from loguru import logger
from pyrogram import raw
from pyrogram.session import Auth, Session
from pyrogram.errors import (
    BadRequest,
    FloodWait,
    PhoneMigrate,
    SessionPasswordNeeded,
    UserMigrate,
)


class AuthService:
    """Manage Telegram authorization without interactive terminal input."""

    # The login client uses its OWN temporary session file. The main downloader
    # client uses "media_downloader"; if both opened the same SQLite file at
    # once, concurrent writes caused "database is locked" crashes. After a
    # successful login the authorization is copied into the main session.
    SESSION_NAME = "media_downloader"
    LOGIN_SESSION_NAME = "media_downloader_login"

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
        """Main downloader session (authoritative authorization state)."""
        return os.path.join(self.app.session_file_path, self.SESSION_NAME + ".session")

    def _login_session_path(self) -> str:
        """Temporary session used only while logging in."""
        return os.path.join(
            self.app.session_file_path, self.LOGIN_SESSION_NAME + ".session"
        )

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
        """Remove local Telegram user session files (main + temporary login).

        Some sandboxed environments intercept ``os.remove`` (secure-delete
        hooks) and leave the stale, server-revoked session behind, which then
        poisons the next login. Fall back to renaming the file aside so the
        next client always starts from a clean session.
        """
        for name in (cls.SESSION_NAME, cls.LOGIN_SESSION_NAME):
            for suffix in ("", "-journal", "-wal", "-shm"):
                path = os.path.join(app.session_file_path, name + ".session" + suffix)
                if not os.path.exists(path):
                    continue
                try:
                    os.remove(path)
                    logger.info(f"Removed session file: {path}")
                    continue
                except OSError as exc:
                    logger.warning(f"Could not remove session file {path}: {exc}")
                # Fallback: move the stale file out of the way (rename is not
                # blocked by secure-delete hooks).
                try:
                    stale = f"{path}.stale.{int(time.time())}"
                    os.replace(path, stale)
                    logger.info(f"Renamed stale session to: {stale}")
                except OSError as exc2:
                    logger.warning(f"Could not rename stale session {path}: {exc2}")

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
            self.LOGIN_SESSION_NAME,
            api_id=self.app.api_id,
            api_hash=self.app.api_hash,
            proxy=self.app.proxy,
            workdir=self.app.session_file_path,
            no_updates=True,
        )

    async def _get_client(self) -> pyrogram.Client:
        async with self._lock:
            if self._client is not None and not self._client.is_connected:
                # A stale client (e.g. after logout / in-place restart) cannot
                # be used for RPCs; drop it and create a fresh one.
                try:
                    await self._client.terminate()
                except Exception:
                    pass
                try:
                    await self._client.storage.close()
                except Exception:
                    pass
                self._client = None
            if self._client is None:
                self._client = self._make_client()
                await self._client.connect()
            return self._client

    async def connectivity_ping(self) -> Dict[str, Any]:
        """Test Telegram reachability with the pre-login client.

        QR / phone login already talks to Telegram before the main downloader
        client exists, so the admin connectivity badge must not require a
        logged-in session. help.getConfig is a lightweight RPC that works on an
        unauthenticated client, which makes it suitable for this check.
        """
        started = time.perf_counter()
        try:
            client = await self._get_client()
            await client.invoke(raw.functions.help.GetConfig())
        except Exception as exc:
            reason = type(exc).__name__
            state = "flood_wait" if reason == "FloodWait" else "network_error"
            return {
                "ok": False,
                "state": state,
                "error": str(exc) or reason,
            }
        return {
            "ok": True,
            "state": "ok",
            "latency_ms": int(round((time.perf_counter() - started) * 1000)),
            "pre_login": True,
        }

    async def close(self) -> None:
        async with self._lock:
            if self._client is not None:
                try:
                    await self._client.terminate()
                except Exception:
                    pass
                # terminate() saves but does not close the SQLite connection;
                # on Windows that keeps the session file locked. Close it
                # explicitly so cleanup/rename can succeed at logout.
                try:
                    await self._client.storage.close()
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

    def _copy_login_to_main_session(self) -> None:
        """Replace the main session with the authorized temporary session.

        The login client writes to ``media_downloader_login.session``; the
        downloader client reads ``media_downloader.session``. Both must never
        open the same file at once. After login we copy the whole temporary
        session file over the main one so the *complete* schema (sessions,
        version, peers, usernames, update_state) and authorization carry over.
        """
        src = self._login_session_path()
        dst = self._session_path()
        if not os.path.exists(src):
            logger.warning("Login session file missing; authorization not copied")
            return
        try:
            # Verify the temporary session is fully authorized before copying.
            src_conn = sqlite3.connect(src)
            src_conn.row_factory = sqlite3.Row
            row = src_conn.execute(
                "SELECT dc_id, user_id, auth_key FROM sessions LIMIT 1"
            ).fetchone()
            src_conn.close()
            if not row or not row["user_id"] or not row["auth_key"]:
                logger.warning("Login session not fully authorized; nothing to copy")
                return

            # File-level copy keeps every table Pyrogram's FileStorage expects.
            for suffix in ("", "-journal", "-wal", "-shm"):
                p = dst + suffix
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            shutil.copy2(src, dst)
            logger.info(
                f"Copied authorized session to main file (dc={row['dc_id']}, "
                f"user={row['user_id']})"
            )
        except Exception as exc:
            logger.warning(f"Could not copy login session to main file: {exc}")

    async def _finish_login(self, client: pyrogram.Client, user) -> Dict[str, Any]:
        user_id = getattr(user, "id", None)
        if not user_id:
            raise RuntimeError("Telegram did not return an authorized user")

        await client.storage.user_id(user_id)
        await client.storage.is_bot(False)
        await client.storage.date(int(time.time()))
        # Persist the temporary session before copying it to the main file.
        await client.storage.save()
        self._copy_login_to_main_session()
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

    async def _switch_dc(self, client: pyrogram.Client, dc_id: int) -> None:
        """Reconnect the auth client to ``dc_id`` and negotiate a fresh key.

        This mirrors Pyrogram's own PhoneMigrate handling
        (pyrogram/methods/auth/send_code.py): stop the old session, persist the
        new dc_id plus a newly created auth_key, then start a new Session.
        """
        logger.info(f"QR login: switching auth client to DC{dc_id}")
        if client.session is not None and client.session.is_started.is_set():
            await client.session.stop()

        await client.storage.dc_id(dc_id)
        await client.storage.auth_key(
            await Auth(
                client,
                await client.storage.dc_id(),
                await client.storage.test_mode(),
            ).create()
        )
        client.session = Session(
            client,
            await client.storage.dc_id(),
            await client.storage.auth_key(),
            await client.storage.test_mode(),
        )
        await client.session.start()
        client.is_connected = True

    async def _authorized(self, client: pyrogram.Client, user) -> Dict[str, Any]:
        """Finish login and add the status flag the web UI polls for."""
        data = await self._finish_login(client, user)
        data["status"] = "success"
        return data

    async def _resolve_token_result(
        self, client: pyrogram.Client, result
    ) -> Dict[str, Any]:
        """Resolve an auth.LoginToken result, following a DC migration hop.

        Returns an authorized-user dict on success, or a waiting dict when the
        token is still pending scan. Follows at most one ``MigrateTo`` hop by
        switching DC and calling ``auth.importLoginToken`` there.
        """
        if isinstance(result, raw.types.auth.LoginTokenSuccess):
            return await self._authorized(client, result.authorization.user)

        if isinstance(result, raw.types.auth.LoginTokenMigrateTo):
            migrate_token = result.token
            await self._switch_dc(client, result.dc_id)
            imported = await client.invoke(
                raw.functions.auth.ImportLoginToken(token=migrate_token)
            )
            if isinstance(imported, raw.types.auth.LoginTokenSuccess):
                return await self._authorized(client, imported.authorization.user)
            # A second migration would be unusual; surface it clearly instead
            # of looping forever.
            raise RuntimeError("二维码登录在目标 DC 上仍要求迁移，请重试")

        # auth.LoginToken: still waiting for the phone to scan/accept.
        return {"status": "waiting"}

    async def qr_start(self) -> Dict[str, Any]:
        client = await self._get_client()

        for attempt in range(3):
            try:
                result = await self._export_token(client)
            except FloodWait as exc:
                raise RuntimeError(f"操作过于频繁，请 {exc.value} 秒后重试") from exc
            except BadRequest as exc:
                raise RuntimeError(f"二维码登录失败：{exc.MESSAGE}") from exc

            if not isinstance(result, raw.types.auth.LoginToken):
                # Success / MigrateTo are handled uniformly (incl. DC switch).
                resolved = await self._resolve_token_result(client, result)
                if resolved.get("authorized"):
                    return resolved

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

        if not isinstance(result, raw.types.auth.LoginToken):
            try:
                resolved = await self._resolve_token_result(client, result)
            except RuntimeError as exc:
                return {"status": "error", "message": str(exc)}
            if resolved.get("authorized"):
                return resolved
            return {"status": "waiting"}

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

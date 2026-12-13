"""Web UI and admin API for the downloader."""

import asyncio
import json
import logging
import os
import re
import shutil
import threading
import time
from urllib.parse import quote

import requests

from flask import (
    Flask,
    abort,
    jsonify,
    render_template,
    request,
    send_file,
    send_from_directory,
)
from flask_login import (
    LoginManager,
    UserMixin,
    login_required,
    login_user,
    logout_user,
)
from werkzeug.exceptions import HTTPException

import utils
from module.app import Application
from module.download_stat import (
    DownloadState,
    get_download_result,
    get_download_state,
    get_total_download_speed,
    set_download_state,
)
from module.storage import get_storage
from module import task_registry
from utils.crypto import AesBase64
from utils.format import format_byte

log = logging.getLogger("werkzeug")
log.setLevel(logging.ERROR)

_flask_app = Flask(__name__)
_flask_app.secret_key = "tdl"
_login_manager = LoginManager()
_login_manager.login_view = "login"
_login_manager.init_app(_flask_app)
web_login_users: dict = {}
deAesCrypt = AesBase64("1234123412ABCDEF", "ABCDEF1234123412")

_app: Application = None
_auth_service = None
_resume_task_callback = None
_telegram_ping_callback = None
_web_started = False
_DIST_DIR = os.path.join(os.path.abspath("."), "module", "static", "dist")


class User(UserMixin):
    """Web Login User"""

    def __init__(self):
        self.sid = "root"

    @property
    def id(self):
        """ID"""
        return self.sid


@_login_manager.user_loader
def load_user(_):
    """Return the single admin user."""
    return User()


def get_flask_app() -> Flask:
    """Get the Flask app instance."""
    return _flask_app


def _has_spa() -> bool:
    return os.path.exists(os.path.join(_DIST_DIR, "index.html"))


def _run_async(coro, timeout: int = 90):
    """Run a coroutine on the application event loop from a Flask thread."""
    return asyncio.run_coroutine_threadsafe(coro, _app.loop).result(timeout=timeout)


def _safe_path(rel_path: str) -> str:
    """Resolve a path and make sure it stays inside save_path."""
    root = os.path.realpath(_app.save_path)
    target = os.path.realpath(os.path.join(root, rel_path or ""))
    try:
        if os.path.commonpath([root, target]) != root:
            abort(403)
    except ValueError:
        abort(403)
    return target


_FILE_KIND_EXTENSIONS = {
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".ts"},
    "image": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic"},
    "audio": {".mp3", ".m4a", ".flac", ".wav", ".ogg", ".aac", ".opus"},
    "text": {
        ".txt", ".md", ".json", ".yaml", ".yml", ".log", ".csv", ".xml",
        ".html", ".htm", ".py", ".js", ".css", ".ini", ".conf",
    },
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"},
}


def _file_kind(name: str) -> str:
    ext = os.path.splitext(str(name or ""))[1].lower()
    for kind, extensions in _FILE_KIND_EXTENSIONS.items():
        if ext in extensions:
            return kind
    return "other"


def _delete_confirm_error(target: str, confirm: str = ""):
    """Extra guard for deleting a directory that still has content."""
    if not os.path.isdir(target):
        return None
    try:
        has_children = any(os.scandir(target))
    except OSError:
        has_children = False
    if not has_children:
        return None
    expected = f"DELETE {os.path.basename(os.path.normpath(target))}"
    if str(confirm or "").strip() != expected:
        return {
            "ok": False,
            "error": f"目录非空，请输入 {expected} 确认删除",
            "require_confirm": expected,
        }
    return None


def run_web_server(app: Application):
    """Run the Flask web server."""
    get_flask_app().run(
        app.web_host, app.web_port, debug=app.debug_web, use_reloader=False
    )


def init_web(
    app: Application,
    auth_service=None,
    resume_task_callback=None,
    telegram_ping_callback=None,
):
    """Initialize web routes and start the server thread once."""
    global _app, _auth_service, _resume_task_callback, _telegram_ping_callback
    global web_login_users, _web_started
    _app = app
    _auth_service = auth_service
    if resume_task_callback is not None:
        _resume_task_callback = resume_task_callback
    if telegram_ping_callback is not None:
        _telegram_ping_callback = telegram_ping_callback

    logging.getLogger("werkzeug").setLevel(
        logging.DEBUG if app.debug_web else logging.ERROR
    )

    storage = get_storage()
    if storage.has_admin_password():
        web_login_users = {}
        _flask_app.config["LOGIN_DISABLED"] = False
    elif app.web_login_secret:
        web_login_users = {"root": str(app.web_login_secret)}
        _flask_app.config["LOGIN_DISABLED"] = False
    else:
        web_login_users = {}
        _flask_app.config["LOGIN_DISABLED"] = True

    if _web_started:
        return
    _web_started = True

    if app.debug_web:
        threading.Thread(target=run_web_server, args=(app,), daemon=True).start()
    else:
        threading.Thread(
            target=get_flask_app().run,
            daemon=True,
            args=(app.web_host, app.web_port),
        ).start()


def disable_admin_login_requirement() -> None:
    """Apply a password reset without waiting for a full process restart.

    ``init_web`` normally decides login mode once at startup. An in-place
    restart keeps the web thread alive, so the reset switch also updates the
    live Flask config here.
    """
    global web_login_users
    web_login_users = {}
    _flask_app.config["LOGIN_DISABLED"] = True


def enable_admin_login_requirement() -> None:
    """Re-enable login enforcement right after a password is set.

    Keeps the set/clear toggle symmetric: clearing disables login live, so
    setting must restore it live too (the caller is already logged in).
    """
    _flask_app.config["LOGIN_DISABLED"] = False


# ----------------------------------------------------------------------
# auth pages
# ----------------------------------------------------------------------
@_flask_app.route("/login", methods=["GET", "POST"])
def login():
    """Login page, also used by the Vue SPA."""
    if request.method == "GET":
        if _has_spa():
            return send_from_directory(_DIST_DIR, "index.html")
        return render_template("login.html")

    data = request.get_json(silent=True) or {}
    password = data.get("password")

    if not password and request.form:
        try:
            password = deAesCrypt.decrypt(request.form.get("password", ""))
        except Exception:
            password = request.form.get("password")

    storage = get_storage()
    if storage.has_admin_password():
        valid = storage.verify_admin_password(password or "")
    else:
        valid = bool(web_login_users.get("root") and web_login_users["root"] == password)

    if not valid:
        return jsonify({"ok": False, "error": "invalid password"}), 401

    login_user(User())
    return jsonify({"ok": True})


@_flask_app.route("/api/logout", methods=["POST"])
@login_required
def api_logout():
    logout_user()
    return jsonify({"ok": True})


@_flask_app.route("/api/admin/password/status")
def api_admin_password_status():
    return jsonify({"has_password": get_storage().has_admin_password()})


@_flask_app.route("/api/admin/password", methods=["POST"])
@login_required
def api_admin_password_set():
    password = (request.get_json(silent=True) or {}).get("password", "")
    if len(password) < 4:
        return jsonify({"ok": False, "error": "password too short"}), 400
    get_storage().set_admin_password(password)
    enable_admin_login_requirement()
    return jsonify({"ok": True})


@_flask_app.route("/api/admin/password/clear", methods=["POST"])
@login_required
def api_admin_password_clear():
    """Remove the admin password so the dashboard needs no login.

    Takes effect immediately in the running web process (no restart needed)
    and persists across restarts, because the stored hash/salt and the legacy
    plaintext web_login_secret are all removed from storage.
    """
    global _app
    storage = get_storage()
    storage.set_setting("admin_password_hash", "")
    storage.set_setting("admin_password_salt", "")
    stored_config = storage.get_config()
    if isinstance(stored_config, dict) and stored_config.get("web_login_secret"):
        stored_config["web_login_secret"] = ""
        storage.save_config(stored_config)
    if _app is not None:
        _app.web_login_secret = ""
    disable_admin_login_requirement()
    return jsonify({"ok": True})


# ----------------------------------------------------------------------
# dashboard / status
# ----------------------------------------------------------------------
@_flask_app.route("/api/status")
@login_required
def api_status():
    storage = get_storage()
    telegram = _auth_service.status() if _auth_service else {"authorized": False}
    return jsonify(
        {
            "version": utils.__version__,
            "telegram": telegram,
            "download_state": get_download_state().name,
            "download_speed": get_total_download_speed(),
            "stats": {
                **storage.get_stats(),
                "active": storage.count_active_tasks(),
            },
            "active_tasks": storage.count_active_tasks(),
            "save_path": _app.save_path,
        }
    )


# ----------------------------------------------------------------------
# Telegram login
# ----------------------------------------------------------------------
@_flask_app.route("/api/auth/status")
def api_auth_status():
    if not _auth_service:
        return jsonify({"authorized": False, "reason": "auth service not ready"})
    return jsonify(_auth_service.status())


@_flask_app.route("/api/telegram/ping", methods=["POST"])
@login_required
def api_telegram_ping():
    """Test a real Telegram round trip and report latency / failure kind."""
    if _telegram_ping_callback is None:
        return jsonify(
            {
                "ok": False,
                "state": "unavailable",
                "error": "Telegram 连通性测试尚未就绪",
            }
        ), 503
    try:
        return jsonify(_run_async(_telegram_ping_callback(), timeout=15))
    except Exception as exc:
        return jsonify({"ok": False, "state": "error", "error": str(exc)})


@_flask_app.route("/api/proxy/test", methods=["POST"])
@login_required
def api_proxy_test():
    """Test the submitted proxy config against CN/global IP echo services."""
    body = request.get_json(silent=True) or {}
    proxy = body.get("proxy") or {}
    scheme = str(proxy.get("scheme") or "socks5").strip().lower()
    hostname = str(proxy.get("hostname") or "").strip()
    port = proxy.get("port")
    username = str(proxy.get("username") or "").strip()
    password = str(proxy.get("password") or "").strip()

    proxy_url = ""
    if hostname and port:
        auth = ""
        if username:
            auth = f"{quote(username, safe='')}:{quote(password, safe='')}@"
        # For HTTP probes, resolve DNS through the proxy too. socks5h/socks4a
        # avoid DNS leaks and make blocked-domain detection meaningful.
        proxy_scheme = {
            "socks5": "socks5h",
            "socks4": "socks4a",
        }.get(scheme, scheme)
        proxy_url = f"{proxy_scheme}://{auth}{hostname}:{int(port)}"

    stamp = int(time.time() * 1000)
    targets = {
        "cn": "https://api.cloudflare-cn.com/cdn-cgi/trace",
        "global": f"https://jsonp-ip.appspot.com/?_t={stamp}",
        "x": f"https://help.x.com/cdn-cgi/trace?_t={stamp}",
    }

    def trace_values(text: str) -> dict:
        values = {}
        for line in (text or "").splitlines():
            if "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
        return values

    results = {}
    for mode in ("direct", "proxy"):
        proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
        if mode == "direct":
            proxies = {"http": None, "https": None}
        for region, url in targets.items():
            key = f"{mode}_{region}"
            started = time.perf_counter()
            if mode == "proxy" and not proxy_url:
                results[key] = {
                    "ok": False,
                    "latency_ms": 0,
                    "error": "代理地址或端口未填写",
                }
                continue
            try:
                response = requests.get(url, proxies=proxies, timeout=12)
                response.raise_for_status()
                if region in ("cn", "x"):
                    trace = trace_values(response.text)
                    ip = trace.get("ip") or ""
                    location = trace.get("loc") or ""
                else:
                    payload = response.json()
                    ip = payload.get("ip") or ""
                    location = ""
                results[key] = {
                    "ok": True,
                    "latency_ms": int(round((time.perf_counter() - started) * 1000)),
                    "ip": ip,
                    "location": location,
                }
            except Exception as exc:
                results[key] = {
                    "ok": False,
                    "latency_ms": int(round((time.perf_counter() - started) * 1000)),
                    "error": str(exc) or type(exc).__name__,
                }

    return jsonify({"ok": True, "proxy_url": proxy_url or None, "results": results})


@_flask_app.route("/api/auth/phone/send", methods=["POST"])
@login_required
def api_auth_phone_send():
    phone = (request.get_json(silent=True) or {}).get("phone_number", "")
    try:
        return jsonify(_run_async(_auth_service.phone_send_code(phone)))
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@_flask_app.route("/api/auth/phone/verify", methods=["POST"])
@login_required
def api_auth_phone_verify():
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(
            _run_async(
                _auth_service.phone_verify(
                    str(body.get("code", "")), body.get("password")
                )
            )
        )
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@_flask_app.route("/api/auth/qr/start", methods=["POST"])
@login_required
def api_auth_qr_start():
    try:
        return jsonify(_run_async(_auth_service.qr_start()))
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@_flask_app.route("/api/auth/qr/status")
@login_required
def api_auth_qr_status():
    try:
        return jsonify(_run_async(_auth_service.qr_status()))
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400


@_flask_app.route("/api/auth/client/close", methods=["POST"])
@login_required
def api_auth_client_close():
    _run_async(_auth_service.close())
    return jsonify({"ok": True})


@_flask_app.route("/api/auth/logout", methods=["POST"])
@login_required
def api_auth_logout():
    """Log out the Telegram user and restart into login setup mode."""
    _app.pending_logout = True
    _app.pending_restart = True
    return jsonify({"ok": True, "message": "logging out and restarting"})


# ----------------------------------------------------------------------
# configuration
# ----------------------------------------------------------------------
@_flask_app.route("/api/config")
@login_required
def api_config_get():
    data = dict(_app.config)
    # These values may not exist in older stored configs. Expose the effective
    # runtime values so the admin page can edit them.
    data.setdefault("max_download_task", _app.max_download_task)
    data.setdefault("max_concurrent_transmissions", _app.max_concurrent_transmissions)

    # A blank config.yaml leaves the raw config empty. Expose the effective
    # runtime values (not just setdefault) so a stored null/empty value cannot
    # render a blank setup form. The web port defaults to 5505.
    data["save_path"] = _app.save_path
    data["web_host"] = _app.web_host
    data["web_port"] = _app.web_port
    data["language"] = _app.language.name
    data["log_level"] = _app.log_level
    data["debug_web"] = _app.debug_web
    data["media_types"] = list(_app.media_types or [])
    data["file_formats"] = dict(_app.file_formats or {})
    # These are edited as comma-separated strings in the admin UI but stored
    # as arrays. Always return arrays so the form never receives a scalar.
    data["file_path_prefix"] = list(_app.file_path_prefix or [])
    data["file_name_prefix"] = list(_app.file_name_prefix or [])
    data["allowed_user_ids"] = list(_app.allowed_user_ids or [])
    data["filter_advertisement_list"] = list(_app.filter_advertisement_list or [])
    data["replace_advertisement_list"] = list(_app.replace_advertisement_list or [])

    # User-facing options that older stored configs may not contain yet.
    # Expose their effective values so the admin page never shows blank fields.
    data.setdefault("hide_file_name", _app.hide_file_name)
    data.setdefault("file_name_prefix_split", _app.file_name_prefix_split)
    data.setdefault("start_timeout", _app.start_timeout)
    data.setdefault("drop_no_audio_video", _app.drop_no_audio_video)
    data.setdefault("enable_download_txt", _app.enable_download_txt)
    data.setdefault("enable_instant_download", _app.enable_instant_download)
    data.setdefault("min_instant_size", _app.min_instant_size)
    data.setdefault("after_upload_telegram_delete", _app.after_upload_telegram_delete)
    data.setdefault("group_add_advertisement", dict(_app.group_add_advertisement or {}))
    data.setdefault("date_format", _app.date_format)
    data.setdefault("forward_limit", _app.forward_limit_call.max_limit_call_times)
    data.setdefault(
        "upload_drive",
        {
            "enable_upload_file": _app.cloud_drive_config.enable_upload_file,
            "rclone_path": _app.cloud_drive_config.rclone_path,
            "remote_dir": _app.cloud_drive_config.remote_dir,
            "upload_adapter": _app.cloud_drive_config.upload_adapter,
            "before_upload_file_zip": _app.cloud_drive_config.before_upload_file_zip,
            "after_upload_file_delete": _app.cloud_drive_config.after_upload_file_delete,
        },
    )
    # Show effective runtime values. Template placeholders are normalised to
    # empty strings by Application.assign_config(), so the admin page never
    # asks the user to edit literal "your_api_id" again.
    data["api_id"] = _app.api_id
    data["api_hash"] = _app.api_hash
    data["bot_token"] = _app.bot_token
    return jsonify(data)


@_flask_app.route("/api/config", methods=["POST"])
@login_required
def api_config_save():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"ok": False, "error": "invalid config"}), 400

    try:
        max_download_task = int(body.get("max_download_task", _app.max_download_task))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "max_download_task 必须是整数"}), 400
    if max_download_task < 1 or max_download_task > 5:
        return jsonify({"ok": False, "error": "max_download_task 需要在 1-5 之间"}), 400
    body["max_download_task"] = max_download_task

    try:
        body["enable_instant_download"] = bool(
            body.get("enable_instant_download", _app.enable_instant_download)
        )
        body["min_instant_size"] = max(
            0, int(body.get("min_instant_size", _app.min_instant_size))
        )
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "min_instant_size 必须是整数"}), 400

    old = dict(_app.config)
    critical_keys = (
        "api_id",
        "api_hash",
        "bot_token",
        "proxy",
        "web_host",
        "web_port",
        "save_path",
        "max_download_task",
    )
    restart_required = any(old.get(k) != body.get(k) for k in critical_keys)
    concurrency_changed = (
        int(old.get("max_download_task", _app.max_download_task)) != max_download_task
    )

    try:
        _app.config = body
        _app.assign_config(body)
        _app.update_config(immediate=True)
    except Exception as exc:
        _app.config = old
        try:
            _app.assign_config(old)
        except Exception:
            pass
        return jsonify({"ok": False, "error": str(exc)}), 400

    # Changing the worker count only needs an in-process restart, which reloads
    # config and recreates workers without dropping the Web service.
    if concurrency_changed:
        _app.pending_restart = True

    return jsonify(
        {
            "ok": True,
            "restart_required": restart_required,
            "auto_restart": concurrency_changed,
        }
    )


# ----------------------------------------------------------------------
# tasks / history
# ----------------------------------------------------------------------
_DATE_DIR_RE = re.compile(r"^\d{4}[-_]\d{1,2}([-_]\d{1,2})?$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:$")


def _infer_chat_title_from_path(file_path: str) -> str:
    """Recover the chat title from a legacy save path when it was not stored.

    Default file_path_prefix puts the chat title directly before the date
    directory, e.g. downloads/<chat title>/2026_10/file.mp4.
    """
    parts = [
        part
        for part in (file_path or "").replace("\\", "/").split("/")
        if part and not _DRIVE_RE.match(part)
    ]
    for index in range(1, len(parts)):
        if _DATE_DIR_RE.match(parts[index]):
            candidate = parts[index - 1]
            if candidate and not candidate.isdigit():
                return candidate
    return ""


def _enrich_chat_titles(items) -> None:
    """Attach chat_title to API rows, backfilling from legacy save paths."""
    storage = get_storage()
    titles = storage.get_chat_titles([item.get("chat_id") for item in items])
    for item in items:
        chat_id = str(item.get("chat_id") or "")
        if not chat_id:
            continue
        title = titles.get(chat_id)
        if not title:
            title = _infer_chat_title_from_path(
                item.get("file_path") or item.get("file_name") or ""
            )
            if title:
                titles[chat_id] = title
                storage.save_chat_title(chat_id, title)
        item["chat_title"] = title or ""


@_flask_app.route("/api/tasks/progress")
@login_required
def api_tasks_progress():
    active_only = request.args.get("all") != "1"
    storage = get_storage()
    progress_rows = storage.get_progress(active_only=active_only)
    for row in progress_rows:
        if row.get("file_name"):
            # Older rows stored the full path; show only the base name.
            row["file_name"] = os.path.basename(row["file_name"].replace("\\", "/"))
        if row.get("status") != "downloading":
            # A stale speed from an interrupted/queued task is misleading.
            row["download_speed"] = 0
        if not row.get("error") and row.get("status") in ("failed", "interrupted"):
            record = storage.get_record_item(row["chat_id"], row["message_id"])
            if record:
                row["error"] = record.get("error", "")
    progress_map = {
        (str(row["chat_id"]), int(row["message_id"])): row for row in progress_rows
    }

    items = []
    seen = set()
    for queued in storage.get_pending_queue():
        key = (str(queued["chat_id"]), int(queued["message_id"]))
        seen.add(key)
        item = {
            "chat_id": queued["chat_id"],
            "message_id": queued["message_id"],
            "file_name": queued.get("display_name") or f"#{queued['message_id']}",
            "down_byte": 0,
            "total_size": 0,
            "download_speed": 0,
            "status": queued.get("status", "queued"),
            "task_id": None,
            "started_at": queued.get("created_at"),
        }
        if key in progress_map:
            item.update(progress_map[key])
        items.append(item)

    for key, row in progress_map.items():
        if key not in seen:
            items.append(row)

    items.sort(key=lambda item: item.get("started_at") or 0, reverse=True)
    _enrich_chat_titles(items)
    return jsonify(items)


@_flask_app.route("/api/tasks/completed")
@login_required
def api_tasks_completed():
    storage = get_storage()
    limit = min(int(request.args.get("limit", 100)), 500)
    status = request.args.get("status") or None
    # The completed tab only shows terminal states. Stale "downloading" records
    # left by older runs belong in the active tab, not here.
    terminal = {"success", "failed", "skipped", "interrupted", "cancelled"}
    if status:
        if status not in terminal:
            return jsonify([])
        rows = storage.list_records(limit, 0, status)
    else:
        rows = [row for row in storage.list_records(limit, 0) if row.get("status") in terminal]
    _enrich_chat_titles(rows)
    return jsonify(rows)


@_flask_app.route("/api/tasks/state", methods=["POST"])
@login_required
def api_tasks_state():
    state = (request.get_json(silent=True) or {}).get("state")
    if state == "pause":
        set_download_state(DownloadState.StopDownload)
    elif state == "resume":
        set_download_state(DownloadState.Downloading)
    else:
        return jsonify({"ok": False, "error": "unknown state"}), 400
    return jsonify({"ok": True, "state": state})


@_flask_app.route("/api/tasks/cancel", methods=["POST"])
@login_required
def api_tasks_cancel():
    """Cancel a queued or running task (keeps the record)."""
    payload = request.get_json(silent=True) or {}
    chat_id = payload.get("chat_id")
    message_id = payload.get("message_id")
    if chat_id is None or message_id is None:
        return jsonify({"ok": False, "error": "missing chat_id/message_id"}), 400
    message_id = int(message_id)
    # Signal the running worker to stop this download.
    was_active = task_registry.cancel(chat_id, message_id)
    task_registry.clear_paused(chat_id, message_id)
    storage = get_storage()
    storage.update_queue_status(chat_id, message_id, "cancelled")
    # Reflect the terminal state in live progress so the task leaves the
    # active tab immediately instead of lingering as "downloading".
    storage.upsert_progress(
        {
            "chat_id": chat_id,
            "message_id": message_id,
            "status": "cancelled",
        }
    )
    progress = storage.get_progress_item(chat_id, message_id) or {}
    storage.add_record(
        {
            "chat_id": chat_id,
            "message_id": message_id,
            "status": "cancelled",
            "file_name": progress.get("file_name", ""),
            "file_path": "",
            "file_size": progress.get("total_size", 0) or 0,
            "down_byte": progress.get("down_byte", 0) or 0,
        }
    )
    return jsonify({"ok": True, "cancelled_download": was_active})


@_flask_app.route("/api/tasks/pause", methods=["POST"])
@login_required
def api_tasks_pause():
    """Pause or resume a single running task without losing its progress."""
    payload = request.get_json(silent=True) or {}
    chat_id = payload.get("chat_id")
    message_id = payload.get("message_id")
    paused = bool(payload.get("paused", True))
    if chat_id is None or message_id is None:
        return jsonify({"ok": False, "error": "missing chat_id/message_id"}), 400
    message_id = int(message_id)

    active = task_registry.set_paused(chat_id, message_id, paused)
    get_storage().set_task_paused(chat_id, message_id, paused)

    if not paused and not active and _resume_task_callback is not None:
        # The task was paused before a restart; re-enqueue it now.
        result = _run_async(_resume_task_callback(chat_id, message_id))
        if not result.get("ok"):
            return jsonify(result), 400

    return jsonify({"ok": True, "paused": paused, "was_active": active})


@_flask_app.route("/api/tasks/resume", methods=["POST"])
@login_required
def api_tasks_resume():
    """Re-enqueue an interrupted task so it can continue from its .temp file."""
    payload = request.get_json(silent=True) or {}
    chat_id = payload.get("chat_id")
    message_id = payload.get("message_id")
    if chat_id is None or message_id is None:
        return jsonify({"ok": False, "error": "missing chat_id/message_id"}), 400
    message_id = int(message_id)

    storage = get_storage()
    existing = storage.get_progress_item(chat_id, message_id) or {}
    progress_update = {
        "chat_id": chat_id,
        "message_id": message_id,
        "status": "queued",
        "download_speed": 0,
    }
    # Keep the persisted progress visible while the task is re-fetched; the
    # resumable downloader will continue from the matching .temp file.
    for key in ("file_name", "down_byte", "total_size", "task_id", "started_at"):
        if existing.get(key) is not None:
            progress_update[key] = existing[key]
    storage.upsert_progress(progress_update)
    # upsert_progress keeps an old error when the incoming one is empty, so
    # the stale "program restarted" message must be cleared explicitly.
    storage.set_progress_status(chat_id, message_id, "queued", error="")
    if _resume_task_callback is None:
        return jsonify({"ok": False, "error": "resume callback not ready"}), 503
    result = _run_async(_resume_task_callback(chat_id, message_id))
    if not result.get("ok"):
        return jsonify(result), 400
    return jsonify(result)


@_flask_app.route("/api/tasks/batch", methods=["POST"])
@login_required
def api_tasks_batch():
    """Apply pause / resume / retry / delete to several tasks at once."""
    payload = request.get_json(silent=True) or {}
    action = payload.get("action")
    rows = payload.get("items") or []
    if action not in ("pause", "resume", "retry", "delete"):
        return jsonify({"ok": False, "error": "invalid batch action"}), 400
    if not isinstance(rows, list) or not rows:
        return jsonify({"ok": False, "error": "no tasks selected"}), 400
    if len(rows) > 100:
        return jsonify({"ok": False, "error": "一次最多处理 100 个任务"}), 400

    storage = get_storage()
    processed = 0
    failures = []
    for row in rows:
        chat_id = row.get("chat_id")
        message_id = row.get("message_id")
        if chat_id is None or message_id is None:
            continue
        try:
            message_id = int(message_id)
            if action in ("pause", "resume"):
                paused = action == "pause"
                active = task_registry.set_paused(chat_id, message_id, paused)
                storage.set_task_paused(chat_id, message_id, paused)
                if not paused and not active and _resume_task_callback is not None:
                    result = _run_async(_resume_task_callback(chat_id, message_id))
                    if not result.get("ok"):
                        failures.append(f"#{message_id}: {result.get('error')}")
                        continue
            elif action == "retry":
                existing = storage.get_progress_item(chat_id, message_id) or {}
                update = {
                    "chat_id": chat_id,
                    "message_id": message_id,
                    "status": "queued",
                    "download_speed": 0,
                    "error": "",
                }
                for key in (
                    "file_name", "down_byte", "total_size", "task_id", "started_at"
                ):
                    if existing.get(key) is not None:
                        update[key] = existing[key]
                storage.upsert_progress(update)
                storage.set_progress_status(chat_id, message_id, "queued", error="")
                if _resume_task_callback is not None:
                    result = _run_async(_resume_task_callback(chat_id, message_id))
                    if not result.get("ok"):
                        failures.append(f"#{message_id}: {result.get('error')}")
                        continue
            elif action == "delete":
                task_registry.cancel(chat_id, message_id)
                task_registry.clear_paused(chat_id, message_id)
                storage.delete_task(chat_id, message_id)
            processed += 1
        except Exception as exc:
            failures.append(f"#{message_id}: {exc}")

    return jsonify({"ok": True, "processed": processed, "failures": failures})


@_flask_app.route("/api/tasks/delete", methods=["POST"])
@login_required
def api_tasks_delete():
    """Delete a task and all of its records."""
    payload = request.get_json(silent=True) or {}
    chat_id = payload.get("chat_id")
    message_id = payload.get("message_id")
    if chat_id is None or message_id is None:
        return jsonify({"ok": False, "error": "missing chat_id/message_id"}), 400
    message_id = int(message_id)
    task_registry.cancel(chat_id, message_id)
    task_registry.clear_paused(chat_id, message_id)
    get_storage().delete_task(chat_id, message_id)
    return jsonify({"ok": True})


@_flask_app.route("/api/history")
@login_required
def api_history():
    storage = get_storage()
    limit = min(int(request.args.get("limit", 50)), 500)
    offset = max(int(request.args.get("offset", 0)), 0)
    status = request.args.get("status") or None
    keyword = request.args.get("keyword") or None
    items = storage.list_records(limit, offset, status, keyword)
    _enrich_chat_titles(items)
    return jsonify(
        {
            "items": items,
            "total": storage.count_records(status),
        }
    )


@_flask_app.route("/api/stats")
@login_required
def api_stats():
    return jsonify(
        {
            **get_storage().get_stats(),
            "download_speed": get_total_download_speed(),
            "active_tasks": get_storage().count_active_tasks(),
        }
    )


# ----------------------------------------------------------------------
# system control
# ----------------------------------------------------------------------
@_flask_app.route("/api/system/restart", methods=["POST"])
@login_required
def api_system_restart():
    _app.pending_restart = True
    return jsonify({"ok": True, "message": "restarting"})


@_flask_app.route("/api/system/status")
@login_required
def api_system_status():
    return jsonify(
        {
            "pending_restart": _app.pending_restart,
            "pending_logout": _app.pending_logout,
        }
    )


# ----------------------------------------------------------------------
# file management
# ----------------------------------------------------------------------
@_flask_app.route("/api/files")
@login_required
def api_files_list():
    rel = request.args.get("path", "")
    target = _safe_path(rel)
    if not os.path.isdir(target):
        return jsonify({"ok": False, "error": "directory not found"}), 404

    entries = []
    for name in sorted(os.listdir(target)):
        full = os.path.join(target, name)
        try:
            stat = os.stat(full)
        except OSError:
            continue
        is_dir = os.path.isdir(full)
        children = 0
        if is_dir:
            try:
                children = sum(1 for _ in os.scandir(full))
            except OSError:
                children = 0
        rel_path = os.path.relpath(full, _app.save_path).replace("\\", "/")
        entries.append(
            {
                "name": name,
                "path": rel_path,
                "type": "directory" if is_dir else "file",
                "kind": "directory" if is_dir else _file_kind(name),
                "size": 0 if is_dir else stat.st_size,
                "size_text": "—" if is_dir else format_byte(stat.st_size),
                "modified": stat.st_mtime,
                "children": children,
                "require_confirm": (
                    f"DELETE {name}" if is_dir and children > 0 else ""
                ),
            }
        )
    return jsonify({"path": rel, "entries": entries})


@_flask_app.route("/api/files/download")
@login_required
def api_files_download():
    target = _safe_path(request.args.get("path", ""))
    if not os.path.isfile(target):
        abort(404)
    return send_file(target, as_attachment=True)


@_flask_app.route("/api/files/delete", methods=["POST"])
@login_required
def api_files_delete():
    body = request.get_json(silent=True) or {}
    target = _safe_path(body.get("path", ""))
    if not os.path.exists(target):
        return jsonify({"ok": False, "error": "not found"}), 404
    confirm_error = _delete_confirm_error(target, body.get("confirm", ""))
    if confirm_error:
        return jsonify(confirm_error), 400
    try:
        if os.path.isdir(target):
            shutil.rmtree(target)
        else:
            os.remove(target)
    except OSError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500
    get_storage().delete_file_index(os.path.relpath(target, _app.save_path))
    return jsonify({"ok": True})


@_flask_app.route("/api/files/delete/batch", methods=["POST"])
@login_required
def api_files_delete_batch():
    """Delete several files/folders with per-item confirm guards."""
    body = request.get_json(silent=True) or {}
    items = body.get("items") or []
    confirms = body.get("confirms") or {}
    if not isinstance(items, list) or not items:
        return jsonify({"ok": False, "error": "no items selected"}), 400
    if len(items) > 100:
        return jsonify({"ok": False, "error": "一次最多删除 100 项"}), 400

    storage = get_storage()
    processed = 0
    failures = []
    for rel in items:
        try:
            target = _safe_path(rel)
            if not os.path.exists(target):
                failures.append(f"{rel}: 不存在")
                continue
            confirm_error = _delete_confirm_error(target, confirms.get(rel, ""))
            if confirm_error:
                failures.append(f"{rel}: {confirm_error['error']}")
                continue
            if os.path.isdir(target):
                shutil.rmtree(target)
            else:
                os.remove(target)
            storage.delete_file_index(str(rel).replace("\\", "/"))
            processed += 1
        except HTTPException:
            raise
        except Exception as exc:
            failures.append(f"{rel}: {exc}")
    return jsonify({"ok": True, "processed": processed, "failures": failures})


@_flask_app.route("/api/files/preview")
@login_required
def api_files_preview():
    """Text content or a media URL for the file preview panel."""
    rel = request.args.get("path", "")
    target = _safe_path(rel)
    if not os.path.isfile(target):
        abort(404)
    kind = _file_kind(target)
    if kind == "text":
        if os.path.getsize(target) > 2 * 1024 * 1024:
            return jsonify({"ok": False, "error": "文本文件超过 2MB，请下载后查看"}), 400
        with open(target, "r", encoding="utf-8", errors="replace") as handle:
            content = handle.read(200000)
        return jsonify({"ok": True, "type": "text", "content": content})
    return jsonify(
        {
            "ok": True,
            "type": kind,
            "url": f"/api/files/download?path={quote(rel)}",
        }
    )


@_flask_app.route("/api/files/scan", methods=["POST"])
@login_required
def api_files_scan():
    root = os.path.realpath(_app.save_path)
    if not os.path.isdir(root):
        return jsonify({"ok": False, "error": "save_path not found"}), 404

    storage = get_storage()
    count = 0
    for dirpath, _, filenames in os.walk(root):
        for name in filenames:
            full = os.path.join(dirpath, name)
            try:
                stat = os.stat(full)
            except OSError:
                continue
            storage.upsert_file(
                {
                    "path": os.path.relpath(full, root).replace("\\", "/"),
                    "size": stat.st_size,
                    "modified_at": stat.st_mtime,
                }
            )
            count += 1
            if count >= 5000:
                break
        if count >= 5000:
            break
    return jsonify({"ok": True, "indexed": count})


@_flask_app.route("/api/files/index")
@login_required
def api_files_index():
    keyword = request.args.get("keyword")
    kind = request.args.get("type")
    rows = get_storage().list_files(keyword, limit=5000)
    if kind:
        rows = [row for row in rows if _file_kind(row.get("path", "")) == kind]
    result = []
    for row in rows:
        item = dict(row)
        item["name"] = os.path.basename(str(item.get("path", "")).replace("\\", "/"))
        item["kind"] = _file_kind(item.get("path", ""))
        item["size_text"] = format_byte(int(item.get("size", 0) or 0))
        result.append(item)
    result.sort(key=lambda item: item.get("modified_at") or 0, reverse=True)
    return jsonify(result[:1000])


# ----------------------------------------------------------------------
# legacy endpoints kept for compatibility
# ----------------------------------------------------------------------
@_flask_app.route("/get_download_status")
def get_download_status_legacy():
    return jsonify(
        {
            "speed": format_byte(get_total_download_speed()) + "/s",
            "state": get_download_state().name,
        }
    )


@_flask_app.route("/set_download_state", methods=["POST"])
def set_download_state_legacy():
    state = request.args.get("state")
    if state == "stop":
        set_download_state(DownloadState.StopDownload)
    else:
        set_download_state(DownloadState.Downloading)
    return jsonify({"ok": True})


@_flask_app.route("/get_download_list")
def get_download_list_legacy():
    result = get_download_result()
    items = []
    for chat_id, messages in result.items():
        for message_id, value in messages.items():
            items.append(
                {
                    "chat": chat_id,
                    "id": message_id,
                    "filename": os.path.basename(value["file_name"]),
                    "total_size": format_byte(value["total_size"]),
                    "download_progress": round(
                        value["down_byte"] / value["total_size"] * 100, 1
                    )
                    if value["total_size"]
                    else 0,
                    "download_speed": format_byte(value["download_speed"]) + "/s",
                    "save_path": value["file_name"].replace("\\", "/"),
                }
            )
    return jsonify(items)


# ----------------------------------------------------------------------
# SPA fallback
# ----------------------------------------------------------------------
@_flask_app.route("/")
@login_required
def index():
    if _has_spa():
        return send_from_directory(_DIST_DIR, "index.html")
    return render_template(
        "index.html",
        download_state=(
            "pause"
            if get_download_state() is DownloadState.Downloading
            else "continue"
        ),
    )


@_flask_app.route("/assets/<path:filename>")
def spa_assets(filename: str):
    if not _has_spa():
        abort(404)
    return send_from_directory(os.path.join(_DIST_DIR, "assets"), filename)


@_flask_app.route("/<path:path>")
@login_required
def spa_fallback(path: str):
    if path.startswith("api/"):
        abort(404)
    if _has_spa():
        return send_from_directory(_DIST_DIR, "index.html")
    abort(404)

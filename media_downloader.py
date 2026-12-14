"""Downloads media from telegram."""
import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
from typing import List, Optional, Tuple, Union

import pyrogram
from loguru import logger
from pyrogram import utils
from pyrogram.file_id import FileId
from pyrogram.types import Audio, Document, Photo, Video, VideoNote, Voice
from rich.logging import RichHandler

from module.app import (
    Application,
    ChatDownloadConfig,
    DownloadStatus,
    TaskNode,
    TaskType,
    consume_admin_password_reset,
)
from module.auth_service import AuthService
from module.bot import _bot, start_download_bot, stop_download_bot
from module.download_stat import update_download_status
from module.get_chat_history_v2 import get_chat_history_v2
from module.language import _t
from module.storage import get_storage
from module import task_registry
from module.pyrogram_extension import (
    HookClient,
    fetch_message,
    get_extension,
    record_download_status,
    reset_download_cache,
    report_bot_download_status,
    set_max_concurrent_transmissions,
    set_meta_data,
    update_cloud_upload_stat,
    upload_telegram_chat,
)
from module.web import disable_admin_login_requirement, init_web
from utils.format import truncate_filename, validate_title
from utils.log import LogFilter
from utils.meta import print_meta
from utils.meta_data import MetaData

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    datefmt="[%X]",
    handlers=[RichHandler()],
)

CONFIG_NAME = "config.yaml"
DATA_FILE_NAME = "data.yaml"
APPLICATION_NAME = "media_downloader"
app = Application(CONFIG_NAME, DATA_FILE_NAME, APPLICATION_NAME)
auth_service: Optional[AuthService] = None
_main_client: Optional[pyrogram.Client] = None
_clients_ready = False

# These exceptions mean the stored auth key was rejected by Telegram. They are
# the only reliable way to know that a session file is really expired/revoked.
SESSION_AUTH_ERRORS = (
    pyrogram.errors.SessionExpired,
    pyrogram.errors.AuthKeyUnregistered,
    pyrogram.errors.AuthKeyInvalid,
    pyrogram.errors.AuthKeyDuplicated,
    pyrogram.errors.UserDeleted,
)

queue: asyncio.Queue = asyncio.Queue()
RETRY_TIME_OUT = 3

logging.getLogger("pyrogram.session.session").addFilter(LogFilter())
logging.getLogger("pyrogram.client").addFilter(LogFilter())

logging.getLogger("pyrogram").setLevel(logging.WARNING)


# Pyrogram opens its ".temp" download file with "wb" and always starts from
# offset 0, which silently discards partial downloads after a restart. Patch it
# with a resumable version that appends from the last 1 MiB boundary.
_ORIGINAL_HANDLE_DOWNLOAD = pyrogram.Client.handle_download


async def _resumable_handle_download(self, packet):
    file_id, directory, file_name, in_memory, file_size, progress, progress_args = packet

    if in_memory:
        return await _ORIGINAL_HANDLE_DOWNLOAD(self, packet)

    os.makedirs(directory, exist_ok=True)
    temp_file_path = (
        os.path.abspath(re.sub(r"\\\\", "/", os.path.join(directory, file_name)))
        + ".temp"
    )
    chunk_size = 1024 * 1024
    offset_bytes = 0

    if os.path.exists(temp_file_path):
        existing = os.path.getsize(temp_file_path)
        if file_size and existing > file_size:
            existing = int(file_size)
        offset_bytes = (existing // chunk_size) * chunk_size
        if offset_bytes < existing:
            with open(temp_file_path, "r+b") as handle:
                handle.truncate(offset_bytes)
        if offset_bytes:
            logger.info(
                f"Resuming {file_name} from {offset_bytes}/{file_size or '?'} bytes"
            )
        if file_size and offset_bytes >= file_size:
            file_path = os.path.splitext(temp_file_path)[0]
            shutil.move(temp_file_path, file_path)
            return file_path

    handle = open(temp_file_path, "ab" if offset_bytes else "wb")
    try:
        async for chunk in self.get_file(
            file_id,
            file_size,
            0,
            offset_bytes // chunk_size,
            progress,
            progress_args,
        ):
            handle.write(chunk)
    except asyncio.CancelledError:
        handle.close()
        raise
    except (pyrogram.errors.FloodWait, pyrogram.errors.FloodPremiumWait):
        handle.close()
        raise
    except BaseException:
        # Keep the partial file so the next run can continue from here.
        handle.close()
        return None
    else:
        handle.close()
        file_path = os.path.splitext(temp_file_path)[0]
        shutil.move(temp_file_path, file_path)
        return file_path


pyrogram.Client.handle_download = _resumable_handle_download


def _check_download_finish(media_size: int, download_path: str, ui_file_name: str):
    """Check download task if finish

    Parameters
    ----------
    media_size: int
        The size of the downloaded resource
    download_path: str
        Resource download hold path
    ui_file_name: str
        Really show file name

    """
    download_size = os.path.getsize(download_path)
    if media_size == download_size:
        logger.success(f"{_t('Successfully downloaded')} - {ui_file_name}")
    else:
        logger.warning(
            f"{_t('Media downloaded with wrong size')}: "
            f"{download_size}, {_t('actual')}: "
            f"{media_size}, {_t('file name')}: {ui_file_name}"
        )
        os.remove(download_path)
        raise pyrogram.errors.exceptions.bad_request_400.BadRequest()


def _move_to_download_path(temp_download_path: str, download_path: str):
    """Move file to download path

    Parameters
    ----------
    temp_download_path: str
        Temporary download path

    download_path: str
        Download path

    """

    directory, _ = os.path.split(download_path)
    os.makedirs(directory, exist_ok=True)
    shutil.move(temp_download_path, download_path)


def _check_timeout(retry: int, _: int):
    """Check if message download timeout, then add message id into failed_ids

    Parameters
    ----------
    retry: int
        Retry download message times

    message_id: int
        Try to download message 's id

    """
    if retry == 2:
        return True
    return False


def _can_download(_type: str, file_formats: dict, file_format: Optional[str]) -> bool:
    """
    Check if the given file format can be downloaded.

    Parameters
    ----------
    _type: str
        Type of media object.
    file_formats: dict
        Dictionary containing the list of file_formats
        to be downloaded for `audio`, `document` & `video`
        media types
    file_format: str
        Format of the current file to be downloaded.

    Returns
    -------
    bool
        True if the file format can be downloaded else False.
    """
    if _type in ["audio", "document", "video"]:
        allowed_formats: list = file_formats[_type]
        if not file_format in allowed_formats and allowed_formats[0] != "all":
            return False
    return True


def _is_exist(file_path: str) -> bool:
    """
    Check if a file exists and it is not a directory.

    Parameters
    ----------
    file_path: str
        Absolute path of the file to be checked.

    Returns
    -------
    bool
        True if the file exists else False.
    """
    return not os.path.isdir(file_path) and os.path.exists(file_path)


# --- Instant transfer (秒传) -------------------------------------------------
# A Telegram file_unique_id is stable for identical content, so it is the
# cheapest and most accurate identity. For files downloaded before this field
# was indexed we fall back to a 1 MiB content fingerprint: only files with the
# exact same byte size are considered, and a single Telegram chunk is fetched
# to compare the fingerprint. Size alone is never treated as proof.
_INSTANT_PREFIX_BYTES = 1024 * 1024
_FILE_READ_CHUNK = 1024 * 1024


def _sha256_file(path: str, limit: Optional[int] = None) -> str:
    digest = hashlib.sha256()
    remaining = limit
    with open(path, "rb") as handle:
        while True:
            read_size = _FILE_READ_CHUNK if remaining is None else min(_FILE_READ_CHUNK, remaining)
            if read_size <= 0:
                break
            chunk = handle.read(read_size)
            if not chunk:
                break
            digest.update(chunk)
            if remaining is not None:
                remaining -= len(chunk)
    return digest.hexdigest()


def _indexed_path_to_abs(path: str) -> str:
    if os.path.isabs(path):
        return path
    return os.path.join(app.save_path, path.replace("/", os.sep))


def _instant_candidates(unique_id: str, size: int) -> Tuple[List[str], bool]:
    """Return local candidates and whether they matched by unique id."""
    storage = get_storage()
    indexed = storage.find_files_by_unique_id(unique_id, size) if unique_id else []
    live_indexed = []
    for row in indexed:
        full = _indexed_path_to_abs(str(row.get("path", "")))
        try:
            if os.path.isfile(full) and os.path.getsize(full) == size:
                live_indexed.append(full)
        except OSError:
            continue
    if live_indexed:
        return live_indexed, True

    if size < int(getattr(app, "min_instant_size", 0)):
        return [], False

    seen = set()
    results: List[str] = []
    for row in storage.find_files_by_size(size):
        full = _indexed_path_to_abs(str(row.get("path", "")))
        key = os.path.normcase(os.path.abspath(full))
        if key in seen:
            continue
        seen.add(key)
        results.append(full)

    # Also cover files placed in the download directory manually.
    for root, _, files in os.walk(app.save_path):
        for name in files:
            if name.lower().endswith(".temp"):
                continue
            full = os.path.join(root, name)
            try:
                if os.path.getsize(full) != size:
                    continue
            except OSError:
                continue
            key = os.path.normcase(os.path.abspath(full))
            if key in seen:
                continue
            seen.add(key)
            results.append(full)
            if len(results) >= 200:
                return results, False
    return results, False


async def _telegram_prefix_hash(client, media, size: int) -> str:
    """Hash the first 1 MiB of a Telegram file without downloading the rest."""
    digest = hashlib.sha256()
    received = 0
    file_id = media.file_id
    # Pyrogram types expose file_id as an encoded string, but get_file()
    # requires the parsed FileId object (it reads .file_type/.dc_id/...).
    if isinstance(file_id, str):
        file_id = FileId.decode(file_id)
    async for chunk in client.get_file(file_id, size, 1, 0):
        if not chunk:
            continue
        digest.update(chunk)
        received += len(chunk)
        if received >= _INSTANT_PREFIX_BYTES:
            break
    return digest.hexdigest()


def _materialize_instant(source: str, target: str) -> None:
    if os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(target)):
        return
    os.makedirs(os.path.dirname(target), exist_ok=True)
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


async def _try_instant_download(client, message, media, target, temp_target, ui_name, node) -> bool:
    """Reuse an identical local file, regardless of its name."""
    if not getattr(app, "enable_instant_download", True):
        return False
    size = int(getattr(media, "file_size", 0) or 0)
    if not size:
        return False
    unique_id = str(getattr(media, "file_unique_id", "") or "")
    candidates, by_unique_id = _instant_candidates(unique_id, size)
    if not candidates:
        return False

    telegram_hash: Optional[str] = None
    loop = asyncio.get_running_loop()
    for source in candidates:
        try:
            if not os.path.isfile(source) or os.path.getsize(source) != size:
                continue
            if not by_unique_id:
                if telegram_hash is None:
                    telegram_hash = await _telegram_prefix_hash(client, media, size)
                source_hash = await loop.run_in_executor(
                    None, _sha256_file, source, _INSTANT_PREFIX_BYTES
                )
                if source_hash != telegram_hash:
                    continue
            _materialize_instant(source, target)
            if temp_target and os.path.exists(temp_target):
                try:
                    os.remove(temp_target)
                except OSError:
                    pass
            content_hash = await loop.run_in_executor(None, _sha256_file, source)
            get_storage().upsert_file(
                {
                    "path": os.path.relpath(target, app.save_path).replace("\\", "/"),
                    "size": size,
                    "modified_at": time.time(),
                    "media_type": getattr(getattr(message, "media", None), "value", "")
                    or "",
                    "chat_id": node.chat_id,
                    "message_id": message.id,
                    "file_unique_id": unique_id,
                    "content_hash": content_hash,
                }
            )
            node.is_instant = True
            logger.info(
                f"id={message.id} {ui_name} 秒传命中本地文件 "
                f"{os.path.basename(source)}（{size} bytes）"
            )
            return True
        except Exception as exc:
            logger.warning(f"id={message.id} 秒传检测跳过候选 {source}: {exc}")
            continue
    return False


# pylint: disable = R0912


async def _get_media_meta(
    chat_id: Union[int, str],
    message: pyrogram.types.Message,
    media_obj: Union[Audio, Document, Photo, Video, VideoNote, Voice],
    _type: str,
) -> Tuple[str, str, Optional[str]]:
    """Extract file name and file id from media object.

    Parameters
    ----------
    media_obj: Union[Audio, Document, Photo, Video, VideoNote, Voice]
        Media object to be extracted.
    _type: str
        Type of media object.

    Returns
    -------
    Tuple[str, str, Optional[str]]
        file_name, file_format
    """
    if _type in ["audio", "document", "video"]:
        # pylint: disable = C0301
        file_format: Optional[str] = media_obj.mime_type.split("/")[-1]  # type: ignore
    else:
        file_format = None

    file_name = None
    temp_file_name = None
    dirname = validate_title(f"{chat_id}")
    if message.chat and message.chat.title:
        dirname = validate_title(f"{message.chat.title}")

    if message.date:
        datetime_dir_name = message.date.strftime(app.date_format)
    else:
        datetime_dir_name = "0"

    if _type in ["voice", "video_note"]:
        # pylint: disable = C0209
        file_format = media_obj.mime_type.split("/")[-1]  # type: ignore
        file_save_path = app.get_file_save_path(_type, dirname, datetime_dir_name)
        file_name = "{} - {}_{}.{}".format(
            message.id,
            _type,
            media_obj.date.isoformat(),  # type: ignore
            file_format,
        )
        file_name = validate_title(file_name)
        temp_file_name = os.path.join(app.temp_save_path, dirname, file_name)

        file_name = os.path.join(file_save_path, file_name)
    else:
        file_name = getattr(media_obj, "file_name", None)
        caption = getattr(message, "caption", None)

        file_name_suffix = ".unknown"
        if not file_name:
            file_name_suffix = get_extension(
                media_obj.file_id, getattr(media_obj, "mime_type", "")
            )
        else:
            # file_name = file_name.split(".")[0]
            _, file_name_without_suffix = os.path.split(os.path.normpath(file_name))
            file_name, file_name_suffix = os.path.splitext(file_name_without_suffix)
            if not file_name_suffix:
                file_name_suffix = get_extension(
                    media_obj.file_id, getattr(media_obj, "mime_type", "")
                )

        if caption:
            caption = validate_title(caption)
            app.set_caption_name(chat_id, message.media_group_id, caption)
            app.set_caption_entities(
                chat_id, message.media_group_id, message.caption_entities
            )
        else:
            caption = app.get_caption_name(chat_id, message.media_group_id)

        if not file_name and message.photo:
            file_name = f"{message.photo.file_unique_id}"

        gen_file_name = (
            app.get_file_name(message.id, file_name, caption) + file_name_suffix
        )

        file_save_path = app.get_file_save_path(_type, dirname, datetime_dir_name)

        temp_file_name = os.path.join(app.temp_save_path, dirname, gen_file_name)

        file_name = os.path.join(file_save_path, gen_file_name)
    return truncate_filename(file_name), truncate_filename(temp_file_name), file_format


def _chat_display_title(message: pyrogram.types.Message, chat_id) -> str:
    """Human-readable chat name, used by the task and history pages."""
    chat = getattr(message, "chat", None)
    if chat is None:
        return ""
    title = getattr(chat, "title", None)
    if title:
        return str(title)
    first = getattr(chat, "first_name", None) or ""
    last = getattr(chat, "last_name", None) or ""
    full_name = f"{first} {last}".strip()
    if full_name:
        return full_name
    username = getattr(chat, "username", None)
    return str(username) if username else ""


def _message_display_name(message: pyrogram.types.Message) -> str:
    """Best-effort display name for a queued message."""
    try:
        media = getattr(message, "media", None)
        if media:
            media_obj = getattr(message, media.value, None)
            file_name = getattr(media_obj, "file_name", None)
            if file_name:
                return os.path.basename(file_name)
        if message.caption:
            return str(message.caption).replace("\n", " ")[:80]
    except Exception:
        pass
    return f"#{message.id}"


def _serialize_node(node: TaskNode) -> str:
    """Persist the parts of a task node needed to resume a download."""
    return json.dumps(
        {
            "chat_id": node.chat_id,
            "from_user_id": node.from_user_id,
            "reply_message_id": node.reply_message_id,
            "reply_message": node.reply_message,
            "upload_telegram_chat_id": node.upload_telegram_chat_id,
            "has_protected_content": node.has_protected_content,
            "download_filter": node.download_filter,
            "limit": node.limit,
            "start_offset_id": node.start_offset_id,
            "end_offset_id": node.end_offset_id,
            "task_id": node.task_id,
            "topic_id": node.topic_id,
            "task_type": node.task_type.value if node.task_type else TaskType.Download.value,
            "total_task": node.total_task,
            "is_bot": bool(node.bot),
            # Forward-to-bot tasks keep their message in the bot's private chat
            # and must be fetched/downloaded with the bot client on resume.
            "via_bot_client": bool(
                node.client is not None and getattr(node.client, "is_bot", False)
            ),
        },
        ensure_ascii=False,
    )


def _restore_node(data: dict, bot_client=None) -> TaskNode:
    """Rebuild a task node from persisted JSON."""
    via_bot = bool(data.get("via_bot_client"))
    node = TaskNode(
        chat_id=data["chat_id"],
        from_user_id=data.get("from_user_id"),
        reply_message_id=data.get("reply_message_id", 0),
        replay_message=data.get("reply_message"),
        upload_telegram_chat_id=data.get("upload_telegram_chat_id"),
        has_protected_content=data.get("has_protected_content", False),
        download_filter=data.get("download_filter"),
        limit=data.get("limit", 0),
        start_offset_id=data.get("start_offset_id", 0),
        end_offset_id=data.get("end_offset_id", 0),
        bot=bot_client if data.get("is_bot") else None,
        task_type=TaskType(data.get("task_type", TaskType.Download.value)),
        task_id=data.get("task_id", 0),
        topic_id=data.get("topic_id", 0),
    )
    # Reattach the client used to download. Forward-to-bot tasks were created
    # with node.client = bot client; without this the worker uses the user
    # account client and cannot access the message at all.
    if via_bot and bot_client is not None:
        node.client = bot_client
    if bot_client and data.get("is_bot"):
        # The bot status loop only reports nodes marked as running. Original
        # bot tasks set is_running = True after enqueueing; restored nodes must
        # do the same or their progress never updates in the bot chat.
        node.is_running = True
        node.total_task = int(data.get("total_task", 0)) or 1
        _bot.add_task_node(node)
    return node


async def add_download_task(
    message: pyrogram.types.Message,
    node: TaskNode,
    expand_group: bool = True,
):
    """Add Download task"""
    if message.empty:
        return False
    if task_registry.get(node.chat_id, message.id) is not None:
        # Startup resume and a manual "continue" click can race; never queue
        # the same message twice or one worker will unregister the other.
        logger.info(f"Task {node.chat_id}/{message.id} is already running")
        return False

    # Telegram albums (several videos/photos in one post) are separate
    # messages that share a media_group_id. A message link points at only one
    # of them, so expand the whole group before queuing. The members enqueued
    # here are registered immediately, so later history iterations skip them.
    if expand_group and getattr(message, "media_group_id", None):
        client = node.client or _main_client
        if client is not None:
            try:
                group = await client.get_media_group(node.chat_id, message.id)
            except Exception as exc:
                logger.warning(
                    f"Could not expand media group of message {node.chat_id}/"
                    f"{message.id}: {exc}"
                )
                group = []
            if len(group) > 1:
                added = 0
                for member in group:
                    if await add_download_task(member, node, expand_group=False):
                        added += 1
                if added:
                    return True

    node.download_status[message.id] = DownloadStatus.Downloading
    # Persist the channel access_hash while the message/client are still valid,
    # so a later restart can re-resolve this private channel instead of failing
    # with PEER_ID_INVALID and leaving the task stuck in "queued".
    await _persist_chat_peer(node.client or _main_client, node.chat_id)
    chat_title = _chat_display_title(message, node.chat_id)
    if chat_title:
        get_storage().save_chat_title(node.chat_id, chat_title)
    get_storage().upsert_queue(
        node.chat_id,
        message.id,
        _serialize_node(node),
        _message_display_name(message),
    )
    task_registry.register(node.chat_id, message.id, node)
    await queue.put((message, node))
    node.total_task += 1
    return True


async def save_msg_to_file(
    app, chat_id: Union[int, str], message: pyrogram.types.Message
):
    """Write message text into file"""
    dirname = validate_title(
        message.chat.title if message.chat and message.chat.title else str(chat_id)
    )
    datetime_dir_name = message.date.strftime(app.date_format) if message.date else "0"

    file_save_path = app.get_file_save_path("msg", dirname, datetime_dir_name)
    file_name = os.path.join(
        app.temp_save_path,
        file_save_path,
        f"{app.get_file_name(message.id, None, None)}.txt",
    )

    os.makedirs(os.path.dirname(file_name), exist_ok=True)

    if _is_exist(file_name):
        return DownloadStatus.SkipDownload, None

    with open(file_name, "w", encoding="utf-8") as f:
        f.write(message.text or "")

    return DownloadStatus.SuccessDownload, file_name


async def download_task(
    client: pyrogram.Client, message: pyrogram.types.Message, node: TaskNode
):
    """Download and Forward media"""

    download_status, file_name = await download_media(
        client, message, app.media_types, app.file_formats, node
    )

    if app.enable_download_txt and message.text and not message.media:
        download_status, file_name = await save_msg_to_file(app, node.chat_id, message)

    if not node.bot:
        app.set_download_id(node, message.id, download_status)

    node.download_status[message.id] = download_status

    file_size = os.path.getsize(file_name) if file_name else 0
    status_text = {
        DownloadStatus.SuccessDownload: "success",
        DownloadStatus.SkipDownload: "skipped",
        DownloadStatus.FailedDownload: "failed",
        DownloadStatus.Downloading: "downloading",
    }.get(download_status, "unknown")
    media_type = getattr(getattr(message, "media", None), "value", "") or ""
    error_text = getattr(node, "last_error", "") if status_text != "success" else ""
    instant = bool(getattr(node, "is_instant", False))
    media_obj = getattr(message, media_type, None) if media_type else None
    file_unique_id = str(getattr(media_obj, "file_unique_id", "") or "")
    storage = get_storage()
    chat_title = _chat_display_title(message, node.chat_id)
    if chat_title:
        storage.save_chat_title(node.chat_id, chat_title)
    storage.update_queue_status(node.chat_id, message.id, status_text)
    storage.add_record(
        {
            "chat_id": node.chat_id,
            "message_id": message.id,
            "file_name": os.path.basename(file_name) if file_name else "",
            "file_path": file_name or "",
            "file_size": file_size,
            "media_type": media_type,
            "status": status_text,
            "error": error_text,
            "instant": instant,
            "task_id": node.task_id,
        }
    )
    storage.upsert_progress(
        {
            "chat_id": node.chat_id,
            "message_id": message.id,
            "file_name": os.path.basename(file_name) if file_name else "",
            "down_byte": file_size,
            "total_size": file_size,
            "status": status_text,
            "error": error_text,
            "instant": instant,
            "task_id": node.task_id,
            "started_at": time.time(),
        }
    )
    if file_name:
        storage.upsert_file(
            {
                "path": os.path.relpath(file_name, app.save_path).replace("\\", "/"),
                "size": file_size,
                "modified_at": time.time(),
                "media_type": media_type,
                "chat_id": node.chat_id,
                "message_id": message.id,
                "file_unique_id": file_unique_id,
            }
        )

    await upload_telegram_chat(
        client,
        node.upload_user if node.upload_user else client,
        app,
        node,
        message,
        download_status,
        file_name,
    )

    # rclone upload
    if (
        not node.upload_telegram_chat_id
        and download_status is DownloadStatus.SuccessDownload
    ):
        ui_file_name = file_name
        if app.hide_file_name:
            ui_file_name = f"****{os.path.splitext(file_name)[-1]}"
        if await app.upload_file(
            file_name, update_cloud_upload_stat, (node, message.id, ui_file_name)
        ):
            node.upload_success_count += 1

    await report_bot_download_status(
        node.bot,
        node,
        download_status,
        file_size,
    )


# pylint: disable = R0915,R0914


@record_download_status
async def download_media(
    client: pyrogram.client.Client,
    message: pyrogram.types.Message,
    media_types: List[str],
    file_formats: dict,
    node: TaskNode,
):
    """
    Download media from Telegram.

    Each of the files to download are retried 3 times with a
    delay of 5 seconds each.

    Parameters
    ----------
    client: pyrogram.client.Client
        Client to interact with Telegram APIs.
    message: pyrogram.types.Message
        Message object retrieved from telegram.
    media_types: list
        List of strings of media types to be downloaded.
        Ex : `["audio", "photo"]`
        Supported formats:
            * audio
            * document
            * photo
            * video
            * voice
    file_formats: dict
        Dictionary containing the list of file_formats
        to be downloaded for `audio`, `document` & `video`
        media types.

    Returns
    -------
    int
        Current message id.
    """

    # pylint: disable = R0912

    file_name: str = ""
    ui_file_name: str = ""
    node.last_error = ""
    node.is_instant = False
    task_start_time: float = time.time()
    media_size = 0
    _media = None
    # Refresh the message to get full media metadata. This call must stay
    # inside a guarded path: on a just-restarted client the peer may not be
    # cached yet (PEER_ID_INVALID), and an uncaught error here used to leave
    # the task stuck in "downloading" forever with no error shown.
    logger.debug(f"download_media {node.chat_id}/{message.id}: fetching fresh message")
    try:
        refreshed = await fetch_message(client, message)
        if refreshed and not getattr(refreshed, "empty", False):
            message = refreshed
    except Exception as exc:
        # The message handed to us is already a real one (e.g. recovered from
        # the queue); keep using it when the refresh fails.
        logger.debug(
            f"download_media {node.chat_id}/{message.id}: message refresh failed "
            f"({exc}); using queued message as-is"
        )
    logger.debug(f"download_media {node.chat_id}/{message.id}: media={getattr(message, 'media', None)}")
    try:
        for _type in media_types:
            _media = getattr(message, _type, None)
            if _media is None:
                continue
            file_name, temp_file_name, file_format = await _get_media_meta(
                node.chat_id, message, _media, _type
            )
            media_size = getattr(_media, "file_size", 0)

            # Use only the file name (not the full Windows path) for display
            # and for progress persistence so the web UI stays readable.
            ui_file_name = os.path.basename(file_name)
            if app.hide_file_name:
                ui_file_name = f"****{os.path.splitext(ui_file_name)[-1]}"

            if _can_download(_type, file_formats, file_format):
                if _is_exist(file_name):
                    file_size = os.path.getsize(file_name)
                    if file_size or file_size == media_size:
                        logger.info(
                            f"id={message.id} {ui_file_name} "
                            f"{_t('already download,download skipped')}.\n"
                        )

                        return DownloadStatus.SkipDownload, None
            else:
                node.last_error = "媒体类型或格式被当前配置过滤"
                return DownloadStatus.SkipDownload, None

            if await _try_instant_download(
                client, message, _media, file_name, temp_file_name, ui_file_name, node
            ):
                return DownloadStatus.SuccessDownload, file_name

            break
    except Exception as e:
        node.last_error = str(e)
        logger.error(
            f"Message[{message.id}]: "
            f"{_t('could not be downloaded due to following exception')}:\n[{e}].",
            exc_info=True,
        )
        return DownloadStatus.FailedDownload, None
    if _media is None:
        node.last_error = "消息中没有可下载的媒体"
        return DownloadStatus.SkipDownload, None

    message_id = message.id

    for retry in range(3):
        try:
            temp_download_path = await client.download_media(
                message,
                file_name=temp_file_name,
                progress=update_download_status,
                progress_args=(
                    message_id,
                    ui_file_name,
                    task_start_time,
                    node,
                    client,
                ),
            )

            if temp_download_path and isinstance(temp_download_path, str):
                _check_download_finish(media_size, temp_download_path, ui_file_name)
                await asyncio.sleep(0.5)
                _move_to_download_path(temp_download_path, file_name)
                # TODO: if not exist file size or media
                return DownloadStatus.SuccessDownload, file_name
        except pyrogram.errors.exceptions.bad_request_400.BadRequest as exc:
            node.last_error = "文件引用过期或文件校验失败，正在重新获取"
            logger.warning(
                f"Message[{message.id}]: {_t('file reference expired, refetching')}..."
            )
            await asyncio.sleep(RETRY_TIME_OUT)
            message = await fetch_message(client, message)
            if _check_timeout(retry, message.id):
                node.last_error = f"重试 3 次后仍失败：{getattr(exc, 'MESSAGE', str(exc))}"
                logger.error(
                    f"Message[{message.id}]: "
                    f"{_t('file reference expired for 3 retries, download skipped.')}"
                )
        except pyrogram.errors.exceptions.flood_420.FloodWait as wait_err:
            node.last_error = f"触发 Telegram 限速，等待 {wait_err.value} 秒"
            await asyncio.sleep(wait_err.value)
            logger.warning("Message[{}]: FlowWait {}", message.id, wait_err.value)
            _check_timeout(retry, message.id)
        except TypeError:
            node.last_error = "下载超时"
            # pylint: disable = C0301
            logger.warning(
                f"{_t('Timeout Error occurred when downloading Message')}[{message.id}], "
                f"{_t('retrying after')} {RETRY_TIME_OUT} {_t('seconds')}"
            )
            await asyncio.sleep(RETRY_TIME_OUT)
            if _check_timeout(retry, message.id):
                logger.error(
                    f"Message[{message.id}]: {_t('Timing out after 3 reties, download skipped.')}"
                )
        except Exception as e:
            node.last_error = str(e)
            # pylint: disable = C0301
            logger.error(
                f"Message[{message.id}]: "
                f"{_t('could not be downloaded due to following exception')}:\n[{e}].",
                exc_info=True,
            )
            break

    if not node.last_error:
        node.last_error = "下载失败（未提供具体原因）"
    return DownloadStatus.FailedDownload, None


def _load_config():
    """Load config"""
    app.load_config()


def _check_config() -> bool:
    """Check config"""
    print_meta(logger)
    try:
        _load_config()
        os.makedirs(app.log_file_path, exist_ok=True)
        logger.add(
            os.path.join(app.log_file_path, "tdl.log"),
            rotation="10 MB",
            retention="10 days",
            level=app.log_level,
        )
        try:
            logging.getLogger().setLevel(app.log_level.upper())
            # Pyrogram wire-level DEBUG floods the terminal and hides the login prompt.
            # Keep it quiet; application-level DEBUG logs still go through loguru.
            logging.getLogger("pyrogram").setLevel(logging.WARNING)
        except ValueError:
            logger.warning(f"invalid log_level in config: {app.log_level}")
    except Exception as e:
        logger.exception(f"load config error: {e}")
        return False

    return True


async def worker(client: pyrogram.client.Client):
    """Work for download task"""
    while app.is_running:
        try:
            item = await queue.get()
            message = item[0]
            node: TaskNode = item[1]

            try:
                storage = get_storage()
                storage.update_queue_status(node.chat_id, message.id, "downloading")
                # The task page reads progress rows first, so the status must move
                # there too. Otherwise a worker that already picked the task up is
                # still rendered as "queued".
                storage.set_progress_status(node.chat_id, message.id, "downloading")
                # Keep the history row in sync so a resumed task is not still
                # counted as "interrupted" in the dashboard while it downloads.
                storage.set_record_status(node.chat_id, message.id, "downloading")
                logger.info(f"Start download task {node.chat_id}/{message.id}")
                if node.is_stop_transmission:
                    continue
                if node.client:
                    await download_task(node.client, message, node)
                else:
                    await download_task(client, message, node)
            finally:
                # Release the registry lock on every exit path, including a
                # task cancelled before pickup or a failed status update.
                # A leaked lock makes every later resume silently no-op.
                task_registry.unregister(node.chat_id, message.id)
        except Exception as e:
            logger.exception(f"{e}")


async def download_chat_task(
    client: pyrogram.Client,
    chat_download_config: ChatDownloadConfig,
    node: TaskNode,
):
    """Download all task"""
    # An explicit start id means "from N to M" and is walked ascending.
    # A bare link has no start id, so walk newest to oldest instead.
    ascending = bool(node.start_offset_id)
    messages_iter = get_chat_history_v2(
        client,
        node.chat_id,
        limit=node.limit,
        max_id=node.end_offset_id,
        offset_id=chat_download_config.last_read_message_id,
        reverse=ascending,
    )

    chat_download_config.node = node

    if chat_download_config.ids_to_retry:
        logger.info(f"{_t('Downloading files failed during last run')}...")
        skipped_messages: list = await client.get_messages(  # type: ignore
            chat_id=node.chat_id, message_ids=chat_download_config.ids_to_retry
        )

        for message in skipped_messages:
            await add_download_task(message, node)

    async for message in messages_iter:  # type: ignore
        meta_data = MetaData()

        caption = message.caption
        if caption:
            caption = validate_title(caption)
            app.set_caption_name(node.chat_id, message.media_group_id, caption)
            app.set_caption_entities(
                node.chat_id, message.media_group_id, message.caption_entities
            )
        else:
            caption = app.get_caption_name(node.chat_id, message.media_group_id)
        set_meta_data(meta_data, message, caption)

        if app.need_skip_message(chat_download_config, message.id):
            continue

        if app.exec_filter(chat_download_config, meta_data):
            await add_download_task(message, node)
        else:
            node.download_status[message.id] = DownloadStatus.SkipDownload
            if message.media_group_id:
                await upload_telegram_chat(
                    client,
                    node.upload_user,
                    app,
                    node,
                    message,
                    DownloadStatus.SkipDownload,
                )

    chat_download_config.need_check = True
    chat_download_config.total_task = node.total_task
    node.is_running = True


async def download_all_chat(client: pyrogram.Client):
    """Download All chat"""
    for key, value in app.chat_download_config.items():
        value.node = TaskNode(chat_id=key)
        try:
            await download_chat_task(client, value, value.node)
        except Exception as e:
            logger.warning(f"Download {key} error: {e}")
        finally:
            value.need_check = True


async def _persist_chat_peer(client: pyrogram.Client, chat_id) -> None:
    """Cache a channel/supergroup's access_hash into the session storage.

    Pyrogram resolves channels via channels.GetChannels(InputChannel(id, 0)),
    but it skips "min" entities when caching peers, so for private channels the
    access_hash is often never written to the session. After a restart the peer
    is gone and get_chat()/get_messages() fail with PEER_ID_INVALID forever,
    stranding resumed tasks in "queued". Here we explicitly fetch the channel
    (using a client that can access it) and store the real access_hash.

    Safe to call repeatedly and on any client: failures are non-fatal.
    """
    if client is None:
        return
    try:
        # chat_id arrives as a string from SQLite and as int in memory; normalize.
        chat_id = int(chat_id)
        # Only channels/supergroups need an explicit access_hash. Users and
        # basic groups are already handled by Pyrogram's normal flow.
        if chat_id >= 0 or utils.get_peer_type(chat_id) != "channel":
            return
        peer_id = utils.get_channel_id(chat_id)
        resolved = await client.resolve_peer(chat_id)
        access_hash = getattr(resolved, "access_hash", None)
        if access_hash is None:
            return
        await client.storage.update_peers(
            [
                (
                    peer_id,
                    access_hash,
                    "channel",
                    None,
                    None,
                )
            ]
        )
        logger.debug(f"Cached channel peer {chat_id} access_hash in session")
    except Exception as exc:
        logger.debug(f"Could not cache channel peer {chat_id}: {exc}")


async def _fetch_resume_message(chat_id, message_id, client, bot_client, via_bot):
    """Fetch one message while recovering a queued task.

    A just-restarted Pyrogram client often has no access_hash for the channel in
    its local peer cache, so get_messages() fails with PEER_ID_INVALID. Calling
    get_chat() first forces Pyrogram to resolve and cache the peer. The user and
    bot clients can also have different channel memberships, so every available
    client is tried (an exception on one must not prevent trying the others).

    Returns (message, fetched_by_bot); message is None when all clients fail.
    """
    candidates = []
    primary = bot_client if via_bot else client
    if primary is not None:
        candidates.append((primary, bool(via_bot)))
    fallback = client if via_bot else bot_client
    if fallback is not None and fallback is not primary:
        candidates.append((fallback, not bool(via_bot)))

    last_error = None
    for attempt in range(2):
        for current, by_bot in candidates:
            try:
                # Persist the channel access_hash before get_chat(), otherwise
                # a private channel resolved only in a previous run is gone
                # from the session and both get_chat()/get_messages() fail with
                # PEER_ID_INVALID on every restart.
                await _persist_chat_peer(current, chat_id)
                # Warm the peer cache; failure here is non-fatal because the
                # get_messages() call below is the authoritative check.
                try:
                    await current.get_chat(chat_id)
                except Exception:
                    pass
                msg = await current.get_messages(chat_id, message_id)
                if msg and not getattr(msg, "empty", False):
                    return msg, by_bot
            except Exception as exc:
                last_error = exc
                logger.debug(
                    f"Resume fetch {chat_id}/{message_id} via "
                    f"{'bot' if by_bot else 'user'} client failed: {exc}"
                )
        if attempt == 0:
            # A freshly started client may need a moment to resolve peers.
            await asyncio.sleep(1.5)

    if last_error is not None:
        logger.debug(
            f"Could not fetch message {chat_id}/{message_id} from any client: {last_error}"
        )
    return None, via_bot


async def _resume_queue_row(row, client: pyrogram.Client) -> bool:
    """Rebuild and enqueue one persisted queue row. Returns True on success."""
    storage = get_storage()
    try:
        data = json.loads(row["node_json"])
        bot_client = _bot.bot if app.bot_token else None
        node = _restore_node(data, bot_client)

        # A task created by forwarding media to the bot keeps its message in
        # the bot's private chat with the user (chat_id == user id). Such
        # messages are invisible to the user account client, so fetch them
        # with the bot client. Everything else uses the user client.
        via_bot = bool(data.get("via_bot_client")) or (
            bot_client is not None and bool(data.get("is_bot"))
            and str(data.get("chat_id")) == str(data.get("from_user_id"))
        )
        via_bot = via_bot and bot_client is not None
        message, fetched_by_bot = await _fetch_resume_message(
            row["chat_id"], row["message_id"], client, bot_client, via_bot
        )
        # Download with the same client that could actually read the message.
        # A PEER_ID_INVALID on the primary client must not leave node.client
        # pinned to a client that cannot access this channel.
        node.client = bot_client if fetched_by_bot else None

        if not message or getattr(message, "empty", False):
            logger.warning(
                f"Cannot fetch message for {row['chat_id']}/{row['message_id']} "
                f"yet; keeping task queued for retry"
            )
            storage.update_queue_status(row["chat_id"], row["message_id"], "queued")
            return False

        # A previous attempt may have registered the task in memory before the
        # process restarted or the download was interrupted. Without clearing
        # that stale lock add_download_task() silently refuses to enqueue.
        if row.get("status") != "downloading":
            task_registry.unregister(row["chat_id"], row["message_id"])

        added = await add_download_task(message, node)
        if not added:
            logger.warning(
                f"Task {row['chat_id']}/{row['message_id']} was not enqueued; "
                f"keeping it queued for retry"
            )
            storage.update_queue_status(row["chat_id"], row["message_id"], "queued")
            return False
        return True
    except Exception as exc:
        logger.warning(
            f"Could not resume task {row['chat_id']}/{row['message_id']}: {exc}; "
            f"keeping task queued for retry"
        )
        storage.update_queue_status(row["chat_id"], row["message_id"], "queued")
        return False


async def resume_queued_tasks(client: pyrogram.Client):
    """Re-enqueue downloads that were interrupted by a restart."""
    pending = get_storage().get_pending_queue()
    if not pending:
        return

    logger.info(f"Resuming {len(pending)} interrupted download task(s)")
    for row in pending:
        await _resume_queue_row(row, client)


async def resume_task_by_id(chat_id, message_id) -> dict:
    """Manually retry one interrupted task from the admin UI."""
    global _main_client
    for _ in range(30):
        if _clients_ready:
            break
        await asyncio.sleep(0.5)
    else:
        return {"ok": False, "error": "Telegram clients are still starting"}
    storage = get_storage()
    row = storage.get_queue_item(chat_id, message_id)

    if row is None:
        # Old interrupted tasks may predate the queue table. Rebuild a minimal
        # queue entry from progress and let the normal resume path fetch it.
        progress = storage.get_progress_item(chat_id, message_id) or {}
        file_name = os.path.basename(str(progress.get("file_name") or "").replace("\\", "/"))
        bot_client = _bot.bot if app.bot_token else None
        data = {
            "chat_id": chat_id,
            "from_user_id": chat_id,
            "reply_message_id": 0,
            "reply_message": "",
            "upload_telegram_chat_id": None,
            "has_protected_content": False,
            "download_filter": None,
            "limit": 1,
            "start_offset_id": 0,
            "end_offset_id": 0,
            "task_id": progress.get("task_id", 0) or 0,
            "topic_id": 0,
            "task_type": TaskType.Download.value,
            "total_task": 1,
            "is_bot": bool(bot_client),
            "via_bot_client": bool(bot_client),
        }
        storage.upsert_queue(
            chat_id,
            message_id,
            json.dumps(data, ensure_ascii=False),
            file_name or f"#{message_id}",
        )
        row = storage.get_queue_item(chat_id, message_id)

    if row is None:
        return {"ok": False, "error": "task not found"}

    storage.update_queue_status(chat_id, message_id, "queued")
    ok = await _resume_queue_row(row, _main_client)
    if ok:
        return {"ok": True, "message": f"task {message_id} requeued"}
    return {"ok": False, "error": "message unavailable, task kept queued"}


async def run_until_all_task_finish():
    """Normal download"""
    while True:
        finish: bool = True
        for _, value in app.chat_download_config.items():
            if not value.need_check or value.total_task != value.finish_task:
                finish = False

        if (
            (not app.bot_token and finish)
            or app.restart_program
            or app.pending_restart
        ):
            break

        await asyncio.sleep(1)


def _exec_loop():
    """Exec loop"""

    app.loop.run_until_complete(run_until_all_task_finish())


def _create_client() -> HookClient:
    """Create a fresh Telegram client using the current app configuration."""
    return HookClient(
        "media_downloader",
        api_id=app.api_id,
        api_hash=app.api_hash,
        proxy=app.proxy,
        workdir=app.session_file_path,
        start_timeout=app.start_timeout,
        no_updates=True,
    )


async def start_server(client: pyrogram.Client):
    """
    Start the server using the provided client.

    client.start() performs a real Telegram authorization check, so it is also
    our session-validity test: an expired/revoked session raises here.
    """
    await client.start()
    # Fetch the real account from Telegram so the admin UI can show who is
    # logged in, and mark the session as server-validated.
    if auth_service is not None:
        try:
            me = await client.get_me()
            auth_service.set_account(me, valid=True)
        except SESSION_AUTH_ERRORS:
            raise
        except Exception as exc:
            logger.warning(f"Could not fetch Telegram account info: {exc}")


async def start_with_valid_session(client: pyrogram.Client) -> pyrogram.Client:
    """Start the client, or re-authenticate through the web UI if it is stale."""
    try:
        await start_server(client)
        return client
    except SESSION_AUTH_ERRORS as exc:
        reason = type(exc).__name__
        if auth_service is not None:
            auth_service.invalidate_account(reason)
        logger.warning(
            f"Telegram session was rejected by the server ({reason}). "
            "The web admin will wait for a new login."
        )
        try:
            if client.is_connected:
                await client.stop()
        except Exception:
            pass
        if auth_service is not None:
            await auth_service.close()
        AuthService.clear_session_files(app)
        if auth_service is None:
            raise
        logger.warning(
            "Open the web admin to sign in again: "
            f"http://127.0.0.1:{app.web_port}"
        )
        await auth_service.wait_for_authorization()
        await auth_service.close()
        fresh_client = _create_client()
        set_max_concurrent_transmissions(fresh_client, app.max_concurrent_transmissions)
        await start_server(fresh_client)
        return fresh_client


async def stop_server(client: pyrogram.Client):
    """
    Stop the server using the provided client.
    """
    await client.stop()


async def wait_for_api_config():
    """Keep the web admin alive until API credentials are submitted."""
    while app.is_running and not app.has_api_config():
        await asyncio.sleep(2)


async def telegram_ping():
    """
    Run a real Telegram round trip for the admin UI latency check.

    get_me() is used instead of a bare network ping: it proves both that the
    configured proxy/network can reach Telegram and that the stored auth key
    is still accepted. Errors are classified so the UI can tell an expired
    session apart from a connectivity problem.
    """
    client = _main_client
    if (
        auth_service is not None
        and (client is None or not client.is_connected or not auth_service.is_authorized())
    ):
        # Before login (or after logout) the main downloader client does not
        # exist yet. The login client can still reach Telegram, so use it for a
        # network-only check instead of reporting a false failure.
        return await auth_service.connectivity_ping()
    if client is None or not client.is_connected:
        return {
            "ok": False,
            "state": "disconnected",
            "error": "Telegram 客户端未连接，请稍后重试或重启程序",
        }
    if auth_service is None or not auth_service.is_authorized():
        return {
            "ok": False,
            "state": "not_logged_in",
            "error": "Telegram 尚未登录",
        }

    started = time.perf_counter()
    try:
        me = await client.get_me()
    except SESSION_AUTH_ERRORS as exc:
        reason = type(exc).__name__
        auth_service.invalidate_account(reason)
        return {
            "ok": False,
            "state": "session_invalid",
            "error": reason,
        }
    except Exception as exc:
        reason = type(exc).__name__
        state = "flood_wait" if reason == "FloodWait" else "network_error"
        return {
            "ok": False,
            "state": state,
            "error": str(exc) or reason,
        }

    if me is None:
        return {
            "ok": False,
            "state": "not_logged_in",
            "error": "Telegram 未返回账号信息，请重新登录",
        }

    latency_ms = int(round((time.perf_counter() - started) * 1000))
    auth_service.set_account(me, valid=True)
    return {
        "ok": True,
        "state": "ok",
        "latency_ms": latency_ms,
        "user": auth_service.status().get("user"),
    }


def main():
    """Main function of the downloader."""
    global auth_service, _main_client, _clients_ready
    app.is_running = True
    _clients_ready = False
    # A web "restart" re-runs main() in the same Python process, so module-level
    # caches survive. A task that was mid-download leaves a stale "Downloading"
    # entry in _download_cache; record_download_status() would then treat the
    # resumed task as already running and skip it forever (stuck at 0 bytes).
    reset_download_cache()
    # Drop stale task locks and pause flags from the previous run too.
    task_registry.reset()
    if consume_admin_password_reset(app.config_file):
        disable_admin_login_requirement()
        logger.success(
            "Admin password cleared from config.yaml; reset_admin_password reset to false."
        )
    while not queue.empty():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            break
    app.load_config()
    tasks = []
    client = None
    app.pre_run()

    if not app.has_api_config():
        # A fresh deployment from the GitHub template still contains
        # your_api_id / your_api_hash. Starting a Pyrogram client here would
        # crash before the admin page is reachable, so keep the web UI up and
        # wait for the credentials to be submitted there.
        auth_service = AuthService(app)
        init_web(app, auth_service, resume_task_by_id, telegram_ping)
        logger.warning(
            "Telegram API ID/Hash is not configured. Open the web admin to fill it in: "
            f"http://127.0.0.1:{app.web_port}"
        )
        app.loop.run_until_complete(wait_for_api_config())
        if app.has_api_config():
            logger.info("Telegram API configuration received; restarting downloader...")
            app.pending_restart = True
        return

    client = _create_client()
    try:
        # Keep queued/downloading rows for resume, drop terminal rows from
        # previous runs so the queue table does not grow without bound.
        get_storage().clear_finished_queue()
        get_storage().mark_progress_interrupted()
        auth_service = AuthService(app)
        init_web(app, auth_service, resume_task_by_id, telegram_ping)

        if not auth_service.is_authorized():
            logger.warning(
                "Telegram is not logged in. Open the web admin to sign in: "
                f"http://127.0.0.1:{app.web_port}"
            )
            app.loop.run_until_complete(auth_service.wait_for_authorization())
            app.loop.run_until_complete(auth_service.close())

        set_max_concurrent_transmissions(client, app.max_concurrent_transmissions)

        client = app.loop.run_until_complete(start_with_valid_session(client))
        _main_client = client
        logger.success(_t("Successfully started (Press Ctrl+C to stop)"))

        app.loop.create_task(download_all_chat(client))
        for _ in range(app.max_download_task):
            task = app.loop.create_task(worker(client))
            tasks.append(task)

        if app.bot_token:
            app.loop.run_until_complete(
                start_download_bot(app, client, add_download_task, download_chat_task)
            )

        _clients_ready = True
        app.loop.run_until_complete(resume_queued_tasks(client))
        _exec_loop()
    except KeyboardInterrupt:
        logger.info(_t("KeyboardInterrupt"))
    except Exception as e:
        logger.exception("{}", e)
    finally:
        app.is_running = False
        if app.bot_token:
            app.loop.run_until_complete(stop_download_bot())
        if client is not None and app.pending_logout and client.is_connected:
            try:
                app.loop.run_until_complete(client.log_out())
                logger.info("Telegram session logged out on server")
            except Exception as exc:
                logger.warning(f"Telegram server logout failed: {exc}")
        if client is not None and client.is_connected:
            app.loop.run_until_complete(stop_server(client))
        for task in tasks:
            task.cancel()
        logger.info(_t("Stopped!"))
        # check_for_updates(app.proxy)
        logger.info(f"{_t('update config')}......")
        app.update_config()
        logger.success(
            f"{_t('Updated last read message_id to config file')},"
            f"{_t('total download')} {app.total_download_task}, "
            f"{_t('total upload file')} "
            f"{app.cloud_drive_config.total_upload_success_file_count}"
        )


if __name__ == "__main__":
    if _check_config():
        while True:
            main()

            if app.pending_logout:
                # Close the login client first: it still holds the temporary
                # session file open, so on Windows the file cannot be removed
                # or renamed while that handle exists.
                try:
                    if auth_service is not None:
                        app.loop.run_until_complete(auth_service.close())
                except Exception as exc:
                    logger.warning(f"Could not close auth client on logout: {exc}")
                AuthService.clear_session_files(app)
                app.pending_logout = False

            if not app.pending_restart:
                break

            app.pending_restart = False
            logger.info("Restarting application in place...")

"""Kaggle 私有 Dataset 文件并发上传，进度与异常输出不含凭据。"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
import io
import logging
import os
from pathlib import Path
import re
import sys
from threading import Event, Lock, Thread
import time

import requests

from cloud_tts_quota import atomic_json, file_lock, read_json
from cloud_tts_worker import sha256_file, spec_hash

MIB = 1024**2
RETRIES = 5
TOKEN_MAX_AGE = 6 * 24 * 3600
TRANSIENT = {408, 429, 500, 502, 503, 504}
EXPIRED_TOKEN = re.compile(r"(?:upload|blob|file)[ _-]*token|\btoken\b", re.I)
INVALID_TOKEN = re.compile(r"expir|invalid|not found|stale|unknown|does not exist", re.I)


class UploadError(Exception):
    pass


class SessionExpired(UploadError):
    pass


@dataclass(frozen=True)
class UploadFile:
    name: str
    path: Path = field(repr=False)
    size: int
    digest: str
    mtime_ns: int


def inventory(directory, state):
    files = []
    for path in sorted(directory.rglob("*")):
        if path in {directory / "dataset-metadata.json", state, state.with_suffix(".lock")}:
            continue
        if path.is_symlink():
            raise UploadError("上传目录包含符号链接")
        if path.is_file():
            stat = path.stat()
            files.append(UploadFile(path.relative_to(directory).as_posix(), path, stat.st_size,
                                    sha256_file(path), stat.st_mtime_ns))
    if not files:
        raise UploadError("上传目录没有数据文件")
    return files


def legacy_client_factory(owner):
    # 导入 legacy loader 前关闭所有自动授权分支，SDK 只收独立目录内的用户名和密码。
    location = os.environ.get("KAGGLE_CONFIG_DIR")
    config = Path(location or ".") / "kaggle.json"
    if not location or not Path(location).is_absolute() or config.is_symlink() or not config.is_file():
        raise UploadError("Kaggle 独立凭据未就绪")
    for name in tuple(os.environ):
        if name.upper() != "KAGGLE_CONFIG_DIR" and (name.upper().startswith("KAGGLE_")
                                                   or name.upper() in {"VERBOSE", "VERBOSE_OUTPUT"}):
            del os.environ[name]

    import kagglesdk
    from kagglesdk import kaggle_env, kaggle_http_client

    def no_token():
        return None, None

    kagglesdk.get_access_token_from_env = kaggle_env.get_access_token_from_env = no_token
    kaggle_http_client.get_access_token_from_env = no_token
    kagglesdk.KaggleCredentials.load = classmethod(lambda cls, *args, **kwargs: None)
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        from kaggle.api.kaggle_api_extended import KaggleApi

        api = KaggleApi()
        api.config = str(config)
        credentials = api.read_config_file(quiet=True)
    username, password = credentials.get("username"), credentials.get("key")
    if not isinstance(username, str) or username.casefold() != owner.casefold() or not password:
        raise UploadError("Kaggle 凭据与 Dataset 所有者不匹配")

    class TimedAdapter(requests.adapters.HTTPAdapter):
        def send(self, request, **kwargs):
            kwargs["timeout"] = kwargs.get("timeout") or (15, 90)
            return super().send(request, **kwargs)

    @contextmanager
    def client():
        with kagglesdk.KaggleClient(env=kaggle_env.KaggleEnv.PROD, username=username, password=password,
                                   user_agent="sc-tts-kaggle-fast-upload") as sdk:
            sdk.http_client()._session.mount("https://", TimedAdapter())
            yield sdk

    return client


def status_code(error):
    response = getattr(error, "response", None)
    return response.status_code if response is not None else None


def start_blob(client, file):
    from kagglesdk.blobs.types.blob_api_service import ApiBlobType, ApiStartBlobUploadRequest

    request = ApiStartBlobUploadRequest()
    request.type = ApiBlobType.DATASET
    request.name = file.name
    request.content_length = file.size
    request.last_modified_epoch_seconds = file.mtime_ns // 10**9
    request.content_type = "application/octet-stream"
    for attempt in range(RETRIES):
        try:
            response = client.blobs.blob_api_client.start_blob_upload(request)
            if not (response.create_url and response.create_url.startswith("https://") and response.token):
                raise UploadError("Kaggle 未返回有效上传会话")
            return response
        except requests.RequestException as exc:
            code = status_code(exc)
            if (code is not None and code not in TRANSIENT) or attempt == RETRIES - 1:
                raise UploadError("Kaggle 上传会话申请失败") from None
            time.sleep(2**attempt)


def put_chunk(session, url, data, content_range):
    headers = {"Content-Length": str(len(data)), "Content-Type": "application/octet-stream"}
    if content_range:
        headers["Content-Range"] = content_range
    try:
        with session.put(url, data=data, headers=headers, timeout=(15, 120), allow_redirects=False) as response:
            code = response.status_code
            if code in {200, 201}:
                return True, 0
            if code == 308:
                received = response.headers.get("Range")
                match = re.fullmatch(r"bytes=0-(\d+)", received or "")
                if received and not match:
                    raise UploadError("GCS 返回了无效的已接收范围")
                return False, int(match[1]) + 1 if match else 0
            if code in {404, 410}:
                raise SessionExpired("GCS 上传会话已过期")
            if code not in TRANSIENT:
                raise UploadError(f"GCS 上传失败（HTTP {code}）")
    except (requests.ConnectionError, requests.Timeout):
        pass
    return None, 0


def send_file(file, url, session, chunk_bytes, progress):
    offset, failures, probe = 0, 0, False
    with file.path.open("rb") as stream:
        while True:
            if probe:
                data, content_range = b"", f"bytes */{file.size}"
            else:
                stream.seek(offset)
                expected = min(chunk_bytes, file.size - offset)
                data = stream.read(expected)
                if len(data) != expected:
                    raise UploadError("文件在上传期间发生变化")
                content_range = f"bytes {offset}-{offset + len(data) - 1}/{file.size}" if data else None
            done, received = put_chunk(session, url, data, content_range)
            if done:
                if not probe and offset + len(data) != file.size:
                    raise UploadError("GCS 提前结束了上传")
                progress(file.name, file.size)
                return
            if done is False and received > offset:
                if received > file.size or (not probe and received > offset + len(data)):
                    raise UploadError("GCS 已接收范围超出已发送数据")
                offset, failures, probe = received, 0, received == file.size
                progress(file.name, offset)
                continue
            if probe and done is False and received <= offset < file.size:
                # 查询结果是服务器的当前偏移。只在确认后重发缺失字节。
                offset, probe = received, False
                progress(file.name, offset)
                continue
            failures += 1
            if failures >= RETRIES:
                raise UploadError("GCS 分块重试次数耗尽")
            time.sleep(2 ** (failures - 1))
            probe = True


class Progress:
    def __init__(self, files, completed):
        self.total = sum(f.size for f in files)
        self.count = len(files)
        self.offsets = {f.name: f.size for f in files if f.name in completed}
        self.completed = set(completed)
        self.base = sum(self.offsets.values())
        self.started = time.monotonic()
        self.lock = Lock()

    def update(self, name, offset):
        with self.lock:
            self.offsets[name] = offset

    def complete(self, name):
        with self.lock:
            self.completed.add(name)

    def report(self):
        with self.lock:
            sent, completed = sum(self.offsets.values()), len(self.completed)
        rate = max(0, sent - self.base) / max(.001, time.monotonic() - self.started) / MIB
        percent = 100 * sent / self.total if self.total else 100 * completed / self.count
        print(f"[upload] {sent/MIB:.1f}/{self.total/MIB:.1f} MiB ({percent:.1f}%) · "
              f"{rate:.2f} MiB/s · files {completed}/{self.count}", flush=True)


def submit_dataset(client, slug, mode, note, tokens):
    from kagglesdk.datasets.types.dataset_api_service import (ApiCreateDatasetRequest, ApiCreateDatasetVersionRequest,
                                                              ApiCreateDatasetVersionRequestBody, ApiDatasetNewFile)

    owner, dataset = slug.split("/")
    files = []
    for token in tokens.values():
        new_file = ApiDatasetNewFile()
        new_file.token = token
        files.append(new_file)
    api = client.datasets.dataset_api_client
    if mode == "create":
        request = ApiCreateDatasetRequest()
        request.owner_slug, request.slug, request.title = owner, dataset, dataset
        request.license_name, request.is_private, request.files = "other", True, files
        response = api.create_dataset(request)
    else:
        request = ApiCreateDatasetVersionRequest()
        request.owner_slug, request.dataset_slug = owner, dataset
        body = ApiCreateDatasetVersionRequestBody()
        body.version_notes, body.files, body.delete_old_versions = note, files, False
        request.body = body
        response = api.create_dataset_version(request)
    error = response.error
    if error or str(response.status).lower() in {"error", "failed"}:
        return error or "failed"
    return None


def require_private_dataset(client, slug):
    from kagglesdk.datasets.types.dataset_api_service import ApiGetDatasetMetadataRequest

    request = ApiGetDatasetMetadataRequest()
    request.owner_slug, request.dataset_slug = slug.split("/")
    response = client.datasets.dataset_api_client.get_dataset_metadata(request)
    if response.error_message or response.info is None or response.info.is_private is not True:
        raise UploadError("现有 Kaggle Dataset 未确认是私有的")


def upload(directory, slug, mode, note, state_path, *, workers=4, chunk_mb=8, client_factory=None):
    directory, state_path = Path(directory).resolve(), Path(state_path).resolve()
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}/[A-Za-z0-9_-]{1,100}", slug):
        raise UploadError("Dataset slug 格式无效")
    if mode not in {"create", "version"} or workers < 1 or not 4 <= chunk_mb <= 16 or not directory.is_dir():
        raise UploadError("上传参数无效")
    with file_lock(state_path.with_suffix(".lock"), wait=0):
        files = inventory(directory, state_path)
        signature = spec_hash([mode, note, [[f.name, f.size, f.digest] for f in files]])
        try:
            previous = read_json(state_path, {})
        except (ValueError, OSError):
            raise UploadError("上传断点记录无法读取") from None
        identity = spec_hash(slug.casefold())
        old = previous if previous.get("identity") == identity else {}
        if old.get("submitted") == signature:
            Progress(files, {f.name for f in files}).report()
            return
        entries = {}
        for f in files:
            row = old.get("files", {}).get(f.name, {})
            if (row.get("size"), row.get("sha256")) == (f.size, f.digest) and row.get("token") and (
                    time.time() - row.get("created", 0) < TOKEN_MAX_AGE):
                entries[f.name] = row
        state = {"version": 1, "identity": identity, "files": entries}
        atomic_json(state_path, state)
        factory = client_factory or legacy_client_factory(slug.split("/")[0])
        if mode == "version":
            with factory() as client:
                require_private_dataset(client, slug)
        lock = Lock()

        def send(file, progress):
            with factory() as client, requests.Session() as session:
                # GCS 会话 URL 自带授权，禁用环境 netrc 认证。
                session.auth = lambda request: request
                for attempt in range(2):
                    response = start_blob(client, file)
                    try:
                        send_file(file, response.create_url, session, chunk_mb * MIB, progress.update)
                        break
                    except SessionExpired:
                        if attempt:
                            raise
                        progress.update(file.name, 0)
            stat = file.path.stat()
            if (stat.st_size, stat.st_mtime_ns) != (file.size, file.mtime_ns):
                raise UploadError("文件在上传期间发生变化")
            with lock:
                entries[file.name] = {"size": file.size, "sha256": file.digest,
                                      "token": response.token, "created": time.time()}
                atomic_json(state_path, state)
                progress.complete(file.name)

        for attempt in range(2):
            reused = set(entries)
            progress = Progress(files, reused)
            stop = Event()

            def report_periodically():
                while not stop.wait(5):
                    progress.report()

            reporter = Thread(target=report_periodically, daemon=True)
            reporter.start()
            try:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [pool.submit(send, f, progress) for f in files if f.name not in reused]
                    for future in as_completed(futures):
                        future.result()
            finally:
                stop.set()
                reporter.join()
                progress.report()
            tokens = {f.name: entries[f.name]["token"] for f in files}
            try:
                with factory() as client:
                    error = submit_dataset(client, slug, mode, note, tokens)
            except requests.HTTPError as exc:
                error = str(exc)
            if error is None:
                # 已提交的匹配清单可直接返回。已使用的上传票据不再复用。
                atomic_json(state_path, {"version": 1, "identity": identity, "submitted": signature})
                return
            if attempt or not (EXPIRED_TOKEN.search(error) and INVALID_TOKEN.search(error)):
                raise UploadError("Kaggle Dataset 提交失败")
            expired = {name for name, token in tokens.items() if token in error or
                       re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", error)}
            for name in expired or reused or tokens.keys():
                entries.pop(name, None)
            atomic_json(state_path, state)


class PrivateParser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, "[upload] 参数无效，请查看 --help\n")


def main(argv=None):
    parser = PrivateParser(description=__doc__)
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--slug", required=True)
    parser.add_argument("--mode", choices=("create", "version"), required=True)
    parser.add_argument("--note", default="Irodori LoRA")
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--chunk-mb", type=int, default=8, choices=range(4, 17))
    args = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    try:
        upload(args.dir, args.slug, args.mode, args.note, args.state, workers=args.workers, chunk_mb=args.chunk_mb)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        message = str(exc) if isinstance(exc, UploadError) else "本地状态或 SDK 调用失败"
        print(f"[upload] {message}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())

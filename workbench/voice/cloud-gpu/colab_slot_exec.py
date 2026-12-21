"""Colab CLI 0.8 的账号隔离垫片，在其独立虚拟环境内运行。"""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
from importlib import resources
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit


def isolate(auth, slot):
    if not re.fullmatch(r"oauth_token_g[123]", slot):
        raise ValueError("Colab 槽位无效")
    auth.KEYRING_USERNAME = slot
    # 上游允许回迁别的账号留下的旧凭证。分账号运行时关闭这一回退。
    auth.LEGACY_TOKEN_PATH = ""
    return auth


def pending_file(path, message):
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(message, encoding="utf-8")
    os.replace(draft, path)


def valid_google_link(link):
    parsed = urlsplit(link)
    query = parse_qs(parsed.query)
    return (parsed.scheme == "https" and parsed.netloc == "accounts.google.com"
            and not any(k.lower() in {"email", "login_hint", "token", "access_token", "refresh_token",
                                      "client_secret", "key", "code"} for k in query)
            and not re.search(r"@|%40", link, re.I))


def loopback(auth, path):
    from google_auth_oauthlib.flow import InstalledAppFlow
    config = json.loads(resources.files("colab_cli").joinpath("oauth_config.json").read_text(encoding="utf-8"))
    flow = InstalledAppFlow.from_client_config(config, auth.PUBLIC_SCOPES, autogenerate_code_verifier=True)
    result = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_GET(self):
            request = urlsplit(self.path)
            query = parse_qs(request.query)
            state = query.get("state", [""])[0]
            valid = request.path == "/" and hmac.compare_digest(state, expected_state)
            if valid and "code" in query:
                result["code"] = query["code"][0]
            elif valid and "error" in query:
                result["denied"] = True
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(("已收到授权回调，请查看终端。" if valid else "授权请求无效。").encode())

    try:
        with HTTPServer(("127.0.0.1", 0), Callback) as server:
            server.timeout = 1
            flow.redirect_uri = f"http://127.0.0.1:{server.server_port}/"
            url, expected_state = flow.authorization_url(access_type="offline", prompt="consent select_account")
            if not valid_google_link(url):
                raise ValueError("OAuth URL 校验失败")
            pending_file(path, "请在本机浏览器打开链接并选择该槽位对应的账号。\n" + url + "\n")
            print("SC_AUTH_NEEDED", flush=True)
            deadline = time.monotonic() + 600
            while not result and time.monotonic() < deadline:
                server.handle_request()
            if "code" not in result:
                return 1
            flow.fetch_token(code=result["code"])
            auth._save_token_to_keyring(flow.credentials.to_json())
            return 0
    finally:
        path.unlink(missing_ok=True)


def prepare_cli(auth):
    from colab_cli import auto_update, cli, common
    from colab_cli.commands import automation

    def require_setup(_config):
        raise RuntimeError("请先运行 auth-colab")

    class NoHistory:
        def log_event(self, *_args, **_kwargs):
            pass

    auth._run_remote_flow = require_setup
    common.state._history = NoHistory()
    auto_update.run_background_check = lambda: None
    cli.setup_logging = lambda *_args, **_kwargs: None
    consent = os.environ.get("SC_COLAB_DRIVE_CONSENT")
    if consent:
        pending = Path(consent)
        confirm = pending.with_suffix(".ready")

        def show_drive_auth_url(url):
            if not isinstance(url, str):
                raise RuntimeError("Drive consent URL 校验失败")
            parsed = urlsplit(url)
            query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                     if key.casefold() not in {"email", "login_hint"}]
            url = parsed._replace(query=urlencode(query)).geturl()
            if not valid_google_link(url):
                raise RuntimeError("Drive consent URL 校验失败")
            confirm.unlink(missing_ok=True)
            pending_file(pending, "在本机浏览器允许 Drive 挂载，再创建同名 .ready 文件。\n" + url + "\n")
            print("SC_DRIVE_AUTH_NEEDED", flush=True)
            deadline = time.monotonic() + 480
            try:
                while time.monotonic() < deadline:
                    if confirm.is_file():
                        return False
                    time.sleep(1)
                print("SC_DRIVE_CONSENT_TIMEOUT", flush=True)
                raise TimeoutError("Drive consent 等待超时")
            finally:
                pending.unlink(missing_ok=True)
                confirm.unlink(missing_ok=True)

        automation.show_drive_auth_url = show_drive_auth_url
    return cli.app


def main():
    args = []
    previous_level = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        import colab_cli.auth as auth
        isolate(auth, os.environ.get("SC_COLAB_KEYRING_SLOT", ""))
        args = sys.argv[1:]
        if args == ["_sc_keyring_ready"]:
            return 0 if auth._get_token_from_keyring() else 1
        if len(args) == 2 and args[0] == "_sc_loopback":
            return loopback(auth, Path(args[1]))
        app = prepare_cli(auth)
        rc = app(standalone_mode=False)
        return rc if type(rc) is int else 0
    except SystemExit as exc:
        return exc.code if type(exc.code) is int else 1
    except Exception as exc:
        # Return a fixed marker only. Exception text can contain account identifiers.
        if "new" in args and any(key in str(exc).lower() for key in (
                "allocation refused", "capacity limit", "too many active sessions", "quota or entitlement")):
            print("SC_ALLOCATION_LIMITED", file=sys.stderr)
        print("SC_COLAB_ERROR", file=sys.stderr)
        return 1
    finally:
        logging.disable(previous_level)


if __name__ == "__main__":
    raise SystemExit(main())


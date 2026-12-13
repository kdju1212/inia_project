"""YouTube Data API / YouTube Analytics API 공용 OAuth (설치형 앱 플로우).

최초 1회 브라우저로 인증하면 YOUTUBE_TOKEN_PATH에 토큰을 저장하고, 이후에는
만료 시 refresh token으로 자동 갱신한다. 토큰 파일은 .gitignore 대상(token*.json)이다.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from pipeline.core.settings import REPO_ROOT

logger = logging.getLogger(__name__)

# 필요한 최소 스코프: 업로드(+썸네일 설정), 채널/영상 읽기, 분석 읽기
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]


class GoogleAuthError(Exception):
    pass


def _resolve(path_value: str | None, default: str) -> Path:
    path = Path(path_value or default)
    return path if path.is_absolute() else REPO_ROOT / path


def load_credentials(interactive: bool = True) -> Any:
    """저장된 토큰을 읽어 필요하면 갱신한다. 토큰이 없고 interactive면 브라우저 인증을 연다.
    자동 실행(cron)에서는 브라우저를 열 수 없으므로, 처음 한 번은 selftest로 직접 인증해 둔다."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    secret_path = _resolve(os.getenv("YOUTUBE_CLIENT_SECRET_PATH"), "client_secret.json")
    token_path = _resolve(os.getenv("YOUTUBE_TOKEN_PATH"), "token.json")

    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path.write_text(creds.to_json(), encoding="utf-8")
        return creds

    if not interactive:
        raise GoogleAuthError(
            f"유효한 YouTube 토큰이 없습니다 ({token_path.name}). "
            "`python -m pipeline.clients.youtube --selftest`를 브라우저가 있는 곳에서 한 번 실행해 인증하세요."
        )
    if not secret_path.exists():
        raise GoogleAuthError(f"OAuth 클라이언트 시크릿 파일이 없습니다: {secret_path.name}")

    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(secret_path), SCOPES)
    creds = flow.run_local_server(port=0, open_browser=True)
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(creds.to_json(), encoding="utf-8")
    try:
        token_path.chmod(0o600)
    except OSError:
        pass
    logger.info("YouTube OAuth 토큰을 저장했습니다: %s", token_path.name)
    return creds


def build_service(name: str, version: str, interactive: bool = False) -> Any:
    from googleapiclient.discovery import build

    return build(name, version, credentials=load_credentials(interactive=interactive), cache_discovery=False)

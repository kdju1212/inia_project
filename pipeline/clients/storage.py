from __future__ import annotations

from pathlib import Path
from typing import Protocol


class StorageClient(Protocol):
    def upload_public(self, path: Path) -> str: ...

    def cleanup(self, older_than_days: int = 7) -> int:
        """업로드 후 older_than_days일이 지난 객체를 지우고 지운 개수를 돌려준다."""
        ...


# ---------------------------------------------------------------------------
# 실제 구현: S3 호환 저장소 (boto3, Cloudflare R2 엔드포인트 지원)
# ---------------------------------------------------------------------------

import logging  # noqa: E402
import mimetypes  # noqa: E402
import uuid  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402
from typing import Any  # noqa: E402

from pipeline.clients._retry import api_retry  # noqa: E402

logger = logging.getLogger(__name__)

KEY_PREFIX = "reels/"
RETENTION_DAYS = 7


class S3StorageClient:
    """StorageClient의 실제 구현. 인스타그램이 영상을 가져갈 수 있도록 공개 URL을 돌려준다.
    버킷 자체는 공개 읽기(R2 public bucket / 커스텀 도메인)로 설정해 두어야 한다."""

    def __init__(self, endpoint_url: str, bucket: str, access_key: str, secret_key: str,
                 public_base_url: str, s3: Any = None):
        if s3 is None:
            import boto3

            s3 = boto3.client(
                "s3",
                endpoint_url=endpoint_url or None,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                region_name="auto",
            )
        self._s3 = s3
        self.bucket = bucket
        self.public_base_url = public_base_url.rstrip("/")

    @api_retry
    def _upload(self, path: Path, key: str, content_type: str) -> None:
        self._s3.upload_file(str(path), self.bucket, key, ExtraArgs={"ContentType": content_type})

    def upload_public(self, path: Path) -> str:
        now = datetime.now(timezone.utc)
        key = f"{KEY_PREFIX}{now:%Y%m%d}/{uuid.uuid4().hex[:8]}-{path.name}"
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self._upload(path, key, content_type)
        url = f"{self.public_base_url}/{key}"
        logger.info("저장소 업로드: %s -> %s", path.name, key)
        return url

    @api_retry
    def _list_page(self, token: str | None) -> dict:
        params: dict[str, Any] = {"Bucket": self.bucket, "Prefix": KEY_PREFIX}
        if token:
            params["ContinuationToken"] = token
        return self._s3.list_objects_v2(**params)

    @api_retry
    def _delete(self, keys: list[str]) -> None:
        self._s3.delete_objects(Bucket=self.bucket, Delete={"Objects": [{"Key": k} for k in keys], "Quiet": True})

    def cleanup(self, older_than_days: int = RETENTION_DAYS, now: datetime | None = None) -> int:
        """업로드 후 older_than_days일이 지난 reels/ 객체를 지운다. 지운 개수를 돌려준다."""
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=older_than_days)
        expired: list[str] = []
        token: str | None = None
        while True:
            page = self._list_page(token)
            expired.extend(obj["Key"] for obj in page.get("Contents", []) if obj["LastModified"] < cutoff)
            if not page.get("IsTruncated"):
                break
            token = page.get("NextContinuationToken")
        for i in range(0, len(expired), 1000):
            self._delete(expired[i:i + 1000])
        if expired:
            logger.info("저장소 정리: %d개 삭제 (%d일 경과)", len(expired), older_than_days)
        return len(expired)


def _selftest() -> str:
    import tempfile

    from pipeline.clients.selftest import require_env

    env = require_env("STORAGE_ENDPOINT", "STORAGE_BUCKET", "STORAGE_ACCESS_KEY", "STORAGE_SECRET_KEY",
                      "STORAGE_PUBLIC_BASE_URL")
    client = S3StorageClient(env["STORAGE_ENDPOINT"], env["STORAGE_BUCKET"], env["STORAGE_ACCESS_KEY"],
                             env["STORAGE_SECRET_KEY"], env["STORAGE_PUBLIC_BASE_URL"])
    with tempfile.TemporaryDirectory() as tmp:
        probe = Path(tmp) / "selftest.txt"
        probe.write_text("first-day-guide selftest", encoding="utf-8")
        url = client.upload_public(probe)
    key = url[len(client.public_base_url) + 1:]
    client._delete([key])
    return f"업로드/삭제 확인 (공개 URL 형식: {client.public_base_url}/reels/...)"


if __name__ == "__main__":
    from pipeline.clients.selftest import selftest_main

    selftest_main("storage", _selftest)

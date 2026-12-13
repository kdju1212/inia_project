"""`python -m pipeline.clients.<name> --selftest` 공통 진입점.

키를 .env에 넣은 뒤 최소 비용 호출 1회로 연결을 확인한다. 목 모드로는 돌리지 않는다
(목으로 통과하면 연결 확인이 안 되므로). 결과와 오류는 logging으로만 남기고,
키 값은 절대 출력하지 않는다.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Callable

from dotenv import load_dotenv

from pipeline.core.settings import REPO_ROOT

logger = logging.getLogger("selftest")


class MissingCredential(Exception):
    pass


def require_env(*names: str) -> dict[str, str]:
    """필요한 환경 변수 값을 돌려준다. 비어 있으면 어떤 키가 없는지(값 말고 이름만) 알려준다."""
    load_dotenv(REPO_ROOT / ".env")
    missing = [name for name in names if not os.getenv(name)]
    if missing:
        raise MissingCredential(f".env에 다음 값이 비어 있습니다: {', '.join(missing)}")
    return {name: os.environ[name] for name in names}


def selftest_main(client_name: str, run: Callable[[], str]) -> None:
    parser = argparse.ArgumentParser(prog=f"python -m pipeline.clients.{client_name}")
    parser.add_argument("--selftest", action="store_true", help="실제 API에 최소 비용 호출 1회로 연결 확인")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not args.selftest:
        parser.print_help()
        sys.exit(2)

    load_dotenv(REPO_ROOT / ".env")
    if os.getenv("MOCK", "0") == "1":
        logger.error("MOCK=1 상태에서는 selftest를 할 수 없습니다. .env의 MOCK을 0으로 바꾸세요.")
        sys.exit(1)

    try:
        summary = run()
    except MissingCredential as exc:
        logger.error("[%s] 키 없음: %s", client_name, exc)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001 - selftest는 어떤 오류든 보고하고 종료
        logger.error("[%s] selftest 실패: %s: %s", client_name, type(exc).__name__, exc)
        sys.exit(1)
    logger.info("[%s] selftest 성공: %s", client_name, summary)

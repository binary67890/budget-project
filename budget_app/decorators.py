"""공통 관심사 데코레이터.

- handle_errors : 예외를 '원인 + 해결 힌트' 메시지와 종료 코드로 변환 (스택트레이스 출력 금지)
- log_execution : 명령 실행 시작/완료/실패를 로그로 기록 (data/app.log, -verbose 시 화면에도)
- timed         : 실행 시간을 측정해 로그로 기록

명령 핸들러는 비즈니스 흐름만 담고, 이 관심사들은 데코레이터로 덧씌운다.
"""

from __future__ import annotations

import functools
import logging
import sys
import time
from typing import Callable, ParamSpec, TypeVar

from .errors import EXIT_ERROR, EXIT_INTERRUPTED, EXIT_STORAGE, BudgetAppError
from .formatters import print_error

P = ParamSpec("P")
R = TypeVar("R")

logger = logging.getLogger("budget_app")


def handle_errors(func: Callable[P, int]) -> Callable[P, int]:
    """예외를 사용자 친화적 메시지와 0이 아닌 종료 코드로 바꾼다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> int:
        try:
            return func(*args, **kwargs)
        except BudgetAppError as exc:
            logger.info("오류 종료(%s): %s", type(exc).__name__, exc.message)
            print_error(exc.message, exc.hint)
            return exc.exit_code
        except KeyboardInterrupt:
            print(file=sys.stderr)
            print_error("사용자가 실행을 중단했습니다.", "저장 전 중단된 내용은 반영되지 않았습니다. 'list'로 확인하세요.")
            return EXIT_INTERRUPTED
        except UnicodeDecodeError as exc:
            logger.info("인코딩 오류: %s", exc)
            print_error("파일을 UTF-8로 읽을 수 없습니다.", "데이터/CSV 파일을 UTF-8 인코딩으로 저장했는지 확인하세요.")
            return EXIT_STORAGE
        except PermissionError as exc:
            print_error(
                f"파일 접근 권한이 없습니다: {exc.filename or exc}",
                "파일/폴더 권한을 확인하거나 -data-dir 로 다른 폴더를 지정하세요.",
            )
            return EXIT_STORAGE
        except OSError as exc:
            print_error(
                f"파일 입출력 오류: {exc.strerror or exc} ({exc.filename or '-'})",
                "경로, 디스크 공간, 권한을 확인하세요.",
            )
            return EXIT_STORAGE
        except Exception as exc:  # noqa: BLE001 - 최후 방어선: 스택트레이스 대신 요약만 출력
            logger.error("예기치 못한 오류: %s: %s", type(exc).__name__, exc)
            print_error(
                f"예기치 못한 오류가 발생했습니다 ({type(exc).__name__}: {exc}).",
                "문제가 반복되면 'backup' 후 데이터 파일을 확인하세요. -verbose 로 실행 로그를 볼 수 있습니다.",
            )
            return EXIT_ERROR

    return wrapper


def log_execution(func: Callable[P, R]) -> Callable[P, R]:
    """함수 실행 시작/완료/실패를 기록한다."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        name = func.__name__
        logger.info("실행 시작: %s", name)
        try:
            result = func(*args, **kwargs)
        except BaseException as exc:
            logger.info("실행 실패: %s (%s)", name, type(exc).__name__)
            raise
        logger.info("실행 완료: %s -> %r", name, result)
        return result

    return wrapper


def timed(func: Callable[P, R]) -> Callable[P, R]:
    """실행 시간을 밀리초 단위로 기록한다(성공/실패 무관)."""

    @functools.wraps(func)
    def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
        start = time.perf_counter()
        try:
            return func(*args, **kwargs)
        finally:
            elapsed = (time.perf_counter() - start) * 1000
            logger.info("실행 시간: %s %.2fms", func.__name__, elapsed)

    return wrapper

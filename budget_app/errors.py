"""애플리케이션 예외와 종료 코드.

모든 사용자 대상 오류는 BudgetAppError 계열로 표현하며,
`message`(원인)와 `hint`(해결 방법)를 함께 가진다.
decorators.handle_errors 가 이를 잡아 스택트레이스 없이 출력한다.
"""

from __future__ import annotations

from typing import Final

EXIT_OK: Final = 0
EXIT_ERROR: Final = 1  # 입력 검증 실패 등 일반 오류
EXIT_USAGE: Final = 2  # 명령/옵션 사용법 오류 (argparse)
EXIT_NOT_FOUND: Final = 3  # 없는 데이터(id, 카테고리, 파일 등)
EXIT_STORAGE: Final = 4  # 파일 입출력/인코딩 오류
EXIT_INTERRUPTED: Final = 130  # Ctrl+C


class BudgetAppError(Exception):
    """사용자에게 보여줄 오류의 기본 클래스."""

    exit_code: int = EXIT_ERROR

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint


class ValidationError(BudgetAppError):
    """입력 값 형식/범위 오류."""


class NotFoundError(BudgetAppError):
    """존재하지 않는 데이터."""

    exit_code = EXIT_NOT_FOUND


class ConflictError(BudgetAppError):
    """현재 상태와 충돌하는 요청(중복 등록, 사용 중인 카테고리 삭제 등)."""


class StorageError(BudgetAppError):
    """저장소(파일) 관련 오류."""

    exit_code = EXIT_STORAGE

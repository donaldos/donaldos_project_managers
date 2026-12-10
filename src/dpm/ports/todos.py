"""Todo·AI 제안함 리포지토리 포트 (4-1·4-2, ADR 0015). `UnitOfWork.todos`·`.suggestions` 로 쓴다."""

from __future__ import annotations

from typing import Protocol

from dpm.domain.suggestions import Suggestion, SuggestionKind
from dpm.domain.todos import Todo, TodoFilter


class TodoRepository(Protocol):
    def get(self, todo_id: str) -> Todo:
        """없으면 LookupError."""
        ...

    def add(self, todo: Todo) -> None: ...

    def update(self, todo: Todo) -> None: ...

    def find(self, flt: TodoFilter) -> list[Todo]:
        """할 일 먼저, 그 안에서 기한 빠른 순(기한 없음은 뒤), 같으면 만든 순."""
        ...


class SuggestionRepository(Protocol):
    def get(self, suggestion_id: str) -> Suggestion:
        """없으면 LookupError."""
        ...

    def add(self, suggestion: Suggestion) -> None: ...

    def update(self, suggestion: Suggestion) -> None: ...

    def delete(self, suggestion_id: str) -> None: ...

    def of_mail(self, mail_id: str, kind: SuggestionKind) -> list[Suggestion]:
        """이 메일의 제안 (모든 상태), 만든 순."""
        ...

    def pending(self, kind: SuggestionKind | None = None) -> list[Suggestion]:
        """검토 대기 제안, 최근 것부터."""
        ...

    def count_pending(self) -> int: ...

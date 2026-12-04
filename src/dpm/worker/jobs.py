"""주기 작업 목록. 각 단계에서 작업을 추가한다 (메일 수집 2-2, 캘린더 동기화 5-2, 백업 8-1 …).

작업 함수는 bootstrap 이 서비스를 주입해 만든다. 여기에는 등록 규칙만 둔다.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import timedelta

from dpm.services.mail_ingest import MailIngestService
from dpm.worker.scheduler import JobSpec

MAIL_JOB_PREFIX = "mail_ingest:"


class MailIngestFailed(RuntimeError):
    """수집이 실패한 계정 — job_runs 에 실패로 남기기 위해 올린다."""


def mail_jobs(
    ingest: Callable[[], MailIngestService], accounts: Sequence[tuple[str, int]]
) -> list[JobSpec]:
    """메일 계정마다 작업 하나. accounts = [(계정 이름, 수집 주기 분)].

    job_runs 의 job 이름은 'mail_ingest:<계정>'.
    """

    def job(account: str) -> Callable[[], str]:
        def run() -> str:
            [report] = ingest().run(account)
            if not report.ok:
                raise MailIngestFailed(report.summary())
            return report.summary()

        return run

    return [
        JobSpec(MAIL_JOB_PREFIX + name, job(name), timedelta(minutes=minutes))
        for name, minutes in accounts
    ]


def default_jobs(
    *, mail: Callable[[], MailIngestService] | None = None, accounts: Sequence[tuple[str, int]] = ()
) -> list[JobSpec]:
    jobs: list[JobSpec] = []
    if mail is not None:
        jobs += mail_jobs(mail, accounts)
    return jobs

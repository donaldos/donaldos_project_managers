# ADR 0005 — CLI 진입점은 composition root(bootstrap)를 거친다

- 상태: 채택 · 날짜: 2026-12-03

## 배경
계층 규칙(ARCHITECTURE 3장)에서 `bootstrap`은 맨 위 계층이고 `cli`는 그 아래다. 따라서 `cli`는 `bootstrap`도 `adapters`도 import할 수 없다. 그런데 `dpm secret ...` 같은 명령은 keyring 어댑터로 조립된 서비스가 필요하다.

## 결정
- 콘솔 스크립트 진입점은 `dpm = "dpm.bootstrap:main"`이다. `main()`이 `Container`를 만들어 `app(obj=Container())`로 Typer 앱을 실행한다.
- `cli`는 `AppServices` Protocol(서비스를 돌려주는 메서드 모음)만 알고, 명령 안에서 `ctx.obj`로 서비스를 받는다.
- `Container`는 서비스를 처음 요청될 때 만든다(lazy). `dpm --version`처럼 서비스가 필요 없는 명령은 keyring·DB 등을 건드리지 않는다.
- 테스트는 `runner.invoke(app, ..., obj=Container(secret_store=가짜))`처럼 가짜 포트를 주입한다.

## 결과
- import-linter 계층 계약을 바꾸지 않고 CLI가 서비스를 쓸 수 있다.
- `dpm.cli:app`을 직접 실행하면 서비스가 필요한 명령은 실패한다(진입점은 반드시 bootstrap).
- `web`(FastAPI)도 같은 방식으로 앱 팩토리에 `Container`를 넘긴다(0-5).

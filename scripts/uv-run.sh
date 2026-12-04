#!/usr/bin/env bash
# pre-commit 훅에서 프로젝트 가상환경으로 명령을 실행한다.
#
# 같은 폴더를 Windows 와 WSL 이 함께 쓰면 .venv 는 Windows 용(Scripts/python.exe)이다.
# 이때 WSL 에서 그냥 `uv run` 을 하면 uv 가 .venv 를 리눅스용으로 지우고 다시 만든다.
# 그래서 .venv 가 Windows 용이면 WSL 에서는 .venv-wsl 을 쓰게 한다.
# 커밋을 어디서 하든(대화형 셸·VS Code·스크립트) ~/.bashrc 설정에 기대지 않는다.
set -euo pipefail

if [ -z "${UV_PROJECT_ENVIRONMENT:-}" ] && [ "$(uname -s)" = "Linux" ] \
    && [ -e .venv/Scripts/python.exe ]; then
    export UV_PROJECT_ENVIRONMENT=.venv-wsl
fi

exec uv run "$@"

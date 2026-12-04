# DPM — donaldos project managers

프로젝트별로 메일·이슈·Todo·일정을 모아 관리하는 개인용 업무 도구입니다.

## 설치 (예정)

```powershell
uv tool install "git+https://github.com/<owner>/donaldos_project_managers"
dpm init        # 설정 파일 생성 (이름, 내 메일 주소, 메일 계정)
dpm secret set mail:회사
dpm serve       # http://127.0.0.1:8790
```

개발자용 안내는 `CLAUDE.md`, 계획은 `docs/ROADMAP.md`, 구조는 `docs/ARCHITECTURE.md`를 보세요.

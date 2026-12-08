# ADR 0012 — 캘린더 읽기: 구글 캘린더 iCal 비공개 주소로 대시보드에 7일 표시

- 상태: 채택 · 날짜: 2026-12-08

## 배경
대시보드 '오늘 할 일' 자리에 구글 캘린더의 업무 일정('페르소나에이아이 업무대시보드' 캘린더 하나)을 오늘 기준 앞뒤 3일(7일)로 보여 주고 싶다.
ROADMAP 5-2 는 DPM → 캘린더 **쓰기**(단방향 동기화)이고 OAuth 가 필요하다. 이번 요구는 **읽기**만이다.

## 결정
- **읽기는 iCal 비공개 주소**(`kind = "ical"`)로 한다. 구글 캘린더가 캘린더마다 주는 '.ics 비공개 주소' 하나로 읽을 수 있어 OAuth·클라우드 콘솔 등록이 필요 없다.
  - 주소 자체가 비밀번호 역할을 하므로 keyring `calendar:<이름>` 에만 둔다. 설정 파일·DB·로그·오류 메시지에 넣지 않는다.
  - 캘린더마다 주소가 따로라 **설정한 캘린더만** 읽힌다. `calendar_name` 을 적으면 캘린더 이름(X-WR-CALNAME)이 같을 때만 보여 준다 — 다른 캘린더 주소를 넣은 실수를 막는다.
- **새 의존성 없음.** 받기는 `urllib`(https 만, 15초 제한, 20MB 상한), 해석은 RFC 5545 를 필요한 만큼 직접(일정·종일·시간대 TZID·반복 RRULE·EXDATE·바뀐 회차 RECURRENCE-ID·취소). 시간대는 `zoneinfo`(Windows 는 tzdata).
  - 반복 규칙은 흔한 것만: DAILY·WEEKLY·MONTHLY·YEARLY, INTERVAL·COUNT·UNTIL·BYDAY·BYMONTHDAY·BYMONTH. 그 밖은 무시(표시용 근사).
- **저장하지 않는다.** 받은 캘린더는 메모리에 5분 두고(대시보드를 열 때마다 받지 않게), 실패는 1분 동안 같은 오류로 답한다. DB 테이블 없음.
- 실패해도 대시보드는 열린다 — 일정 칸 위에 오류만 표시. `dpm doctor` 는 실제로 받아 캘린더 이름과 7일 일정 수를 보여 준다.
- '오늘'은 설정 `calendar.timezone`(빈 값이면 이 PC 시간대) 기준. 표시 범위는 `days_around`(기본 3 → 7일).

## 결과
- 사용자 준비: 구글 캘린더 → 설정 → 해당 캘린더 → 캘린더 통합 → 'iCal 형식의 비공개 주소' 복사 → `dpm secret set calendar:<이름>` → 설정에 `[calendar] enabled = true` 와 `[[calendar.sources]]`.
- 주소를 '재설정'하면 예전 주소는 막힌다(HTTP 404) — 새 주소로 다시 저장.
- ROADMAP 5-2(쓰기)는 4단계(할 일) 뒤에 OAuth 로 따로 결정한다. 이 읽기 기능과 같은 `CalendarSource` 포트를 쓰지 않아도 된다.

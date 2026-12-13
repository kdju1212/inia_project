# CLAUDE.md — First Day Guide 자동화 파이프라인

이 레포는 미국 시청자 대상 유튜브 채널 "직업별 첫 출근 가이드"를 완전 자동으로 만드는 파이프라인이다.
매일 1회 실행되어 롱폼 1편(10~15분, 16:9)과 숏폼 2~3개(9:16)를 만들고 예약 업로드한다.
주 1회 성과 데이터를 받아 `config.yaml`을 자동으로 조정한다.

전체 설계는 `docs/SPEC.md`에 있다. 작업 전에 해당 섹션을 반드시 읽는다.

## 절대 규칙

1. **단계 간 데이터는 `episode.json` 하나로만 주고받는다.** 단계끼리 함수를 직접 호출하거나 전역 상태를 공유하지 않는다. 스키마는 `pipeline/schemas/episode.py`(pydantic)가 유일한 기준이다.
2. **모든 단계는 단독 실행이 가능해야 한다.** `python -m pipeline.stages.s05_tts --episode episodes/<id>` 형태로 혼자 돌릴 수 있어야 한다.
3. **모든 외부 API는 `pipeline/clients/` 안에서만 호출한다.** 단계 코드에서 requests나 SDK를 직접 쓰지 않는다.
4. **목(mock) 모드를 항상 유지한다.** API 키가 없거나 `MOCK=1`이면 모든 클라이언트가 가짜 응답을 돌려줘서 파이프라인이 끝까지 돈다. 새 클라이언트를 만들 때 목 구현을 같이 만든다.
5. **API 키와 토큰은 `.env`에만 둔다.** 코드, 로그, 커밋에 키를 절대 남기지 않는다. `.env`, `token*.json`, `client_secret*.json`은 `.gitignore`에 넣는다.
6. **프롬프트는 `pipeline/prompts/*.md` 파일에만 쓴다.** 코드 안에 긴 프롬프트 문자열을 하드코딩하지 않는다.
7. **자동 개선 에이전트가 바꿀 수 있는 파일은 `config.yaml` 하나뿐이다.** `rules.yaml`, 코드, 프롬프트 파일은 자동으로 수정하지 않는다. 허용 키와 범위는 `pipeline/improve/allowed_keys.py`에서 검증한다.
8. **모든 유료 API 호출은 비용을 기록한다.** `pipeline/core/costs.py`의 `log_cost()`를 거쳐 SQLite `costs` 테이블에 남긴다. 하루 한도(`config.yaml`의 `budget.daily_usd`)를 넘으면 즉시 중단한다.
9. **실패하면 그 단계부터 재시작한다.** 각 단계는 끝날 때 `episode.json`의 `stages.<name>.status`를 `done`으로 쓰고, 산출물 경로를 기록한다. 이미 `done`인 단계는 `--force` 없이는 건너뛴다.
10. **업로드는 기본이 비공개(private)다.** `config.yaml`의 `upload.privacy`가 `public`이고 `rules.yaml`의 `allow_public_upload: true`일 때만 공개 또는 예약 공개로 올린다.

## 코딩 규칙

- Python 3.11+, 타입 힌트 필수, pydantic v2, 로깅은 `logging` (print 금지)
- 영상 렌더링은 `video/`의 Remotion(TypeScript) 프로젝트로 한다. Python에서 `npx remotion render`를 subprocess로 호출한다.
- 파일 경로는 `pathlib.Path`로 다룬다. 에피소드 폴더 밖에 산출물을 쓰지 않는다.
- 외부 API 호출은 `tenacity`로 재시도(지수 백오프, 최대 3회). 4xx 중 인증 오류는 재시도하지 않는다.
- 테스트는 pytest. 외부 API는 항상 목 모드로 테스트한다. 테스트에서 실제 과금이 일어나면 안 된다.
- 작업 하나 끝날 때마다 `pytest`와 목 모드 전체 실행(`python -m pipeline.run --mock --topic amazon-fc-associate`)이 통과해야 커밋한다.

## 자주 쓰는 명령

```bash
python -m pipeline.run --mock --topic amazon-fc-associate   # 목 모드 전체 실행
python -m pipeline.run                                      # 오늘 분 실행 (주제 자동 선택)
python -m pipeline.run --episode episodes/<id> --from s06_images   # 특정 단계부터 재실행
python -m pipeline.analytics.collect                        # 성과 수집
python -m pipeline.improve.weekly --dry-run                 # 주간 개선안 미리보기
pytest -q
```

## 하지 말 것

- 대본에 리서치 사실 목록(`facts`)에 없는 구체적 숫자(시급, 시간, 인원 등)를 넣지 않는다.
- 제목과 썸네일 문구에 영상 본문에 없는 내용을 넣지 않는다.
- 실존 인물 얼굴, 회사 로고, 상표 이미지를 생성하지 않는다. 회사명은 텍스트로만 쓴다.
- 한 번에 여러 단계를 크게 고치지 않는다. 단계 하나씩 바꾸고 테스트한다.

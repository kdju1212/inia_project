# town/ — 3D 블록 캐릭터 "이 마을에서는…" 숏츠 엔진

저장소 루트의 영상 파이프라인(`pipeline/`, `video/`, `config.yaml`)과는 따로 돌아가는 별도 프로젝트다.
이 폴더 안에서 작업할 때는 아래 규칙을 따른다. 루트 CLAUDE.md 규칙 중 파이프라인 전용 규칙
(episode.json, 목 모드 전체 실행, config.yaml 자동 개선 등)은 `pipeline/`이나 `video/`를 고칠 때만 적용한다.

## 규칙

1. **town/ 밖의 파일은 고치지 않는다.** 예외: `.github/workflows/town-video.yml`, 웹 페이지 탭이 필요할 때의
   `scripts/build_site.py` (고치면 루트 `pytest`가 통과해야 한다), `.gitignore`.
2. **영상의 유일한 입력은 plan.json이다.** 스키마는 `town/engine/plan.py`(pydantic)가 기준이다.
3. **캐릭터와 세트는 이 프로젝트에서 새로 만든 블록 모양만 쓴다.** 다른 게임의 아바타, 옷, 아이템, 로고,
   실존 인물을 쓰거나 흉내 내지 않는다. 영상과 제목에 다른 게임 이름을 쓰지 않는다.
4. **외부 호출은 `town/engine/tts.py`에서만 한다.** `TOWN_MOCK=1`이면 네트워크 없이 끝까지 돈다.
5. **유료 API를 쓰지 않는다.** 음성은 무료 edge-tts, 렌더링은 블렌더(무료). 유료를 붙이려면 먼저 사용자에게 묻는다.
6. **산출물은 저장소 밖이나 `town/output/`(git 무시)에만 쓴다.** 영상은 Releases(`town-<번호>`)에 보관한다.
7. 키와 토큰은 코드, 로그, 커밋에 남기지 않는다.

## 확인 (커밋 전)

```bash
pytest -q town/tests                    # 블렌더 없이 도는 테스트
pytest -q                               # town 밖을 고쳤다면 전체
TOWN_MOCK=1 python -m town.engine.render town/examples/demo/plan.json --out town/output/demo --preview
```

블렌더 장면 코드(`blender_scene.py`)를 고쳤다면 위 미리보기를 돌려 프레임을 눈으로 확인한다.

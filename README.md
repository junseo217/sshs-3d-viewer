# sshs-3d-viewer

서울과학고 3D 모델 프로젝트의 현황판. 어디까지 만들었는지, 어떻게 생겼는지, 무엇이 바뀌었는지를 Blender 없이 웹에서 본다.

모델 원본(blend)은 비공개 저장소에 있고, 여기에는 변환 스크립트와 웹 화면, 그리고 자동으로 만들어진 결과(`site` 브랜치)만 있다.

## 팀원이 할 일

1. **모델 올리기.** 평소처럼 원본 저장소에 push하거나, 웹의 "새 버전 올리기"나 "새 모델 올리기"를 누른다. 나머지는 자동이다.
2. **상태 적기.** 원본 저장소의 `진행상황.yml`에 한 줄씩 적는다. 안 적어도 모델은 "미분류"에 나온다.

```yaml
예지관:
  2F:
    - 이름: 지구과학 강의실1
      상태: 진행중        # 예정, 진행중, 완료
      파일: blender/예지관/강의실/지구과학 강의실1.blend
```

- 웹에 보이면 안 되는 모델은 `숨김: true`를 적는다. 새로 올린 모델은 자동으로 공개되므로, 감출 것은 올리기 **전에** `main` 브랜치의 표에 적는다. 다른 브랜치의 표는 읽지 않는다.
- 표에 오타가 있으면 고칠 때까지 표에 없던 모델은 웹에서 숨긴다.
- 사진이 이상하게 잘리면 `종류:`에 `공간`(천장을 자름), `객체`, `건물` 중 하나를 적는다.
- 텍스처는 blend에 포함하거나(File > External Data > Pack Resources) 함께 올린다. 빠지면 모델 화면에 "텍스처 누락"이 나온다.
- `main`이 아닌 브랜치의 모델은 늦어도 다음 날 새벽에 나온다.

## 구조

| 위치 | 하는 일 |
|---|---|
| `pipeline/scan.py` | 모든 브랜치에서 모델, 이력, 최근 변경 찾기 |
| `pipeline/run_convert.py`, `convert.py` | 바뀐 것만 골라 Blender로 사진과 glb 만들기 |
| `pipeline/build_site.py` | 사이트 자료 만들기, 공개 금지 정보 검사 |
| `web/` | 화면. 빌드 과정이 없다 |
| `source/` | 원본 저장소에 넣는 파일 두 개 |

사진이나 glb를 만드는 방식을 바꾸면 `run_convert.py`의 `VERSION`을 올린다. 그래야 기존 모델도 다시 변환된다.

## 내 PC에서 돌려 보기

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pipeline.run_convert run --repo <원본 복제본> --assets old --out new --blender <blender 실행 파일>
python -m pipeline.build_site --repo <원본 복제본> --assets new --web web --out _site
python -m http.server 8123 --directory _site
BLENDER=<blender 실행 파일> python -m pytest
```

`web/vendor/three`는 [three.js](https://threejs.org) 0.188.0(MIT)이다.

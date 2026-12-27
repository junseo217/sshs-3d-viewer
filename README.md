# sshs-3d-viewer

서울과학고 3D 모델 프로젝트의 현황판. 어디까지 만들었는지, 어떻게 생겼는지, 무엇이 바뀌었는지를 Blender 없이 웹에서 본다.

모델 원본(blend)은 비공개 저장소에 있고, 여기에는 변환 스크립트와 웹 화면, 그리고 자동으로 만들어진 결과(`site` 브랜치)만 있다.

## 팀원이 할 일

1. **모델 올리기.** 현황판에서 "새 모델 올리기"를 누르고 blend를 끌어다 놓는다. 고친 파일은 그 모델 화면에서 올린다. 팀 비밀번호가 필요하다. 저장, 변환, 반영은 자동이고, 상태표에도 자동으로 적힌다. 원본 저장소에 push해도 된다.
2. **상태 고치기.** 원본 저장소의 `진행상황.yml`을 고친다. 모델을 push로 올렸다면 여기에 한 줄 적는다. 안 적어도 "미분류"에 나온다.

```yaml
예지관:
  2F:
    - 이름: 지구과학 강의실1
      상태: 진행중        # 예정, 진행중, 완료
      파일: blender/예지관/강의실/지구과학 강의실1.blend
```

- 웹에 보이면 안 되는 모델은 `숨김: true`를 적는다. 웹에서 올릴 때는 "웹에 보이지 않게 저장"을 고른다. push로 올린 모델은 자동으로 공개되므로, 감출 것은 올리기 **전에** `main` 브랜치의 표에 적는다. 다른 브랜치의 표는 읽지 않는다.
- 표에 오타가 있으면 고칠 때까지 표에 없던 모델은 웹에서 숨긴다.
- 사진이 이상하게 잘리면 `종류:`에 `공간`(천장을 자름), `객체`, `건물` 중 하나를 적는다.
- 텍스처는 blend에 포함한다(File > External Data > Pack Resources). push할 때는 함께 올려도 된다. 빠지면 모델 화면에 "텍스처 누락"이 나온다.
- 다른 blend를 연결(Link)해 쓰는 모델은 그 blend와 그림까지 함께 push한다. 웹에서는 파일 하나씩만 올릴 수 있다. 연결된 blend도 따로 모델로 나오므로, 부품일 뿐이면 표에 `숨김: true`를 적는다.
- 웹에서는 100MB보다 작은 파일만 올릴 수 있고, 지우거나 이름을 바꿀 수는 없다. 잘못 덮어써도 원본 저장소의 커밋 기록에 이전 버전이 남는다.
- `main`이 아닌 브랜치의 모델은 늦어도 다음 날 새벽에 나온다.

## 구조

| 위치 | 하는 일 |
|---|---|
| `upload/` | 업로드 서버(Cloudflare Worker). 비밀번호를 확인하고 파일을 원본 저장소의 "받은 파일함"(임시 릴리스)으로 넘긴다 |
| `pipeline/receive.py` | 받은 파일을 확인해 원본 저장소에 커밋하고 상태표에 적기 |
| `pipeline/scan.py` | 모든 브랜치에서 모델, 이력, 최근 변경 찾기 |
| `pipeline/run_convert.py`, `convert.py` | 바뀐 것만 골라 Blender로 사진과 glb 만들기 |
| `pipeline/build_site.py` | 사이트 자료 만들기, 공개 금지 정보 검사 |
| `web/` | 화면. 빌드 과정이 없다 |
| `source/` | 원본 저장소에 넣는 파일 두 개 |

사진이나 glb를 만드는 방식을 바꾸면 `run_convert.py`의 `VERSION`을 올린다. 그래야 기존 모델도 다시 변환된다.

## 업로드 서버

`web/config.js`의 `UPLOAD`가 비어 있으면 올리기 버튼이 나오지 않는다. 서버를 띄우려면 Cloudflare 계정과, 원본 저장소 하나에 **Contents: Read and write** 권한만 준 GitHub 토큰(fine-grained)이 필요하다. 비밀 값은 저장소에 적지 않고 아래 명령이 물을 때 입력한다.

```bash
cd upload
npm ci
npx wrangler login
npx wrangler deploy
npx wrangler secret put PASSWORD      # 팀 비밀번호, 12자 이상
npx wrangler secret put GITHUB_TOKEN
```

그런 다음 나온 주소를 `web/config.js`에 적는다. 현황판 주소나 원본 저장소가 바뀌면 `upload/wrangler.jsonc`를 고친다.

## 내 PC에서 돌려 보기

```bash
pip install -r requirements.txt -r requirements-dev.txt
python -m pipeline.run_convert run --repo <원본 복제본> --assets old --out new --blender <blender 실행 파일>
python -m pipeline.build_site --repo <원본 복제본> --assets new --web web --out _site
python -m http.server 8123 --directory _site
(cd upload && npm ci)
BLENDER=<blender 실행 파일> python -m pytest
```

`web/vendor/three`는 [three.js](https://threejs.org) 0.188.0(MIT)이다.

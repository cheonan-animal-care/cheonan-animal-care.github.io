# 천안시 동물보호센터 공개 홈페이지

천안시 동물보호센터의 보호동물 현황·보호종료 동물·일일 유기/유실현황(현황판)·입양 상담 안내를 시민에게 보여 주는 **정적 공개 웹사이트**와 **직원 관리 페이지**입니다.

- 시민 화면: `index.html` (GitHub Pages 로 무료 공개)
- 직원 화면: `admin.html` (Supabase 로그인 + 직원 전용 메모·사진 관리, 선택 기능)
- 데이터 자동 갱신: GitHub Actions 가 **30분마다** 국가동물보호정보시스템 + 구글시트 ‘현황판’ 을 내려받아 `data/*.json` 을 갱신합니다.

```
cheonan-shelter-web/
├── index.html              시민 공개 홈페이지
├── admin.html              직원 관리 페이지 (시민에겐 링크 없음 — 하단 ‘직원 관리’ 링크)
├── config.js               Supabase 연결 설정 (비워 두면 기본 기능만 동작)
├── assets/                 로고, 배너 사진 3장
├── data/
│   ├── animals.json        보호동물(공고중·보호중) 목록 — 자동 생성
│   ├── ended.json          최근 120일 보호종료 동물 — 자동 생성
│   └── sheet.json          구글시트 ‘현황판’ 요약·전체표 — 자동 생성
├── scripts/sync.py         데이터 동기화 스크립트 (인증키는 환경변수에서만 읽음)
├── supabase/schema.sql     Supabase 테이블·RLS·Storage 설정 SQL
└── .github/workflows/sync.yml   30분 자동 갱신 워크플로
```

---

## 1. GitHub 저장소 만들기

1. <https://github.com/new> 에서 새 저장소를 만듭니다.
   - Repository name: `cheonan-animal-shelter`
   - **Public** 선택
2. 이 폴더(`cheonan-shelter-web/`)의 **안에 있는 내용물**(`index.html`, `assets/`, `data/`, `.github/` 포함)을 저장소 최상위에 올립니다.
   - GitHub 웹에서 **Add file → Upload files** 로 끌어다 놓아도 되고, `git` 을 쓸 수 있으면 그대로 push 해도 됩니다.
   - ⚠️ `.github` 폴더가 반드시 저장소 최상위에 있어야 자동 갱신이 동작합니다. (숨김 폴더라 업로드 시 빠지지 않게 확인)
3. **Settings → Pages → Build and deployment**
   - Source: `Deploy from a branch`
   - Branch: `main` / 폴더: `/ (root)` → **Save**
   - 잠시 뒤 `https://<아이디>.github.io/cheonan-animal-shelter/` 주소로 공개됩니다.

## 2. 공공데이터 인증키를 GitHub Secrets 에 등록

국가동물보호정보시스템(공공데이터포털) 인증키는 **코드나 파일에 넣지 않고** GitHub Secrets 에만 저장합니다.

1. 저장소 → **Settings → Secrets and variables → Actions → New repository secret**
2. Name: `DATA_GO_KR_SERVICE_KEY`
3. Secret: 공공데이터포털에서 발급받은 인증키 값 입력 → **Add secret**
4. **Settings → Actions → General → Workflow permissions** 가 `Read and write permissions` 인지 확인해 주세요. (자동 커밋에 필요)

> 첫 자동 갱신은 30분 주기가 돌 때까지 기다리지 말고 **Actions 탭 → 보호동물 데이터 자동 갱신 → Run workflow** 로 바로 실행해 확인할 수 있어요.

동작 방식: `scripts/sync.py` 가
- `state=notice`, `state=protect` (2025-01-01 ~ 오늘 KST)
- 최근 120일 `state=finish` (보호종료)
- 구글시트 `현황판` 탭 CSV

를 내려받아 `data/animals.json`, `data/ended.json`, `data/sheet.json` 을 씁니다. **내용이 실제로 바뀐 경우에만** 워크플로가 커밋·푸시하므로 저장소 기록이 깔끔하게 유지됩니다.

## 3. (선택) 직원 관리 페이지 — Supabase 연결

직원들이 홈페이지에서 **상태 표시 변경(입양가능 등)·공개 입양 안내 메모·사양관리 특이사항(직원 전용)·추가 사진/영상**을 관리할 수 있게 하려면 아래를 한 번만 설정하세요. (무료 요금제로 충분합니다.)

1. <https://supabase.com> 에서 무료 프로젝트를 만듭니다.
2. Supabase 대시보드 → **SQL Editor → New query** 에 `supabase/schema.sql` 전체를 붙여넣고 **Run**.
   - 테이블 4개(`staff_members`, `animal_overrides`, `animal_care_notes`, `animal_media`), 행 수준 보안(RLS) 정책, Storage 버킷 `animal-media` 가 만들어집니다.
3. **Authentication → Sign In / Providers → Email** 에서 **Allow new users to sign up** 을 끕니다. (직원만 계정을 가질 수 있게)
4. **Authentication → Users → Add user → Create new user** 로 직원 계정(이메일 + 비밀번호)을 직접 만듭니다.
   - Email 을 확인 처리(`Auto Confirm User`)해 주세요.
5. 만든 직원 이메일을 허용 목록에 추가합니다. SQL Editor 에서:
   ```sql
   insert into public.staff_members (email, display_name)
   values ('직원이메일@example.com', '담당자 이름')
   on conflict (email) do update set active = true;
   ```
   (여러 명은 여러 번 실행하면 됩니다. `active = false` 로 바꾸면 접근이 막힙니다.)
6. Supabase → **Project Settings → API** 의 `Project URL` 과 `anon public key` 를 `config.js` 에 입력:
   ```js
   window.SHELTER_CONFIG = {
     SUPABASE_URL: "https://xxxxx.supabase.co",
     SUPABASE_ANON_KEY: "eyJhbGciOi..."
   };
   ```
   - `anon public key` 는 공개되어도 안전한 키입니다. 실제 데이터 보호는 `schema.sql` 의 RLS 정책이 담당합니다.
   - ⚠️ **`service_role` key 는 절대 `config.js` 나 저장소에 넣지 마세요.**
7. 사이트의 `admin.html` (공개 홈페이지 맨 아래 ‘직원 관리’ 링크)로 들어가 직원 이메일·비밀번호로 로그인합니다.

`config.js` 를 비워 두면 `admin.html` 은 설정 안내 화면을 보여 주고, 공개 홈페이지는 기본 데이터만으로 정상 동작합니다.

### 직원 관리 페이지에서 할 수 있는 일
- `data/animals.json` + `data/ended.json` 의 모든 아이 검색·필터
- **보호 상태 표시** 변경 (`입양가능 / 공고중 / 보호중 / 입양완료`) — 시스템 데이터가 갱신돼도 유지
- **공개 입양 안내 메모** — 시민 상세 화면에 표시
- **사양관리 특이사항** — 직원 전용(RLS 로 보호, 시민 홈페이지에 절대 노출되지 않음)
- **추가 사진 업로드**(Storage 버킷 `animal-media`) · **영상 링크 추가** · 공개/비공개 전환

### 사진 표시 규칙 (최신순 갤러리)
- 목록 카드의 대표 사진은 **직원이 올린 공개 사진(가장 최신 것)** 이 먼저 보이고, 아직 없으면 국가동물보호정보시스템의 원래 입소 사진이 보입니다.
- 상세 화면 갤러리는 **최신순**으로 정렬됩니다: 직원 공개 사진(최신 → 오래된 순, 날짜 표시) → 직원 영상 → 맨 끝에 원래 **`입소 사진`**(접수일 표시).
- 새 사진을 올려도 국가동물보호정보시스템의 원래 입소 사진은 덮어쓰거나 지우지 않습니다.

## 4. 꼭 지켜 주세요

- 공공데이터포털 인증키(`DATA_GO_KR_SERVICE_KEY`)는 **GitHub Secrets 에만** 보관하고, 어떤 파일에도 적지 않습니다. (`sync.py` 는 환경변수에서만 읽고 출력하지 않습니다.)
- Supabase `service_role` key 는 저장소·`config.js` 어디에도 넣지 않습니다.
- `animal-shelter-app/` (피클 앱 안의 미니앱)은 이 저장소와 별개로 그대로 유지됩니다.

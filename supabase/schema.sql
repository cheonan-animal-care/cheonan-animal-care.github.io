-- ============================================================================
-- 천안시 동물보호센터 공개 홈페이지 · 직원 관리(Supabase) 스키마
-- ----------------------------------------------------------------------------
-- Supabase 대시보드 → SQL Editor 에 이 파일 전체를 붙여넣고 한 번 실행하세요.
-- (여러 번 실행해도 안전하도록 if not exists / drop policy if exists 사용)
--
-- 구조 요약
--   1. staff_members       : 직원 허용 목록(이메일). 여기 등록된 계정만 쓰기 가능
--   2. animal_overrides    : 상태 표시 변경 + 시민 공개 입양 안내 메모 (공개 읽기)
--   3. animal_care_notes   : 사양관리 특이사항 — 직원 전용 비공개 메모 (RLS)
--   4. animal_media        : 추가 사진·영상 (is_public = true 인 것만 공개)
--   5. Storage 버킷         : animal-media (사진 파일, 공개 읽기 / 직원만 업로드)
--
-- 설정 순서 (README.md 참고)
--   a) Supabase 프로젝트 생성
--   b) 이 SQL 실행
--   c) Authentication → Sign In / Providers → Email 설정에서
--      "Allow new users to sign up" 을 끄고, Authentication → Users → Add user
--      로 직원 계정(이메일+비밀번호)을 직접 만듭니다.
--   d) 아래 staff_members 안 EXAMPLE 부분을 실제 직원 이메일로 바꿔 실행합니다.
--      (또는 Table Editor 에서 staff_members 행을 추가)
--   e) config.js 에 SUPABASE_URL / SUPABASE_ANON_KEY 입력
-- ============================================================================

create extension if not exists pgcrypto;

-- ----------------------------------------------------------------------------
-- 1. 직원 허용 목록
-- ----------------------------------------------------------------------------
create table if not exists public.staff_members (
  email        text primary key,
  display_name text,
  active       boolean not null default true,
  created_at   timestamptz not null default now()
);

alter table public.staff_members enable row level security;
-- staff_members 자체에는 아무 정책도 만들지 않습니다.
-- (아래 is_staff() 보안 함수로만 직원 여부를 확인하므로 외부에 노출되지 않음)

create or replace function public.is_staff()
returns boolean
language sql
stable
security definer
set search_path = public
as $$
  select exists (
    select 1
    from public.staff_members s
    where lower(s.email) = lower(coalesce(auth.jwt() ->> 'email', ''))
      and s.active = true
  );
$$;

revoke all on function public.is_staff() from public;
grant execute on function public.is_staff() to anon, authenticated;

-- ★ 직원 이메일을 아래 형식으로 등록하세요 (예시 값은 반드시 지우고 실제 이메일로 교체)
-- insert into public.staff_members (email, display_name)
-- values ('staff@example.com', '담당자 이름')
-- on conflict (email) do update set active = true;

-- ----------------------------------------------------------------------------
-- 2. 상태 표시 + 공개 입양 안내 메모 (시민 공개)
-- ----------------------------------------------------------------------------
create table if not exists public.animal_overrides (
  desertion_no    text primary key,
  status_override text check (status_override is null or status_override in ('입양가능', '공고중', '보호중', '입양완료')),
  public_note     text,
  updated_by      uuid default auth.uid() references auth.users(id) on delete set null,
  updated_at      timestamptz not null default now()
);

alter table public.animal_overrides enable row level security;

drop policy if exists "overrides public read" on public.animal_overrides;
create policy "overrides public read"
  on public.animal_overrides for select
  to anon, authenticated
  using (true);

drop policy if exists "overrides staff insert" on public.animal_overrides;
create policy "overrides staff insert"
  on public.animal_overrides for insert
  to authenticated
  with check (public.is_staff());

drop policy if exists "overrides staff update" on public.animal_overrides;
create policy "overrides staff update"
  on public.animal_overrides for update
  to authenticated
  using (public.is_staff())
  with check (public.is_staff());

drop policy if exists "overrides staff delete" on public.animal_overrides;
create policy "overrides staff delete"
  on public.animal_overrides for delete
  to authenticated
  using (public.is_staff());

-- 익명(시민)에게는 공개 컬럼만 열어 둡니다 (updated_by 등 비공개 컬럼 차단).
revoke all on public.animal_overrides from anon;
grant select (desertion_no, status_override, public_note, updated_at) on public.animal_overrides to anon;
grant select, insert, update, delete on public.animal_overrides to authenticated;

-- ----------------------------------------------------------------------------
-- 3. 사양관리 특이사항 (직원 전용 · 비공개)
-- ----------------------------------------------------------------------------
create table if not exists public.animal_care_notes (
  id           uuid primary key default gen_random_uuid(),
  desertion_no text not null,
  tag          text not null default '기타',
  note         text not null,
  created_by   uuid default auth.uid() references auth.users(id) on delete set null,
  created_at   timestamptz not null default now()
);

create index if not exists idx_care_notes_dno on public.animal_care_notes (desertion_no, created_at desc);

alter table public.animal_care_notes enable row level security;

-- anon(시민)은 이 테이블에 대한 권한 자체가 없고 정책도 없으므로 읽을 수 없습니다.
revoke all on public.animal_care_notes from anon;
grant select, insert, update, delete on public.animal_care_notes to authenticated;

drop policy if exists "care notes staff read" on public.animal_care_notes;
create policy "care notes staff read"
  on public.animal_care_notes for select
  to authenticated
  using (public.is_staff());

drop policy if exists "care notes staff insert" on public.animal_care_notes;
create policy "care notes staff insert"
  on public.animal_care_notes for insert
  to authenticated
  with check (public.is_staff());

drop policy if exists "care notes staff update" on public.animal_care_notes;
create policy "care notes staff update"
  on public.animal_care_notes for update
  to authenticated
  using (public.is_staff())
  with check (public.is_staff());

drop policy if exists "care notes staff delete" on public.animal_care_notes;
create policy "care notes staff delete"
  on public.animal_care_notes for delete
  to authenticated
  using (public.is_staff());

-- ----------------------------------------------------------------------------
-- 4. 추가 사진 · 영상 (is_public = true 인 행만 시민에게 공개)
-- ----------------------------------------------------------------------------
create table if not exists public.animal_media (
  id           uuid primary key default gen_random_uuid(),
  desertion_no text not null,
  kind         text not null default 'photo' check (kind in ('photo', 'video')),
  url          text not null,
  storage_path text,
  caption      text,
  is_public    boolean not null default true,
  sort_order   integer not null default 0,
  created_by   uuid default auth.uid() references auth.users(id) on delete set null,
  created_at   timestamptz not null default now()
);

create index if not exists idx_animal_media_dno on public.animal_media (desertion_no, sort_order, created_at);

alter table public.animal_media enable row level security;

revoke all on public.animal_media from anon;
grant select (id, desertion_no, kind, url, caption, is_public, sort_order, created_at) on public.animal_media to anon;
grant select, insert, update, delete on public.animal_media to authenticated;

drop policy if exists "media public read" on public.animal_media;
create policy "media public read"
  on public.animal_media for select
  to anon, authenticated
  using (is_public = true);

drop policy if exists "media staff read all" on public.animal_media;
create policy "media staff read all"
  on public.animal_media for select
  to authenticated
  using (public.is_staff());

drop policy if exists "media staff insert" on public.animal_media;
create policy "media staff insert"
  on public.animal_media for insert
  to authenticated
  with check (public.is_staff());

drop policy if exists "media staff update" on public.animal_media;
create policy "media staff update"
  on public.animal_media for update
  to authenticated
  using (public.is_staff())
  with check (public.is_staff());

drop policy if exists "media staff delete" on public.animal_media;
create policy "media staff delete"
  on public.animal_media for delete
  to authenticated
  using (public.is_staff());

-- ----------------------------------------------------------------------------
-- 5. updated_at / updated_by 자동 기록
-- ----------------------------------------------------------------------------
create or replace function public.touch_override_meta()
returns trigger
language plpgsql
set search_path = public
as $$
begin
  new.updated_at = now();
  if auth.uid() is not null then
    new.updated_by = auth.uid();
  end if;
  return new;
end;
$$;

drop trigger if exists trg_animal_overrides_meta on public.animal_overrides;
create trigger trg_animal_overrides_meta
  before insert or update on public.animal_overrides
  for each row execute function public.touch_override_meta();

-- ----------------------------------------------------------------------------
-- 6. Storage 버킷 'animal-media' (사진 파일)
--    · 공개 읽기(public URL) / 업로드·수정·삭제는 직원 계정만
-- ----------------------------------------------------------------------------
insert into storage.buckets (id, name, public)
values ('animal-media', 'animal-media', true)
on conflict (id) do update set public = excluded.public;

drop policy if exists "animal-media public read" on storage.objects;
create policy "animal-media public read"
  on storage.objects for select
  to anon, authenticated
  using (bucket_id = 'animal-media');

drop policy if exists "animal-media staff insert" on storage.objects;
create policy "animal-media staff insert"
  on storage.objects for insert
  to authenticated
  with check (bucket_id = 'animal-media' and public.is_staff());

drop policy if exists "animal-media staff update" on storage.objects;
create policy "animal-media staff update"
  on storage.objects for update
  to authenticated
  using (bucket_id = 'animal-media' and public.is_staff())
  with check (bucket_id = 'animal-media' and public.is_staff());

drop policy if exists "animal-media staff delete" on storage.objects;
create policy "animal-media staff delete"
  on storage.objects for delete
  to authenticated
  using (bucket_id = 'animal-media' and public.is_staff());

-- ============================================================================
-- 확인용 (선택): 등록된 직원 목록 보기 — SQL Editor(관리자)에서만 실행
--   select * from public.staff_members;
-- ============================================================================

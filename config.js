/* 천안시 동물보호센터 공개 홈페이지 설정
 *
 * [선택] 직원 관리(상태 변경·입양 안내 메모·추가 사진/영상) 기능을 쓰려면
 * Supabase 프로젝트를 만든 뒤 아래 두 값을 채워 주세요.
 * 비워 두면 공개 홈페이지는 data/*.json 기본 데이터만으로 정상 동작합니다.
 *
 *  SUPABASE_URL      : Supabase 프로젝트 → Project Settings → API → Project URL
 *  SUPABASE_ANON_KEY : Supabase 프로젝트 → Project Settings → API → anon public key
 *
 * ※ anon key 는 공개되어도 안전한 키입니다. 실제 접근은 supabase/schema.sql 의
 *    Row Level Security(RLS) 정책이 제한합니다.
 *    service_role key 는 절대 이 파일에 넣지 마세요!
 */
window.SHELTER_CONFIG = {
  SUPABASE_URL: "",
  SUPABASE_ANON_KEY: ""
};

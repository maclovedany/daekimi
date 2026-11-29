-- 순환형 기획의 진행 상태와 산출물 사본. 서버 디스크가 지워져도(재시작 · 재배포 · 잠듦) 이어서 하려고 둔다.
-- Supabase SQL Editor 에서 한 번 실행한다. 데모_v06 의 supabase/001~005 와 같은 스키마(daesatu)를 쓴다.
CREATE TABLE IF NOT EXISTS daesatu."pipeline_files" (
  "path" TEXT PRIMARY KEY,
  "content" TEXT NOT NULL,
  "updated_at" BIGINT NOT NULL
);
ALTER TABLE daesatu."pipeline_files" ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON daesatu."pipeline_files" FROM PUBLIC, anon, authenticated;

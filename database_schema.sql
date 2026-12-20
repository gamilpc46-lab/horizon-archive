-- ==============================================================
-- HORIZON ARCHIVE - MASTER DATABASE SCHEMA & STORAGE SETUP
-- ==============================================================

-- 1. Dashboard Settings Table
CREATE TABLE IF NOT EXISTS public.dashboard_settings (
    id INT PRIMARY KEY DEFAULT 1,
    master_mode TEXT NOT NULL DEFAULT 'review' CHECK (master_mode IN ('review', 'full_auto')),
    shorts_engine_enabled BOOLEAN NOT NULL DEFAULT true,
    long_engine_enabled BOOLEAN NOT NULL DEFAULT true,
    yt_enabled BOOLEAN NOT NULL DEFAULT true,
    fb_enabled BOOLEAN NOT NULL DEFAULT true,
    tt_enabled BOOLEAN NOT NULL DEFAULT true,
    daily_shorts_count INT NOT NULL DEFAULT 1 CHECK (daily_shorts_count >= 1 AND daily_shorts_count <= 5),
    long_video_days TEXT[] NOT NULL DEFAULT ARRAY['Mon', 'Wed', 'Fri'],
    posting_times_bst JSONB NOT NULL DEFAULT '["18:00", "21:00"]'::jsonb,
    is_paused BOOLEAN NOT NULL DEFAULT false,
    custom_topic_queue TEXT[] NOT NULL DEFAULT ARRAY[]::text[],
    last_title_style TEXT DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc'::text, now())
);

-- Insert default single-row settings if not exists
INSERT INTO public.dashboard_settings (id)
VALUES (1)
ON CONFLICT (id) DO NOTHING;

-- 2. Used Topics (Lifetime Topic & Concept Blocklist)
CREATE TABLE IF NOT EXISTS public.used_topics (
    id BIGSERIAL PRIMARY KEY,
    topic_slug TEXT NOT NULL UNIQUE,
    core_subject TEXT NOT NULL,
    title TEXT NOT NULL,
    script_hash TEXT NOT NULL,
    video_type TEXT NOT NULL CHECK (video_type IN ('short', 'long')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc'::text, now())
);
CREATE INDEX IF NOT EXISTS idx_used_topics_slug ON public.used_topics (topic_slug);
CREATE INDEX IF NOT EXISTS idx_used_topics_hash ON public.used_topics (script_hash);

-- 3. Videos (Queue & Upload State Machine with Strict Idempotency Locks)
CREATE TABLE IF NOT EXISTS public.videos (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    topic_slug TEXT NOT NULL,
    title TEXT NOT NULL,
    script_hash TEXT NOT NULL,
    video_type TEXT NOT NULL CHECK (video_type IN ('short', 'long')),
    storage_path TEXT,
    thumbnail_path TEXT,
    review_status TEXT NOT NULL DEFAULT 'pending_review' CHECK (review_status IN ('pending_review', 'approved', 'rejected', 'published')),
    yt_status TEXT NOT NULL DEFAULT 'pending' CHECK (yt_status IN ('pending', 'uploading', 'posted', 'failed', 'disabled')),
    fb_status TEXT NOT NULL DEFAULT 'pending' CHECK (fb_status IN ('pending', 'uploading', 'posted', 'failed', 'disabled')),
    tt_status TEXT NOT NULL DEFAULT 'pending' CHECK (tt_status IN ('pending', 'uploading', 'posted', 'failed', 'disabled')),
    yt_video_id TEXT,
    fb_video_id TEXT,
    tt_publish_id TEXT,
    error_log TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc'::text, now()),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc'::text, now())
);
CREATE INDEX IF NOT EXISTS idx_videos_review_status ON public.videos (review_status);
CREATE INDEX IF NOT EXISTS idx_videos_created_at ON public.videos (created_at DESC);

-- 4. Used Stock Footage Tracking
CREATE TABLE IF NOT EXISTS public.used_media_ids (
    id BIGSERIAL PRIMARY KEY,
    clip_id TEXT NOT NULL UNIQUE,
    provider TEXT NOT NULL CHECK (provider IN ('pexels', 'pixabay')),
    used_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc'::text, now())
);
CREATE INDEX IF NOT EXISTS idx_used_media_clip ON public.used_media_ids (clip_id);

-- 5. Concurrency Job Locks
CREATE TABLE IF NOT EXISTS public.job_locks (
    lock_name TEXT PRIMARY KEY,
    is_locked BOOLEAN NOT NULL DEFAULT false,
    locked_at TIMESTAMPTZ,
    locked_by TEXT
);
INSERT INTO public.job_locks (lock_name, is_locked)
VALUES ('video_generation', false), ('video_publishing', false)
ON CONFLICT (lock_name) DO NOTHING;

-- 6. Activity & Error Logs
CREATE TABLE IF NOT EXISTS public.activity_logs (
    id BIGSERIAL PRIMARY KEY,
    level TEXT NOT NULL CHECK (level IN ('info', 'warn', 'error')),
    action TEXT NOT NULL,
    message TEXT NOT NULL,
    details JSONB,
    created_at TIMESTAMPTZ NOT NULL DEFAULT timezone('utc'::text, now())
);
CREATE INDEX IF NOT EXISTS idx_activity_logs_created_at ON public.activity_logs (created_at DESC);

-- 7. Storage Bucket for Temporary Review Videos
INSERT INTO storage.buckets (id, name, public)
VALUES ('videos', 'videos', true)
ON CONFLICT (id) DO UPDATE SET public = true;

-- Storage Policies for Public Streaming of Previews
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE tablename = 'objects' AND policyname = 'Allow public select on videos bucket'
    ) THEN
        CREATE POLICY "Allow public select on videos bucket" ON storage.objects FOR SELECT USING (bucket_id = 'videos');
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE tablename = 'objects' AND policyname = 'Allow service insert on videos bucket'
    ) THEN
        CREATE POLICY "Allow service insert on videos bucket" ON storage.objects FOR INSERT WITH CHECK (bucket_id = 'videos');
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies WHERE tablename = 'objects' AND policyname = 'Allow service delete on videos bucket'
    ) THEN
        CREATE POLICY "Allow service delete on videos bucket" ON storage.objects FOR DELETE USING (bucket_id = 'videos');
    END IF;
END $$;

-- Pocket Pilot — Supabase Postgres schema
-- Run this once in: Supabase Dashboard -> SQL Editor -> New Query -> Run

create table if not exists public.app_state (
  id text primary key,
  data jsonb not null,
  updated_at timestamptz not null default now()
);

create table if not exists public.undo_history (
  id bigserial primary key,
  workspace_id text not null default 'default',
  action text not null,
  state jsonb not null,
  created_at timestamptz not null default now()
);

create index if not exists idx_undo_history_workspace_id
  on public.undo_history (workspace_id, id desc);

create table if not exists public.zerodha_snapshots (
  id text primary key,
  data jsonb not null,
  synced_at timestamptz not null default now()
);

-- Security: enable Row Level Security with no public anon policies.
-- Only the server-side service_role key can read/write these tables.
alter table public.app_state enable row level security;
alter table public.undo_history enable row level security;
alter table public.zerodha_snapshots enable row level security;

-- Required on newer Supabase projects using sb_secret_ keys
grant select, insert, update, delete on public.app_state to service_role;
grant select, insert, update, delete on public.undo_history to service_role;
grant usage, select on sequence public.undo_history_id_seq to service_role;
grant select, insert, update, delete on public.zerodha_snapshots to service_role;

begin;

create table public.users (
  id uuid primary key references auth.users(id) on delete cascade,
  created_at timestamptz not null default now()
);
create table public.user_settings (
  owner_id uuid primary key references public.users(id) on delete cascade,
  configuration jsonb not null default '{}',
  updated_at timestamptz not null default now()
);
create table public.broker_accounts (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.users(id) on delete cascade,
  broker text not null check (broker = 'Exness'),
  mode text not null check (mode = 'demo'),
  currency text not null check (currency = 'USD'),
  label text not null,
  created_at timestamptz not null default now(),
  unique (id, owner_id)
);
create table public.trading_strategies (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.users(id) on delete cascade,
  configuration jsonb not null,
  name text not null,
  created_at timestamptz not null default now(),
  unique (id, owner_id)
);
create table public.trading_sessions (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.users(id) on delete cascade,
  account_id uuid not null,
  strategy_id uuid not null,
  mode text not null check (mode in ('running','stopped','emergency')),
  created_at timestamptz not null default now(),
  unique (id, owner_id),
  foreign key (account_id, owner_id) references public.broker_accounts(id, owner_id) on delete cascade,
  foreign key (strategy_id, owner_id) references public.trading_strategies(id, owner_id) on delete cascade
);
create table public.market_signals (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.users(id) on delete cascade,
  session_id uuid not null,
  signal_key text not null,
  decision text not null check (decision in ('BUY','SELL','WAIT')),
  score integer not null check (score between 0 and 100),
  created_at timestamptz not null default now(),
  unique (session_id, signal_key),
  unique (id, owner_id),
  foreign key (session_id, owner_id) references public.trading_sessions(id, owner_id) on delete cascade
);
create table public.ai_analysis (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.users(id) on delete cascade,
  signal_id uuid not null,
  model text not null,
  advisory jsonb not null,
  created_at timestamptz not null default now(),
  foreign key (signal_id, owner_id) references public.market_signals(id, owner_id) on delete cascade
);
create table public.trades (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.users(id) on delete cascade,
  session_id uuid not null,
  command_id text not null,
  broker_ticket text,
  status text not null check (status in ('queued','sent','open','closed','rejected','unknown')),
  side text not null check (side in ('BUY','SELL')),
  volume numeric not null check (volume > 0),
  realized_pnl numeric,
  created_at timestamptz not null default now(),
  unique (owner_id, command_id),
  unique (id, owner_id),
  foreign key (session_id, owner_id) references public.trading_sessions(id, owner_id) on delete cascade
);
create unique index one_open_or_unresolved_trade on public.trades(owner_id)
  where status in ('queued','sent','open','unknown');
create table public.trade_events (
  id bigint generated always as identity primary key, owner_id uuid not null references public.users(id) on delete cascade,
  trade_id uuid not null, event text not null, payload jsonb not null default '{}',
  created_at timestamptz not null default now(),
  foreign key (trade_id, owner_id) references public.trades(id, owner_id) on delete cascade
);
create table public.account_snapshots (
  id bigint generated always as identity primary key, owner_id uuid not null references public.users(id) on delete cascade,
  account_id uuid not null, balance numeric not null, equity numeric not null, free_margin numeric not null,
  created_at timestamptz not null default now(),
  foreign key (account_id, owner_id) references public.broker_accounts(id, owner_id) on delete cascade
);
create table public.risk_events (
  id bigint generated always as identity primary key, owner_id uuid not null references public.users(id) on delete cascade,
  session_id uuid, code text not null, payload jsonb not null default '{}',
  created_at timestamptz not null default now(),
  foreign key (session_id, owner_id) references public.trading_sessions(id, owner_id) on delete cascade
);
create table public.api_usage (
  id text primary key, owner_id uuid not null references public.users(id) on delete cascade,
  model text not null, input_tokens integer not null check (input_tokens >= 0),
  output_tokens integer not null check (output_tokens >= 0), cost_usd numeric not null check (cost_usd >= 0),
  created_at timestamptz not null default now()
);
create table public.notifications (
  id bigint generated always as identity primary key, owner_id uuid not null references public.users(id) on delete cascade,
  channel text not null check (channel in ('dashboard','telegram')), payload jsonb not null,
  created_at timestamptz not null default now()
);
create table public.system_logs (
  id bigint generated always as identity primary key, owner_id uuid not null references public.users(id) on delete cascade,
  code text not null, payload jsonb not null default '{}',
  created_at timestamptz not null default now()
);
create table public.backtest_results (
  id uuid primary key default gen_random_uuid(), owner_id uuid not null references public.users(id) on delete cascade,
  strategy_id uuid, parameters jsonb not null, result jsonb not null,
  created_at timestamptz not null default now(),
  foreign key (strategy_id, owner_id) references public.trading_strategies(id, owner_id) on delete cascade
);

alter table public.users enable row level security;
revoke all on public.users from public, anon, authenticated;
grant select on public.users to authenticated;
create policy select_own_profile on public.users for select to authenticated using ((select auth.uid()) = id);

do $$
declare relation text;
begin
  foreach relation in array array['user_settings','broker_accounts','trading_strategies','trading_sessions',
    'market_signals','ai_analysis','trades','trade_events','account_snapshots','risk_events',
    'api_usage','notifications','system_logs','backtest_results']
  loop
    execute format('alter table public.%I enable row level security', relation);
    execute format('revoke all on public.%I from public, anon, authenticated', relation);
    execute format('grant select on public.%I to authenticated', relation);
    execute format('create policy select_own_rows on public.%I for select to authenticated using ((select auth.uid()) = owner_id)', relation);
    if relation <> 'user_settings' then
      execute format('create index on public.%I (owner_id, created_at desc)', relation);
    end if;
  end loop;
end $$;

commit;

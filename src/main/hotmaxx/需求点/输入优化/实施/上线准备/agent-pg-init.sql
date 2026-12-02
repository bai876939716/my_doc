-- ============================================================================
-- AgentServerCenter · PostgreSQL 授权/建表脚本（运维手动执行）
--
-- 执行位置：DMS → 实例 pgm-bp16b7ti7o7r807y → 库 prod_agent_server_center
-- 执行账号：库主账号（RDS 高权限账号；第 0 段会打印出库主是谁）
-- 执行方式：DMS 若报 [3050 Multiple SQL statements are not supported]，是安全规则禁了一次多条，
--           逐条选中执行即可（每句以分号结尾，一句一次）。第 0 段校验"是不是在这个库里"，不是就报错中止
-- 执行后：不用重启 Pod。跳板机打一次 /readyz（命令见文末），应用会自己把缺的表幂等建好
-- 幂等：全部 IF NOT EXISTS / ON CONFLICT，重复跑无副作用
-- ============================================================================


-- ---------- 0. 校验上下文（防止跑到 postgres 库里：schema 是挂在库下面的） ----------
do $$
begin
  if current_database() <> 'prod_agent_server_center' then
    raise exception '当前库是 %，请在 prod_agent_server_center 里执行', current_database();
  end if;
  if not exists (select 1 from pg_roles where rolname = 'agent') then
    raise exception '角色 agent 不存在，请先在 RDS 控制台创建账号 agent';
  end if;
end $$;

select current_database() as db,
       current_user       as executor,
       pg_get_userbyid(datdba) as db_owner
  from pg_database where datname = current_database();


-- ---------- 1. 授权（必做）：让 agent 能在 public 建表 ----------
-- 根因就在这一句：库是高权限账号建的，agent 不是库主；PG 15 起 public 默认不许非库主建表
grant usage, create on schema public to agent;

-- 若上面报 "must be owner of schema public"：执行账号不是库主，换第 0 段打印出来的 db_owner 账号；
-- 实在下不了就改用：alter schema public owner to agent;

-- 验证：期望 t
select has_schema_privilege('agent', 'public', 'CREATE') as agent_can_create;

-- 到这里就够了：应用打一次 /readyz 会自己建出全部 7 张表（框架 4 + 应用 3）。


-- ---------- 2. 建表（可选，仅想不等 /readyz 就把表建出来时执行；必须在第 1 段之后） ----------
-- 建完把 owner 交给 agent：应用启动会 ALTER TABLE 补列、建索引，非 owner 会报 must be owner

-- 框架四表（langgraph-checkpoint-postgres 3.2.1 的迁移，原样）
create table if not exists checkpoint_migrations (
    v integer primary key
);
create table if not exists checkpoints (
    thread_id text not null,
    checkpoint_ns text not null default '',
    checkpoint_id text not null,
    parent_checkpoint_id text,
    type text,
    checkpoint jsonb not null,
    metadata jsonb not null default '{}',
    primary key (thread_id, checkpoint_ns, checkpoint_id)
);
create table if not exists checkpoint_blobs (
    thread_id text not null,
    checkpoint_ns text not null default '',
    channel text not null,
    version text not null,
    type text not null,
    blob bytea,
    primary key (thread_id, checkpoint_ns, channel, version)
);
alter table checkpoint_blobs alter column blob drop not null;
create table if not exists checkpoint_writes (
    thread_id text not null,
    checkpoint_ns text not null default '',
    checkpoint_id text not null,
    task_id text not null,
    idx integer not null,
    channel text not null,
    type text,
    blob bytea not null,
    primary key (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);
alter table checkpoint_writes add column if not exists task_path text not null default '';
-- 空表直接建普通索引（应用里是 CONCURRENTLY 版，不能在事务块里跑；结果一样）
create index if not exists checkpoints_thread_id_idx      on checkpoints(thread_id);
create index if not exists checkpoint_blobs_thread_id_idx  on checkpoint_blobs(thread_id);
create index if not exists checkpoint_writes_thread_id_idx on checkpoint_writes(thread_id);
-- 标记迁移已应用，应用启动的 saver.setup() 会读这张表决定要不要重跑
insert into checkpoint_migrations (v)
select g from generate_series(0, 9) g
on conflict (v) do nothing;

-- 应用三表（与 app/core/pgstore.py 的 APP_TABLE_DDL 一致）
create table if not exists agent_active_index (
    key          text primary key,       -- rp:active:{uid}:{store_no}
    sid          text not null,
    expires_at   timestamptz not null,   -- 每轮交互刷新；惰性过期 + 后台清理
    resume_count integer not null default 0
);
create index if not exists idx_agent_active_expires on agent_active_index (expires_at);
create index if not exists idx_agent_active_sid on agent_active_index (sid);

create table if not exists agent_session_archive (
    sid          text primary key,
    skill        text not null,
    uid          text not null,
    store_no     text not null,
    status       text not null,          -- submitted | abandoned
    order_no     text,
    category     text,
    llm_calls     integer not null default 0,
    msg_count    integer not null default 0,
    started_at   timestamptz,
    resume_count integer not null default 0,
    branch       text,
    final_mode   text,
    archived_at  timestamptz not null default now()
);

create table if not exists agent_message_archive (
    sid   text not null,
    seq   integer not null,
    role  text not null,                 -- user | server
    type  text not null,
    data  jsonb not null,
    primary key (sid, seq)
);

-- 表 owner 交给 agent（新 owner 需要 schema 的 CREATE 权限，所以第 1 段必须先成功）
alter table checkpoint_migrations   owner to agent;
alter table checkpoints             owner to agent;
alter table checkpoint_blobs        owner to agent;
alter table checkpoint_writes       owner to agent;
alter table agent_active_index      owner to agent;
alter table agent_session_archive   owner to agent;
alter table agent_message_archive   owner to agent;


-- ---------- 3. 回执：把这三段的结果截图 ----------
select has_schema_privilege('agent', 'public', 'CREATE') as agent_can_create;   -- 期望 t
select tablename, tableowner as owner                                          -- pg_tables 的 tableowner 已经是名字，别再套 pg_get_userbyid
  from pg_tables where schemaname = 'public' order by 1;                        -- 期望 7 张，owner 都是 agent
select count(*) as applied_migrations from checkpoint_migrations;              -- 跑了第 2 段期望 10

-- ============================================================================
-- 执行完后，在 htm-dev-jumpserver 上打一次（应用自己幂等建表 + 探活）：
-- POD_IP=$(kubectl get pods -n python -o custom-columns=NAME:.metadata.name,PHASE:.status.phase,IP:.status.podIP --no-headers | grep '^dev-python-provider-agent-server-center' | grep ' Running ' | awk '{print $3}' | head -1); curl -sS --connect-timeout 5 -m 45 -w '\nHTTP=%{http_code}\n' "http://$POD_IP:8000/readyz"
-- 期望 "ready": true
-- ============================================================================

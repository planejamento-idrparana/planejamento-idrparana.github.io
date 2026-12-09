-- Tarefas Deplan: quadro de tarefas da equipe de desenvolvimento com IA.
-- Roda no mesmo projeto Supabase do sistema de Arranjos Regionais (schema public, que o Arranjos não usa).
-- O login é o do Arranjos: matrícula + senha, conta em auth.users ligada a app.usuarios.
-- Idempotente: pode rodar de novo sem perder dados.

-- ===== Tabelas =====
create table if not exists public.pessoas (
  id uuid primary key default gen_random_uuid(),
  matricula text not null unique check (matricula ~ '^[0-9]{1,10}$'),
  nome text not null check (length(nome) between 1 and 120),
  papel text not null default 'desenvolvimento'
    check (papel in ('especificacao', 'desenvolvimento', 'referencia', 'coordenacao')),
  coordena boolean not null default false,
  ativo boolean not null default true,
  criado_em timestamptz not null default now()
);

create table if not exists public.niveis (
  pessoa_id uuid primary key references public.pessoas on delete cascade,
  nivel smallint not null default 1 check (nivel between 1 and 4),
  atualizado_em timestamptz not null default now()
);

create table if not exists public.tarefas (
  id bigint generated always as identity primary key,
  titulo text not null check (length(titulo) between 1 and 200),
  objetivo text, contexto text, pronto_quando text, nao_mexer text, teste text,
  nivel smallint not null default 1 check (nivel between 1 and 4),
  status text not null default 'a_fazer' check (status in ('a_fazer', 'fazendo', 'revisao', 'entregue')),
  responsavel_id uuid references public.pessoas on delete set null,
  revisor_id uuid references public.pessoas on delete set null,
  criado_por uuid references public.pessoas on delete set null,
  prazo date,
  horas numeric(6,1) check (horas is null or horas >= 0),
  usou_ia boolean,
  voltas_revisao integer not null default 0,
  criado_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now(),
  iniciado_em timestamptz,
  entregue_em timestamptz
);

create table if not exists public.eventos (
  id bigint generated always as identity primary key,
  tarefa_id bigint not null references public.tarefas on delete cascade,
  autor_id uuid references public.pessoas on delete set null,
  tipo text not null check (tipo in ('criada', 'status', 'comentario')),
  texto text check (texto is null or length(texto) <= 4000),
  criado_em timestamptz not null default now()
);
create index if not exists eventos_tarefa_idx on public.eventos (tarefa_id, criado_em);

-- ===== Quem sou eu =====
-- Pessoa ativa da equipe ligada à conta logada. Conta com senha temporária ainda não entra.
create or replace function public.eu() returns uuid
language sql stable security definer set search_path = '' as $$
  select p.id
  from public.pessoas p
  join app.usuarios u on u.matricula = p.matricula
  where u.user_id = auth.uid() and u.senha_temporaria_ate is null and p.ativo
  limit 1
$$;

create or replace function public.e_coord() returns boolean
language sql stable security definer set search_path = '' as $$
  select coalesce((select coordena from public.pessoas where id = public.eu()), false)
$$;

-- ===== Regras de status (o servidor decide, o navegador não consegue burlar) =====
create or replace function public.tarefas_antes() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if tg_op = 'INSERT' then
    new.criado_por := public.eu();
    new.voltas_revisao := 0;
    new.criado_em := now();
    new.iniciado_em := case when new.status in ('fazendo', 'revisao', 'entregue') then now() end;
    new.entregue_em := case when new.status = 'entregue' then now() end;
  else
    new.criado_por := old.criado_por;
    new.criado_em := old.criado_em;
    new.voltas_revisao := old.voltas_revisao;
    new.iniciado_em := old.iniciado_em;
    new.entregue_em := old.entregue_em;
    if new.status is distinct from old.status then
      if new.status = 'fazendo' and old.iniciado_em is null then new.iniciado_em := now(); end if;
      if old.status = 'revisao' and new.status in ('a_fazer', 'fazendo') then
        new.voltas_revisao := old.voltas_revisao + 1;
      end if;
      new.entregue_em := case when new.status = 'entregue' then now() end;
    end if;
  end if;
  new.atualizado_em := now();
  return new;
end $$;

create or replace function public.tarefas_depois() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
  if tg_op = 'INSERT' then
    insert into public.eventos (tarefa_id, autor_id, tipo) values (new.id, public.eu(), 'criada');
  elsif new.status is distinct from old.status then
    insert into public.eventos (tarefa_id, autor_id, tipo, texto)
    values (new.id, public.eu(), 'status', old.status || '>' || new.status);
  end if;
  return null;
end $$;

drop trigger if exists tarefas_antes on public.tarefas;
create trigger tarefas_antes before insert or update on public.tarefas
  for each row execute function public.tarefas_antes();
drop trigger if exists tarefas_depois on public.tarefas;
create trigger tarefas_depois after insert or update on public.tarefas
  for each row execute function public.tarefas_depois();

-- ===== Acesso =====
alter table public.pessoas enable row level security;
alter table public.niveis enable row level security;
alter table public.tarefas enable row level security;
alter table public.eventos enable row level security;

revoke all on public.pessoas, public.niveis, public.tarefas, public.eventos from anon, public;
grant select, insert, update on public.pessoas, public.niveis to authenticated;
grant select, insert, update, delete on public.tarefas to authenticated;
grant select, insert on public.eventos to authenticated;
revoke all on function public.eu(), public.e_coord(), public.tarefas_antes(), public.tarefas_depois() from public, anon;
grant execute on function public.eu(), public.e_coord() to authenticated;

drop policy if exists pessoas_ler on public.pessoas;
create policy pessoas_ler on public.pessoas for select to authenticated using (public.eu() is not null);
drop policy if exists pessoas_coord_incluir on public.pessoas;
create policy pessoas_coord_incluir on public.pessoas for insert to authenticated with check (public.e_coord());
drop policy if exists pessoas_coord_editar on public.pessoas;
create policy pessoas_coord_editar on public.pessoas for update to authenticated
  using (public.e_coord()) with check (public.e_coord());

-- O nível de cada pessoa só aparece para ela mesma e para a coordenação.
drop policy if exists niveis_ler on public.niveis;
create policy niveis_ler on public.niveis for select to authenticated
  using (pessoa_id = public.eu() or public.e_coord());
drop policy if exists niveis_coord_incluir on public.niveis;
create policy niveis_coord_incluir on public.niveis for insert to authenticated with check (public.e_coord());
drop policy if exists niveis_coord_editar on public.niveis;
create policy niveis_coord_editar on public.niveis for update to authenticated
  using (public.e_coord()) with check (public.e_coord());

drop policy if exists tarefas_ler on public.tarefas;
create policy tarefas_ler on public.tarefas for select to authenticated using (public.eu() is not null);
drop policy if exists tarefas_incluir on public.tarefas;
create policy tarefas_incluir on public.tarefas for insert to authenticated with check (public.eu() is not null);
drop policy if exists tarefas_editar on public.tarefas;
create policy tarefas_editar on public.tarefas for update to authenticated
  using (public.eu() is not null) with check (public.eu() is not null);
drop policy if exists tarefas_excluir on public.tarefas;
create policy tarefas_excluir on public.tarefas for delete to authenticated
  using (public.e_coord() or criado_por = public.eu());

drop policy if exists eventos_ler on public.eventos;
create policy eventos_ler on public.eventos for select to authenticated using (public.eu() is not null);
drop policy if exists eventos_comentar on public.eventos;
create policy eventos_comentar on public.eventos for insert to authenticated
  with check (tipo = 'comentario' and autor_id = public.eu());

-- ===== 2026-12-09: cards genéricos (qualquer tipo de trabalho da equipe) =====
alter table public.tarefas
  add column if not exists categoria text not null default 'outro'
    check (categoria in ('desenvolvimento', 'dados', 'relatorio', 'documentacao', 'articulacao', 'suporte', 'administrativo', 'outro')),
  add column if not exists projeto text check (projeto is null or length(projeto) <= 80),
  add column if not exists prioridade text not null default 'normal'
    check (prioridade in ('baixa', 'normal', 'alta', 'urgente'));
alter table public.pessoas drop constraint if exists pessoas_papel_check;
alter table public.pessoas add constraint pessoas_papel_check
  check (papel in ('geral', 'especificacao', 'desenvolvimento', 'dados', 'referencia', 'coordenacao'));

-- ===== 2026-12-09: atividades (agrupam várias tarefas, visão da chefia) =====
create table if not exists public.atividades (
  id bigint generated always as identity primary key,
  nome text not null check (length(nome) between 1 and 120),
  descricao text check (descricao is null or length(descricao) <= 2000),
  resultado text check (resultado is null or length(resultado) <= 1000),
  responsavel_id uuid references public.pessoas on delete set null,
  inicio date,
  prazo date,
  situacao text not null default 'andamento'
    check (situacao in ('planejada', 'andamento', 'pausada', 'concluida')),
  criado_por uuid references public.pessoas on delete set null default public.eu(),
  criado_em timestamptz not null default now(),
  atualizado_em timestamptz not null default now()
);
alter table public.tarefas
  add column if not exists atividade_id bigint references public.atividades on delete set null;
create index if not exists tarefas_atividade_idx on public.tarefas (atividade_id);

alter table public.atividades enable row level security;
revoke all on public.atividades from anon, public;
grant select, insert, update, delete on public.atividades to authenticated;

drop policy if exists atividades_ler on public.atividades;
create policy atividades_ler on public.atividades for select to authenticated using (public.eu() is not null);
drop policy if exists atividades_incluir on public.atividades;
create policy atividades_incluir on public.atividades for insert to authenticated with check (public.eu() is not null);
drop policy if exists atividades_editar on public.atividades;
create policy atividades_editar on public.atividades for update to authenticated
  using (public.eu() is not null) with check (public.eu() is not null);
drop policy if exists atividades_excluir on public.atividades;
create policy atividades_excluir on public.atividades for delete to authenticated
  using (public.e_coord() or criado_por = public.eu());

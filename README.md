# ShiftFlow — escala de folgas (MVP)

Primeira entrega: o núcleo que **gera, valida e publica** escalas de folgas.
Portal do funcionário, trocas de turno e Legal Intelligence ficam para depois.

```
shiftflow/
  apps/scheduler/          motor Python (OR-Tools CP-SAT) + validador independente
    shiftflow_scheduler/
      models.py            contratos de entrada/saída (pydantic)
      rules.py             resolução de regras por vigência e escopo
      solver.py            modelo de otimização + diagnóstico de inviabilidade
      validator.py         conferência independente (sem OR-Tools)
      cli.py               gera a escala de um JSON e imprime a tabela
    examples/              loja fictícia na transição 6x1 -> 5x2 (16/12/2026)
    tests/                 27 testes (critérios SCH-001..008)
  apps/worker/             fila do banco -> motor -> banco (psycopg), com teste ponta a ponta
  apps/web-demo/           demo web da escala (tabela editável com revalidação ao vivo)
  supabase/
    migrations/            banco multi-tenant com RLS, auditoria e RPCs
    seed/                  regras brasileiras em RASCUNHO (precisam de revisão jurídica)
    tests/                 testes de isolamento SEC-001/002, PUB-001/002, RN-009/012
  docs/decisoes.md         decisões tomadas e pendências
```

## Rodar o motor

```bash
cd apps/scheduler
pip install -r requirements.txt
python examples/build_example.py
python -m shiftflow_scheduler.cli examples/loja_centro.json -o resultado.json
python -m pytest -q
```

## Testar o banco localmente (Postgres 15+)

```bash
./supabase/tests/run_local.sh
```

O script cria um banco descartável, aplica um *stub* mínimo do Supabase
(`auth.uid()`, papéis), as migrations e os testes de RLS.
No Supabase real, aplique só `supabase/migrations/`.

## Fluxo

1. RH cria o período (`schedule_periods`) e chama `request_generation(period_id)`.
2. O worker chama `claim_next_generation()`, monta o JSON de entrada (contratos,
   ausências aprovadas, cobertura, regras APPROVED vigentes, histórico publicado),
   grava `input_snapshot`, roda `generate()` e insere atribuições e ocorrências.
3. RH revisa; `approve_generation()` só aceita geração concluída e sem ERROR.
4. `publish_generation()` cria a versão publicada. Gerações concluídas são imutáveis;
   qualquer ajuste vira nova geração.

## Rodar o worker

```bash
cd apps/worker
pip install -r requirements.txt
export PYTHONPATH=.:../scheduler
DATABASE_URL=postgresql://... python -m shiftflow_worker.worker          # contínuo
TEST_DATABASE_URL=postgresql:///shiftflow_test python -m pytest -q      # testes e2e
```

## Próximos passos

- Hospedar: Supabase (banco + login) e o worker num serviço com Python (Render, Railway ou Fly.io).
- PWA (`apps/web`): login, cadastro, importação CSV, tela da escala ligada ao banco.

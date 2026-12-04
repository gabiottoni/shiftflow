# Decisões do MVP e pendências

## Escopo
- MVP = escala de **folgas** (trabalha/folga por dia). Horários de turno, trocas,
  portal do funcionário e Legal Intelligence ficam para fases seguintes.
- Regras têm **vigência** desde o início (`rule_versions`), cadastradas manualmente.
  O Legal Intelligence futuro só vai propor novas versões nessa tabela.

## Motor
- CP-SAT com uma variável booleana por funcionário/dia livre.
- Obrigatórias (hard): folgas mínimas por semana, horas semanais máximas, dias
  consecutivos máximos, folga dominical a cada N domingos, cobertura mínima/máxima.
- Preferências (soft): dias preferidos de folga, meta contratual de dias trabalhados,
  equilíbrio de domingos por função, folgas emendadas, estabilidade em relação a uma
  escala anterior.
- Semana que atravessa mudança de lei (ex.: 14–20/12/2026): aplica-se o limite
  **mais protetivo** à semana toda.
- Histórico anterior entra no cálculo (o período não "zera" contagens). Sem histórico,
  o motor assume não-trabalho e o validador emite `MISSING_HISTORY` (INFO).
- Inviável: o motor roda de novo com folga na cobertura só para dizer **onde e quanto**
  falta. Esse rascunho nunca é publicável.
- Validador independente, sem OR-Tools, também serve para escalas editadas à mão.

## Pontos que precisam de validação jurídica
1. **Ausência conta como folga?** Hoje não: férias/afastamento reduzem o número de
   folgas exigidas na semana apenas quando não sobram dias. Revisar.
2. **42h com 8h/dia**: pela cautelar nas ADIs 8.041/8.042, passar de 8h/dia exige
   norma coletiva. O motor bloqueia contrato acima de `MAX_DAILY_HOURS`.
3. **Domingo**: regra de 1 a cada 3 semanas é do comércio (Lei 10.101/2000); outros
   setores e CCTs variam. Cadastrar por tenant/estabelecimento.
4. **Máx. de dias consecutivos (6)**: baseado na OJ 410 do TST; confirmar.
5. **Definição de semana** (seg–dom vs. dom–sáb) por estabelecimento.
6. Feriados ainda não são tratados.

## Pendências técnicas
- Worker Python que conecta banco e motor.
- Montagem do `input_snapshot` a partir das tabelas.
- Front-end PWA.
- Feriados (`holidays`) e exceções de calendário.

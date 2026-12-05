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


## Regras editáveis, dias de folga e feriados (05/12/2026)
- O RH cria novas versões de regra pela tela (valor + data de início + função opcional).
  Dono e administrador de RH aprovam. A versão mais recente já em vigor vale.
- Valores menos protetivos que o padrão legal só são aprovados com **fundamento**
  (ex.: cláusula da convenção coletiva). O sistema não bloqueia CCT/ACT legítima,
  mas obriga a documentar. A tela mostra "exceção por norma coletiva".
- Regras gerais aprovadas não são apagadas: troca-se por nova versão (histórico preservado).
- Dias de folga obrigatórios: "não pode folgar" e "folga fixa", por função ou por pessoa.
  A regra da pessoa vale mais que a da função. São restrições obrigatórias (hard).
- Feriados por unidade: fechada = ninguém escalado e o dia não conta como folga;
  aberta = escala normal, com aviso de quem trabalhou (compensação ou pagamento em dobro).
  Feriados nacionais de dez/2026 e 2027 importáveis; estaduais e municipais manuais.

## Turnos (05/12/2026)
- Turnos por unidade com entrada, saída e intervalo; turno que passa da meia-noite
  pertence ao dia em que começa (data operacional), com início/fim reais em timestamptz.
- Por pessoa: 1 turno permitido = fixo; vários = rodízio; nenhum = qualquer turno.
- Cobertura por turno (mínimo de pessoas da função em cada turno) além da do dia.
- Obrigatórias: 11h entre jornadas (CLT art. 66) e 24h + 11h em volta de uma folga
  isolada (Súmula 110 TST); jornada diária e semanal contam a hora noturna reduzida
  (22h–5h, 52min30s = 1h). Conservador: o intervalo não é descontado das horas noturnas.
- Preferências: menos trocas de turno entre dias seguidos; noites divididas de forma justa.
- A validar com jurídico: prorrogação do horário noturno após as 5h, trabalhador rural
  (horário noturno diferente), 12x36 e turnos ininterruptos de revezamento (6h).

## Flexibilidade do RH (05/12/2026)
- Sigla livre por turno (1–4 letras/números, única por unidade), ex.: M1 9h–18h, M2 10h–19h.
- Turno pode ser editado; escalas publicadas guardam os horários reais e não mudam.
- A jornada do contrato (horas por dia) é o teto da pessoa: turnos maiores nunca são
  usados para ela. Serve para jornada reduzida (mães, acordos) e estágio.
- Regras por pessoa (escopo funcionário) pela tela, mais o atalho de estágio:
  6h/dia e 30h/semana (Lei 11.788/2008, art. 10, II) — conferir o nível de ensino.
- Trabalho híbrido: turno marcado como remoto não conta na cobertura presencial do dia;
  por pessoa, mínimo (desejável) e máximo (obrigatório) de dias remotos por semana.

## Regimes, folgas e alertas (05/12/2026)
- Regime por função: 5x2 (5 dias), 6x1 (6 dias), 12x36 (alterna trabalho/folga, turno até 12h)
  e personalizado (dias por pessoa). Funções existentes ficaram como 5x2.
- 6x1 a partir de 16/12/2026: aviso, e a escala respeita as 2 folgas da EC 141. Manter 6x1
  exige norma coletiva com compensação (cadastrar exceção em Regras). Compensação mensal
  (2 folgas/semana na média do mês) ainda não é calculada.
- 12x36: exige fundamento (CLT art. 59-A); descanso semanal embutido, sem limite semanal
  de horas no motor; domingo continua valendo. A validar: feriados no 12x36 e média mensal.
- Folga em excesso (mais folgas que o regime) vira aviso EXCESS_REST com causa provável:
  máximo de pessoas por dia/turno, nenhum turno cabe na jornada ou outras regras.
- Folgas da pessoa num só lugar: fixa (obrigatória), não pode folgar (obrigatório) e
  preferida (desejo). Na grade: FF = fixa, FP = preferida atendida, F = comum.

## Domingos de folga (05/12/2026)
- Coluna "Dom." da escala mostra domingos de FOLGA (antes mostrava os trabalhados).
- Opção por unidade (padrão: iguais):
  - Iguais no período: mesma quantidade por função, diferença máxima de 1 (peso forte).
  - Compensar mês a mês: soma o histórico de domingos de folga das escalas publicadas
    nas 12 semanas anteriores (proporcional aos domingos em que a pessoa estava escalável).
  - Livre: só o mínimo legal e equilíbrio leve.
- Compara só quem estava disponível em todos os domingos do período (férias ficam de fora);
  12x36 segue a própria alternância. Aviso SUNDAY_UNEVEN quando não deu para igualar.

## Edição manual e exportação (05/12/2026)
- Editar escala: o RH troca dias de trabalho/folga e o turno; ao salvar vira uma NOVA
  versão (source = manual) baseada na anterior, que continua intacta. O worker aplica as
  alterações sobre o snapshot congelado da versão base e roda só o validador. Versão com
  erro não pode ser aprovada. Ausência, feriado e fora do contrato não são editáveis ali.
- Exportar: Excel (abas Escala colorida, Detalhado com entrada/saída no fuso da unidade,
  Ocorrências) e PDF paisagem (A4 até 31 dias, A3 acima) com legenda e rodapé.
  Bibliotecas locais (CSP só permite scripts do próprio site), carregadas sob demanda.

## Próximas regras (não feitas ainda)
- Grupos/equipes fixos e dinâmicos.
- Cobertura específica para feriados abertos (hoje vale a cobertura do dia da semana).

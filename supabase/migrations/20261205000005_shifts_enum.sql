-- Valor novo de enum precisa de migration própria (não pode ser usado na mesma transação).
alter type public.rule_type add value if not exists 'MIN_REST_BETWEEN_SHIFTS';

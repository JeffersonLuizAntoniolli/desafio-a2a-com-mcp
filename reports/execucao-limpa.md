# Execucao em checkout limpo

Clone HTTPS do fork publico, acrescido somente dos arquivos candidatos da entrega antes do push final, sem .env ou .venv originais. Novo ambiente virtual; pip install -r requirements.lock e pip install -e . -c requirements.lock, conforme README. Segredo novo gerado localmente.

Python 3.14.7. Todos os testes terminaram com codigo 0; inclui 36/36 verificacoes oficiais e reinicio real do MCP. dados/, exemplos/ e validador/ intactos.

```text
test_01_official_validator_and_trace (test_acceptance.Acceptance.test_01_official_validator_and_trace) ... ok
test_02_restart_mcp_between_a2a_rounds (test_acceptance.Acceptance.test_02_restart_mcp_between_a2a_rounds) ... ok
test_03_expired_state_and_wrong_secret (test_acceptance.Acceptance.test_03_expired_state_and_wrong_secret) ... ok
test_04_cancel_and_invalid_choice_do_not_reserve (test_acceptance.Acceptance.test_04_cancel_and_invalid_choice_do_not_reserve) ... ok
test_05_mirror_headers (test_acceptance.Acceptance.test_05_mirror_headers) ... ok
test_06_window_boundaries_offsets_and_overlap (test_acceptance.Acceptance.test_06_window_boundaries_offsets_and_overlap) ... ok
test_07_alternative_became_busy_is_revalidated (test_acceptance.Acceptance.test_07_alternative_became_busy_is_revalidated) ... ok
test_08_bad_a2a_inputs (test_acceptance.Acceptance.test_08_bad_a2a_inputs) ... ok
test_get_task_during_work_and_same_task_reentry (test_agent_state.Concurrency.test_get_task_during_work_and_same_task_reentry) ... ok

----------------------------------------------------------------------
Ran 9 tests in 75.917s

OK
```

# Desafio 05 — A Ponte

Preparação em 01/12/2026. Enunciado conferido na Full Cycle (projeto 70, fase 308) e no starter oficial.
Base: https://github.com/devfullcycle/desafio-a2a-com-mcp
Commit inicial: 263f17e202fd861d14aa7a5e6a539d13a62857c3.

## Estado atual

- Starter clonado localmente; Python 3.14.7 disponível.
- README original, dados, exemplos de contratos e estrutura do validador conferidos.
- Servidor MCP e agente A2A implementados em servidor-mcp/ e agente/, usando SDK oficial MCP 2.3.0.
- Validador oficial: 36/36 PASS. Testes adicionais cobrem retomada após restart, expiração, troca de chave, headers, cancelamento, janela, disponibilidade e GetTask durante I/O.
- Passos 1 a 7 concluídos: clone HTTPS novo do fork, instalação conforme README, 36/36 verificações oficiais e 9/9 testes adicionais passaram com a estrutura final.
- Fork público criado: https://github.com/JeffersonLuizAntoniolli/desafio-a2a-com-mcp. Passo 8: publicar este commit e registrar o link na Full Cycle.
- Manter dados/, exemplos/ e validador/ exatamente como recebidos.
- O README final documenta execução, ponte, decisões e saída real do validador; o original está acessível no commit inicial.
- Há 11 arquivos de exemplos no checkout, incluindo a recusa, apesar de o texto sugerir dez pares.

## Arquitetura exigida

Cliente A2A → agente (porta 7300) → HTTP MCP → servidor MCP (porta 7301).

O servidor MCP decide política, conflitos, alternativas e reservas; o agente só interpreta o formato fixo e traduz os protocolos. Dois processos separados, sem importação direta de funções do servidor pelo agente. Sem LLM, ORM ou banco. Reservas e Tasks podem ficar em memória. Não adicionar Docker, frontend, autenticação ou SSE: estão fora do escopo do enunciado.

O requestState é opaco para o agente. Deve conter no servidor os dados suficientes para retomar sem sessão, com integridade protegida e expiração de 5 a 30 minutos. Proposta inicial: 15 minutos e utilitário oficial do SDK; segredo aleatório de pelo menos 32 bytes em REQUEST_STATE_SECRET, estável entre reinícios e nunca versionado.

## Ordem de implementação e dependências

| Passo | Implementação | Validação antes de avançar |
|---|---|---|
| 1. Contratos e SDK | Ler os 11 exemplos integralmente. Selecionar SDK oficial MCP v2 compatível com revisão 2026-07-28 e fixar versões. Preferência inicial por Python por já estar instalado; confirmar suporte antes de fechar a stack. Criar ambiente isolado e configuração de segredo local. | Confirmar MRTR, form elicitation, validação de capabilities, proteção/expiração de estado e transporte stateless na versão instalada. Não reescrever MCP para contornar SDK incompatível. |
| 2. MCP mínimo | Streamable HTTP em /mcp:7301, listar_salas e resource politica://uso. Schemas, structuredContent e texto JSON, capabilities, metadados obrigatórios e logs stderr. | Descoberta, política, schemas, erros -32602/HTTP 400, URI desconhecida, header/corpo consistentes. |
| 3. Domínio pronto | consultar_disponibilidade e reserva livre. Ler JSON inicial; novas reservas em memória. Validar sala, janela 08–20h -03:00, duração até 2h e fim posterior ao início. | Mensagens exatas do enunciado, limites, sobreposição e consultas subsequentes. Datas passadas continuam permitidas. |
| 4. MRTR | Conflito devolve input_required, elicitation form, alternativas ordenadas e estado protegido. Retry reconstrói dados selados, aceita/recusa e revalida disponibilidade. | Capability ausente -32021/HTTP 400, adulteração/expiração -32602, argumentos adulterados sem efeito, nenhuma alternativa, decline/cancel sem erro. Reiniciar somente MCP e retomar com a mesma chave. |
| 5. Host MCP | Agente descobre tools/list, lê resource e chama tools via HTTP. _meta e headers em todas as chamadas. Preserva trace-id. | tools/list antes do primeiro tools/call, versão da política obtida do resource, traceparent presente nos logs. |
| 6. A2A e ponte | Card v1.0, /a2a com SendMessage/GetTask. Tasks SUBMITTED → WORKING → COMPLETED/FAILED ou INPUT_REQUIRED; continuação e recusa. | Mesma Task na retomada, novo ID JSON-RPC MCP, chave de inputResponses correta, estado opaco sem vazamento, escolha inválida mantém pausa, duas Tasks independentes e estados terminais definitivos. |
| 7. Aceite e documentação | Rodar validador original, testes adicionais e execução do zero; completar README. | 36/36 PASS e saída 0, evidências de restart e rastreamento, arquivos protegidos intactos, segredo fora do Git. |
| 8. Entrega | Fork público do starter, código completo em main, conferir remoto e enviar URL na Full Cycle. | Conferir link público e registro de Desafio Enviado. Aprovação é etapa posterior da plataforma. |

## Matriz do aceite

- Verificações 01–20: MCP, schemas, metadados, resource, erros e MRTR.
- Verificações 21–36: Agent Card, Tasks, artefato, pausa, retomada, recusa, isolamento, erro e determinismo.
- Reiniciar os dois processos antes de cada execução do validador: ele cria reservas que alteram a rodada seguinte.
- Ensaios adicionais: estado válido após restart do MCP mantendo REQUEST_STATE_SECRET; estado expirado; action cancel; headers divergentes; logs com descoberta, mesmo trace-id e IDs diferentes no retry; janela e duração também em consultar_disponibilidade.
- Conferir nenhuma exposição do requestState em card, status, histórico ou artifact, inclusive duas Tasks simultaneamente pausadas.
- Conferir que consultas GetTask continuam disponíveis durante a execução de outra requisição.
- Determinismo significa decisões e texto de alternativas iguais para entradas/estado iguais; não exige reutilizar IDs novos de Tasks ou reservas.

Comando oficial no Windows:

```powershell
python validador/validar.py --agente http://localhost:7300 --mcp http://localhost:7301
```

## README final — quatro seções obrigatórias

1. Como rodar: instalação com versões fixas, geração/exportação segura do segredo, dois terminais e validador a partir de clone limpo.
2. Onde a ponte acontece: arquivos/funções que convertem input_required para TASK_STATE_INPUT_REQUIRED e reenviam requestState.
3. Decisões técnicas: proteção/validade do estado, armazenamento de Tasks e limites relevantes do SDK, se comprovados.
4. Saída do validador: saída completa da última execução real, sem resultados inventados.

## Pontos que exigem cuidado

- MCP usa revisão 2026-07-28; A2A usa 1.0. Não usar exemplos de versões anteriores como contrato.
- Capability exigida: {"elicitation":{"form":{}}}; não basta declarar elicitation genérico.
- Alternativas: salas livres, capacidade maior ou igual à pedida, até três, ordenadas por capacidade e depois id.
- A linha da pausa é exatamente alternativas: <ids separados por vírgula e espaço>.
- O agente não abre requestState nem decide regras de sala.
- REQUEST_STATE_SECRET não é autenticação. Autenticação fica fora do escopo.
- O artifact reserva inclui politica com versão lida do resource, não um valor fixo no agente.

# A Ponte: um agente A2A com MCP por dentro

Implementação do quinto desafio do MBA Full Cycle. Agente determinístico A2A 1.0 → HTTP MCP 2026-07-28 → reservas de salas. [Enunciado original](https://github.com/devfullcycle/desafio-a2a-com-mcp/blob/263f17e202fd861d14aa7a5e6a539d13a62857c3/README.md).

## Como rodar

Pré-requisitos: Git e Python 3.11 ou superior. Execução validada em Windows com Python 3.14.7. Use dois terminais na raiz do clone. Portas 7300 e 7301 livres. Não requer chave de API, LLM, Docker ou banco.

No PowerShell:

```powershell
git clone https://github.com/JeffersonLuizAntoniolli/desafio-a2a-com-mcp.git
cd desafio-a2a-com-mcp
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.lock
.venv\Scripts\python.exe -m pip install -e . -c requirements.lock
.venv\Scripts\python.exe -c "from pathlib import Path; import secrets; p=Path('.env'); p.write_text('REQUEST_STATE_SECRET='+secrets.token_hex(32)+'\n', encoding='utf-8') if not p.exists() else None"
```

A geração não exibe a chave nem sobrescreve uma chave existente. O `.env` fica ignorado pelo Git. O servidor exige exatamente 32 bytes em hexadecimal; também aceita `REQUEST_STATE_SECRET` no ambiente, com prioridade sobre o arquivo. Mantenha a mesma chave quando reiniciar somente o MCP para testar uma retomada.

Para exportar explicitamente a chave no terminal do MCP, sem exibi-la (a leitura automática do `.env` também funciona):

```powershell
$env:REQUEST_STATE_SECRET = [System.IO.File]::ReadAllText("$PWD/.env").Trim().Split('=',2)[1]
```

Terminal 1 — servidor MCP:

```powershell
.venv\Scripts\python.exe -m servidor_mcp.server
```

Terminal 2 — agente A2A:

```powershell
.venv\Scripts\python.exe -m agente.server
```

Terminal 3 — card e validador original:

```powershell
curl.exe http://127.0.0.1:7300/.well-known/agent-card.json
.venv\Scripts\python.exe validador/validar.py --agente http://127.0.0.1:7300 --mcp http://127.0.0.1:7301
```

Os endpoints são `/a2a` e `/mcp`. `localhost` também funciona; `127.0.0.1` evita a demora de fallback IPv6 observada neste Windows. Encerre com Ctrl+C e reinicie **os dois processos antes de cada rodada** do validador, pois ele cria reservas.

Em Linux/macOS, use `python3 -m venv .venv` e substitua `.venv\Scripts\python.exe` por `.venv/bin/python`; use `curl` no lugar de `curl.exe`. Essa variante de sistema operacional não foi executada nesta entrega.

Com os servidores manuais encerrados, a suíte adicional cria e encerra os próprios processos:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

A suíte usa uma chave temporária, executa as 36 verificações oficiais e grava evidências sem segredos em [reports/validador.txt](reports/validador.txt) e [reports/trace.json](reports/trace.json). Inclui reinício real do MCP durante uma Task pausada, expiração, troca de chave, cancelamento, concorrência de leitura, disponibilidade e limites. A expiração usa TTL reduzido somente na factory do teste; o executável sempre usa 900 segundos.

Exemplo de mensagem JSON-RPC para `POST /a2a`:

```json
{"jsonrpc":"2.0","id":1,"method":"SendMessage","params":{"message":{"messageId":"msg-1","role":"ROLE_USER","parts":[{"text":"reservar sala=sala-garagem inicio=2026-11-03T14:00:00-03:00 fim=2026-11-03T15:00:00-03:00 responsavel=Marty"}]}}}
```

Copie `result.task.id` para `message.taskId` de um novo `SendMessage`, com novo `messageId`, texto `escolha=sala-fusca` ou `escolha=recusar` e novo id JSON-RPC. Consulte com `{"jsonrpc":"2.0","id":3,"method":"GetTask","params":{"id":"ID_DA_TASK"}}`. Os [exemplos originais](exemplos/wire/) contêm os envelopes completos.

## Onde a ponte acontece

- [servidor-mcp/server.py](servidor-mcp/server.py), `reservar_sala`: decide disponibilidade e alternativas; devolve `InputRequiredResult` com uma pergunta form e os argumentos/alternativas no estado protegido pelo SDK. Na retomada, usa o conteúdo autenticado, revalida disponibilidade e conclui ou pede nova escolha.
- [agente/server.py](agente/server.py), `Bridge.discover`: descobre ferramentas via `tools/list`, verifica a capacidade de reserva e lê `politica://uso` para obter a versão. Não importa funções do servidor nem reconstrói seus schemas.
- `Bridge.execute`: usa `Client.session.call_tool(..., allow_input_required=True)`. Guarda `requestState`, chave da pergunta e alternativas exclusivamente no objeto privado `Task`, devolvendo `TASK_STATE_INPUT_REQUIRED` e `alternativas: <ids>`.
- `Bridge.send_message`: valida a escolha dentro do enum e repete nome/argumentos originais, acrescentando `inputResponses` e o token opaco. O SDK atribui um novo id. Escolha inválida mantém a pausa; recusa usa `decline`; Tasks terminais não reabrem.
- `Task.snapshot` só serializa dados públicos. O token não entra em status, histórico ou artifacts. `safe_execute` evita expor exceções de protocolo que possam carregar o token.

Fluxo: `SUBMITTED → WORKING → COMPLETED/FAILED` ou `INPUT_REQUIRED → WORKING → COMPLETED/CANCELED/FAILED`. Um novo conflito entre as rodadas pode voltar a `INPUT_REQUIRED`. O artifact `reserva` inclui a versão lida do resource.

## Decisões técnicas

Python e SDK oficial MCP **2.3.0**, revisão **2026-07-28**, Uvicorn **0.55.0** e Starlette **1.10.0**. Dependências diretas fixadas em [pyproject.toml](pyproject.toml); conjunto transitivo fixado em [requirements.lock](requirements.lock), com `pywin32` condicionado ao Windows. A2A implementa o recorte JSON-RPC 1.0 exigido: card, `SendMessage` e `GetTask`. Não há SDK de provedor de LLM.

`MCPServer` fornece transporte Streamable HTTP stateless, schemas, structuredContent, erros e MRTR. `RequestStateSecurity` usa **AES-256-GCM**, TTL de **15 minutos**, audiência e vínculo com método, ferramenta e argumentos. O payload guarda os argumentos e alternativas suficientes para a retomada. Não há tabela de perguntas pendentes no MCP. Chave estável permite retomar após reinício; chave trocada, token alterado, expirado ou argumentos trocados são rejeitados com `-32602`.

O MCP é dono das regras: fuso fixo -03:00, janela 08–20h, duração máxima de 2h, conflito por interseção aberta nas bordas e alternativas por capacidade/id, limitadas a três. Datas passadas são válidas. `decline`/`cancel` concluem sem reserva e sem `isError`. Erros de domínio preservam as mensagens exigidas, com o prefixo do SDK.

Reservas são carregadas dos JSON e ficam em memória. Tasks ficam em um mapa no agente, com trava por Task para evitar duas continuações simultâneas. HTTP assíncrono mantém `GetTask` disponível durante I/O. Reiniciar o agente perde suas Tasks; reiniciar MCP perde reservas novas, mas preserva a validade dos tokens com a mesma chave. Não há autenticação, coordenação entre múltiplos workers, persistência durável ou execução de LLM, conforme o escopo.

Compatibilidade observada no SDK 2.3.0: um header `MCP-Protocol-Version` antigo seleciona o transporte legado antes da comparação com `_meta`. `RequestLog` aplica a exigência de metadados e rejeita a divergência de versão com `-32020`/HTTP 400 antes do SDK. Demais validações e despacho continuam no SDK. O teste adicional reproduz essa diferença; não foi necessário reimplementar MCP.

O cliente SDK inclui os metadados e headers espelhados. Cada chamada da Task recebe o mesmo `traceparent` válido; quando ausente, o agente cria um. O stderr MCP registra método, id, traceparent e indicação de retry, sem argumentos, tokens ou chave. [reports/trace.json](reports/trace.json) mostra a descoberta e leitura da política antes da reserva e um retry com id novo. IDs numéricos são do cliente SDK; a sonda direta do validador usa id textual.

[Plano e critérios](docs/PLANO.md). [Resultado dos testes adicionais](reports/testes.txt). [Execução em clone limpo](reports/execucao-limpa.md). `dados/`, `exemplos/` e `validador/` permanecem idênticos ao starter. O código do MCP fica em `servidor-mcp/` e o do agente em `agente/`, preenchendo a estrutura obrigatória. O mapeamento de pacote no pyproject permite importar a pasta com hífen como `servidor_mcp`.

## Saída do validador

Saída real da execução documentada, com ambos os processos recém-iniciados; código de saída 0. Cópia em [reports/validador.txt](reports/validador.txt).

```text
trace-id desta execucao: 19bf43e35282e916fcfa078a9f642d61
procure esse valor no stderr do servidor MCP para conferir a propagacao do traceparent.

PASS 01 tools/list traz as tres tools
PASS 02 toda tool tem inputSchema de objeto
PASS 03 listar_salas devolve structuredContent e o mesmo JSON em texto
PASS 04 _meta sem protocolVersion devolve -32602 e HTTP 400
PASS 05 _meta sem clientCapabilities devolve -32602 e HTTP 400
PASS 06 tool inexistente e recusada, por -32602 ou por isError
PASS 07 resources/read de politica://uso devolve a politica
PASS 08 resources/read de URI inexistente devolve -32602
PASS 09 sala inexistente devolve isError com a mensagem exata
PASS 10 fora da janela devolve isError com a mensagem exata
PASS 11 duracao acima de 2h devolve isError com a mensagem exata
PASS 12 intervalo invertido devolve isError com a mensagem exata
PASS 13 conflito devolve input_required com inputRequests e requestState
PASS 14 a elicitation e form mode e oferece as alternativas na ordem certa
PASS 15 conflito sem a capability elicitation devolve -32021 e HTTP 400
PASS 16 retry com inputResponses e requestState conclui a reserva
PASS 17 requestState adulterado e rejeitado com -32602
PASS 18 argumentos adulterados no retry nao tomam efeito
PASS 19 recusa conclui sem reservar e sem isError
PASS 20 conflito sem alternativa possivel devolve isError com a mensagem exata

PASS 21 agent card responde 200 no well-known com JSON
PASS 22 o card declara a interface JSON-RPC com url e versao 1.0
PASS 23 o card declara a skill reservar-sala
PASS 24 SendMessage com sala livre conclui a Task
PASS 25 o artifact chama reserva e traz a versao da politica
PASS 26 GetTask devolve id, contextId e estado corrente
PASS 27 SendMessage com sala ocupada pausa a Task
PASS 28 a Task pausada lista as alternativas na ordem certa
PASS 29 escolha fora do enum mantem a Task pausada
PASS 30 a continuacao conclui a Task na sala escolhida
PASS 31 SendMessage em Task terminal e recusado
PASS 32 a recusa termina a Task em CANCELED
PASS 33 duas Tasks pausadas ao mesmo tempo concluem cada uma com a sua reserva
PASS 34 nenhuma resposta A2A carrega o requestState
PASS 35 sala inexistente termina a Task em FAILED com a mensagem da tool
PASS 36 o agente e deterministico: o mesmo pedido produz a mesma pausa

resumo: 36 passaram, 0 falharam, de 36 verificacoes
```

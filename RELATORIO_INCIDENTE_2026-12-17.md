# Relatório de Incidente — Estado Zumbi na Evolution API (`suporte_glpi`)

> **Data do incidente:** 15/12/2026 22:40 (UTC-3) → 17/12/2026 ~09:30 (Manaus, UTC-4)  
> **Serviços envolvidos:** `automacao-worker` (`GLPI_notification`) e `evolution_api` (`evoapicloud/evolution-api:v2.3.7-chatwoot-header-fix`, instância `suporte_glpi`)  
> **Data do relatório:** 17/12/2026  

---

## 1. Resumo Executivo

Entre a manhã de **16/12/2026 (`08:01:49` Manaus)** e a manhã de **17/12/2026 (`09:26:26` Manaus)**, todas as tentativas de envio de notificações do `automacao-worker` via Evolution API falharam com erro `Connection Closed` (HTTP `400` ou HTTP `500`), apesar de o endpoint de monitoramento `GET /instance/connectionState/suporte_glpi` continuar respondendo **`state: "open"`**.

A investigação nos logs da `evolution_api`, do `postgres_evolution` e no código compilado da Evolution API (`v2.3.7`) confirmou que a causa raiz foi um **estado zumbi em memória**: uma lentidão de **213,988 segundos** em um checkpoint do `postgres_evolution` provocou falhas `PrismaClientKnownRequestError (P1001)` na Evolution API, descartando o evento `connection.update (close)` do Baileys antes que o estado da instância fosse atualizado. Com isso, o WebSocket do WhatsApp permaneceu fechado (`closed = true`), enquanto `connectionStatus.state` ficou congelado em `"open"`, impedindo tanto a reconexão automática quanto o recovery via `POST /instance/restart/suporte_glpi`.

O serviço foi restabelecido em **17/12/2026 ~09:30 (Manaus)** após o reinício manual do container `evolution_api`, e todas as notificações pendentes (`#11131`, `#11133` e `#11124`) foram entregues no ciclo de `09:31:29`–`09:31:32` (Manaus). Como melhoria preventiva, foi implementada a detecção reativa de estado zumbi em `Evolution_API/criar_instancia.py` com alerta `[CRITICAL]` explícito e cobertura de testes unitários em `tests/test_criar_instancia.py`.

---

## 2. Linha do Tempo

> **Nota sobre fusos horários:** os logs de `automacao-worker` (`monitor_logs.log`) usam `America/Manaus` (**UTC-4**); os logs do `evolution_api` exibem horário **UTC-3**; e os timestamps do `postgres_evolution` e campos ISO (`updatedAt`) estão em **UTC**.

| Data / Hora | Fuso | Origem | Evento observado |
| :--- | :--- | :--- | :--- |
| `15/12/2026 16:30:15` | UTC-4 (Manaus) | `monitor_logs.log` | Última entrega bem-sucedida antes do incidente (chamado `#11124` para Mychael). |
| `15/12/2026 22:19:58` – `22:32:45` | UTC-3 | `evolution_api` | Instância `suporte_glpi` operou normalmente e sincronizou mensagens enviadas por outro dispositivo (`fromMe: true`, `source: "web"`). |
| `16/12/2026 01:29:09` – `01:32:43` | UTC | `postgres_evolution` | Checkpoint de 16 buffers levou **`213.988 s`** (`01:29:09` → `01:32:43` UTC; `22:29` → `22:32` UTC-3). |
| `15/12/2026 22:32:43` | UTC-3 | `evolution_api` | Primeiro erro `PrismaClientKnownRequestError (P1001): Can't reach database server at postgres:5432` em `messages.upsert`. |
| `15/12/2026 22:32:48` | UTC-3 | `evolution_api` | `suporte_glpi` ainda conseguiu reconectar normalmente (`CONNECTED TO WHATSAPP`, `state: 'open'`, `updatedAt: 2026-12-16T01:32:48.204Z`). |
| `15/12/2026 22:40:33` | UTC-3 | `evolution_api` | Novo erro `P1001` dentro de `io.findSettings()` durante o `eventHandler()` descartou o processamento de eventos do Baileys no fechamento do socket; a instância entrou em **estado zumbi** (`ws.isOpen = false` com `state = 'open'`). |
| `16/12/2026 08:01:49` – `17/12/2026 09:26:26` | UTC-4 (Manaus) | `monitor_logs.log` | Todas as tentativas de envio falharam a cada 5 minutos: HTTP `400` (`["Error: Connection Closed"]`) para números em cache Redis (`#11126`, `#11131`, `#11124`) e HTTP `500` (`"Connection Closed"`) para números fora do cache (`#11133`), enquanto `/instance/connectionState/suporte_glpi` continuava retornando `open`. |
| `17/12/2026 10:06:55` e `10:07:37` | UTC-3 | `evolution_api` | Duas execuções de `Restarting instance: suporte_glpi` registradas pelo `InstanceController`, sem efeito no estado da conexão. |
| `17/12/2026 ~09:30` | UTC-4 (Manaus) | Operador | Reinício manual do container `evolution_api`. |
| `17/12/2026 09:31:29` – `09:31:32` | UTC-4 (Manaus) | `monitor_logs.log` | Ciclo seguinte do `automacao-worker` entregou normalmente todas as notificações pendentes (`#11131`, `#11133` e `#11124`). |

---

## 3. Análise Técnica da Causa Raiz

### 3.1 Por que a instância entrou em estado zumbi (`evolution_api` v2.3.7)

Na inspeção de `/evolution/dist/main.js` dentro do container `evolution_api`:

1. O método `eventHandler()` registra um listener em `this.client.ev.process(...)`. Antes de encaminhar qualquer evento — inclusive `connection.update` — ele executa `let o = await this.findSettings();` consultando o PostgreSQL.
2. Às `22:40:33` (UTC-3) de `15/12/2026`, o `findSettings()` falhou com `PrismaClientKnownRequestError (P1001)` (`Can't reach database server at postgres:5432`).
3. A exceção foi capturada pelo `try { ... } catch(t) { this.logger.error(t) }`, abortando o restante do bloco e **descartando o evento `connection.update` (`close`)**.
4. Como `this.connectionUpdate(...)` nunca foi chamado, `this.stateConnection.state` (`connectionStatus.state`) permaneceu congelado em **`"open"`** e a reconexão automática (`connectToWhatsapp`) não foi disparada, mesmo com o WebSocket interno do Baileys já fechado (`closed = true`).

### 3.2 Por que `POST /instance/restart/suporte_glpi` não recuperou a sessão

Nos logs da `evolution_api` constam duas chamadas `Restarting instance: suporte_glpi` (`10:06:55` e `10:07:37` UTC-3) que não produziram reconexão. A inspeção de `restartInstance()` em `/evolution/dist/main.js` e de `end()` em `/evolution/node_modules/baileys/lib/Socket/socket.js` explica o comportamento:

- Quando `t === "open"` (ou `"connecting"`), `restartInstance()` executa `e.client?.end(new Error("restart"))` e depois `await this.connectToWhatsapp({instanceName: s})`.
- No Baileys, `end()` começa com `if (closed) return;` — como o socket já estava fechado, `end()` não emite `connection.update` e não altera `state`.
- Em seguida, `connectToWhatsapp()` verifica `o == "open"` e apenas retorna `connectionState` (`{state: "open"}`) **sem abrir uma nova conexão**.

### 3.3 Por que ocorreram dois códigos HTTP (`400` e `500`) para a mesma falha

No Baileys (`sendRawMessage` em `socket.js`), quando `!ws.isOpen`, é lançada a exceção `Boom('Connection Closed', { statusCode: 428 })` (`Precondition Required`). Na Evolution API:
- **HTTP `400 Bad Request`** (`{"status":400,"error":"Bad Request","response":{"message":["Error: Connection Closed"]}}`): ocorre quando o destinatário já está no cache Redis (`Number ... found in cache`) e a falha acontece durante o envio em `getUSyncDevices` → `sendRawMessage`.
- **HTTP `500 Internal Server Error`** (`{"status":500,"error":"Internal Server Error","response":{"message":"Connection Closed"}}`): ocorre quando o destinatário não está no cache (`Checking ... numbers via Baileys`) e a falha acontece antes, em `onWhatsApp` → `sendRawMessage` (ex.: chamado `#11133` em `17/12 09:16:15`).

---

## 4. Avaliação sobre a Segunda Instância na VPS (Mesmo Número)

**Conclusão:** a conexão do mesmo número em outra instância da Evolution API na VPS **não foi a causa direta** deste incidente.

- **Evidências nos logs:** não há nenhuma ocorrência de desconexão por `401 (loggedOut)` ou `440 (conflict / replaced)` nos logs da `evolution_api` durante o período (o campo `disconnectionReasonCode: 401` exibido em `/instance/fetchInstances` refere-se a um evento histórico de `10/11/2026`). Além disso, entre `22:19` e `22:32` de `15/12/2026`, a instância local operou normalmente em paralelo e recebeu via sincronização multi-dispositivo mensagens enviadas pela outra sessão (`fromMe: true`, `source: "web"`).
- **Cuidados recomendados ao manter o mesmo número nas duas instâncias:**
  1. Parear cada instância com seu próprio **QR Code** (dispositivos vinculados independentes, respeitando o limite de 4 aparelhos simultâneos do WhatsApp); nunca copiar credenciais/sessão entre servidores.
  2. Ter ciência de que mensagens enviadas pela VPS são espelhadas para a instância local, podendo acionar integrações locais (como o Chatwoot/Postgres) e aumentar o volume de gravações no banco.

---

## 5. Solução Aplicada e Melhoria Preventiva

### 5.1 Recuperação em produção
- Reinício do container `evolution_api` (`docker restart evolution_api`), limpando o estado em memória congelado e restabelecendo o WebSocket do Baileys.

### 5.2 Melhoria preventiva implementada no `GLPI_notification`
- **`Evolution_API/criar_instancia.py`:**
  - Adicionada detecção reativa de estado zumbi sem alterar o fluxo normal de envio nem introduzir probes ativos periódicos:
    - `_resposta_indica_conexao_fechada(response)`: identifica respostas HTTP `428` ou corpo contendo `"connection closed"` (cobrindo os formatos `400` e `500` da Evolution API).
    - `diagnosticar_erro_conexao_fechada(response)`: consulta `GET /instance/connectionState/suporte_glpi` após a falha de envio. Se `state == "open"`, marca `_estado_zumbi_detectado = True`, contabiliza falhas consecutivas e emite **`[CRITICAL] [ESTADO ZUMBI DETECTADO]`** (respeitando `COOLDOWN_ALERTA_ZUMBI_SEGUNDOS = 600` e registrando `[WARNING] [ESTADO ZUMBI PERSISTENTE]` durante o cooldown) com orientação explícita para `docker restart evolution_api`.
    - Se `state` for `"connecting"` ou `"close"`, limpa o marcador zumbi e orienta conforme o fluxo normal (`garantir_conexao_evolution()` ou novo QR Code).
    - Em `garantir_conexao_evolution()`, quando `_estado_zumbi_detectado` é `True` e `state == "open"`, registra `[WARNING]` mas **libera o ciclo** (`True`) para que o sistema volte a entregar automaticamente assim que `evolution_api` for reiniciado.
    - Quando `enviar_mensagem_whatsapp()` volta a retornar sucesso (`2xx`), limpa o estado zumbi via `resetar_estado_zumbi()` e registra `[INFO] [RECUPERADO]`.
- **Por que não usar probe ativo periódico:** inspeção direta do código da Evolution API `v2.3.7` mostrou que `fetchPrivacySettings` lê cache em memória do Baileys (não garante teste de socket), `profilePicture`/`getStatus` engolem erros retornando `null`, e chamadas periódicas de `whatsappNumber` usam cache Redis ou geram consultas artificiais ao WhatsApp com risco anti-spam. A detecção reativa no erro real de envio evita falsos positivos e tráfego desnecessário.
- **Testes unitários (`tests/test_criar_instancia.py`):** adicionada cobertura para HTTP `400`/`500` com `Connection Closed`, cooldown de alerta crítico, recuperação pós-sucesso, comportamento em `connecting`/`close`, erros sem `Connection Closed` e interação com `garantir_conexao_evolution()`.

---

## 6. Runbook Operacional

Quando aparecer nos logs de `dados/monitor_logs.log` ou `docker logs automacao-worker`:

```text
[CRITICAL]-diagnosticar_erro_conexao_fechada: [ESTADO ZUMBI DETECTADO] Instância 'suporte_glpi' reporta state='open', mas o envio falhou com 'Connection Closed' ... Ação necessária: executar 'docker restart evolution_api'.
```

**Procedimento de recuperação:**
1. Reiniciar apenas o container da Evolution API:
   ```bash
   docker restart evolution_api
   ```
2. Acompanhar o próximo ciclo (até 5 minutos) em `dados/monitor_logs.log` e confirmar a mensagem `[RECUPERADO]` seguida de `Mensagem entregue.`.
3. Caso o estado mude para `state='close'` após o restart, gerar novo QR Code para a instância `suporte_glpi`.

---

## 7. Validação

- **Suíte de testes unitários (`tests/`):** executada dentro do container `automacao-worker` via `/app/.venv/bin/python -m unittest discover -s tests -v` — **28 de 28 testes aprovados** (`Ran 28 tests in 0.069s`, `OK`), cobrindo `test_criar_instancia.py`, `test_glpi_monitor.py`, `test_db_manager.py` e `test_contatos_manager.py`.
- **Rebuild exclusivo do `automacao-worker`:** executado `docker compose up -d --build` (preservando os layers em cache e recriando apenas `automacao-worker`; `evolution_api`, `postgres_evolution`, `redis_evolution` e demais containers permaneceram intactos).
- **Ajuste adicional no `dockerfile`:** `CMD` atualizado para `["/app/.venv/bin/python", "-u", "main.py"]`, evitando que `uv run` tente baixar `cpython-3.12.11` em runtime por divergência com `.python-version`.
- **Smoke check ao vivo:** `garantir_conexao_evolution()` e `em_estado_zumbi()` retornaram `OK: True ZUMBI: False`.
- **Logs pós-deploy (`automacao-worker` / `dados/monitor_logs.log`):** inicialização limpa às `17/12/2026 09:46:31` (`SISTEMA INICIADO!` e sessão GLPI renovada com sucesso), sem erros.

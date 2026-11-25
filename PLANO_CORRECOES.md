# Plano de Correções e Melhorias — `GLPI_notification`

Documento de continuidade (handoff) consolidando o diagnóstico concluído, o que já foi corrigido em produção e o backlog priorizado de correções e melhorias para as próximas sessões.

> **Data de referência:** 25/11/2026  
> **Diretório do projeto:** `/home/luan/GLPI_notification`  
> **Container da aplicação:** `automacao-worker` (serviço `automacao-python` em `docker-compose.yaml`)  
> **Escopo obrigatório:** todas as alterações de código e rebuilds devem permanecer **restritos a `/home/luan/GLPI_notification` e ao container `automacao-worker`**. Não modificar outros projetos ou containers (`evolution_api`, `postgres_evolution`, `redis_evolution`, `chatwoot-*`, `gcu-internet-*`) sem autorização explícita.

---

## 1. Contexto e o que já foi resolvido

### 1.1 Diagnóstico da parada de envios (19/11/2026 → 24/11/2026)
- **Causa raiz confirmada na EvolutionAPI** (`evoapicloud/evolution-api:v2.3.7-chatwoot-header-fix`, instância `suporte_glpi`):
  - Última entrega bem-sucedida antes da falha: `19/11/2026 10:35:15` (Manaus, UTC-4) / `11:35:15` (São Paulo, UTC-3).
  - Às `11:54:17`–`11:54:27` (UTC-3), durante uma reconexão, a busca dinâmica da versão do WhatsApp Web expirou (10s) e o Baileys fez fallback para a constante antiga `2.3000.1027934701`. A instância entrou em `state: "connecting"` e ficou travada nesse estado zumbi sem nunca reconectar (enquanto `GET /instance/fetchInstances` continuava mostrando `"connectionStatus": "open"` do banco PostgreSQL).
  - Todas as tentativas de envio passaram a falhar com `Error: Connection Closed (statusCode: 428, Precondition Required)` — retornando HTTP `500` (números fora do cache Redis, via `onWhatsApp`) ou HTTP `400` (números em cache, via `getUSyncDevices`/`sendRawMessage`).
  - **Confirmação independente:** o `ChatwootService` dentro da EvolutionAPI também falhou com o mesmo erro `428 Connection Closed` em `23/11/2026`, descartando culpa da aplicação Python na parada de envios.
- **Recuperação aplicada (sem reiniciar containers externos):**
  - Executado `POST /instance/restart/suporte_glpi` em `24/11/2026 16:49:31 UTC`.
  - `GET /instance/connectionState/suporte_glpi` retornou `state: "open"` (Baileys `2.3000.1043857760`, sem precisar de novo QR Code), `POST /chat/whatsappNumbers/suporte_glpi` voltou a responder `200 OK` e o ciclo seguinte do `automacao-worker` (`12:53` Manaus) entregou normalmente as notificações pendentes.

### 1.2 Mitigação já implementada e em produção no `automacao-worker`
- **`Evolution_API/criar_instancia.py` (L17–L144):**
  - `_config_evolution_valida()` (L20–L25): valida presença de `EVOLUTION_API_URL` e `EVOLUTION_API_KEY`.
  - `obter_estado_instancia(timeout=10)` (L27–L45): consulta o estado real em memória via `GET /instance/connectionState/suporte_glpi`.
  - `reiniciar_instancia_evolution(timeout=15)` (L47–L66): dispara `POST /instance/restart/suporte_glpi` validando resposta 2xx e ausência de `"error": true`.
  - `garantir_conexao_evolution(...)` (L68–L144):
    - `state == "open"` → libera o ciclo (`True`).
    - `state == "connecting"` → aguarda `5s` e reconsulta (para não interromper reconexões normais de ~3s); persistindo em `"connecting"` e fora do cooldown (`COOLDOWN_RESTART_SEGUNDOS = 600`), dispara `POST /instance/restart/suporte_glpi` e valida até 3 vezes (`3s` cada) se retornou para `"open"`.
    - `state == "close"` ou falha de comunicação → registra `[CRITICAL]`/`[ERROR]` e retorna `False` sem chamar `/instance/restart`.
- **`main.py` (L4 e L32–L34):**
  - `executar_monitoramento()` agora chama `garantir_conexao_evolution()` logo após `check_api()`, abortando a varredura caso a instância não esteja `"open"`.
- **Validação concluída:** container `automacao-worker` reconstruído via `docker compose up -d --build`, 6 cenários unitários com `unittest.mock` aprovados dentro do container e checagem ao vivo somente leitura retornando `STATE: open OK: True`.

### 1.3 Decisões técnicas registradas sobre a EvolutionAPI (apenas referência)
- **Atualização de imagem:**
  - `evoapicloud/evolution-api:v2.3.8` (`latest`, publicada em `23/11/2026`) inclui patch via `patch-package` no Baileys `7.0.0-rc.9` corrigindo ack de stanzas `<status>` (evita quedas `stream errored out` a cada ~50 min), sem exigir licença nem novo QR Code. **Ressalva crítica:** a imagem atual é uma build local customizada (`v2.3.7-chatwoot-header-fix`); antes de migrar para `v2.3.8`, é necessário confirmar se o ajuste de header para o Chatwoot v4.1.0 já está na `v2.3.8` ou reaplicá-lo.
  - `2.4.0-rc1` / `2.4.0-rc2`: **não recomendadas para produção** (pre-releases da branch `develop` + *breaking change* exigindo ativação de licença com `HTTP 503 LICENSE_REQUIRED` e migração `RuntimeConfig`).
- **Automação de `CONFIG_SESSION_PHONE_VERSION` / `CONFIG_SESSION_VERSION`:**
  - Não existe cron/systemd timer no host para isso, e **não faz sentido criar**: inspeção de `/evolution/dist/main.js` comprovou que a `v2.3.7` **não lê** `CONFIG_SESSION_PHONE_VERSION` (lê apenas `CONFIG_SESSION_PHONE_CLIENT` e `CONFIG_SESSION_PHONE_NAME`), buscando dinamicamente em `https://web.whatsapp.com/sw.js` a cada reconexão. A mitigação eficaz dentro do nosso escopo é o watchdog já implementado no `automacao-worker`.

---

## 2. Correções Mapeadas Pendentes (`GLPI_notification`)

### P1 — [CRÍTICA] Loop infinito de `UnboundLocalError: texto_msg` e acúmulo de chamados antigos em `notificacoes_requerentes`
- **Sintoma / Impacto nos logs:** **13.600 ocorrências** de `cannot access local variable 'texto_msg' where it is not associated with a value`; **75 chamados** acumulados em `notificacoes_requerentes` no `dados/automacao_glpi.db` (vários desde maio/2026) sendo reconsultados na API do GLPI a cada 5 minutos e enchendo múltiplos arquivos de log de 5 MB.
- **Onde está:**
  - `glpi_monitor.py` → `mensagem_para_requerente()` (L263–L306, especificamente L273–L295)
  - `glpi_monitor.py` → `verificar_status_chamado()` (L308–L362, especificamente L321–L324, L332–L334, L345–L360)
- **Causa técnica:**
  1. `verificar_status_chamado()` inclui `status == 6` (Fechado) na condição `if (status in [2,4,5,6]) and (status_no_banco!=status):` (L345) e chama `mensagem_para_requerente()`.
  2. `mensagem_para_requerente()` define `texto_msg` apenas para `status == 2`, `4` e `5` (L273–L294) — não há `elif status == 6` nem `else`, disparando `UnboundLocalError` na L295.
  3. A exclusão em `notificacoes_requerentes` só ocorre quando `status == 5` (L358–L360). Chamados com `status == 6` (Fechado), `is_deleted == 1` (L332–L334) ou `404` (L321–L324) são removidos apenas de `chamados_notificados`, nunca de `notificacoes_requerentes`.
- **Proposta de correção:**
  1. Definir a regra de negócio para `status == 6` (Fechado):
     - Opção recomendada: não enviar mensagem para `status == 6` (ou enviar mensagem específica se desejado) e **remover imediatamente** o chamado de `notificacoes_requerentes` quando `is_deleted == 1`, `status == 6` ou `404` (além de `status == 5` após notificação/contato vazio).
  2. Em `mensagem_para_requerente()`, adicionar um `else:` defensivo que retorne `"STATUS IGNORADO"` (sem tentar enviar mensagem com `texto_msg` indefinida).
  3. **Limpeza segura do SQLite (`dados/automacao_glpi.db`):** fazer backup prévio do arquivo (`cp automacao_glpi.db automacao_glpi.db.bak`) antes de subir a correção; após subir o código corrigido, o próprio ciclo de `verificar_status_chamado()` limpará automaticamente os chamados fechados/excluídos/404 da tabela `notificacoes_requerentes` sem precisar deletar manualmente no escuro.
- **Critério de verificação:**
  - Testes unitários cobrindo `status == 6`, `is_deleted == 1`, `404` e status desconhecido em `mensagem_para_requerente()` e `verificar_status_chamado()`.
  - Após um ciclo real no `automacao-worker`, zero ocorrências novas de `texto_msg` em `dados/monitor_logs.log` e redução drástica na contagem de linhas em `notificacoes_requerentes` (ficando apenas chamados realmente ativos).

---

### P2 — [ALTA] `UnboundLocalError: status` / `id_requerente` e falta de renovação de sessão em `401` dentro de `verificar_status_chamado()`
- **Sintoma / Impacto nos logs:** **92 ocorrências `[CRITICAL]`** de `cannot access local variable 'status' where it is not associated with a value`, **77 ocorrências `[CRITICAL]`** de `ERRO DESCONHECIDO 401: <Response [401]>` e **1 ocorrência `[CRITICAL]`** de `cannot access local variable 'id_requerente'`. Quando acontece, a exceção interrompe o loop de `verificar_status_chamado()` para todos os chamados restantes do ciclo.
- **Onde está:** `glpi_monitor.py` → `verificar_status_chamado()` (L308–L362).
- **Causa técnica:**
  1. `status` e `status_no_banco` só são atribuídas dentro do ramo `elif response.status_code == 200:` (L326–L329). Quando há erro de rede/DNS/timeout (`except` em L342) ou resposta `401`/não-200 (`else` em L340), a função **não retorna** e segue para a L345 lendo `status` indefinida.
  2. Na L347–L348, `id_requerente = None` é declarado **depois** de `requests.get(url_ticket_requerente)`; se essa requisição lançar exceção, a L357 lê `id_requerente` indefinida.
  3. Se a sessão do GLPI expirar durante o loop (`401`), `verificar_status_chamado()` não renova o token via `iniciar_sessao_glpi()`.
- **Proposta de correção:**
  1. Inicializar `status = None`, `status_no_banco = None` e `id_requerente = None` no início da função/escopo e dar `return None` em caso de exceção ou status HTTP inesperado.
  2. Ao receber `response.status_code in (401, 403)` em `verificar_status_chamado()`, chamar `iniciar_sessao_glpi()`, atualizar o header `Session-Token` com `obter_token_cache()` e refazer a consulta uma única vez.
- **Critério de verificação:**
  - Testes unitários simulando `ConnectionError`/`Timeout`, resposta `401` (validando renovação + 1 retry), resposta `500` e erro na busca de `Ticket_User`: nenhum `UnboundLocalError` levantado e o loop continua para os próximos chamados.

---

### P3 — [ALTA] Técnico com telefone vazio `""` gera `ValueError` em `formatar_numero()`
- **Sintoma / Impacto nos logs:** **145 ocorrências `[ERROR]`** de `Número "" resultou em formato inválido: "55"` / `Telefone fora do padrão: 55`.
- **Onde está:**
  - `glpi_monitor.py` → `mensagem_para_tecnico()` (L251–L252)
  - `Manager_db/contatos_manager.py` → `formatar_numero()` (L37–L54)
- **Causa técnica:** O GLPI retorna `""` (string vazia) ou espaços em `mobile` quando o técnico não tem celular cadastrado. A validação `if not telefone is None:` (L251) deixa `""` passar; `formatar_numero("")` prefixa `'55'` e falha na checagem de tamanho (`len("55") not in (12, 13)`).
- **Proposta de correção:**
  1. Em `glpi_monitor.py` (L251), validar `if telefone and str(telefone).strip():` e, caso vazio/ausente, registrar um `logging.warning` claro (sem estourar exceção).
  2. Em `contatos_manager.py` (`formatar_numero`), falhar cedo quando `numero` (após remover não-dígitos) estiver vazio, evitando adicionar `'55'` em string vazia e produzindo mensagem de erro mais clara.
- **Critério de verificação:**
  - Testes unitários com `telefone=None`, `""`, `"   "`, `"92999999999"` e `"(92) 99999-9999"`.

---

### P4 — [MÉDIA] Observabilidade do erro da EvolutionAPI e ausência de `timeout` nas requisições HTTP
- **Sintoma / Impacto:** Quando a EvolutionAPI retornou `500`/`400`, o log exibiu apenas `500 Server Error for url: ...`, ocultando o corpo JSON (`428 Connection Closed`). Além disso, chamadas `requests.get`/`requests.post` sem `timeout` podem travar indefinidamente o processo Python (já houve `Read timed out` / `ConnectionResetError` no GLPI).
- **Onde está:**
  - `Evolution_API/criar_instancia.py` → `enviar_mensagem_whatsapp()` (L270–L276), `obter_qr_code()` (L158), `criar_e_conectar_instancia()` (L240)
  - `glpi_monitor.py` → `check_api()` (L56), `iniciar_sessao_glpi()` (L85), `buscar_chamados_recentes()` (L133), `buscar_usuario()` (L197), `verificar_status_chamado()` (L319, L347)
- **Proposta de correção:**
  1. Definir constante `HTTP_TIMEOUT = 15` (ou parâmetro padrão) e aplicar `timeout=` em todas as chamadas `requests.get`/`requests.post`.
  2. Em `enviar_mensagem_whatsapp()`, quando houver `HTTPError` (ou `response` presente na exceção), logar também `e.response.status_code` e `e.response.text[:300]`.
- **Critério de verificação:**
  - Teste unitário simulando `HTTPError` com corpo JSON `428 Connection Closed` confirmando que o log inclui status + corpo e que todas as chamadas passam `timeout`.

---

### P5 — [MÉDIA] Inconsistências de configuração e janela de agendamento
- **Itens mapeados:**
  1. **Nomes das variáveis de token do GLPI:** `.env` (L2–L3) define `APP_TOKEN` e `USER_TOKEN`, enquanto `glpi_monitor.py` (L18–L19) lê `os.getenv("GLPI_APP_TOKEN")` e `os.getenv("GLPI_USER_TOKEN")` (ambas ficam `None`). Além disso, `verificar_status_chamado()` (L313–L316) nem inclui `App-Token` nos headers.
     - *Correção:* alinhar a leitura com fallback (`os.getenv("GLPI_APP_TOKEN") or os.getenv("APP_TOKEN")`, idem para `USER_TOKEN`) e incluir `App-Token` quando presente em `verificar_status_chamado()`.
  2. **URL da EvolutionAPI por IP fixo do host:** `.env` (L7–L8) usa `http://172.22.3.126:8080`, apesar de `automacao-worker` e `evolution_api` compartilharem a rede Docker `evolutionapi_default` (já validado que `http://evolution_api:8080` responde `200 OK` de dentro do container).
     - *Correção:* confirmar com o usuário e migrar `EVOLUTION_API_URL` no `.env` para `http://evolution_api:8080` para não quebrar caso o IP da máquina host mude.
  3. **Regra de dias úteis incluindo sábado:** `main.py` (L67–L68) tem o comentário `# Se for fim de semana (valores menores que 5)` mas a expressão usa `datetime.now().weekday() <= 5`, que **inclui sábado** (`0=seg ... 4=sex, 5=sáb, 6=dom`).
     - *Correção:* confirmar com o usuário se sábado deve ser monitorado; se for apenas segunda a sexta, alterar para `weekday() < 5`.
- **Critério de verificação:**
  - Validar carregamento das variáveis dentro do container (`docker exec automacao-worker uv run python -c ...`) sem expor valores em log, e confirmar conectividade com `http://evolution_api:8080`.

---

### P6 — [BAIXA] Bugs defensivos menores e otimização de build Docker
- **Itens mapeados na revisão estática do código:**
  1. `glpi_monitor.py` → `processar_chamados_brutos()` (L166): `chamado.get('83').split('> ')[-1]` quebra com `AttributeError` se o chamado vier sem localização (`None`). Usar `(chamado.get('83') or 'Não informado').split('> ')[-1]`.
  2. `glpi_monitor.py` → `buscar_usuario()` (L216): `dados_usuario.get('firstname') + ' ' + dados_usuario.get('realname')` quebra com `TypeError` se um dos campos for `None` (já houve `ERRO ao buscar nome` nos logs). Usar `f"{dados_usuario.get('firstname') or ''} {dados_usuario.get('realname') or ''}".strip() or dados_usuario.get('name')`.
  3. `main.py` → `executar_monitoramento()` (L46–L48): se `processar_chamados_brutos(chamados)` lançar exceção, `chamados_limpos` fica indefinida na L48. Inicializar `chamados_limpos = []` antes do `try`.
  4. `Manager_db/db_manager.py` → `deletar_chamado()` (L99–L104): adicionar `else: raise ValueError(...)` caso `nome_do_banco` seja inválido.
  5. `.dockerignore` (L1–L22): não ignora a pasta `dados/`, fazendo o `docker compose up -d --build` enviar ~29 MB de logs/SQLite no build context (que de qualquer forma são sobrepostos pelo bind mount `./dados:/app/dados`). Adicionar `dados/` ao `.dockerignore`.
- **Critério de verificação:**
  - Testes unitários com `setor=None`, `firstname=None`/`realname=None` e exceção em `processar_chamados_brutos()`; verificar redução do tamanho do build context no `docker compose build`.

---

## 3. Possíveis Melhorias Futuras (Evolução e Robustez)

Separadas das correções de bugs acima para priorizar depois que a base estiver limpa:

1. **Suíte automatizada de testes (`tests/`):**
   - Criar testes unitários persistentes (`unittest` ou `pytest` em grupo `dev`) cobrindo `glpi_monitor.py`, `criar_instancia.py`, `db_manager.py` e `contatos_manager.py` com mocks para GLPI, EvolutionAPI e SQLite em memória (`:memory:`).
2. **Alerta administrativo quando a EvolutionAPI entrar em `close` ou falhar após restart:**
   - Hoje `garantir_conexao_evolution()` registra `[CRITICAL]` nos logs quando o estado é `"close"` (ex.: logout `401` exigindo QR Code) ou quando o restart não recupera para `"open"`. Pode-se adicionar notificação por canal alternativo (ex.: e-mail SMTP, webhook interno ou registro dedicado) para que a equipe saiba imediatamente que precisa ler o QR Code.
3. **Revisão da lógica de persistência em `notificacoes_requerentes`:**
   - Em `main.py` (L50), o chamado já é gravado/atualizado em `notificacoes_requerentes` **antes** de `chamado_notificado()` tentar enviar a mensagem ao requerente (`glpi_monitor.py` L373–L375). Isso faz `verificar_notificacao(id_chamado)` retornar não-`None` na mesma rodada, podendo suprimir a notificação inicial de atribuição ao requerente ou registrar status como notificado mesmo quando o envio falha. Vale revisar e separar claramente "chamado rastreado" vs "último status efetivamente notificado".
4. **Persistência do arquivo de sessão GLPI em `/app/dados`:**
   - Hoje `ARQUIVO_SESSAO = 'glpi_session.txt'` (`glpi_monitor.py` L22) fica na raiz `/app` (efêmero a cada recriação do container). Movê-lo para `dados/glpi_session.txt` evita renovar sessão a cada rebuild.
5. **Limpeza de `pyproject.toml` e alinhamento com `dockerfile`:**
   - `pyproject.toml` declara `requires-python = ">=3.12"`, enquanto `dockerfile` parte de `ghcr.io/astral-sh/uv:python3.11-bookworm-slim` (forçando o `uv` a baixar Python 3.12 no build). Também inclui `auto-py-to-exe` (usado apenas para empacotamento Windows) e o pacote `dotenv` duplicado junto com `python-dotenv`.
6. **Observabilidade e nível de log configurável:**
   - Permitir `LOG_LEVEL` via `.env` (padrão `INFO`) e emitir um resumo curto ao fim de ciclos com atividade (chamados analisados, entregas, falhas), mantendo ciclos ociosos silenciosos.

---

## 4. Checklist para Retomar na Próxima Sessão

### Ordem sugerida de execução
1. **Conferir estado atual antes de editar:**
   - Verificar `git status` / `git diff` (lembrar que `docker-compose.yaml` tem uma mudança pré-existente de espaço em branco na L12 e que as mudanças da sessão atual em `Evolution_API/criar_instancia.py` e `main.py` ainda não foram commitadas).
   - Confirmar se `automacao-worker` segue entregando normalmente e se a instância `suporte_glpi` está `"open"`.
2. **Alinhar rapidamente 3 decisões de regra de negócio com o usuário:**
   - `status == 6` (Fechado): apenas limpar de `notificacoes_requerentes` sem notificar, ou enviar mensagem de fechamento?
   - Janela de monitoramento em `main.py`: manter segunda–sexta (`< 5`) ou incluir sábado (`<= 5`)?
   - `.env`: trocar `EVOLUTION_API_URL` para `http://evolution_api:8080`?
3. **Bloco 1 (Estabilidade e limpeza de logs):** aplicar **P1 + P2 + P3** (com backup prévio de `dados/automacao_glpi.db`).
4. **Bloco 2 (Observabilidade, config e higiene):** aplicar **P4 + P5 + P6**.
5. **Build e validação (somente `automacao-worker`):**
   ```bash
   cd /home/luan/GLPI_notification
   docker compose up -d --build
   docker ps --format "table {{.Names}}\t{{.Status}}"
   tail -n 50 /home/luan/GLPI_notification/dados/monitor_logs.log
   ```
   - Confirmar que apenas `automacao-worker` foi recriado e que `evolution_api`, `postgres_evolution`, `redis_evolution` e demais containers permaneceram intocados.
   - Rodar os testes unitários dentro de `automacao-worker` (`docker exec automacao-worker uv run python ...`) e confirmar zero erros novos nos ciclos subsequentes.
6. **Commit organizado:** após validação em produção, revisar `git diff` e commitar as correções no repositório.

---

## 5. Status de execução (25/11/2026)

- **Escopo executado:** correções **P1–P6** aplicadas em `glpi_monitor.py`, `main.py`, `Evolution_API/criar_instancia.py`, `Manager_db/contatos_manager.py`, `Manager_db/db_manager.py` e `.dockerignore`, além da suíte de testes unitários persistentes em `tests/`. (Os itens da Seção 3 permanecem para iterações futuras.)
- **Decisões de negócio aplicadas:**
  - `status == 6` (Fechado): removido de `chamados_notificados` e `notificacoes_requerentes` sem envio de mensagem ao requerente.
  - Janela de monitoramento em `main.py`: alterada para segunda a sexta (`weekday() < 5`), das `07:50` às `16:50`.
  - `.env` (`EVOLUTION_API_URL`): mantido o IP atual conforme solicitação do usuário.
- **Backup prévio do SQLite:** `dados/automacao_glpi.db.bak-20261125`.
- **Validação após rebuild exclusivo do `automacao-worker`:**
  - `uv run python -m unittest discover -s tests -v`: **20 testes aprovados** (`OK`).
  - `APP_TOKEN` carregado com fallback (`APP_TOKEN set: True`) e `initSession` validado (`200 OK`).
  - Build context reduzido para `87.00kB` com `dados/` no `.dockerignore`.
  - Contagens antes/depois no ciclo real (`13:51:46` e `13:56:57` Manaus):
    - `notificacoes_requerentes`: **79 → 26** linhas (53 chamados antigos/fechados/404 limpos automaticamente).
    - `chamados_notificados`: **15** linhas.
    - Novas ocorrências de `texto_msg`, `UnboundLocalError` ou `[CRITICAL]` após o deploy: **0** (contagem histórica em `dados/monitor_logs.log` congelada em `2178` antes do restart).
  - Demais containers (`evolution_api`, `postgres_evolution`, `redis_evolution`, `chatwoot-*`, `gcu-internet-*`) permaneceram intocados.

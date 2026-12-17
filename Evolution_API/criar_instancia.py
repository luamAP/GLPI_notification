import os
import requests
import time
import socket
import socketserver
import http.server as server
from dotenv import load_dotenv
import logging

from Manager_db.contatos_manager import formatar_numero

load_dotenv()

EVOLUTION_API_URL = os.getenv("EVOLUTION_API_URL") # API local no Docker
EVOLUTION_API_KEY = os.getenv("EVOLUTION_API_KEY")
NOME_INSTANCIA = "suporte_glpi" # Nome interno da sessão
COOLDOWN_RESTART_SEGUNDOS = 600
COOLDOWN_ALERTA_ZUMBI_SEGUNDOS = 600
HTTP_TIMEOUT = 15
_ultimo_restart_evolution = None
_estado_zumbi_detectado = False
_ultimo_alerta_zumbi = None
_falhas_zumbi_consecutivas = 0

def em_estado_zumbi():
    """Indica se a instância foi marcada em estado zumbi após erro de envio."""
    return _estado_zumbi_detectado

def resetar_estado_zumbi():
    """Limpa os marcadores internos de estado zumbi da instância."""
    global _estado_zumbi_detectado, _ultimo_alerta_zumbi, _falhas_zumbi_consecutivas
    _estado_zumbi_detectado = False
    _ultimo_alerta_zumbi = None
    _falhas_zumbi_consecutivas = 0

def _resposta_indica_conexao_fechada(response):
    """Identifica se a resposta HTTP da Evolution API indica WebSocket fechado no Baileys."""
    if response is None:
        return False
    if getattr(response, "status_code", None) == 428:
        return True
    texto = getattr(response, "text", "") or ""
    return "connection closed" in str(texto).lower()

def diagnosticar_erro_conexao_fechada(response, cooldown_segundos=COOLDOWN_ALERTA_ZUMBI_SEGUNDOS):
    """Diferencia estado zumbi ('open' com socket fechado) de desconexões reais após erro de envio."""
    global _estado_zumbi_detectado, _ultimo_alerta_zumbi, _falhas_zumbi_consecutivas

    estado = obter_estado_instancia()
    status_http = getattr(response, "status_code", "desconhecido")

    if estado == "open":
        _estado_zumbi_detectado = True
        _falhas_zumbi_consecutivas += 1
        agora = time.monotonic()
        if _ultimo_alerta_zumbi is None or (agora - _ultimo_alerta_zumbi) >= cooldown_segundos:
            _ultimo_alerta_zumbi = agora
            logging.critical(
                f"[ESTADO ZUMBI DETECTADO] Instância '{NOME_INSTANCIA}' reporta state='open', "
                f"mas o envio falhou com 'Connection Closed' (HTTP {status_http}, "
                f"falhas consecutivas={_falhas_zumbi_consecutivas}). O WebSocket interno do Baileys "
                "está fechado e /instance/restart não recupera esse estado na Evolution API v2.3.7. "
                "Ação necessária: executar 'docker restart evolution_api'."
            )
        else:
            logging.warning(
                f"[ESTADO ZUMBI PERSISTENTE] Instância '{NOME_INSTANCIA}' segue falhando com "
                f"'Connection Closed' (HTTP {status_http}, falhas consecutivas={_falhas_zumbi_consecutivas})."
            )
        return "zumbi"

    if estado == "connecting":
        resetar_estado_zumbi()
        logging.warning(
            f"Instância '{NOME_INSTANCIA}' entrou em estado 'connecting' durante o envio; "
            "a recuperação automática será tratada por garantir_conexao_evolution() no próximo ciclo."
        )
        return "connecting"

    if estado == "close":
        resetar_estado_zumbi()
        logging.critical(
            f"Instância '{NOME_INSTANCIA}' está desconectada (state='close') após erro 'Connection Closed'; "
            "pode ser necessário novo QR Code."
        )
        return "close"

    logging.error(
        f"Não foi possível confirmar connectionState da instância '{NOME_INSTANCIA}' após erro "
        f"'Connection Closed' (state={estado!r})."
    )
    return "desconhecido"

def _config_evolution_valida():
    """Valida se URL e chave da Evolution API estão configuradas."""
    if not EVOLUTION_API_URL or not EVOLUTION_API_KEY:
        logging.error("EVOLUTION_API_URL ou EVOLUTION_API_KEY não configuradas.")
        return False
    return True

def obter_estado_instancia(timeout=10):
    """Consulta o estado em memória da instância na Evolution API."""
    if not _config_evolution_valida():
        return None

    url = f"{EVOLUTION_API_URL.rstrip('/')}/instance/connectionState/{NOME_INSTANCIA}"
    headers = {"apikey": EVOLUTION_API_KEY}

    try:
        response = requests.get(url, headers=headers, timeout=timeout)
        response.raise_for_status()
        dados = response.json()
        if not isinstance(dados, dict):
            return None
        instancia = dados.get("instance")
        return instancia.get("state") if isinstance(instancia, dict) else None
    except (requests.exceptions.RequestException, ValueError) as e:
        logging.error(f"Erro ao consultar connectionState da Evolution API: {e}")
        return None

def reiniciar_instancia_evolution(timeout=15):
    """Dispara o restart da instância na Evolution API sem reiniciar o container."""
    if not _config_evolution_valida():
        return False

    url = f"{EVOLUTION_API_URL.rstrip('/')}/instance/restart/{NOME_INSTANCIA}"
    headers = {"apikey": EVOLUTION_API_KEY}

    try:
        response = requests.post(url, headers=headers, timeout=timeout)
        response.raise_for_status()
        dados = response.json() if response.text.strip() else {}
        if isinstance(dados, dict) and dados.get("error"):
            logging.error(f"Evolution API recusou o restart de '{NOME_INSTANCIA}': {dados}")
            return False
        logging.info(f"Comando de restart aceito pela Evolution API para '{NOME_INSTANCIA}': {dados}")
        return True
    except (requests.exceptions.RequestException, ValueError) as e:
        logging.error(f"Erro ao reiniciar instância '{NOME_INSTANCIA}' na Evolution API: {e}")
        return False

def garantir_conexao_evolution(
    espera_rechecagem=5,
    tentativas_pos_restart=3,
    intervalo_pos_restart=3,
    cooldown_segundos=COOLDOWN_RESTART_SEGUNDOS,
):
    """Verifica se a instância está 'open' e dispara restart automático se travada em 'connecting'."""
    global _ultimo_restart_evolution

    estado = obter_estado_instancia()
    if estado == "open":
        if _estado_zumbi_detectado:
            logging.warning(
                f"Instância '{NOME_INSTANCIA}' reporta state='open', mas houve detecção prévia de "
                f"estado zumbi ({_falhas_zumbi_consecutivas} falha(s) com 'Connection Closed'). "
                "Liberando ciclo para validar se o container evolution_api já foi reiniciado."
            )
        else:
            logging.debug(f"Instância '{NOME_INSTANCIA}' conectada (state='open').")
        return True
    if estado is None:
        logging.error(f"Não foi possível obter o estado da instância '{NOME_INSTANCIA}'.")
        return False
    if estado == "close":
        if _estado_zumbi_detectado:
            resetar_estado_zumbi()
        logging.critical(
            f"Instância '{NOME_INSTANCIA}' está desconectada (state='close'). "
            "O endpoint /instance/restart não se aplica nesse estado; pode ser necessário novo QR Code."
        )
        return False
    if estado != "connecting":
        logging.error(f"Estado desconhecido da instância '{NOME_INSTANCIA}': {estado!r}.")
        return False
    if _estado_zumbi_detectado:
        resetar_estado_zumbi()

    # Aguarda brevemente antes de reiniciar para não interromper reconexões rápidas normais.
    logging.warning(
        f"Instância '{NOME_INSTANCIA}' em estado 'connecting'. "
        f"Aguardando {espera_rechecagem}s para confirmar antes de reiniciar..."
    )
    if espera_rechecagem > 0:
        time.sleep(espera_rechecagem)

    estado = obter_estado_instancia()
    if estado == "open":
        logging.info(f"Instância '{NOME_INSTANCIA}' reconectou sozinha para 'open'.")
        return True
    if estado != "connecting":
        logging.error(
            f"Estado da instância '{NOME_INSTANCIA}' mudou para {estado!r} durante rechecagem; abortando restart."
        )
        return False

    agora = time.monotonic()
    if _ultimo_restart_evolution is not None and (agora - _ultimo_restart_evolution) < cooldown_segundos:
        restante = int(cooldown_segundos - (agora - _ultimo_restart_evolution))
        logging.warning(
            f"Instância '{NOME_INSTANCIA}' ainda em 'connecting', mas em cooldown de restart "
            f"(aguarde {restante}s)."
        )
        return False

    _ultimo_restart_evolution = agora
    if not reiniciar_instancia_evolution():
        return False

    for tentativa in range(1, tentativas_pos_restart + 1):
        if intervalo_pos_restart > 0:
            time.sleep(intervalo_pos_restart)
        estado_pos = obter_estado_instancia()
        logging.info(
            f"Verificação pós-restart ({tentativa}/{tentativas_pos_restart}) de '{NOME_INSTANCIA}': state={estado_pos!r}"
        )
        if estado_pos == "open":
            logging.info(f"Instância '{NOME_INSTANCIA}' recuperada com sucesso para 'open'.")
            return True
        if estado_pos == "close":
            logging.critical(
                f"Instância '{NOME_INSTANCIA}' foi para 'close' após restart; pode ser necessário novo QR Code."
            )
            return False

    logging.error(
        f"Instância '{NOME_INSTANCIA}' não atingiu 'open' após {tentativas_pos_restart} verificações pós-restart."
    )
    return False

def obter_qr_code():
    # Rota GET para conectar/obter o QR code de uma instância existente
    url = f"{EVOLUTION_API_URL}/instance/connect/{NOME_INSTANCIA}"
    
    headers = {
        "apikey": EVOLUTION_API_KEY
    }
    
    logging.info("Buscando o QR Code no servidor...")
    
    for tentativa in range(1, 16): 
        try:
            response = requests.get(url, headers=headers, timeout=HTTP_TIMEOUT)

            if response.status_code == 200:
                dados = response.json()
                base64_img = dados.get("base64")
                
                if base64_img:                  
                    # 1. Monta uma página HTML simples com a imagem
                    html_content = f"""
                    <html>
                    <head><title>QR Code WhatsApp</title></head>
                    <body style="display: flex; justify-content: center; align-items: center; height: 100vh; background-color: #2e2e2e; color: white; font-family: sans-serif;">
                        <div style="text-align: center;">
                            <h2>Escaneie o QR Code</h2>
                            <p>Válido por 30 segundos. Atualize a página se expirar.</p>
                            <img src="{base64_img}" alt="QR Code" style="border: 4px solid #075e54; border-radius: 10px; padding: 15px; background: white;" />
                        </div>
                    </body>
                    </html>
                    """
                    
                    # 2. Salva o arquivo na mesma pasta do script
                    caminho_arquivo = os.path.abspath("qrcode_temp.html")
                    with open(caminho_arquivo, "w", encoding="utf-8") as f:
                        f.write(html_content)
                    
                    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    try:
                        s.connect(('10.255.255.255', 1))
                        ip_local = s.getsockname()[0]
                    except Exception: ip_local = '127.0.0.1'
                    finally: s.close()

                    PORTA = 8000
                    logging.info(f'''
= = = = = = = = = = = = = = = =  = = = = = = = = = = = = = = = = = = = = = = = = = = = = = =
                    📡 SERVIDOR WEB INICIADO NA REDE INTERNA!
                    ➡️ Peça para o dono do celular acessar este link no navegador dele:
                    http://{ip_local}:{PORTA}/qrcode_temp.html

                    ⏳ Pressione CTRL+C neste terminal APÓS o celular ler o QR Code para desligar este servidor.
= = = = = = = = = = = = = = = =  = = = = = = = = = = = = = = = = = = = = = = = = = = = = = =
                        ''')
                    
                    # Sobe um servidor web básico na pasta atual para servir o HTML
                    Handler = server.SimpleHTTPRequestHandler
                    # Evita o erro de "Address already in use" caso o script rode duas vezes rápido
                    socketserver.TCPServer.allow_reuse_address = True

                    with socketserver.TCPServer(('', PORTA), Handler) as httpd:
                        try: httpd.serve_forever()
                        except KeyboardInterrupt:
                            logging.info('Servidor web encerrado. Instância pronta para uso!')
                    
                    return
                    
        except requests.exceptions.RequestException:
            pass # Ignora erros de conexão durante o polling
            
        logging.info(f"[{tentativa}/15] Motor iniciando... Aguardando QR Code...")
        time.sleep(3) 
        
    logging.info("Falha: O tempo limite de inicialização foi atingido.")

def criar_e_conectar_instancia():
    url = f"{EVOLUTION_API_URL}/instance/create"
    
    headers = {
        "Content-Type": "application/json",
        "apikey": EVOLUTION_API_KEY
    }
    
    # Payload de configuração da Evolution API v2
    payload = {
        "instanceName": NOME_INSTANCIA,
        "qrcode": True, # Pede para retornar o QR Code no terminal/base64
        "integration": "WHATSAPP-BAILEYS"
    }
    
    logging.info("Solicitando criação da instância...")
    
    try:
        response = requests.post(url, json=payload, headers=headers, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        
        if response.status_code in [200, 201]: logging.info("Sucesso! Instância criada no backend.")
        else: logging.error(f"Aviso: A API retornou status {response.status_code}. A instância pode já estar criada.")

        obter_qr_code()

    except requests.exceptions.RequestException as e:
        logging.error(f"ERRO grave de conexão: {e}")

def enviar_mensagem_whatsapp(numero, mensagem):
    """
    Limpa o número de telefone e envia uma mensagem de texto pela Evolution API.
    """
    url = f'{EVOLUTION_API_URL}/message/sendText/{NOME_INSTANCIA}'

    headers = {
        'Content-Type': 'application/json',
        'apikey': EVOLUTION_API_KEY
    }

    # Tratamento de dados
    try:
        numero = formatar_numero(numero)
    except ValueError as e:
        logging.error(f'Número inválido para envio: {e}')
        return False

    payload = {
        'number': numero,
        'text': mensagem
    }

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=HTTP_TIMEOUT)
        response.raise_for_status() # Verifica se a API retornou erro (400, 500, etc)
        if _estado_zumbi_detectado:
            falhas = _falhas_zumbi_consecutivas
            resetar_estado_zumbi()
            logging.info(
                f"[RECUPERADO] Instância '{NOME_INSTANCIA}' voltou a entregar mensagens com sucesso "
                f"após {falhas} falha(s) em estado zumbi."
            )
        return True
    except requests.exceptions.RequestException as e:
        resp = getattr(e, 'response', None)
        if resp is not None:
            logging.error(
                f'Erro na Evolution API ao enviar mensagem: {e} | status={resp.status_code} | corpo={resp.text[:300]}'
            )
            if _resposta_indica_conexao_fechada(resp):
                diagnosticar_erro_conexao_fechada(resp)
        else:
            logging.error(f'Erro na Evolution API ao enviar mensagem: {e}')
        return False

if __name__ == "__main__":
    criar_e_conectar_instancia()
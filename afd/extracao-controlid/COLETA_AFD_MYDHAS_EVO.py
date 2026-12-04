#!/usr/bin/env python3
"""
Coleta AFD com túnel SSH (serveo.net) - captura .serveousercontent.com
e salva em pasta pública para ser lido pelo HTML.
COM LISTA MANUAL DE USUÁRIOS (SEM BANCO DE DADOS)

Dispositivos podem ser configurados de duas formas:
  - "ip" + "port"  -> abre túnel SSH (serveo.net) automaticamente
  - "url"          -> URL pública fixa (ex.: ngrok), sem abrir túnel
"""

import os
import sys
import re
import time
import json
import subprocess
import threading
import requests
import urllib3
from datetime import datetime

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ============================================================
# CONFIGURAÇÕES DIRETAS
# ============================================================
# Configure aqui os dispositivos manualmente
DISPOSITIVOS = [
    {
        "ip": "127.0.0.1",
        "desc": "REP_01",
        "port": "80",
        "user": "Admin",
        "password": "SUA_SENHA_AQUI"
    },
    {
        # EVO - acessado por URL fixa do ngrok (não abre túnel SSH)
        "url": "https://seu-tunel.ngrok-free.dev",
        "desc": "EVO",
        "user": "admin",
        "password": "admin",
        "exportar_arquivos": True,   # permite baixar/exportar o AFD por essa URL
    },
]

# Cabeçalhos enviados ao relógio. O "ngrok-skip-browser-warning" é obrigatório
# no ngrok-free: sem ele o ngrok devolve uma página HTML de aviso no lugar do
# JSON/arquivo, e o login/exportação falham.
HEADERS_DISPOSITIVO = {
    "ngrok-skip-browser-warning": "true",
    "User-Agent": "empresaColetaAFD/1.0",
}

# Configurações do MyDhas
MEU_BANCO = {
    "username": "CASA_DAS_MANGUEIRAS_6593",
    "password": "SUA_SENHA_AQUI",
    "company": "casadasmangueiras"
}

# ============================================================
# LISTA MANUAL DE USUÁRIOS (SUBSTITUI O BANCO)
# ============================================================
USUARIOS = [
    {"id": 2, "name": "João Silva", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 3, "name": "Maria Santos", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 4, "name": "Carlos Oliveira", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 5, "name": "Ana Souza", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 7, "name": "Pedro Ferreira", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 8, "name": "Lucia Rodrigues", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 9, "name": "Marcos Lima", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 10, "name": "Fernanda Costa", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 11, "name": "Ricardo Alves", "email": "usuario@empresa.com.br", "document": ""},
    {"id": 12, "name": "Patricia Gomes", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 13, "name": "André Santos", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 14, "name": "Carla Pereira", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 15, "name": "Rafael Martins", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 16, "name": "Juliana Nunes", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 17, "name": "Felipe Cardoso", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 18, "name": "Aline Rocha", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 19, "name": "Bruno Teixeira", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 20, "name": "Camila Barros", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 21, "name": "Diego Mendes", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 22, "name": "Elena Duarte", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 23, "name": "Gustavo Freitas", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 24, "name": "Helena Castro", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 25, "name": "Igor Machado", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 26, "name": "Janaína Ribeiro", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 27, "name": "Leandro Silveira", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 32, "name": "Mônica Carvalho", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 39, "name": "Nelson Almeida", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 41, "name": "Olívia Pires", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 43, "name": "Paulo Henrique", "email": "usuario@empresa.com.br", "document": "00000000000"},
    {"id": 44, "name": "Renata Lopes", "email": "usuario@empresa.com.br", "document": "00000000000"}
]

# Configurações para importação
IMPORT_CONFIG = {
    "start_date": "2026-07-01T00:00:00",
    "end_date": "2026-07-15T00:00:00",
    "keep_clocking": True,
    "keep_activities": True,
    "keep_schedules": True,
    "keep_turnarounds": True,
    "keep_allowances": True,
    "keep_parameters": True
}

TIMEOUT_CAPTURA_URL = 35
TIMEOUT_REQUISICAO = 15
TIMEOUT_DOWNLOAD_AFD = 120   # AFD grande via ngrok pode demorar
TIMEOUT_GLOBAL_POR_DISPOSITIVO = 90
SSH_KEY_PATH = os.path.expanduser("~/.ssh/id_rsa")
SERVICO = "serveo.net"

MEU_BANCO = "https://app.mydhas.com.br/api"

# Pasta onde os arquivos AFD serão salvos
PASTA_PUBLICA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public", "afd")
os.makedirs(PASTA_PUBLICA, exist_ok=True)

METADADOS_PATH = os.path.join(PASTA_PUBLICA, "ultimo_afd.json")
COOKIE_PATH = os.path.join(PASTA_PUBLICA, "mydhas_cookie.json")
LOG_USUARIOS_PATH = os.path.join(PASTA_PUBLICA, "log_usuarios.json")

# ============================================================
# FUNÇÕES DE AUTENTICAÇÃO MYDHAS
# ============================================================
class MyDhasSession:
    def __init__(self):
        self.session = requests.Session()
        self.logged_in = False
        self.cookie_jar = None
        self.usuarios_criados = []
        self.usuarios_erro = []
        self.usuarios_existentes = []

    def login(self, username, password, company):
        """Faz login no MyDhas e mantém a sessão"""
        print(f"🔑 Logando no MyDhas...")
        print(f"👤 Usuário: {username}")
        print(f"🏢 Empresa: {company}")

        try:
            response = self.session.post(
                f"{MEU_BANCO}/login",
                json={
                    'username': username,
                    'password': password,
                    'company': company,
                    'rememberLogin': True
                },
                headers={'Content-Type': 'application/json'},
                timeout=TIMEOUT_REQUISICAO
            )

            if response.status_code == 200:
                self.logged_in = True
                self.cookie_jar = self.session.cookies.get_dict()
                with open(COOKIE_PATH, 'w') as f:
                    json.dump(self.cookie_jar, f)
                print("✅ Login MyDhas bem-sucedido!")
                return True
            else:
                print(f"❌ Falha no login: {response.status_code}")
                print(f"📋 Resposta: {response.text}")
                return False

        except Exception as e:
            print(f"❌ Erro no login: {e}")
            return False

    def load_cookie(self):
        """Carrega cookie salvo anteriormente"""
        if os.path.exists(COOKIE_PATH):
            try:
                with open(COOKIE_PATH, 'r') as f:
                    cookies = json.load(f)
                    self.session.cookies.update(cookies)
                    self.logged_in = True
                    print("✅ Cookie carregado com sucesso!")
                    return True
            except Exception:
                pass
        return False

    def buscar_usuario_existente(self, usuario_id):
        """Verifica se o usuário já existe no MyDhas"""
        if not self.logged_in:
            return None
        try:
            response = self.session.get(f"{MEU_BANCO}/employees/{usuario_id}",
                                        timeout=TIMEOUT_REQUISICAO)
            if response.status_code == 200:
                return response.json()
            return None
        except Exception:
            return None

    def criar_usuario(self, usuario_data):
        """CRIA um novo usuário no MyDhas"""
        if not self.logged_in:
            print("❌ Não está logado no MyDhas")
            return False

        usuario_id = usuario_data.get('id')
        if usuario_id:
            existente = self.buscar_usuario_existente(usuario_id)
            if existente:
                print(f"⚠️ Usuário ID {usuario_id} ({usuario_data.get('name')}) já existe no MyDhas")
                self.usuarios_existentes.append(usuario_data)
                return True

        payload = {
            "id": usuario_data.get('id'),
            "name": usuario_data.get('name'),
            "email": usuario_data.get('email'),
            "document": usuario_data.get('document'),
            "phone": usuario_data.get('phone', ''),
            "department": usuario_data.get('department', 'Geral'),
            "position": usuario_data.get('position', 'Funcionário'),
            "admission_date": usuario_data.get('admission_date', datetime.now().strftime("%Y-%m-%d")),
            "status": usuario_data.get('status', 'active'),
            "password": usuario_data.get('password', '123456'),
            "work_schedule": usuario_data.get('work_schedule', '08:00-17:00')
        }
        payload = {k: v for k, v in payload.items() if v}

        try:
            response = self.session.post(f"{MEU_BANCO}/employees", json=payload,
                                         timeout=TIMEOUT_REQUISICAO)

            if response.status_code in [200, 201]:
                print(f"✅ Usuário {usuario_data.get('name')} (ID: {usuario_data.get('id')}) criado com sucesso!")
                self.usuarios_criados.append(usuario_data)
                return True
            else:
                print(f"❌ Falha ao criar usuário {usuario_data.get('name')}: {response.status_code}")
                print(f"📋 Resposta: {response.text}")
                self.usuarios_erro.append(usuario_data)
                return False

        except Exception as e:
            print(f"❌ Erro ao criar usuário: {e}")
            self.usuarios_erro.append(usuario_data)
            return False

    def criar_usuarios(self, usuarios_lista):
        """Cria vários usuários no MyDhas"""
        print(f"\n👤 Criando {len(usuarios_lista)} usuários no MyDhas...")
        print("=" * 60)

        for i, usuario in enumerate(usuarios_lista, 1):
            print(f"\n[{i}/{len(usuarios_lista)}] Processando...")
            self.criar_usuario(usuario)
            time.sleep(0.3)

        print("\n" + "=" * 60)
        print("📊 RESUMO DA CRIAÇÃO DE USUÁRIOS")
        print("=" * 60)
        print(f"✅ Já existentes: {len(self.usuarios_existentes)}")
        print(f"✅ Criados com sucesso: {len(self.usuarios_criados)}")
        print(f"❌ Falhas: {len(self.usuarios_erro)}")

        if self.usuarios_existentes:
            print("\n⚠️ USUÁRIOS JÁ EXISTENTES:")
            for u in self.usuarios_existentes[:10]:
                print(f"  - {u.get('name')} (ID: {u.get('id')})")

        if self.usuarios_criados:
            print("\n✅ USUÁRIOS CRIADOS:")
            for u in self.usuarios_criados[:10]:
                print(f"  - {u.get('name')} (ID: {u.get('id')})")
            if len(self.usuarios_criados) > 10:
                print(f"  ... e mais {len(self.usuarios_criados) - 10} usuários")

        if self.usuarios_erro:
            print("\n❌ USUÁRIOS COM FALHA:")
            for u in self.usuarios_erro:
                print(f"  - {u.get('name')} (ID: {u.get('id')})")

        with open(LOG_USUARIOS_PATH, 'w', encoding='utf-8') as f:
            json.dump({
                "timestamp": datetime.now().isoformat(),
                "total": len(usuarios_lista),
                "existentes": len(self.usuarios_existentes),
                "criados": len(self.usuarios_criados),
                "erros": len(self.usuarios_erro),
                "usuarios_existentes": self.usuarios_existentes,
                "usuarios_criados": self.usuarios_criados,
                "usuarios_erro": self.usuarios_erro
            }, f, indent=2, ensure_ascii=False)

        print(f"\n📋 Log detalhado salvo em: {LOG_USUARIOS_PATH}")
        print("=" * 60)

        return len(self.usuarios_criados) > 0

    def import_afd(self, file_path, employee_ids, start_date, end_date, options):
        """Envia o arquivo AFD para o MyDhas"""
        if not self.logged_in:
            print("❌ Não está logado no MyDhas")
            return False

        if not os.path.exists(file_path):
            print(f"❌ Arquivo AFD não encontrado: {file_path}")
            return False

        print(f"📤 Enviando AFD para o MyDhas...")
        print(f"📄 Arquivo: {os.path.basename(file_path)}")
        print(f"👤 Funcionários: {len(employee_ids)}")
        print(f"📅 Período: {start_date} até {end_date}")

        data = {
            'employeeIds': ','.join(str(i) for i in employee_ids),
            'keepClocking': str(options.get('keep_clocking', True)).lower(),
            'keepActivities': str(options.get('keep_activities', True)).lower(),
            'keepSchedules': str(options.get('keep_schedules', True)).lower(),
            'keepTurnarounds': str(options.get('keep_turnarounds', True)).lower(),
            'keepAllowances': str(options.get('keep_allowances', True)).lower(),
            'keepParameters': str(options.get('keep_parameters', True)).lower(),
            'startDate': start_date,
            'endDate': end_date,
            'importFromFile': 'true',
            'importFromEquipment': 'false'
        }

        try:
            with open(file_path, 'rb') as fh:
                files = {'files': (os.path.basename(file_path), fh, 'text/plain')}
                response = self.session.post(
                    f"{MEU_BANCO}/import-clocking",
                    data=data,
                    files=files,
                    timeout=TIMEOUT_REQUISICAO * 2
                )

            if response.status_code == 200:
                print("✅ AFD importado com sucesso!")
                try:
                    print(f"📋 Resposta: {json.dumps(response.json(), indent=2)}")
                except Exception:
                    print(f"📋 Resposta: {response.text}")
                return True
            else:
                print(f"❌ Falha na importação: {response.status_code}")
                print(f"📋 Resposta: {response.text}")
                return False

        except Exception as e:
            print(f"❌ Erro ao importar AFD: {e}")
            return False

# ============================================================
# FUNÇÕES DO TÚNEL SSH
# ============================================================
def ensure_ssh_key():
    if os.path.exists(SSH_KEY_PATH):
        return True
    print("🔑 Gerando chave SSH...")
    os.makedirs(os.path.dirname(SSH_KEY_PATH), exist_ok=True)
    try:
        subprocess.run([
            "ssh-keygen", "-t", "rsa", "-b", "4096",
            "-f", SSH_KEY_PATH, "-N", "", "-q"
        ], check=True)
        return True
    except Exception:
        return False

def iniciar_tunnel(device):
    if not ensure_ssh_key():
        return None, None

    local_ip = device["ip"]
    local_port = device.get("port", "80")
    desc = device["desc"]

    cmd = [
        "ssh", "-i", SSH_KEY_PATH,
        "-o", "StrictHostKeyChecking=no",
        "-o", "ServerAliveInterval=60",
        "-R", f"80:{local_ip}:{local_port}",
        SERVICO
    ]

    print(f"🚀 Túnel {desc} usando {SERVICO}...")

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            bufsize=1
        )

        url = None
        start = time.time()

        padrao_principal = r'https?://([a-zA-Z0-9-]+)\.serveousercontent\.com'
        padrao_fallback = r'https?://([a-zA-Z0-9-]+)\.serveo\.net'
        rejeitar = ["admin", "console", "welcome", "localhost.run"]

        while time.time() - start < TIMEOUT_CAPTURA_URL:
            if process.poll() is not None:
                break
            linha = process.stdout.readline()
            if not linha:
                time.sleep(0.05)
                continue

            print(f"[SSH] {linha.strip()}")

            for padrao in (padrao_principal, padrao_fallback):
                match = re.search(padrao, linha)
                if match and not any(p in match.group(0) for p in rejeitar):
                    url = match.group(0)
                    break
            if url:
                break

        if not url:
            print(f"⏰ Nenhuma URL válida em {TIMEOUT_CAPTURA_URL}s para {desc}")
            encerrar_tunnel(process)
            return None, None

        print(f"🌐 URL capturada: {url}")
        return url, process

    except Exception as e:
        print(f"❌ Erro túnel: {e}")
        return None, None

def encerrar_tunnel(process):
    if process is None:
        return
    try:
        process.terminate()
        process.wait(timeout=2)
        if process.poll() is None:
            process.kill()
    except Exception:
        pass

# ============================================================
# DOWNLOAD / EXPORTAÇÃO AFD
# ============================================================
def _parece_html(resp):
    """True se a resposta é página HTML (ex.: aviso do ngrok) e não o arquivo."""
    ctype = resp.headers.get("Content-Type", "").lower()
    inicio = resp.content[:200].lstrip().lower()
    return "text/html" in ctype or inicio.startswith(b"<!doctype html") or inicio.startswith(b"<html")

def _salvar_afd(conteudo, desc, origem):
    nome_arquivo = f"AFD_{desc}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    caminho_completo = os.path.join(PASTA_PUBLICA, nome_arquivo)
    with open(caminho_completo, "wb") as f:
        f.write(conteudo)
    # cópia "mais recente" com nome fixo, usada pelo HTML
    with open(os.path.join(PASTA_PUBLICA, f"AFD_{desc}.txt"), "wb") as f:
        f.write(conteudo)
    print(f"✅ AFD salvo em {caminho_completo} ({origem}, {len(conteudo)} bytes)")
    return caminho_completo

def baixar_afd(url_base, device):
    base = url_base.rstrip('/')
    desc = device["desc"]

    if not device.get("exportar_arquivos", True):
        print(f"⚠️ Exportação de arquivos desativada para {desc}")
        return None

    http = requests.Session()
    http.headers.update(HEADERS_DISPOSITIVO)
    http.verify = False

    try:
        print(f"🔑 Login no relógio {desc} ({base})...")
        payload = {"login": device["user"], "password": device["password"]}
        resp = http.post(f"{base}/login.fcgi", json=payload, timeout=TIMEOUT_REQUISICAO)
        try:
            dados = resp.json()
        except ValueError:
            print(f"❌ Resposta não é JSON (status {resp.status_code}): {resp.text[:200]}")
            return None

        session = dados.get("session")
        if not session:
            print(f"❌ Sessão não obtida: {dados}")
            return None

        print(f"📥 Download AFD {desc}...")
        resp = http.post(f"{base}/get_afd.fcgi", params={"session": session},
                         json={"session": session}, timeout=TIMEOUT_DOWNLOAD_AFD)
        if resp.status_code == 200 and resp.content and not _parece_html(resp):
            return _salvar_afd(resp.content, desc, "get_afd")

        # Fallback: export_afd (Portaria 671)
        print(f"↪️  Tentando export_afd.fcgi para {desc}...")
        resp = http.post(f"{base}/export_afd.fcgi",
                         params={"session": session, "mode": 671},
                         json={}, timeout=TIMEOUT_DOWNLOAD_AFD)
        if resp.status_code == 200 and resp.content and not _parece_html(resp):
            return _salvar_afd(resp.content, desc, "export_afd")

        print(f"❌ Nenhum arquivo recebido para {desc} (status {resp.status_code}): {resp.text[:200]}")
        return None

    except Exception as e:
        print(f"❌ Download falhou: {e}")
        return None

# ============================================================
# MAIN
# ============================================================
def main():
    print("=" * 60)
    print("🚀 AUTOMAÇÃO AFD + MYDHAS")
    print("=" * 60)
    print(f"📅 Data/Hora: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    # 1. Mostra usuários da lista manual
    print("\n" + "=" * 60)
    print("👤 USUÁRIOS DA LISTA MANUAL")
    print("=" * 60)
    print(f"📋 Total de usuários: {len(USUARIOS)}")
    print("\n📋 Lista de usuários:")
    for u in USUARIOS:
        print(f"  ID: {u['id']:3} - {u['name']}")
    print("=" * 60)

    employee_ids = [u.get('id') for u in USUARIOS if u.get('id')]
    print(f"\n📋 IDs para importação: {employee_ids}")

    # 2. Inicializa sessão MyDhas
    mydhas = MyDhasSession()
    if not mydhas.load_cookie():
        print("⚠️ Nenhum cookie salvo encontrado.")
        if not mydhas.login(
            MEU_BANCO["username"],
            MEU_BANCO["password"],
            MEU_BANCO["company"]
        ):
            print("❌ Falha no login do MyDhas. Abortando.")
            sys.exit(1)

    # 3. Cria os usuários no MyDhas
    print("\n" + "=" * 60)
    print("👤 CRIANDO USUÁRIOS NO MYDHAS")
    print("=" * 60)
    mydhas.criar_usuarios(USUARIOS)

    # 4. Processa cada dispositivo
    print("\n" + "=" * 60)
    print("📡 PROCESSANDO DISPOSITIVOS")
    print("=" * 60)

    devices = DISPOSITIVOS
    if not devices:
        print("⚠️ Nenhum dispositivo configurado.")
        return

    print(f"ℹ️ {len(devices)} dispositivo(s) configurado(s).")

    ultimo_afd = None

    for device in devices:
        desc = device["desc"]
        print(f"\n▶️  Processando {desc}")

        timer = threading.Timer(TIMEOUT_GLOBAL_POR_DISPOSITIVO, lambda: None)
        timer.start()

        # 4.1 URL fixa (ngrok) ou túnel SSH
        process = None
        if device.get("url"):
            url = device["url"]
            print(f"🌐 Usando URL fixa: {url}")
        else:
            url, process = iniciar_tunnel(device)
            if not url:
                timer.cancel()
                print(f"❌ Túnel falhou para {desc}")
                continue

        # 4.2 Baixa o AFD
        arquivo_afd = baixar_afd(url, device)
        encerrar_tunnel(process)
        timer.cancel()

        if not arquivo_afd:
            print(f"❌ {desc} falhou no download")
            continue

        print(f"✅ {desc} AFD baixado com sucesso!")

        # 4.3 Envia AFD para o MyDhas
        print(f"\n📤 Enviando AFD de {desc} para o MyDhas...")
        sucesso_import = mydhas.import_afd(
            arquivo_afd,
            employee_ids,
            IMPORT_CONFIG["start_date"],
            IMPORT_CONFIG["end_date"],
            IMPORT_CONFIG
        )

        if sucesso_import:
            print(f"✅ {desc} processado e importado com sucesso!")
        else:
            print(f"⚠️ {desc} AFD baixado mas falha na importação")

        ultimo_afd = {
            "descricao": desc,
            "arquivo": os.path.basename(arquivo_afd),
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "importado": bool(sucesso_import)
        }

    # 5. Salva metadados
    if ultimo_afd:
        with open(METADADOS_PATH, "w") as f:
            json.dump(ultimo_afd, f, indent=2)
        print(f"\n📋 Metadados salvos em {METADADOS_PATH}")

    print("\n" + "=" * 60)
    print("🏁 PROCESSO CONCLUÍDO")
    print("=" * 60)

if __name__ == "__main__":
    main()

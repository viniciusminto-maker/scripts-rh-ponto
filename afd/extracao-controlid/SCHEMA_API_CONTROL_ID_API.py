#!/usr/bin/env python3
"""
Sincronizador Control ID ↔ MyDhas (APENAS API - SEM CACHE DE FOTOS)
- Busca todos os usuários via /api/person/getById (varredura de IDs)
- SEMPRE baixa a foto mais recente do S3 via /api/getCdnResource
- NUNCA usa cache para fotos
- Sincroniza cadastros e fotos com o Control ID
- Baixa AFD do Control ID e importa no MyDhas via API
- NÃO usa banco de dados
- Configurações criptografadas
- Interface gráfica completa com Tkinter
- Auto-sync com renovação de credenciais a cada execução
"""

import os
import sys
import re
import time
import json
import threading
import queue
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from datetime import datetime, timedelta
from typing import List, Dict, Optional
import calendar
import urllib.parse
import base64

import requests
import urllib3
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ============================================================
# CONFIGURAÇÕES PADRÃO
# ============================================================
DEFAULT_CONFIG = {
    "devices": [
        {
            "id": "device_1",
            "ip": "http://127.0.0.1",
            "description": "REP_01",
            "user": "Admin",
            "password": "SUA_SENHA_AQUI"
        }
    ],
    "mydhas": {
        "username": "CASA_DAS_MANGUEIRAS_6593",
        "password": "SUA_SENHA_AQUI",
        "company": "casadasmangueiras"
    },
    "import": {
        "start_date": "",
        "end_date": "",
        "keep_clocking": True,
        "keep_activities": True,
        "keep_schedules": True,
        "keep_turnarounds": True,
        "keep_allowances": True,
        "keep_parameters": True
    },
    "auto_sync": {
        "enabled": False,
        "interval_hours": 1,
        "run_on_start": False,
        "renew_credentials": True  # NOVA: forçar renovação de credenciais
    },
    "general": {
        "batch_size": 50,
        "pause_between": 0.3,
        "timeout": 15,
        "max_id_scan": 2000,
        "max_consecutive_fails": 30
    }
}

CONFIG_FILE = "sincronizador_api_config.json"
LOG_FILE = "sincronizador_api_log.txt"
KEY_FILE = "sincronizador_api_key.key"
PASTA_PUBLICA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "public", "afd")
os.makedirs(PASTA_PUBLICA, exist_ok=True)

# ============================================================
# CRIPTOGRAFIA
# ============================================================
def get_cipher():
    """Obtém ou cria uma chave de criptografia"""
    if os.path.exists(KEY_FILE):
        with open(KEY_FILE, "rb") as f:
            key = f.read()
    else:
        salt = b"sincronizador_salt_2024"
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=100000,
        )
        key = base64.urlsafe_b64encode(kdf.derive(b"sincronizador_master_key"))
        with open(KEY_FILE, "wb") as f:
            f.write(key)
    return Fernet(key)

def encrypt_password(password: str) -> str:
    if not password:
        return ""
    cipher = get_cipher()
    encrypted = cipher.encrypt(password.encode())
    return base64.b64encode(encrypted).decode()

def decrypt_password(encrypted_password: str) -> str:
    if not encrypted_password:
        return ""
    try:
        cipher = get_cipher()
        encrypted_bytes = base64.b64decode(encrypted_password.encode())
        decrypted = cipher.decrypt(encrypted_bytes)
        return decrypted.decode()
    except:
        return encrypted_password

# ============================================================
# FUNÇÕES DE LOG
# ============================================================
def log_message(msg: str, log_queue: Optional[queue.Queue] = None):
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    linha = f"[{timestamp}] {msg}"
    print(linha)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
    except:
        pass
    if log_queue:
        try:
            log_queue.put(linha)
        except:
            pass

# ============================================================
# SELETOR DE DATA (CALENDÁRIO)
# ============================================================
class DatePicker:
    def __init__(self, parent, initial_date: Optional[datetime] = None):
        self.parent = parent
        self.selected_date = None
        self.window = tk.Toplevel(parent)
        self.window.title("Selecionar Data")
        self.window.transient(parent)
        self.window.grab_set()
        self.window.resizable(False, False)
        if initial_date is None:
            initial_date = datetime.now()
        self.current_year = initial_date.year
        self.current_month = initial_date.month
        self.current_day = initial_date.day
        self._create_widgets()
        self._update_calendar()
        self.window.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() // 2) - (self.window.winfo_width() // 2)
        y = parent.winfo_y() + (parent.winfo_height() // 2) - (self.window.winfo_height() // 2)
        self.window.geometry(f"+{x}+{y}")

    def _create_widgets(self):
        nav_frame = ttk.Frame(self.window)
        nav_frame.pack(pady=5)
        ttk.Button(nav_frame, text="◀", command=self._prev_month).pack(side=tk.LEFT, padx=2)
        self.month_label = ttk.Label(nav_frame, text="", font=("Arial", 12, "bold"))
        self.month_label.pack(side=tk.LEFT, padx=10)
        ttk.Button(nav_frame, text="▶", command=self._next_month).pack(side=tk.LEFT, padx=2)

        self.cal_frame = ttk.Frame(self.window)
        self.cal_frame.pack(padx=10, pady=5)
        dias_semana = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"]
        for i, dia in enumerate(dias_semana):
            ttk.Label(self.cal_frame, text=dia, font=("Arial", 9, "bold"),
                     width=6, anchor=tk.CENTER).grid(row=0, column=i, padx=1, pady=2)
        self.day_buttons = []
        for row in range(1, 7):
            row_buttons = []
            for col in range(7):
                btn = ttk.Button(self.cal_frame, text="", width=6,
                               command=lambda r=row, c=col: self._select_day(r, c))
                btn.grid(row=row+1, column=col, padx=1, pady=1)
                row_buttons.append(btn)
            self.day_buttons.append(row_buttons)
        ttk.Button(self.window, text="Hoje", command=self._select_today).pack(pady=5)
        ttk.Button(self.window, text="Cancelar", command=self.window.destroy).pack(pady=5)

    def _update_calendar(self):
        self.month_label.config(text=f"{self.current_month:02d}/{self.current_year}")
        first_day, num_days = calendar.monthrange(self.current_year, self.current_month)
        day = 1
        for row in range(6):
            for col in range(7):
                if row == 0 and col < first_day:
                    self.day_buttons[row][col].config(text="", state=tk.DISABLED)
                elif day <= num_days:
                    self.day_buttons[row][col].config(text=str(day), state=tk.NORMAL)
                    if (day == datetime.now().day and
                        self.current_month == datetime.now().month and
                        self.current_year == datetime.now().year):
                        self.day_buttons[row][col].config(style="Accent.TButton")
                    else:
                        self.day_buttons[row][col].config(style="TButton")
                    day += 1
                else:
                    self.day_buttons[row][col].config(text="", state=tk.DISABLED)

    def _prev_month(self):
        if self.current_month == 1:
            self.current_month = 12
            self.current_year -= 1
        else:
            self.current_month -= 1
        self._update_calendar()

    def _next_month(self):
        if self.current_month == 12:
            self.current_month = 1
            self.current_year += 1
        else:
            self.current_month += 1
        self._update_calendar()

    def _select_day(self, row, col):
        btn = self.day_buttons[row][col]
        day_text = btn.cget("text")
        if day_text and day_text.isdigit():
            day = int(day_text)
            self.selected_date = datetime(self.current_year, self.current_month, day)
            self.window.destroy()

    def _select_today(self):
        now = datetime.now()
        self.selected_date = datetime(now.year, now.month, now.day)
        self.window.destroy()

    def get_date(self) -> Optional[datetime]:
        self.window.wait_window()
        return self.selected_date

# ============================================================
# GERENCIADOR DE CONFIGURAÇÃO
# ============================================================
class ConfigManager:
    def __init__(self, config_file: str = CONFIG_FILE):
        self.config_file = config_file
        self.config = self.load()

    def load(self) -> dict:
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, "r", encoding="utf-8") as f:
                    config = json.load(f)
                config = self._merge_config(DEFAULT_CONFIG, config)
                self._fill_current_month_dates(config)
                return config
            except:
                pass
        config = DEFAULT_CONFIG.copy()
        self._fill_current_month_dates(config)
        return config

    def _fill_current_month_dates(self, config):
        imp = config.get("import", {})
        if not imp.get("start_date") or not imp.get("end_date"):
            now = datetime.now()
            first_day = datetime(now.year, now.month, 1, 0, 0, 0)
            if now.month == 12:
                last_day = datetime(now.year+1, 1, 1, 0, 0, 0) - timedelta(seconds=1)
            else:
                last_day = datetime(now.year, now.month+1, 1, 0, 0, 0) - timedelta(seconds=1)
            imp["start_date"] = first_day.strftime("%Y-%m-%dT%H:%M:%S")
            imp["end_date"] = last_day.strftime("%Y-%m-%dT%H:%M:%S")
            config["import"] = imp

    def save(self):
        config_copy = json.loads(json.dumps(self.config))
        
        if "devices" in config_copy:
            for device in config_copy["devices"]:
                if "password" in device and device["password"]:
                    device["password"] = encrypt_password(device["password"])
        
        if "mydhas" in config_copy:
            if "password" in config_copy["mydhas"] and config_copy["mydhas"]["password"]:
                config_copy["mydhas"]["password"] = encrypt_password(config_copy["mydhas"]["password"])
        
        try:
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(config_copy, f, indent=2, ensure_ascii=False)
            return True
        except:
            return False

    def _merge_config(self, default: dict, user: dict) -> dict:
        result = default.copy()
        for key, value in user.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._merge_config(result[key], value)
            else:
                result[key] = value
        return result

    def get_devices(self) -> List[dict]:
        devices = self.config.get("devices", [])
        for device in devices:
            if "password" in device and device["password"]:
                device["password"] = decrypt_password(device["password"])
        return devices

    def set_devices(self, devices: List[dict]):
        self.config["devices"] = devices
        self.save()

    def get_mydhas(self) -> dict:
        mydhas = self.config.get("mydhas", {})
        if "password" in mydhas and mydhas["password"]:
            mydhas["password"] = decrypt_password(mydhas["password"])
        return mydhas

    def set_mydhas(self, mydhas: dict):
        self.config["mydhas"] = mydhas
        self.save()

    def get_import_config(self) -> dict:
        return self.config.get("import", {})

    def set_import_config(self, imp: dict):
        self.config["import"] = imp
        self.save()

    def get_auto_sync(self) -> dict:
        return self.config.get("auto_sync", {})

    def set_auto_sync(self, auto: dict):
        self.config["auto_sync"] = auto
        self.save()

    def get_credentials_refresh_config(self) -> dict:
        """Obtém configurações de renovação de credenciais"""
        return self.config.get("auto_sync", {})

# ============================================================
# GERENCIADOR DE SINCRONIZAÇÃO (APENAS API - SEM CACHE DE FOTOS)
# ============================================================
class SyncManager:
    def __init__(self, config: ConfigManager, log_queue: Optional[queue.Queue] = None):
        self.config = config
        self.log_queue = log_queue
        self.is_running = False
        self.stop_requested = False
        self.last_sync_time = None
        self.last_status = "Pronto"
        self.mydhas_session = None
        self.bearer_token = None
        self.usuarios_cache = []  # Cache apenas para lista de usuários (não para fotos)
        self.foto_cache = {}  # NUNCA usar para fotos - sempre baixar do CDN
        self.ultimo_login_mydhas = None  # Controle de renovação de credenciais

    def _log(self, msg: str):
        log_message(msg, self.log_queue)

    # ---------- MYDHAS LOGIN COM RENOVAÇÃO DE CREDENCIAIS ----------
    def login_mydhas(self, username: str, password: str, company: str, force_renew: bool = False) -> Optional[requests.Session]:
        """
        Faz login no MyDhas com opção de renovação forçada
        """
        # Verifica se precisa renovar (a cada hora ou forçado)
        deve_renovar = force_renew
        if not deve_renovar and self.ultimo_login_mydhas:
            tempo_decorrido = (datetime.now() - self.ultimo_login_mydhas).total_seconds() / 3600
            if tempo_decorrido >= 1:  # Renova a cada 1 hora
                deve_renovar = True
                self._log("🔄 Credenciais expiradas (1h), renovando...")
        
        # Se não precisa renovar e já tem sessão válida, retorna
        if not deve_renovar and self.mydhas_session and self.bearer_token:
            # Verifica se a sessão ainda está ativa (teste rápido)
            try:
                test_response = self.mydhas_session.get(
                    'https://app.mydhas.com.br/api/person/getById',
                    params={'id': 1},
                    headers=self._headers_mydhas(),
                    timeout=5
                )
                if test_response.status_code == 200:
                    return self.mydhas_session
                else:
                    self._log("⚠️ Sessão MyDhas expirada, renovando...")
            except:
                self._log("⚠️ Sessão MyDhas indisponível, renovando...")
        
        # Renova a sessão
        try:
            # Cria nova sessão
            if self.mydhas_session:
                try:
                    self.mydhas_session.close()
                except:
                    pass
            
            session = requests.Session()
            self._log("🔑 Logando no MyDhas (API)...")

            response = session.post(
                'https://app.mydhas.com.br/api/login',
                json={'username': username, 'password': password, 'company': company, 'rememberLogin': True},
                headers={'Content-Type': 'application/json'},
                timeout=self.config.config.get("general", {}).get("timeout", 15)
            )

            if response.status_code == 200:
                self._log("✅ Login MyDhas bem-sucedido!")
                self.mydhas_session = session
                self.ultimo_login_mydhas = datetime.now()

                try:
                    dados_resposta = response.json()
                    if 'authorization' in dados_resposta:
                        auth_header = dados_resposta['authorization']
                        if auth_header.startswith('Bearer '):
                            self.bearer_token = auth_header[7:]
                        else:
                            self.bearer_token = auth_header
                    if not self.bearer_token and 'token' in dados_resposta:
                        self.bearer_token = dados_resposta['token']
                    if self.bearer_token:
                        self._log(f"🔑 Token obtido: {self.bearer_token[:30]}...")
                    return session
                except Exception as e:
                    self._log(f"⚠️ Erro ao processar resposta: {e}")
                    return session
            else:
                self._log(f"❌ Falha no login: {response.status_code}")
                return None
        except Exception as e:
            self._log(f"❌ Erro no login MyDhas: {e}")
            return None

    def ensure_mydhas_session(self, force_renew: bool = False) -> bool:
        """
        Garante que a sessão MyDhas está ativa, renovando se necessário
        """
        # Verifica configuração de renovação
        auto_cfg = self.config.get_auto_sync()
        renew_credentials = auto_cfg.get("renew_credentials", True)
        
        if renew_credentials or force_renew:
            mydhas_cfg = self.config.get_mydhas()
            session = self.login_mydhas(
                mydhas_cfg.get("username", ""),
                mydhas_cfg.get("password", ""),
                mydhas_cfg.get("company", ""),
                force_renew=force_renew
            )
            return session is not None
        else:
            # Modo sem renovação automática
            if self.mydhas_session:
                return True
            mydhas_cfg = self.config.get_mydhas()
            session = self.login_mydhas(
                mydhas_cfg.get("username", ""),
                mydhas_cfg.get("password", ""),
                mydhas_cfg.get("company", ""),
                force_renew=False
            )
            return session is not None

    def _headers_mydhas(self) -> dict:
        headers = {
            'accept': '*/*',
            'accept-language': 'pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7,en-GB;q=0.6',
            'sec-fetch-dest': 'empty',
            'sec-fetch-mode': 'cors',
            'sec-fetch-site': 'same-origin',
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
        }
        if self.bearer_token:
            headers['Authorization'] = f'Bearer {self.bearer_token}'
        return headers

    def buscar_pessoa_por_id(self, person_id: int) -> Optional[dict]:
        """GET /api/person/getById?id={person_id} - Retorna userData"""
        try:
            resp = self.mydhas_session.get(
                'https://app.mydhas.com.br/api/person/getById',
                params={'id': person_id},
                headers=self._headers_mydhas(),
                timeout=self.config.config.get("general", {}).get("timeout", 15)
            )
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    if isinstance(data, dict) and 'userData' in data:
                        return data['userData']
                    return data
                except:
                    return None
            return None
        except Exception as e:
            self._log(f"   ⚠️ Erro ao consultar id={person_id}: {e}")
            return None

    def buscar_usuarios_mydhas(self, forcar_atualizacao: bool = False) -> List[Dict]:
        """Varre os IDs no MyDhas e retorna lista de usuários"""
        if not forcar_atualizacao and self.usuarios_cache:
            self._log(f"📦 Usando cache de lista ({len(self.usuarios_cache)} usuários)")
            return self.usuarios_cache

        # Força renovação de credenciais antes de buscar usuários
        self._log("🔄 Verificando credenciais antes da busca...")
        if not self.ensure_mydhas_session(force_renew=forcar_atualizacao):
            self._log("❌ Sessão MyDhas inválida")
            return []

        gen_cfg = self.config.config.get("general", {})
        max_id = gen_cfg.get("max_id_scan", 2000)
        max_fails = gen_cfg.get("max_consecutive_fails", 30)
        pause = gen_cfg.get("pause_between", 0.3)

        self._log("=" * 60)
        self._log(f"🔍 BUSCANDO USUÁRIOS NO MYDHAS (IDs 1 até {max_id})")
        self._log("=" * 60)

        usuarios = []
        falhas_seguidas = 0
        encontrados = 0
        com_cpf = 0
        com_foto = 0

        for person_id in range(1, max_id + 1):
            if self.stop_requested:
                self._log("⏹️ Varredura interrompida")
                break

            user_data = self.buscar_pessoa_por_id(person_id)

            if user_data is None:
                falhas_seguidas += 1
                if falhas_seguidas >= max_fails:
                    self._log(f"   ⏹️ {max_fails} falhas seguidas - encerrando em id={person_id}")
                    break
                continue

            falhas_seguidas = 0
            encontrados += 1

            nome = user_data.get('name', f"Usuário {person_id}")
            cpf_bruto = user_data.get('cpf', '')
            image_path = user_data.get('imagePath')

            if cpf_bruto:
                cpf_limpo = re.sub(r'[^0-9]', '', str(cpf_bruto))
                if len(cpf_limpo) == 11:
                    com_cpf += 1
                    usuario = {
                        'id': person_id,
                        'nome': nome,
                        'cpf': cpf_limpo,
                        'imagePath': image_path
                    }
                    usuarios.append(usuario)
                    
                    if image_path:
                        com_foto += 1
                        self._log(f"   ✅ id={person_id} | {nome[:30]} | CPF {cpf_limpo} | COM FOTO")
                    else:
                        self._log(f"   ℹ️ id={person_id} | {nome[:30]} | CPF {cpf_limpo} | SEM FOTO")
                else:
                    self._log(f"   ⚠️ id={person_id} | {nome[:30]} | CPF inválido: '{cpf_bruto}'")
            else:
                self._log(f"   ℹ️ id={person_id} | {nome[:30]} | SEM CPF")

            time.sleep(pause)

        self._log(f"📊 Varredura: {encontrados} pessoas, {com_cpf} com CPF, {com_foto} com foto")
        self.usuarios_cache = usuarios
        return usuarios

    # ---------- BAIXAR FOTO DO MYDHAS VIA CDN (SEM CACHE) ----------
    def baixar_foto_mydhas(self, image_path: str) -> Optional[bytes]:
        """
        Baixa a foto SEMPRE do CDN via sessão autenticada.
        NUNCA usa cache - sempre a foto mais recente.
        """
        try:
            self._log(f"   ⬇️ Baixando foto do CDN (sempre a mais recente)...")
            
            # Codifica a URL para passar como parâmetro
            encoded_url = urllib.parse.quote(image_path, safe='')
            
            # Usa o endpoint oficial do MyDhas para baixar recursos do CDN
            cdn_url = f"https://app.mydhas.com.br/api/getCdnResource?url={encoded_url}"
            
            # Adiciona timestamp para evitar cache do navegador/CDN
            timestamp = int(time.time())
            cdn_url_with_cache_buster = f"{cdn_url}&_t={timestamp}"
            
            # Usa a sessão autenticada
            response = self.mydhas_session.get(
                cdn_url_with_cache_buster,
                headers={
                    'accept': '*/*',
                    'referer': 'https://app.mydhas.com.br/suporte/registers/person',
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                    'Cache-Control': 'no-cache, no-store, must-revalidate',
                    'Pragma': 'no-cache',
                    'Expires': '0'
                },
                timeout=self.config.config.get("general", {}).get("timeout", 15)
            )
            
            if response.status_code == 200:
                content = response.content
                
                # Verifica se é uma imagem válida
                if content.startswith(b'\xff\xd8\xff') or content.startswith(b'\x89PNG\r\n\x1a\n'):
                    self._log(f"   ✅ Foto baixada ({len(content)} bytes)")
                    return content
                else:
                    # Tenta extrair base64 se for JSON
                    try:
                        texto = content.decode('utf-8', errors='ignore').strip()
                        if texto.startswith('{'):
                            dados = json.loads(texto)
                            # Verifica se tem o campo 'blob' (comum na resposta)
                            if 'blob' in dados:
                                blob = dados['blob']
                                if blob.startswith('data:image'):
                                    blob = blob.split(',', 1)[1]
                                decoded = base64.b64decode(blob)
                                if decoded.startswith(b'\xff\xd8\xff') or decoded.startswith(b'\x89PNG\r\n\x1a\n'):
                                    self._log(f"   ✅ Foto extraída do JSON ({len(decoded)} bytes)")
                                    return decoded
                            # Tenta outros campos comuns
                            for campo in ('image', 'data', 'base64', 'content', 'file'):
                                if campo in dados:
                                    valor = dados[campo]
                                    if isinstance(valor, str):
                                        if valor.startswith('data:image'):
                                            valor = valor.split(',', 1)[1]
                                        try:
                                            decoded = base64.b64decode(valor)
                                            if decoded.startswith(b'\xff\xd8\xff') or decoded.startswith(b'\x89PNG\r\n\x1a\n'):
                                                self._log(f"   ✅ Foto extraída do campo '{campo}' ({len(decoded)} bytes)")
                                                return decoded
                                        except:
                                            pass
                    except:
                        pass
                    
                    self._log(f"   ⚠️ Resposta não é uma imagem válida")
                    return None
            else:
                self._log(f"   ⚠️ Falha ao baixar: status {response.status_code}")
                return None
                
        except Exception as e:
            self._log(f"   ❌ Erro ao baixar foto: {e}")
            return None

    # ---------- CONTROL ID ----------
    def login_controlid(self, base_url: str, username: str, password: str) -> Optional[str]:
        try:
            payload = {"login": username, "password": password}
            resp = requests.post(
                f"{base_url}/login.fcgi",
                json=payload,
                verify=False,
                timeout=self.config.config.get("general", {}).get("timeout", 15)
            )
            if resp.status_code == 200:
                dados = resp.json()
                session = dados.get("session")
                if session:
                    self._log(f"✅ Login Control ID OK - {base_url}")
                    return session
                return None
            self._log(f"❌ Falha login: {resp.status_code}")
            return None
        except Exception as e:
            self._log(f"❌ Erro no login: {e}")
            return None

    def criar_usuarios_controlid(self, base_url: str, session: str, usuarios: List[dict],
                                  batch_size: int = 50) -> tuple:
        if not usuarios:
            return 0, 0

        total_ok = 0
        total_falhas = 0
        pause = self.config.config.get("general", {}).get("pause_between", 0.3)
        timeout = self.config.config.get("general", {}).get("timeout", 15)

        for i in range(0, len(usuarios), batch_size):
            batch = usuarios[i:i+batch_size]
            self._log(f"   Lote {i//batch_size + 1}: {len(batch)} usuários")

            users_values = []
            for u in batch:
                try:
                    id_control = int(u['cpf'])
                except:
                    continue
                users_values.append({
                    "id": id_control,
                    "name": u['nome'],
                    "registration": u['cpf'],  # CPF como matrícula também
                })

            if not users_values:
                continue

            try:
                resp = requests.post(
                    f"{base_url}/create_or_modify_objects.fcgi",
                    params={"session": session},
                    json={"object": "users", "values": users_values},
                    verify=False,
                    timeout=timeout * 2
                )
                if resp.status_code != 200:
                    self._log(f"      ⚠️ Falha: {resp.status_code}")
                    total_falhas += len(batch)
                    continue
                self._log("      ✅ Usuários criados/atualizados")
            except Exception as e:
                self._log(f"      ❌ Erro: {e}")
                total_falhas += len(batch)
                continue

            cpf_values = [{"user_id": int(u['cpf']), "cpf": u['cpf']} 
                          for u in batch if u.get('cpf')]

            if cpf_values:
                try:
                    resp_cpf = requests.post(
                        f"{base_url}/create_objects.fcgi",
                        params={"session": session},
                        json={"object": "c_users", "values": cpf_values},
                        verify=False,
                        timeout=timeout * 2
                    )
                    if resp_cpf.status_code == 200:
                        self._log("      ✅ CPF enviados")
                        total_ok += len(batch)
                    else:
                        self._log(f"      ❌ Falha CPF: {resp_cpf.status_code}")
                        total_falhas += len(batch)
                except Exception as e:
                    self._log(f"      ❌ Erro CPF: {e}")
                    total_falhas += len(batch)
            else:
                total_ok += len(batch)

            time.sleep(pause)

        return total_ok, total_falhas

    def enviar_foto_controlid(self, base_url: str, session: str, user_id: int, foto_bytes: bytes) -> bool:
        try:
            resp = requests.post(
                f"{base_url}/user_set_image.fcgi",
                params={
                    'session': session,
                    'user_id': user_id,
                    'timestamp': int(time.time()),
                    'match': 0
                },
                data=foto_bytes,
                headers={
                    'Accept': 'application/json, text/plain, */*',
                    'Content-Type': 'application/octet-stream',
                    'Origin': base_url,
                    'Referer': f'{base_url}/registration/users',
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
                },
                verify=False,
                timeout=self.config.config.get("general", {}).get("timeout", 15) * 2
            )

            if resp.status_code == 200:
                return True
            else:
                self._log(f"   ❌ Erro ao enviar foto: {resp.status_code}")
                return False

        except Exception as e:
            self._log(f"   ❌ Erro ao enviar foto: {e}")
            return False

    def baixar_afd_controlid(self, base_url: str, session: str, desc: str) -> Optional[str]:
        try:
            self._log(f"📥 Baixando AFD do {desc}...")
            resp = requests.post(
                f"{base_url}/export_afd.fcgi",
                params={"session": session},
                json={},
                verify=False,
                timeout=self.config.config.get("general", {}).get("timeout", 15) * 2
            )
            if resp.status_code == 200 and len(resp.content) > 0:
                nome_arquivo = f"AFD_{desc}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
                caminho = os.path.join(PASTA_PUBLICA, nome_arquivo)
                with open(caminho, "wb") as f:
                    f.write(resp.content)
                self._log(f"✅ AFD salvo ({len(resp.content)} bytes)")
                return caminho
            self._log(f"❌ Falha no download: {resp.status_code}")
            return None
        except Exception as e:
            self._log(f"❌ Erro no download: {e}")
            return None

    def importar_afd_mydhas(self, file_path: str, employee_ids: List[int],
                            start_date: str, end_date: str, options: dict) -> bool:
        if not self.ensure_mydhas_session():
            self._log("❌ Sessão MyDhas inválida")
            return False

        if not os.path.exists(file_path):
            self._log(f"❌ Arquivo não encontrado")
            return False

        self._log(f"📤 Enviando AFD com {len(employee_ids)} funcionários...")

        try:
            files = {'files': (os.path.basename(file_path), open(file_path, 'rb'), 'text/plain')}
            data = []
            for emp_id in employee_ids:
                data.append(('employeeIds', str(emp_id)))
            data.extend([
                ('keepClocking', str(options.get('keep_clocking', True)).lower()),
                ('keepActivities', str(options.get('keep_activities', True)).lower()),
                ('keepSchedules', str(options.get('keep_schedules', True)).lower()),
                ('keepTurnarounds', str(options.get('keep_turnarounds', True)).lower()),
                ('keepAllowances', str(options.get('keep_allowances', True)).lower()),
                ('keepParameters', str(options.get('keep_parameters', True)).lower()),
                ('startDate', start_date),
                ('endDate', end_date),
                ('importFromFile', 'true'),
                ('importFromEquipment', 'false')
            ])

            response = self.mydhas_session.post(
                'https://app.mydhas.com.br/api/import-clocking',
                data=data,
                files=files,
                timeout=self.config.config.get("general", {}).get("timeout", 15) * 3
            )
            files['files'][1].close()

            if response.status_code == 200:
                self._log("✅ AFD importado com sucesso!")
                return True
            else:
                self._log(f"❌ Falha na importação: {response.status_code}")
                return False

        except Exception as e:
            self._log(f"❌ Erro na importação: {e}")
            return False

    # ---------- OPERAÇÕES PRINCIPAIS ----------
    def sincronizar_cadastros(self) -> dict:
        self._log("=" * 60)
        self._log("🔄 SINCRONIZANDO CADASTROS (API MyDhas → Control ID)")
        self._log("=" * 60)

        resultado = {"sucesso": False, "usuarios": 0, "total_ok": 0, "total_falhas": 0, "erro": None}

        # Força renovação de credenciais antes de cada operação
        self._log("🔄 Renovando credenciais para cadastros...")
        if not self.ensure_mydhas_session(force_renew=True):
            resultado["erro"] = "Falha na autenticação MyDhas"
            return resultado

        usuarios = self.buscar_usuarios_mydhas(forcar_atualizacao=True)
        if not usuarios:
            resultado["erro"] = "Nenhum usuário encontrado no MyDhas"
            return resultado

        usuarios_com_cpf = [u for u in usuarios if u.get('cpf')]
        resultado["usuarios"] = len(usuarios_com_cpf)
        
        if not usuarios_com_cpf:
            resultado["erro"] = "Nenhum usuário com CPF encontrado"
            return resultado

        devices = self.config.get_devices()
        if not devices:
            resultado["erro"] = "Nenhum dispositivo configurado"
            return resultado

        for device in devices:
            if self.stop_requested:
                break

            desc = device.get("description", "Desconhecido")
            base_url = device.get("ip", "").rstrip('/')
            if not base_url:
                continue

            self._log(f"\n▶️  Processando: {desc} ({base_url})")

            session_control = self.login_controlid(
                base_url, device.get("user", "Admin"), device.get("password", "SUA_SENHA_AQUI")
            )
            if not session_control:
                resultado["total_falhas"] += len(usuarios_com_cpf)
                continue

            batch_size = self.config.config.get("general", {}).get("batch_size", 50)
            ok, falhas = self.criar_usuarios_controlid(base_url, session_control, usuarios_com_cpf, batch_size)
            resultado["total_ok"] += ok
            resultado["total_falhas"] += falhas
            self._log(f"📊 {desc}: {ok} ok, {falhas} falhas")

        resultado["sucesso"] = resultado["total_ok"] > 0
        self.last_sync_time = datetime.now()
        self.last_status = f"Cadastros: {resultado['total_ok']} ok, {resultado['total_falhas']} falhas"
        return resultado

    def sincronizar_fotos(self) -> dict:
        self._log("=" * 60)
        self._log("📸 SINCRONIZANDO FOTOS (SEMPRE A MAIS RECENTE DO CDN → Control ID)")
        self._log("=" * 60)

        resultado = {"sucesso": False, "total": 0, "ok": 0, "falhas": 0, "sem_foto": 0, "erro": None}

        # Força renovação de credenciais antes de cada operação
        self._log("🔄 Renovando credenciais para fotos...")
        if not self.ensure_mydhas_session(force_renew=True):
            resultado["erro"] = "Falha na autenticação MyDhas"
            return resultado

        # FORÇA atualização da lista de usuários para pegar o imagePath mais recente
        usuarios = self.buscar_usuarios_mydhas(forcar_atualizacao=True)
        if not usuarios:
            resultado["erro"] = "Nenhum usuário encontrado no MyDhas"
            return resultado

        # Filtra usuários com foto
        usuarios_com_foto = [u for u in usuarios if u.get('cpf') and u.get('imagePath')]
        self._log(f"📊 {len(usuarios)} usuários, {len(usuarios_com_foto)} com foto")

        if not usuarios_com_foto:
            resultado["erro"] = "Nenhum usuário com foto encontrada"
            return resultado

        devices = self.config.get_devices()
        if not devices:
            resultado["erro"] = "Nenhum dispositivo configurado"
            return resultado

        for device in devices:
            if self.stop_requested:
                break

            desc = device.get("description", "Desconhecido")
            base_url = device.get("ip", "").rstrip('/')
            if not base_url:
                continue

            self._log(f"\n▶️  Processando: {desc} ({base_url})")

            session_control = self.login_controlid(
                base_url, device.get("user", "Admin"), device.get("password", "SUA_SENHA_AQUI")
            )
            if not session_control:
                resultado["falhas"] += len(usuarios_com_foto)
                continue

            for idx, usuario in enumerate(usuarios_com_foto, 1):
                if self.stop_requested:
                    break

                nome = usuario['nome']
                cpf = usuario['cpf']
                image_path = usuario['imagePath']

                self._log(f"\n[{idx}/{len(usuarios_com_foto)}] 📸 {nome} (CPF: {cpf})")

                # Verifica se o image_path é válido
                if not image_path or not image_path.startswith('http'):
                    self._log(f"   ⚠️ URL da foto inválida: {image_path}")
                    resultado["falhas"] += 1
                    resultado["total"] += 1
                    continue

                # SEMPRE baixa a foto do CDN (nunca usa cache)
                foto_bytes = self.baixar_foto_mydhas(image_path)
                if not foto_bytes:
                    resultado["falhas"] += 1
                    resultado["total"] += 1
                    continue

                try:
                    user_id = int(cpf)
                except ValueError:
                    self._log(f"   ❌ CPF inválido: {cpf}")
                    resultado["falhas"] += 1
                    resultado["total"] += 1
                    continue

                if self.enviar_foto_controlid(base_url, session_control, user_id, foto_bytes):
                    resultado["ok"] += 1
                    self._log(f"   ✅ Foto sincronizada!")
                else:
                    resultado["falhas"] += 1
                    self._log(f"   ❌ Falha ao enviar foto")

                resultado["total"] += 1
                time.sleep(self.config.config.get("general", {}).get("pause_between", 0.3))

        resultado["sucesso"] = resultado["ok"] > 0
        self.last_sync_time = datetime.now()
        self.last_status = f"Fotos: {resultado['ok']} ok, {resultado['falhas']} falhas"
        return resultado

    def executar_ponto(self) -> dict:
        self._log("=" * 60)
        self._log("📥 ENVIANDO AFD PARA O MYDHAS")
        self._log("=" * 60)

        resultado = {"sucesso": False, "dispositivos": [], "importados": 0, "falhas": 0, "erro": None}

        # Força renovação de credenciais antes de cada operação
        self._log("🔄 Renovando credenciais para AFD...")
        if not self.ensure_mydhas_session(force_renew=True):
            resultado["erro"] = "Falha na autenticação MyDhas"
            return resultado

        usuarios = self.buscar_usuarios_mydhas(forcar_atualizacao=True)
        if not usuarios:
            resultado["erro"] = "Nenhum usuário encontrado"
            return resultado

        employee_ids = [u['id'] for u in usuarios if u.get('cpf')]
        self._log(f"📊 {len(employee_ids)} funcionários para importar")

        if not employee_ids:
            resultado["erro"] = "Nenhum funcionário com CPF"
            return resultado

        import_cfg = self.config.get_import_config()
        devices = self.config.get_devices()
        if not devices:
            resultado["erro"] = "Nenhum dispositivo configurado"
            return resultado

        for device in devices:
            if self.stop_requested:
                break

            desc = device.get("description", "Desconhecido")
            base_url = device.get("ip", "").rstrip('/')
            if not base_url:
                continue

            self._log(f"\n▶️  Processando: {desc} ({base_url})")

            session_control = self.login_controlid(
                base_url, device.get("user", "Admin"), device.get("password", "SUA_SENHA_AQUI")
            )
            if not session_control:
                resultado["dispositivos"].append({"desc": desc, "status": "falha_login"})
                resultado["falhas"] += 1
                continue

            arquivo_afd = self.baixar_afd_controlid(base_url, session_control, desc)
            if not arquivo_afd:
                resultado["dispositivos"].append({"desc": desc, "status": "falha_download"})
                resultado["falhas"] += 1
                continue

            sucesso = self.importar_afd_mydhas(
                arquivo_afd,
                employee_ids,
                import_cfg.get("start_date", datetime.now().strftime("%Y-%m-%dT00:00:00")),
                import_cfg.get("end_date", datetime.now().strftime("%Y-%m-%dT23:59:59")),
                import_cfg
            )

            if sucesso:
                resultado["importados"] += 1
                resultado["dispositivos"].append({"desc": desc, "status": "sucesso"})
            else:
                resultado["falhas"] += 1
                resultado["dispositivos"].append({"desc": desc, "status": "falha_importacao"})

        resultado["sucesso"] = resultado["importados"] > 0
        self.last_sync_time = datetime.now()
        self.last_status = f"Ponto: {resultado['importados']} importados, {resultado['falhas']} falhas"
        return resultado

    def executar_completo(self) -> dict:
        self._log("🚀 EXECUTANDO PROCESSO COMPLETO (APENAS API - SEM CACHE)")
        self._log(f"🔄 Renovação de credenciais ativada para esta execução")
        
        resultado = {"sucesso": False, "cadastros": None, "fotos": None, "ponto": None, "erro": None}

        self._log("\n" + "=" * 60)
        self._log("FASE 1: SINCRONIZAR CADASTROS (API → Control ID)")
        self._log("=" * 60)
        res_cad = self.sincronizar_cadastros()
        resultado["cadastros"] = res_cad
        if self.stop_requested:
            resultado["erro"] = "Operação interrompida"
            return resultado

        self._log("\n" + "=" * 60)
        self._log("FASE 2: SINCRONIZAR FOTOS (SEMPRE A MAIS RECENTE DO CDN → Control ID)")
        self._log("=" * 60)
        res_fotos = self.sincronizar_fotos()
        resultado["fotos"] = res_fotos
        if self.stop_requested:
            resultado["erro"] = "Operação interrompida"
            return resultado

        self._log("\n" + "=" * 60)
        self._log("FASE 3: ENVIAR AFD (Control ID → MyDhas API)")
        self._log("=" * 60)
        res_ponto = self.executar_ponto()
        resultado["ponto"] = res_ponto

        resultado["sucesso"] = res_cad.get("sucesso", False)
        self._log("\n" + "=" * 60)
        self._log("🏁 PROCESSO COMPLETO FINALIZADO")
        self._log(f"🔑 Próxima renovação de credenciais em 1 hora")
        return resultado

# ============================================================
# APLICAÇÃO GUI (SIMPLIFICADA - APENAS API)
# ============================================================
class SyncApp:
    def __init__(self, root):
        self.root = root
        self.root.title("🔄 Sincronizador Control ID ↔ MyDhas (SEM CACHE)")
        self.root.geometry("1100x700")
        self.root.minsize(900, 600)

        self.config = ConfigManager()
        self.sync = SyncManager(self.config)
        self.sync.log_queue = queue.Queue()

        self.auto_sync_timer = None
        self.auto_sync_enabled = False
        self.current_task = None
        self.device_edit_index = None

        self._create_widgets()
        self._load_config_to_ui()
        self._poll_log_queue()
        self._load_auto_sync_state()
        self._update_status("Pronto")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _create_widgets(self):
        header = ttk.Frame(self.root)
        header.pack(fill=tk.X, padx=10, pady=5)
        ttk.Label(header, text="🔄 Sincronizador Control ID ↔ MyDhas (SEM CACHE)",
                  font=("Arial", 14, "bold")).pack(side=tk.LEFT)
        ttk.Label(header, text="v7.0 - Com Renovação de Credenciais", font=("Arial", 10)).pack(side=tk.RIGHT)
        ttk.Separator(self.root, orient='horizontal').pack(fill=tk.X, padx=10)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        self.tab_devices = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_devices, text="📟 Dispositivos")
        self._create_tab_devices()

        self.tab_config = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_config, text="⚙️ Configurações")
        self._create_tab_config()

        self.tab_log = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_log, text="📋 Log")
        self._create_tab_log()

        action_frame = ttk.Frame(self.root)
        action_frame.pack(fill=tk.X, padx=10, pady=5)

        ttk.Button(action_frame, text="🔄 Cadastros", command=self._run_sync_cadastros, width=15).pack(side=tk.LEFT, padx=2)
        ttk.Button(action_frame, text="📸 Fotos (S3)", command=self._run_sync_fotos, width=15).pack(side=tk.LEFT, padx=2)
        ttk.Button(action_frame, text="📥 AFD (Ponto)", command=self._run_executar_ponto, width=18).pack(side=tk.LEFT, padx=2)
        ttk.Button(action_frame, text="🚀 Completo", command=self._run_executar_completo, width=18).pack(side=tk.LEFT, padx=2)

        ttk.Separator(action_frame, orient='vertical').pack(side=tk.LEFT, padx=10, fill=tk.Y)

        self.auto_sync_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(action_frame, text="Auto-sync", variable=self.auto_sync_var, command=self._toggle_auto_sync).pack(side=tk.LEFT, padx=5)
        ttk.Label(action_frame, text="Intervalo:").pack(side=tk.LEFT, padx=(10, 2))
        self.interval_var = tk.StringVar(value="1")
        ttk.Spinbox(action_frame, from_=1, to=24, width=4, textvariable=self.interval_var, command=self._on_interval_change).pack(side=tk.LEFT)
        ttk.Label(action_frame, text="h").pack(side=tk.LEFT)

        # Botão para renovar credenciais manualmente
        ttk.Button(action_frame, text="🔄 Renovar Creds", command=self._renew_credentials, width=15).pack(side=tk.LEFT, padx=10)

        self.stop_btn = ttk.Button(action_frame, text="⏹ Parar", command=self._stop_task, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.RIGHT, padx=5)

        status_frame = ttk.Frame(self.root)
        status_frame.pack(fill=tk.X, padx=10, pady=(0, 5))
        self.status_label = ttk.Label(status_frame, text="Pronto", relief=tk.SUNKEN, anchor=tk.W)
        self.status_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.time_label = ttk.Label(status_frame, text="", relief=tk.SUNKEN, width=25)
        self.time_label.pack(side=tk.RIGHT)
        self._update_time_label()

    def _create_tab_devices(self):
        # ... (mesmo código anterior - mantido por brevidade)
        frame = self.tab_devices
        list_frame = ttk.LabelFrame(frame, text="📟 Dispositivos Control ID", padding=5)
        list_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 5))

        tree_frame = ttk.Frame(list_frame)
        tree_frame.pack(fill=tk.BOTH, expand=True)
        columns = ("id", "descricao", "ip", "usuario")
        self.device_tree = ttk.Treeview(tree_frame, columns=columns, show="headings", height=12)
        self.device_tree.heading("id", text="ID")
        self.device_tree.heading("descricao", text="Descrição")
        self.device_tree.heading("ip", text="IP / URL")
        self.device_tree.heading("usuario", text="Usuário")
        self.device_tree.column("id", width=40)
        self.device_tree.column("descricao", width=150)
        self.device_tree.column("ip", width=250)
        self.device_tree.column("usuario", width=100)
        scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.device_tree.yview)
        self.device_tree.configure(yscrollcommand=scroll.set)
        self.device_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        btn_frame = ttk.Frame(list_frame)
        btn_frame.pack(fill=tk.X, pady=5)
        ttk.Button(btn_frame, text="➕ Adicionar", command=self._device_add).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="✏️ Editar", command=self._device_edit).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="🗑️ Remover", command=self._device_delete).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="⬆️ Subir", command=self._device_up).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="⬇️ Descer", command=self._device_down).pack(side=tk.LEFT, padx=2)
        self.device_tree.bind("<Double-1>", lambda e: self._device_edit())

        form_frame = ttk.LabelFrame(frame, text="✏️ Editar Dispositivo", padding=10)
        form_frame.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True, padx=(5, 0))
        ttk.Label(form_frame, text="Descrição:").grid(row=0, column=0, sticky=tk.W, pady=3)
        self.dev_desc_var = tk.StringVar()
        ttk.Entry(form_frame, textvariable=self.dev_desc_var, width=30).grid(row=0, column=1, sticky=tk.W, pady=3, padx=(5, 0))
        ttk.Label(form_frame, text="IP / URL:").grid(row=1, column=0, sticky=tk.W, pady=3)
        self.dev_ip_var = tk.StringVar()
        ttk.Entry(form_frame, textvariable=self.dev_ip_var, width=30).grid(row=1, column=1, sticky=tk.W, pady=3, padx=(5, 0))
        ttk.Label(form_frame, text="Usuário:").grid(row=2, column=0, sticky=tk.W, pady=3)
        self.dev_user_var = tk.StringVar(value="Admin")
        ttk.Entry(form_frame, textvariable=self.dev_user_var, width=30).grid(row=2, column=1, sticky=tk.W, pady=3, padx=(5, 0))
        ttk.Label(form_frame, text="Senha:").grid(row=3, column=0, sticky=tk.W, pady=3)
        self.dev_pass_var = tk.StringVar(value="Admin")
        ttk.Entry(form_frame, textvariable=self.dev_pass_var, width=30, show="•").grid(row=3, column=1, sticky=tk.W, pady=3, padx=(5, 0))
        form_btn_frame = ttk.Frame(form_frame)
        form_btn_frame.grid(row=4, column=0, columnspan=2, pady=10)
        self.dev_form_btn = ttk.Button(form_btn_frame, text="💾 Salvar", command=self._device_save)
        self.dev_form_btn.pack(side=tk.LEFT, padx=5)
        ttk.Button(form_btn_frame, text="❌ Cancelar", command=self._device_clear_form).pack(side=tk.LEFT, padx=5)
        self.dev_edit_id_var = tk.StringVar(value="")
        ttk.Label(form_frame, textvariable=self.dev_edit_id_var, font=("Arial", 8, "italic")).grid(row=5, column=0, columnspan=2, pady=2)
        self._refresh_device_list()

    def _refresh_device_list(self):
        for item in self.device_tree.get_children():
            self.device_tree.delete(item)
        for dev in self.config.get_devices():
            self.device_tree.insert("", tk.END, values=(
                dev.get("id", ""), dev.get("description", ""), dev.get("ip", ""), dev.get("user", "")
            ))

    def _device_add(self):
        self.dev_edit_id_var.set("🔵 Novo dispositivo")
        self.dev_desc_var.set("")
        self.dev_ip_var.set("http://")
        self.dev_user_var.set("Admin")
        self.dev_pass_var.set("Admin")
        self.device_edit_index = None
        self.dev_form_btn.config(text="➕ Adicionar")

    def _device_edit(self):
        selection = self.device_tree.selection()
        if not selection:
            messagebox.showinfo("Aviso", "Selecione um dispositivo para editar.")
            return
        item = selection[0]
        values = self.device_tree.item(item, "values")
        if not values:
            return
        dev_id = values[0]
        devices = self.config.get_devices()
        for i, dev in enumerate(devices):
            if str(dev.get("id", "")) == str(dev_id):
                self.device_edit_index = i
                self.dev_edit_id_var.set(f"✏️ Editando: {dev.get('description', '')}")
                self.dev_desc_var.set(dev.get("description", ""))
                self.dev_ip_var.set(dev.get("ip", ""))
                self.dev_user_var.set(dev.get("user", "Admin"))
                self.dev_pass_var.set(dev.get("password", "SUA_SENHA_AQUI"))
                self.dev_form_btn.config(text="💾 Atualizar")
                break

    def _device_save(self):
        desc = self.dev_desc_var.get().strip()
        ip = self.dev_ip_var.get().strip()
        user = self.dev_user_var.get().strip()
        password = self.dev_pass_var.get().strip()
        if not desc or not ip:
            messagebox.showwarning("Aviso", "Preencha a descrição e o IP/URL.")
            return
        devices = self.config.get_devices()
        if self.device_edit_index is not None and 0 <= self.device_edit_index < len(devices):
            devices[self.device_edit_index] = {
                "id": devices[self.device_edit_index].get("id", f"device_{len(devices)+1}"),
                "description": desc, "ip": ip, "user": user or "Admin", "password": password or "Admin"
            }
        else:
            new_id = f"device_{len(devices) + 1}"
            devices.append({"id": new_id, "description": desc, "ip": ip, "user": user or "Admin", "password": password or "Admin"})
        self.config.set_devices(devices)
        self._refresh_device_list()
        self._device_clear_form()
        self._update_status("Dispositivo salvo com sucesso!")

    def _device_clear_form(self):
        self.dev_edit_id_var.set("")
        self.dev_desc_var.set("")
        self.dev_ip_var.set("")
        self.dev_user_var.set("Admin")
        self.dev_pass_var.set("Admin")
        self.device_edit_index = None
        self.dev_form_btn.config(text="💾 Salvar")

    def _device_delete(self):
        selection = self.device_tree.selection()
        if not selection:
            return
        if not messagebox.askyesno("Confirmar", "Remover dispositivo?"):
            return
        item = selection[0]
        values = self.device_tree.item(item, "values")
        if not values:
            return
        dev_id = values[0]
        devices = self.config.get_devices()
        devices = [d for d in devices if str(d.get("id", "")) != str(dev_id)]
        self.config.set_devices(devices)
        self._refresh_device_list()
        self._device_clear_form()

    def _device_up(self):
        selection = self.device_tree.selection()
        if not selection or len(selection) != 1:
            return
        item = selection[0]
        values = self.device_tree.item(item, "values")
        if not values:
            return
        dev_id = values[0]
        devices = self.config.get_devices()
        for i, d in enumerate(devices):
            if str(d.get("id", "")) == str(dev_id) and i > 0:
                devices[i], devices[i-1] = devices[i-1], devices[i]
                self.config.set_devices(devices)
                self._refresh_device_list()
                break

    def _device_down(self):
        selection = self.device_tree.selection()
        if not selection or len(selection) != 1:
            return
        item = selection[0]
        values = self.device_tree.item(item, "values")
        if not values:
            return
        dev_id = values[0]
        devices = self.config.get_devices()
        for i, d in enumerate(devices):
            if str(d.get("id", "")) == str(dev_id) and i < len(devices) - 1:
                devices[i], devices[i+1] = devices[i+1], devices[i]
                self.config.set_devices(devices)
                self._refresh_device_list()
                break

    def _create_tab_config(self):
        frame = self.tab_config
        inner = ttk.Notebook(frame)
        inner.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)

        # Aba MyDhas
        tab_mydhas = ttk.Frame(inner)
        inner.add(tab_mydhas, text="MyDhas (API)")
        mydhas_frame = ttk.LabelFrame(tab_mydhas, text="🔑 Credenciais MyDhas", padding=15)
        mydhas_frame.pack(fill=tk.X, padx=10, pady=10)
        ttk.Label(mydhas_frame, text="Usuário:").grid(row=0, column=0, sticky=tk.W, pady=5)
        self.mydhas_user_var = tk.StringVar()
        ttk.Entry(mydhas_frame, textvariable=self.mydhas_user_var, width=40).grid(row=0, column=1, padx=10, pady=5)
        ttk.Label(mydhas_frame, text="Senha:").grid(row=1, column=0, sticky=tk.W, pady=5)
        self.mydhas_pass_var = tk.StringVar()
        ttk.Entry(mydhas_frame, textvariable=self.mydhas_pass_var, width=40, show="•").grid(row=1, column=1, padx=10, pady=5)
        ttk.Label(mydhas_frame, text="Empresa:").grid(row=2, column=0, sticky=tk.W, pady=5)
        self.mydhas_company_var = tk.StringVar()
        ttk.Entry(mydhas_frame, textvariable=self.mydhas_company_var, width=40).grid(row=2, column=1, padx=10, pady=5)
        
        cred_frame = ttk.Frame(mydhas_frame)
        cred_frame.grid(row=3, column=0, columnspan=2, pady=10)
        ttk.Button(cred_frame, text="💾 Salvar MyDhas", command=self._save_mydhas).pack(side=tk.LEFT, padx=5)
        
        # Opção de renovação automática de credenciais
        self.renew_creds_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(cred_frame, text="Renovar credenciais a cada execução", 
                       variable=self.renew_creds_var, command=self._save_renew_creds).pack(side=tk.LEFT, padx=20)

        # Aba Importação AFD
        tab_import = ttk.Frame(inner)
        inner.add(tab_import, text="Importação AFD")
        import_frame = ttk.LabelFrame(tab_import, text="📥 Configurações de Importação", padding=15)
        import_frame.pack(fill=tk.X, padx=10, pady=10)
        ttk.Label(import_frame, text="Data Início:").grid(row=0, column=0, sticky=tk.W, pady=5)
        self.imp_start_var = tk.StringVar()
        ttk.Entry(import_frame, textvariable=self.imp_start_var, width=30).grid(row=0, column=1, padx=10, pady=5)
        ttk.Button(import_frame, text="📅", width=3, command=lambda: self._pick_date(self.imp_start_var)).grid(row=0, column=2)
        ttk.Label(import_frame, text="Data Fim:").grid(row=1, column=0, sticky=tk.W, pady=5)
        self.imp_end_var = tk.StringVar()
        ttk.Entry(import_frame, textvariable=self.imp_end_var, width=30).grid(row=1, column=1, padx=10, pady=5)
        ttk.Button(import_frame, text="📅", width=3, command=lambda: self._pick_date(self.imp_end_var)).grid(row=1, column=2)
        ttk.Button(import_frame, text="📆 Mês Corrente", command=self._set_current_month).grid(row=2, column=0, columnspan=3, pady=10)

        cb_frame = ttk.LabelFrame(import_frame, text="Manter dados existentes", padding=10)
        cb_frame.grid(row=3, column=0, columnspan=3, pady=10, sticky=tk.W)
        self.imp_keep_clocking = tk.BooleanVar(value=True)
        self.imp_keep_activities = tk.BooleanVar(value=True)
        self.imp_keep_schedules = tk.BooleanVar(value=True)
        self.imp_keep_turnarounds = tk.BooleanVar(value=True)
        self.imp_keep_allowances = tk.BooleanVar(value=True)
        self.imp_keep_parameters = tk.BooleanVar(value=True)
        ttk.Checkbutton(cb_frame, text="Marcações", variable=self.imp_keep_clocking).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(cb_frame, text="Atividades", variable=self.imp_keep_activities).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(cb_frame, text="Escalas", variable=self.imp_keep_schedules).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(cb_frame, text="Turnos", variable=self.imp_keep_turnarounds).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(cb_frame, text="Adicionais", variable=self.imp_keep_allowances).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(cb_frame, text="Parâmetros", variable=self.imp_keep_parameters).pack(side=tk.LEFT, padx=10)
        ttk.Button(import_frame, text="💾 Salvar Importação", command=self._save_import).grid(row=4, column=0, columnspan=3, pady=15)

        # Aba Geral
        tab_general = ttk.Frame(inner)
        inner.add(tab_general, text="Geral")
        general_frame = ttk.LabelFrame(tab_general, text="⚙️ Configurações Gerais", padding=15)
        general_frame.pack(fill=tk.X, padx=10, pady=10)
        ttk.Label(general_frame, text="Lote:").grid(row=0, column=0, sticky=tk.W, pady=5)
        self.gen_batch_var = tk.StringVar(value="50")
        ttk.Spinbox(general_frame, from_=10, to=200, width=10, textvariable=self.gen_batch_var).grid(row=0, column=1, padx=10, pady=5)
        ttk.Label(general_frame, text="Pausa (s):").grid(row=1, column=0, sticky=tk.W, pady=5)
        self.gen_pause_var = tk.StringVar(value="0.3")
        ttk.Spinbox(general_frame, from_=0.1, to=5, increment=0.1, width=10, textvariable=self.gen_pause_var).grid(row=1, column=1, padx=10, pady=5)
        ttk.Label(general_frame, text="Timeout (s):").grid(row=2, column=0, sticky=tk.W, pady=5)
        self.gen_timeout_var = tk.StringVar(value="15")
        ttk.Spinbox(general_frame, from_=5, to=120, width=10, textvariable=self.gen_timeout_var).grid(row=2, column=1, padx=10, pady=5)

        ttk.Separator(general_frame, orient='horizontal').grid(row=3, column=0, columnspan=2, sticky=tk.EW, pady=10)
        ttk.Label(general_frame, text="🔍 Varredura de usuários (getById)", font=("Arial", 9, "bold")).grid(row=4, column=0, columnspan=2, sticky=tk.W, pady=(0,5))
        ttk.Label(general_frame, text="Maior id a testar:").grid(row=5, column=0, sticky=tk.W, pady=5)
        self.gen_max_id_var = tk.StringVar(value="2000")
        ttk.Spinbox(general_frame, from_=10, to=100000, width=10, textvariable=self.gen_max_id_var).grid(row=5, column=1, padx=10, pady=5)
        ttk.Label(general_frame, text="Parar após X falhas seguidas:").grid(row=6, column=0, sticky=tk.W, pady=5)
        self.gen_max_fails_var = tk.StringVar(value="30")
        ttk.Spinbox(general_frame, from_=5, to=500, width=10, textvariable=self.gen_max_fails_var).grid(row=6, column=1, padx=10, pady=5)

        ttk.Button(general_frame, text="💾 Salvar Gerais", command=self._save_general).grid(row=7, column=0, columnspan=2, pady=15)

    def _pick_date(self, target_var):
        current = None
        try:
            if target_var.get():
                current = datetime.strptime(target_var.get()[:19], "%Y-%m-%dT%H:%M:%S")
        except:
            pass
        picker = DatePicker(self.root, current)
        selected = picker.get_date()
        if selected:
            if target_var == self.imp_start_var:
                selected = selected.replace(hour=0, minute=0, second=0)
            else:
                selected = selected.replace(hour=23, minute=59, second=59)
            target_var.set(selected.strftime("%Y-%m-%dT%H:%M:%S"))

    def _set_current_month(self):
        now = datetime.now()
        first_day = datetime(now.year, now.month, 1, 0, 0, 0)
        if now.month == 12:
            last_day = datetime(now.year+1, 1, 1, 0, 0, 0) - timedelta(seconds=1)
        else:
            last_day = datetime(now.year, now.month+1, 1, 0, 0, 0) - timedelta(seconds=1)
        self.imp_start_var.set(first_day.strftime("%Y-%m-%dT%H:%M:%S"))
        self.imp_end_var.set(last_day.strftime("%Y-%m-%dT%H:%M:%S"))

    def _load_config_to_ui(self):
        myd = self.config.get_mydhas()
        self.mydhas_user_var.set(myd.get("username", ""))
        self.mydhas_pass_var.set(myd.get("password", ""))
        self.mydhas_company_var.set(myd.get("company", ""))

        # Carrega configuração de renovação de credenciais
        auto_cfg = self.config.get_auto_sync()
        self.renew_creds_var.set(auto_cfg.get("renew_credentials", True))

        imp = self.config.get_import_config()
        self.imp_start_var.set(imp.get("start_date", ""))
        self.imp_end_var.set(imp.get("end_date", ""))
        self.imp_keep_clocking.set(imp.get("keep_clocking", True))
        self.imp_keep_activities.set(imp.get("keep_activities", True))
        self.imp_keep_schedules.set(imp.get("keep_schedules", True))
        self.imp_keep_turnarounds.set(imp.get("keep_turnarounds", True))
        self.imp_keep_allowances.set(imp.get("keep_allowances", True))
        self.imp_keep_parameters.set(imp.get("keep_parameters", True))

        gen = self.config.config.get("general", {})
        self.gen_batch_var.set(str(gen.get("batch_size", 50)))
        self.gen_pause_var.set(str(gen.get("pause_between", 0.3)))
        self.gen_timeout_var.set(str(gen.get("timeout", 15)))
        self.gen_max_id_var.set(str(gen.get("max_id_scan", 2000)))
        self.gen_max_fails_var.set(str(gen.get("max_consecutive_fails", 30)))

    def _save_mydhas(self):
        self.config.set_mydhas({
            "username": self.mydhas_user_var.get().strip(),
            "password": self.mydhas_pass_var.get().strip(),
            "company": self.mydhas_company_var.get().strip()
        })
        self._update_status("✅ MyDhas salvo!")

    def _save_renew_creds(self):
        auto_cfg = self.config.get_auto_sync()
        auto_cfg["renew_credentials"] = self.renew_creds_var.get()
        self.config.set_auto_sync(auto_cfg)
        self._update_status("✅ Configuração de renovação salva!")

    def _save_import(self):
        self.config.set_import_config({
            "start_date": self.imp_start_var.get().strip(),
            "end_date": self.imp_end_var.get().strip(),
            "keep_clocking": self.imp_keep_clocking.get(),
            "keep_activities": self.imp_keep_activities.get(),
            "keep_schedules": self.imp_keep_schedules.get(),
            "keep_turnarounds": self.imp_keep_turnarounds.get(),
            "keep_allowances": self.imp_keep_allowances.get(),
            "keep_parameters": self.imp_keep_parameters.get()
        })
        self._update_status("✅ Importação salva!")

    def _save_general(self):
        try:
            batch = int(self.gen_batch_var.get())
            pause = float(self.gen_pause_var.get())
            timeout = int(self.gen_timeout_var.get())
            max_id = int(self.gen_max_id_var.get())
            max_fails = int(self.gen_max_fails_var.get())
        except ValueError:
            messagebox.showerror("Erro", "Valores inválidos.")
            return
        self.config.config["general"] = {
            "batch_size": batch,
            "pause_between": pause,
            "timeout": timeout,
            "max_id_scan": max_id,
            "max_consecutive_fails": max_fails
        }
        self.config.save()
        self._update_status("✅ Gerais salvas!")

    def _create_tab_log(self):
        frame = self.tab_log
        self.log_text = scrolledtext.ScrolledText(frame, wrap=tk.WORD, font=("Consolas", 9))
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        self.log_text.tag_config("ERROR", foreground="red")
        self.log_text.tag_config("WARNING", foreground="orange")
        self.log_text.tag_config("SUCCESS", foreground="green")
        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill=tk.X, padx=5, pady=5)
        ttk.Button(btn_frame, text="🗑️ Limpar", command=self._clear_log).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="📋 Copiar", command=self._copy_log).pack(side=tk.LEFT, padx=2)
        ttk.Button(btn_frame, text="📂 Abrir", command=self._open_log_file).pack(side=tk.LEFT, padx=2)

    def _clear_log(self):
        self.log_text.delete(1.0, tk.END)
        try:
            open(LOG_FILE, "w", encoding="utf-8").close()
        except:
            pass

    def _copy_log(self):
        content = self.log_text.get(1.0, tk.END)
        self.root.clipboard_clear()
        self.root.clipboard_append(content)

    def _open_log_file(self):
        if os.path.exists(LOG_FILE):
            if sys.platform == "win32":
                os.startfile(LOG_FILE)
            elif sys.platform == "darwin":
                os.system(f"open {LOG_FILE}")
            else:
                os.system(f"xdg-open {LOG_FILE}")

    def _poll_log_queue(self):
        try:
            while True:
                msg = self.sync.log_queue.get_nowait()
                self._append_log(msg)
        except queue.Empty:
            pass
        self.root.after(200, self._poll_log_queue)

    def _append_log(self, msg):
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        if "❌" in msg or "Erro" in msg:
            last = self.log_text.index("end-2l")
            self.log_text.tag_add("ERROR", last, "end-1c")
        elif "⚠️" in msg:
            last = self.log_text.index("end-2l")
            self.log_text.tag_add("WARNING", last, "end-1c")
        elif "✅" in msg:
            last = self.log_text.index("end-2l")
            self.log_text.tag_add("SUCCESS", last, "end-1c")

    def _update_status(self, msg):
        self.status_label.config(text=msg)
        self.sync.last_status = msg
        self.root.update_idletasks()

    def _update_time_label(self):
        self.time_label.config(text=f"🕐 {datetime.now().strftime('%H:%M:%S')}")
        self.root.after(1000, self._update_time_label)

    def _set_buttons_enabled(self, enabled):
        state = tk.NORMAL if enabled else tk.DISABLED
        for child in self.root.winfo_children():
            if isinstance(child, ttk.Frame):
                for btn in child.winfo_children():
                    if isinstance(btn, ttk.Button) and btn not in [self.stop_btn]:
                        try:
                            btn.config(state=state)
                        except:
                            pass
        self.stop_btn.config(state=tk.NORMAL if not enabled else tk.DISABLED)

    def _run_task(self, task_func, task_name):
        if self.current_task and self.current_task.is_alive():
            messagebox.showinfo("Aviso", "Já existe uma tarefa em execução.")
            return
        self._set_buttons_enabled(False)
        self._update_status(f"⏳ Executando: {task_name}...")
        self.sync.stop_requested = False
        self.sync.is_running = True
        result_queue = queue.Queue()

        def wrapper():
            try:
                result = task_func()
                result_queue.put(result)
            except Exception as e:
                result_queue.put({"erro": str(e), "sucesso": False})
            finally:
                self.sync.is_running = False

        self.current_task = threading.Thread(target=wrapper, daemon=True)
        self.current_task.start()
        self._monitor_task(result_queue, task_name)

    def _monitor_task(self, result_queue, task_name):
        if self.current_task and self.current_task.is_alive():
            self.root.after(500, lambda: self._monitor_task(result_queue, task_name))
            return
        self._set_buttons_enabled(True)
        self.sync.is_running = False
        try:
            result = result_queue.get_nowait()
            if result and result.get("sucesso", False):
                self._update_status(f"✅ {task_name} concluído com sucesso!")
            else:
                erro = result.get("erro", "Erro desconhecido") if result else "Sem resultado"
                self._update_status(f"❌ {task_name} falhou: {erro}")
        except queue.Empty:
            self._update_status(f"⚠️ {task_name} concluído sem resultado.")
        self.current_task = None

    def _stop_task(self):
        if self.current_task and self.current_task.is_alive():
            self.sync.stop_requested = True
            self._update_status("⏹️ Interrompendo...")
            self.stop_btn.config(state=tk.DISABLED)

    def _renew_credentials(self):
        """Renova as credenciais manualmente"""
        self._update_status("🔄 Renovando credenciais manualmente...")
        if self.sync.ensure_mydhas_session(force_renew=True):
            self._update_status("✅ Credenciais renovadas com sucesso!")
        else:
            self._update_status("❌ Falha ao renovar credenciais")

    def _run_sync_cadastros(self):
        self._run_task(self.sync.sincronizar_cadastros, "Sincronização de Cadastros")

    def _run_executar_ponto(self):
        self._run_task(self.sync.executar_ponto, "Envio de AFD (Ponto)")

    def _run_sync_fotos(self):
        self._run_task(self.sync.sincronizar_fotos, "Sincronização de Fotos (SEMPRE ATUALIZADA)")

    def _run_executar_completo(self):
        self._run_task(self.sync.executar_completo, "Processo Completo")

    def _load_auto_sync_state(self):
        auto = self.config.get_auto_sync()
        self.auto_sync_var.set(auto.get("enabled", False))
        self.interval_var.set(str(auto.get("interval_hours", 1)))
        if auto.get("enabled", False):
            self._start_auto_sync()

    def _toggle_auto_sync(self):
        enabled = self.auto_sync_var.get()
        interval = int(self.interval_var.get() or 1)
        if enabled:
            self._start_auto_sync()
        else:
            self._stop_auto_sync()
        self.config.set_auto_sync({"enabled": enabled, "interval_hours": interval, "renew_credentials": self.renew_creds_var.get()})

    def _on_interval_change(self):
        if self.auto_sync_var.get():
            self._stop_auto_sync()
            self._start_auto_sync()
            interval = int(self.interval_var.get() or 1)
            self.config.set_auto_sync({"enabled": True, "interval_hours": interval, "renew_credentials": self.renew_creds_var.get()})

    def _start_auto_sync(self):
        if self.auto_sync_timer:
            self.root.after_cancel(self.auto_sync_timer)
        self.auto_sync_enabled = True
        self._schedule_auto_sync()
        self._update_status("🔄 Auto-sync ativado - executará a cada 1 hora com credenciais renovadas")

    def _stop_auto_sync(self):
        self.auto_sync_enabled = False
        if self.auto_sync_timer:
            self.root.after_cancel(self.auto_sync_timer)
            self.auto_sync_timer = None
        self._update_status("⏹️ Auto-sync desativado")

    def _schedule_auto_sync(self):
        if not self.auto_sync_enabled:
            return
        interval = int(self.interval_var.get() or 1)
        delay_ms = interval * 60 * 60 * 1000
        self.auto_sync_timer = self.root.after(delay_ms, self._execute_auto_sync)
        self._update_status(f"⏰ Próximo auto-sync em {interval} hora(s) com renovação de credenciais")

    def _execute_auto_sync(self):
        if not self.auto_sync_enabled:
            return
        if self.current_task and self.current_task.is_alive():
            self._schedule_auto_sync()
            return
        self._update_status("🔄 Auto-sync: executando com renovação de credenciais...")
        
        # Força renovação de credenciais antes do auto-sync
        if self.renew_creds_var.get():
            self._update_status("🔄 Renovando credenciais para auto-sync...")
            self.sync.ensure_mydhas_session(force_renew=True)
        
        self._run_task(self.sync.executar_completo, "Auto-sync")
        self._schedule_auto_sync()

    def _on_close(self):
        if self.current_task and self.current_task.is_alive():
            if not messagebox.askyesno("Confirmar", "Tarefa em execução. Sair?"):
                return
            self.sync.stop_requested = True
            time.sleep(0.5)
        self._stop_auto_sync()
        self.root.destroy()
        sys.exit(0)

# ============================================================
# MAIN
# ============================================================
def main():
    root = tk.Tk()
    app = SyncApp(root)
    root.mainloop()

if __name__ == "__main__":
    main()
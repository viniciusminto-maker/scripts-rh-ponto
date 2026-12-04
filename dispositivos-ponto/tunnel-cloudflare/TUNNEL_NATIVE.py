#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import requests
import threading
import time
import json
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from dataclasses import dataclass, asdict, field
from typing import List, Optional, Dict, Any
import webbrowser
import os
import subprocess
import re
import sys
import platform
from enum import Enum
from collections import deque
from datetime import datetime, timedelta

CONFIG_FILE = "tunnel_config.json"

# ================== CONTROLE DE TAXA (RATE LIMITING) ==================
class RateLimiter:
    """Controla a taxa de requisições para a API"""
    def __init__(self, max_requests_per_minute=10):
        self.max_requests = max_requests_per_minute
        self.requests = deque()
        self.lock = threading.Lock()
    
    def wait_if_needed(self):
        """Espera se necessário para respeitar o limite de taxa"""
        with self.lock:
            now = datetime.now()
            # Remove requisições mais antigas que 1 minuto
            while self.requests and (now - self.requests[0]) > timedelta(minutes=1):
                self.requests.popleft()
            
            # Se atingiu o limite, espera
            if len(self.requests) >= self.max_requests:
                oldest = self.requests[0]
                wait_time = (oldest + timedelta(minutes=1) - now).total_seconds()
                if wait_time > 0:
                    return wait_time
            
            # Registra a requisição
            self.requests.append(now)
            return 0

# ================== PROVEDORES DE TÚNEL ==================
class TunnelProvider(Enum):
    LOCALHOST_RUN = "localhost.run"
    NGROK = "ngrok"
    SERVEO = "serveo"

@dataclass
class TunnelConfig:
    provider: TunnelProvider
    name: str
    command_template: List[str]
    url_patterns: List[str]
    requires_auth: bool = False
    auth_command: Optional[List[str]] = None
    default_port: str = "80"
    requires_token: bool = False
    token_env_var: Optional[str] = None
    priority: int = 0
    timeout: int = 30
    requires_ssh: bool = True

# ================== CONFIGURAÇÕES DOS PROVEDORES ==================
TUNNEL_PROVIDERS = {
    TunnelProvider.LOCALHOST_RUN: TunnelConfig(
        provider=TunnelProvider.LOCALHOST_RUN,
        name="localhost.run",
        command_template=[
            "ssh", "-R", "{port}:{local_ip}:{local_port}",
            "-o", "StrictHostKeyChecking=no",
            "-o", "ServerAliveInterval=60",
            "localhost.run"
        ],
        url_patterns=[
            r'https?://[a-zA-Z0-9-]+\.localhost\.run',
            r'https?://[a-zA-Z0-9-]+\.lhr\.life'
        ],
        priority=0,
        timeout=30,
        requires_ssh=True
    ),
    TunnelProvider.NGROK: TunnelConfig(
        provider=TunnelProvider.NGROK,
        name="ngrok",
        command_template=[
            "ngrok", "http", "{local_port}",
            "--host-header=rewrite"
        ],
        url_patterns=[
            r'https?://[a-zA-Z0-9-]+\.ngrok\.io',
            r'https?://[a-zA-Z0-9-]+\.ngrok-free\.app'
        ],
        requires_auth=True,
        auth_command=["ngrok", "config", "add-authtoken", "{token}"],
        priority=1,
        timeout=30,
        requires_ssh=False
    ),
    TunnelProvider.SERVEO: TunnelConfig(
        provider=TunnelProvider.SERVEO,
        name="Serveo",
        command_template=[
            "ssh", "-R", "{port}:{local_ip}:{local_port}",
            "-o", "StrictHostKeyChecking=no",
            "-o", "ServerAliveInterval=60",
            "serveo.net"
        ],
        url_patterns=[
            r'https?://[a-zA-Z0-9-]+\.lhr\.life',
            r'https?://[a-zA-Z0-9-]+\.lhr\.web\.app',
            r'https?://[a-zA-Z0-9-]+\.serveo\.net',
            r'https?://[a-zA-Z0-9-]+\.serveousercontent\.com'
        ],
        priority=10,
        timeout=20,
        requires_ssh=True
    )
}

# ================== CONFIGURAÇÕES ==================
@dataclass
class DeviceConfig:
    device_id: str
    identification: str
    local_ip: str
    local_port: str
    external_port: Optional[int] = None
    user_device: str = "admin"
    password_device: str = "admin"
    latitude: float = -11.150352
    longitude: float = -50.170807
    timezone: str = "America/Sao_Paulo"
    tunnel_url: Optional[str] = None
    afd_serial_number: int = 0
    device_type: int = 0
    provider: str = "localhost.run"
    provider_config: Dict[str, Any] = field(default_factory=dict)
    fallback_providers: List[str] = field(default_factory=lambda: ["ngrok", "serveo"])
    last_validated_url: Optional[str] = None
    last_validation_time: float = 0
    last_api_update: float = 0  # Timestamp da última atualização da API
    api_update_count: int = 0  # Contador de atualizações

@dataclass
class APIConfig:
    login_url: str = "https://faceum-api.dtfaceum.com/api/user/login"
    device_url: str = "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice"
    username: str = ""
    password: str = ""
    update_on_url_change_only: bool = True
    max_retries: int = 3
    retry_delay: int = 5  # Delay inicial em segundos
    max_retry_delay: int = 60  # Delay máximo

# ================== PUBLICADOR ==================
class Publisher:
    def __init__(self, api_config: APIConfig, devices: List[DeviceConfig], log_callback=None):
        self.api_config = api_config
        self.devices = devices
        self.log_callback = log_callback
        self.cached_token = None
        self.token_expiry = 0
        self.active = {}
        self.stop_event = threading.Event()
        self.monitor_thread = None
        self.running = False
        self.update_lock = threading.Lock()
        self.validation_cache = {}
        self.rate_limiter = RateLimiter(max_requests_per_minute=5)  # Máximo 5 requisições por minuto
        self.api_failures = {}  # device_id -> contagem de falhas
        self.last_api_attempt = {}  # device_id -> timestamp da última tentativa
        self.min_interval_between_updates = 60  # Intervalo mínimo entre atualizações (segundos)
        
        self.provider_status = {
            "localhost.run": {"working": True, "last_check": 0},
            "ngrok": {"working": True, "last_check": 0},
            "serveo": {"working": False, "last_check": 0}
        }

    def log(self, message):
        if self.log_callback:
            self.log_callback(message)
        else:
            print(message)

    # ========== TOKEN ==========
    def obter_token(self, force_refresh=False):
        now = time.time()
        if not force_refresh and self.cached_token and now < self.token_expiry:
            return self.cached_token

        try:
            # Aguarda rate limit
            wait_time = self.rate_limiter.wait_if_needed()
            if wait_time > 0:
                self.log(f"⏳ Aguardando {wait_time:.1f}s para rate limit...")
                time.sleep(wait_time)
            
            resp = requests.post(
                self.api_config.login_url,
                json={"username": self.api_config.username, "password": self.api_config.password},
                timeout=10
            )
            resp.raise_for_status()
            token = resp.headers.get("Authorization")
            if not token:
                raise Exception("Token não encontrado")
            expires_in = 3000
            try:
                data = resp.json()
                if 'expires_in' in data:
                    expires_in = int(data['expires_in'])
            except:
                pass
            self.cached_token = token
            self.token_expiry = now + expires_in - 60
            self.log(f"✅ Token obtido (válido por {expires_in}s)")
            return token
        except Exception as e:
            self.log(f"❌ Falha ao obter token: {e}")
            return None

    # ========== VALIDAÇÃO LOCAL ==========
    def validar_dispositivo_local(self, device, url):
        """Valida o dispositivo localmente testando endpoints específicos"""
        self.log(f"🔍 Validando dispositivo em: {url}")
        
        cache_key = f"{url}_{device.user_device}_{device.password_device}"
        now = time.time()
        if cache_key in self.validation_cache:
            cached_data = self.validation_cache[cache_key]
            if now - cached_data.get('timestamp', 0) < 60:
                self.log(f"   📦 Usando cache de validação")
                return (
                    cached_data.get('sucesso', False),
                    cached_data.get('tipo', 'desconhecido'),
                    cached_data.get('mensagem', 'Cache'),
                    cached_data.get('dados', {})
                )

        endpoints = {
            'controlid': [
                '/api/login',
                '/login',
                '/api/status',
                '/',
                '/ping'
            ],
            'intelbras': [
                '/api/login',
                '/cgi-bin/Login',
                '/cgi-bin/Status',
                '/',
                '/ping'
            ]
        }
        
        resultados = {}
        
        # Testa endpoints do Control ID
        self.log("   🔍 Testando endpoints Control ID...")
        for endpoint in endpoints['controlid']:
            try:
                test_url = f"{url}{endpoint}"
                if endpoint == '/api/login':
                    resp = requests.post(test_url, json={
                        "username": device.user_device,
                        "password": device.password_device
                    }, timeout=10, allow_redirects=False)
                else:
                    resp = requests.get(test_url, timeout=10, allow_redirects=False)
                
                if resp.status_code == 200:
                    content_type = resp.headers.get('content-type', '')
                    if 'json' in content_type:
                        try:
                            data = resp.json()
                            if any(key in str(data).lower() for key in ['device', 'control', 'status', 'serial', 'model']):
                                resultados['controlid'] = {
                                    'sucesso': True,
                                    'endpoint': endpoint,
                                    'dados': data
                                }
                                self.log(f"   ✅ Control ID detectado em {endpoint}")
                                break
                        except:
                            pass
                    elif 'html' in content_type:
                        if any(pattern in resp.text.lower() for pattern in ['control id', 'controlid', 'login']):
                            resultados['controlid'] = {
                                'sucesso': True,
                                'endpoint': endpoint,
                                'dados': {'html': True}
                            }
                            self.log(f"   ✅ Control ID detectado em {endpoint}")
                            break
            except:
                pass

        # Se não encontrou Control ID, testa Intelbras
        if 'controlid' not in resultados:
            self.log("   🔍 Testando endpoints Intelbras...")
            for endpoint in endpoints['intelbras']:
                try:
                    test_url = f"{url}{endpoint}"
                    if endpoint == '/api/login':
                        resp = requests.post(test_url, json={
                            "username": device.user_device,
                            "password": device.password_device
                        }, timeout=10, allow_redirects=False)
                    else:
                        resp = requests.get(test_url, timeout=10, allow_redirects=False)
                    
                    if resp.status_code == 200:
                        content_type = resp.headers.get('content-type', '')
                        if 'json' in content_type:
                            try:
                                data = resp.json()
                                if any(key in str(data).lower() for key in ['intelbras', 'device', 'status', 'serial']):
                                    resultados['intelbras'] = {
                                        'sucesso': True,
                                        'endpoint': endpoint,
                                        'dados': data
                                    }
                                    self.log(f"   ✅ Intelbras detectado em {endpoint}")
                                    break
                            except:
                                pass
                        elif 'html' in content_type:
                            if any(pattern in resp.text.lower() for pattern in ['intelbras', 'login', 'device']):
                                resultados['intelbras'] = {
                                    'sucesso': True,
                                    'endpoint': endpoint,
                                    'dados': {'html': True}
                                }
                                self.log(f"   ✅ Intelbras detectado em {endpoint}")
                                break
                except:
                    pass

        # Determina o tipo de dispositivo
        if 'controlid' in resultados:
            tipo = 'controlid'
            sucesso = True
            mensagem = f"Control ID validado em {resultados['controlid']['endpoint']}"
            dados = resultados['controlid']['dados']
        elif 'intelbras' in resultados:
            tipo = 'intelbras'
            sucesso = True
            mensagem = f"Intelbras validado em {resultados['intelbras']['endpoint']}"
            dados = resultados['intelbras']['dados']
        else:
            # Verifica se pelo menos responde
            try:
                resp = requests.get(url, timeout=10)
                if resp.status_code < 500:
                    sucesso = True
                    tipo = 'desconhecido'
                    mensagem = f"Servidor responde (status {resp.status_code})"
                    dados = {'server': 'unknown', 'status': resp.status_code}
                else:
                    sucesso = False
                    tipo = 'desconhecido'
                    mensagem = f"Falha na validação (status {resp.status_code})"
                    dados = {}
            except:
                sucesso = False
                tipo = 'desconhecido'
                mensagem = "Servidor não responde"
                dados = {}

        # Atualiza cache
        self.validation_cache[cache_key] = {
            'timestamp': now,
            'sucesso': sucesso,
            'tipo': tipo,
            'mensagem': mensagem,
            'dados': dados
        }

        return sucesso, tipo, mensagem, dados

    def testar_url_completo(self, device, url, tentativas=2, timeout=15):
        """Testa a URL completamente com validação local"""
        self.log(f"🔍 Validando URL: {url}")
        
        for tentativa in range(tentativas):
            try:
                start_time = time.time()
                resp = requests.get(url, timeout=timeout, allow_redirects=False)
                response_time = time.time() - start_time
                
                if resp.status_code >= 500:
                    self.log(f"   ⚠️ Servidor respondeu com erro {resp.status_code}")
                    if tentativa < tentativas - 1:
                        time.sleep(2)
                        continue
                    return False, 'desconhecido', f"Erro {resp.status_code}", {}
                
                sucesso, tipo, mensagem, dados = self.validar_dispositivo_local(device, url)
                
                if sucesso:
                    self.log(f"   ✅ Dispositivo validado: {mensagem}")
                    return True, tipo, mensagem, dados
                else:
                    self.log(f"   ❌ Falha na validação: {mensagem}")
                    
            except requests.exceptions.Timeout:
                self.log(f"   ⏰ Timeout (tentativa {tentativa+1}/{tentativas})")
            except requests.exceptions.ConnectionError:
                self.log(f"   🔌 Erro de conexão (tentativa {tentativa+1}/{tentativas})")
            except Exception as e:
                self.log(f"   ❌ Erro: {e} (tentativa {tentativa+1}/{tentativas})")
            
            if tentativa < tentativas - 1:
                time.sleep(2)
        
        return False, 'desconhecido', "Falha após todas as tentativas", {}

    # ========== ATUALIZAR API COM BACKOFF EXPONENCIAL ==========
    def atualizar_dispositivo(self, token, device, url, force=False):
        """Atualiza o dispositivo na API com backoff exponencial e rate limiting"""
        
        now = time.time()
        
        # Verifica se já atualizou recentemente
        if not force:
            # Intervalo mínimo entre atualizações
            if device.device_id in self.last_api_attempt:
                time_since_last = now - self.last_api_attempt[device.device_id]
                if time_since_last < self.min_interval_between_updates:
                    self.log(f"⏭️ [{device.identification}] Aguardando {self.min_interval_between_updates - time_since_last:.0f}s para próxima atualização")
                    return False, "Rate limited - waiting"
            
            # Se a URL não mudou, não atualiza
            if self.api_config.update_on_url_change_only and device.tunnel_url == url:
                self.log(f"⏭️ [{device.identification}] URL não mudou, pulando atualização")
                return True, "URL unchanged"
        
        # Verifica se está com muitas falhas
        fail_count = self.api_failures.get(device.device_id, 0)
        if fail_count >= 5:
            self.log(f"⏸️ [{device.identification}] Muitas falhas ({fail_count}), pausando atualizações por 5 minutos")
            return False, f"Too many failures ({fail_count})"
        
        # Valida o dispositivo
        if device.last_validated_url != url or (now - device.last_validation_time) > 120:
            self.log(f"🔍 Validando dispositivo antes de enviar para API...")
            acessivel, tipo, mensagem, dados = self.testar_url_completo(device, url)
            
            if not acessivel:
                self.log(f"❌ [{device.identification}] Dispositivo NÃO está acessível! Não enviando para API.")
                return False, f"Dispositivo inacessível: {mensagem}"
            
            self.log(f"✅ [{device.identification}] Dispositivo validado: {mensagem}")
            device.last_validated_url = url
            device.last_validation_time = now
        
        # Prepara dados
        device_type = device.device_type
        data = {
            "iud": device.device_id,
            "facialRecognitionDeviceType": device_type,
            "afdSerialNumber": device.afd_serial_number,
            "ip": url,
            "identification": device.identification,
            "userDevice": device.user_device,
            "passwordDevice": device.password_device,
            "fixedGeolocation": {
                "latitude": device.latitude,
                "longitude": device.longitude
            },
            "timezone": device.timezone
        }
        headers = {"Authorization": token, "Content-Type": "application/json"}
        
        # Tenta com backoff exponencial
        for tentativa in range(self.api_config.max_retries):
            try:
                # Aguarda rate limit
                wait_time = self.rate_limiter.wait_if_needed()
                if wait_time > 0:
                    self.log(f"⏳ [{device.identification}] Aguardando {wait_time:.1f}s para rate limit...")
                    time.sleep(wait_time)
                
                # Calcula delay com backoff exponencial
                delay = self.api_config.retry_delay * (2 ** tentativa)
                delay = min(delay, self.api_config.max_retry_delay)
                
                if tentativa > 0:
                    self.log(f"⏳ [{device.identification}] Aguardando {delay}s antes de tentar novamente...")
                    time.sleep(delay)
                
                resp = requests.put(self.api_config.device_url, json=data, headers=headers, timeout=10)
                
                if resp.status_code == 404:
                    resp = requests.post(self.api_config.device_url, json=data, headers=headers, timeout=10)
                
                if resp.status_code == 429:
                    # Rate limit da API
                    self.log(f"⚠️ [{device.identification}] Rate limit (429), aguardando 60s...")
                    time.sleep(60)
                    continue
                
                if resp.status_code == 500:
                    self.log(f"⚠️ [{device.identification}] Erro 500 no servidor, tentando novamente...")
                    continue
                
                resp.raise_for_status()
                
                # Sucesso!
                device.tunnel_url = url
                device.last_api_update = now
                device.api_update_count += 1
                self.last_api_attempt[device.device_id] = now
                self.api_failures[device.device_id] = 0  # Reset falhas
                
                self.log(f"✅ [{device.identification}] API atualizada com sucesso: {url}")
                return True, "API updated"
                
            except requests.exceptions.RequestException as e:
                self.log(f"⚠️ [{device.identification}] Tentativa {tentativa+1}/{self.api_config.max_retries} falhou: {e}")
                
                if tentativa == self.api_config.max_retries - 1:
                    # Última tentativa falhou
                    self.api_failures[device.device_id] = self.api_failures.get(device.device_id, 0) + 1
                    self.log(f"❌ [{device.identification}] Falha ao atualizar API após {self.api_config.max_retries} tentativas")
                    return False, str(e)
        
        return False, "Max retries exceeded"

    # ========== GERAR CHAVE SSH ==========
    def encontrar_ssh_keygen(self):
        if platform.system() == "Windows":
            paths = [
                r"C:\Windows\System32\OpenSSH\ssh-keygen.exe",
                r"C:\Program Files\OpenSSH\bin\ssh-keygen.exe",
                r"C:\Program Files\Git\usr\bin\ssh-keygen.exe",
                r"C:\Program Files (x86)\Git\usr\bin\ssh-keygen.exe"
            ]
            for path in paths:
                if os.path.exists(path):
                    return path
            try:
                result = subprocess.run(["where", "ssh-keygen"], capture_output=True, text=True)
                if result.returncode == 0:
                    paths = result.stdout.strip().split("\n")
                    for path in paths:
                        if os.path.exists(path):
                            return path
            except:
                pass
        else:
            try:
                result = subprocess.run(["which", "ssh-keygen"], capture_output=True, text=True)
                if result.returncode == 0:
                    return result.stdout.strip()
            except:
                pass
        return None

    def encontrar_ssh(self):
        if platform.system() == "Windows":
            paths = [
                r"C:\Windows\System32\OpenSSH\ssh.exe",
                r"C:\Program Files\OpenSSH\bin\ssh.exe",
                r"C:\Program Files\Git\usr\bin\ssh.exe",
                r"C:\Program Files (x86)\Git\usr\bin\ssh.exe"
            ]
            for path in paths:
                if os.path.exists(path):
                    return path
            try:
                result = subprocess.run(["where", "ssh"], capture_output=True, text=True)
                if result.returncode == 0:
                    paths = result.stdout.strip().split("\n")
                    for path in paths:
                        if os.path.exists(path):
                            return path
            except:
                pass
        else:
            try:
                result = subprocess.run(["which", "ssh"], capture_output=True, text=True)
                if result.returncode == 0:
                    return result.stdout.strip()
            except:
                pass
        return None

    def encontrar_ngrok(self):
        if platform.system() == "Windows":
            paths = [
                r"C:\Program Files\ngrok\ngrok.exe",
                r"C:\ngrok\ngrok.exe",
                os.path.expanduser("~\\ngrok.exe")
            ]
            for path in paths:
                if os.path.exists(path):
                    return path
            try:
                result = subprocess.run(["where", "ngrok"], capture_output=True, text=True)
                if result.returncode == 0:
                    paths = result.stdout.strip().split("\n")
                    for path in paths:
                        if os.path.exists(path):
                            return path
            except:
                pass
        else:
            try:
                result = subprocess.run(["which", "ngrok"], capture_output=True, text=True)
                if result.returncode == 0:
                    return result.stdout.strip()
            except:
                pass
        return None

    def verificar_ssh(self):
        ssh_path = self.encontrar_ssh()
        if not ssh_path:
            self.log("❌ SSH não encontrado no sistema!")
            return False
        self.log(f"✅ SSH encontrado em: {ssh_path}")
        return True

    def gerar_chave_ssh_auto(self):
        ssh_dir = os.path.expanduser("~/.ssh")
        ssh_key = os.path.join(ssh_dir, "id_rsa")
        
        if not os.path.exists(ssh_dir):
            os.makedirs(ssh_dir, mode=0o700)
            self.log(f"📁 Diretório .ssh criado em: {ssh_dir}")
        
        if os.path.exists(ssh_key):
            self.log("✅ Chave SSH já existe.")
            return True
        
        ssh_keygen = self.encontrar_ssh_keygen()
        if not ssh_keygen:
            self.log("❌ ssh-keygen não encontrado!")
            return False
        
        self.log(f"🔑 Gerando nova chave SSH...")
        try:
            cmd = [ssh_keygen, "-t", "rsa", "-b", "4096", "-f", ssh_key, "-N", ""]
            
            if platform.system() == "Windows":
                creationflags = subprocess.CREATE_NO_WINDOW
                result = subprocess.run(cmd, capture_output=True, text=True, creationflags=creationflags)
            else:
                result = subprocess.run(cmd, capture_output=True, text=True)
            
            if result.returncode == 0:
                self.log("✅ Chave SSH gerada com sucesso!")
                try:
                    os.chmod(ssh_key, 0o600)
                    os.chmod(ssh_key + ".pub", 0o644)
                except:
                    pass
                return True
            else:
                self.log(f"❌ Falha ao gerar chave SSH: {result.stderr}")
                return False
        except Exception as e:
            self.log(f"❌ Erro ao gerar chave SSH: {e}")
            return False

    # ========== INICIAR TÚNEL ==========
    def get_ordered_providers(self, device):
        """Retorna lista de provedores em ordem de prioridade"""
        providers = []
        
        main = device.provider or "localhost.run"
        if main not in providers:
            providers.append(main)
        
        if device.fallback_providers:
            for fb in device.fallback_providers:
                if fb not in providers:
                    providers.append(fb)
        
        if len(providers) < 3:
            default_fallbacks = ["localhost.run", "ngrok", "serveo"]
            for fb in default_fallbacks:
                if fb not in providers and len(providers) < 3:
                    providers.append(fb)
        
        working_providers = []
        problematic_providers = []
        
        for p in providers:
            if p in self.provider_status:
                if self.provider_status[p].get("working", True):
                    working_providers.append(p)
                else:
                    problematic_providers.append(p)
            else:
                working_providers.append(p)
        
        return working_providers + problematic_providers

    def iniciar_tunel_com_fallback(self, device):
        """Tenta iniciar o túnel com fallback automático"""
        provedores_para_tentar = self.get_ordered_providers(device)
        
        self.log(f"📋 Ordem de tentativa para {device.identification}: {provedores_para_tentar}")
        
        url_final = None
        process_final = None
        provedor_usado = None
        
        for provider_name in provedores_para_tentar:
            if provider_name in self.provider_status:
                if not self.provider_status[provider_name].get("working", True):
                    self.log(f"⏭️ Pulando {provider_name} (marcado como problemático)")
                    continue
            
            self.log(f"🔄 Tentando provedor: {provider_name}")
            
            device.provider = provider_name
            process, url = self.iniciar_tunel(device)
            
            if process and url:
                self.log(f"🔍 Validando URL do {provider_name}...")
                acessivel, tipo, mensagem, dados = self.testar_url_completo(device, url)
                
                if acessivel:
                    self.log(f"✅ [{device.identification}] Provedor {provider_name} funcionou!")
                    self.log(f"   Dispositivo: {tipo}, {mensagem}")
                    url_final = url
                    process_final = process
                    provedor_usado = provider_name
                    
                    if provider_name in self.provider_status:
                        self.provider_status[provider_name]["working"] = True
                        self.provider_status[provider_name]["last_check"] = time.time()
                    
                    break
                else:
                    self.log(f"❌ [{device.identification}] Provedor {provider_name} falhou: {mensagem}")
                    
                    if provider_name in self.provider_status:
                        self.provider_status[provider_name]["working"] = False
                        self.provider_status[provider_name]["last_check"] = time.time()
                    
                    try:
                        process.terminate()
                        process.wait(2)
                        if process.poll() is None:
                            process.kill()
                    except:
                        pass
            else:
                self.log(f"❌ [{device.identification}] Falha ao iniciar túnel com {provider_name}")
                
                if provider_name in self.provider_status:
                    self.provider_status[provider_name]["working"] = False
                    self.provider_status[provider_name]["last_check"] = time.time()
            
            time.sleep(3)
        
        if url_final and process_final:
            device.provider = provedor_usado
            device.last_validated_url = url_final
            device.last_validation_time = time.time()
            return process_final, url_final, provedor_usado
        
        self.log(f"❌ [{device.identification}] Todos os provedores falharam!")
        return None, None, None

    def iniciar_tunel(self, device):
        """Inicia o túnel usando o provedor configurado"""
        provider = device.provider or "localhost.run"
        
        if provider.lower() == "localhost.run":
            return self.iniciar_tunel_localhost_run(device)
        elif provider.lower() == "ngrok":
            return self.iniciar_tunel_ngrok(device)
        elif provider.lower() == "serveo":
            return self.iniciar_tunel_serveo(device)
        else:
            self.log(f"❌ Provedor '{provider}' não suportado. Usando localhost.run como fallback.")
            return self.iniciar_tunel_localhost_run(device)

    def iniciar_tunel_serveo(self, device):
        if not self.verificar_ssh():
            return None, None
        
        ssh_key = os.path.expanduser("~/.ssh/id_rsa")
        if not os.path.exists(ssh_key):
            self.log(f"🔑 [{device.identification}] Gerando chave SSH...")
            if not self.gerar_chave_ssh_auto():
                return None, None
        
        ssh_cmd = self.encontrar_ssh()
        if not ssh_cmd:
            return None, None
        
        tunnel_port = str(device.external_port or 80)
        
        comando = [
            ssh_cmd,
            "-i", ssh_key,
            "-o", "StrictHostKeyChecking=no",
            "-o", "ServerAliveInterval=60",
            "-o", "ConnectTimeout=10",
            "-R", f"{tunnel_port}:{device.local_ip}:{device.local_port}",
            "serveo.net"
        ]

        self.log(f"🚀 [{device.identification}] Iniciando túnel Serveo...")
        return self._executar_tunel(device, comando, TUNNEL_PROVIDERS[TunnelProvider.SERVEO].url_patterns, timeout=20)

    def iniciar_tunel_localhost_run(self, device):
        if not self.verificar_ssh():
            return None, None
        
        ssh_key = os.path.expanduser("~/.ssh/id_rsa")
        if not os.path.exists(ssh_key):
            self.log(f"🔑 [{device.identification}] Gerando chave SSH...")
            if not self.gerar_chave_ssh_auto():
                return None, None
        
        ssh_cmd = self.encontrar_ssh()
        if not ssh_cmd:
            return None, None
        
        comando = [
            ssh_cmd,
            "-R", f"{device.local_port}:{device.local_ip}:{device.local_port}",
            "-o", "StrictHostKeyChecking=no",
            "-o", "ServerAliveInterval=60",
            "localhost.run"
        ]

        self.log(f"🚀 [{device.identification}] Iniciando túnel localhost.run...")
        return self._executar_tunel(device, comando, TUNNEL_PROVIDERS[TunnelProvider.LOCALHOST_RUN].url_patterns, timeout=30)

    def iniciar_tunel_ngrok(self, device):
        ngrok_cmd = self.encontrar_ngrok()
        if not ngrok_cmd:
            self.log(f"❌ [{device.identification}] ngrok não encontrado!")
            self.log("💡 Baixe em: https://ngrok.com/download")
            return None, None
        
        token = device.provider_config.get("ngrok_token", os.environ.get("NGROK_AUTHTOKEN", ""))
        if token:
            auth_cmd = [ngrok_cmd, "config", "add-authtoken", token]
            try:
                if platform.system() == "Windows":
                    subprocess.run(auth_cmd, creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)
                else:
                    subprocess.run(auth_cmd, capture_output=True)
                self.log(f"✅ [{device.identification}] ngrok autenticado")
            except:
                pass
        
        comando = [
            ngrok_cmd,
            "http",
            f"{device.local_ip}:{device.local_port}",
            "--host-header=rewrite",
            "--log=stdout"
        ]
        
        if "ngrok_domain" in device.provider_config:
            comando.extend(["--domain", device.provider_config["ngrok_domain"]])
        
        self.log(f"🚀 [{device.identification}] Iniciando túnel ngrok...")
        return self._executar_tunel_ngrok(device, comando)

    def _executar_tunel(self, device, comando, url_patterns, timeout=30):
        try:
            creationflags = 0
            startupinfo = None
            
            if platform.system() == "Windows":
                creationflags = subprocess.CREATE_NO_WINDOW
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
            
            process = subprocess.Popen(
                comando,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1,
                creationflags=creationflags,
                startupinfo=startupinfo
            )
            
            url = None
            start = time.time()
            
            self.log(f"⏳ Aguardando URL do túnel (máx {timeout}s)...")
            
            all_patterns = url_patterns + [
                r'https?://[a-zA-Z0-9-]+\.lhr\.life',
                r'https?://[a-zA-Z0-9-]+\.localhost\.run',
                r'https?://[a-zA-Z0-9-]+\.ngrok\.io',
                r'https?://[a-zA-Z0-9-]+\.ngrok-free\.app',
                r'https?://[a-zA-Z0-9-]+\.serveo\.net',
                r'https?://[a-zA-Z0-9-]+\.serveousercontent\.com'
            ]
            
            while time.time() - start < timeout:
                if process.poll() is not None:
                    self.log(f"⚠️ [{device.identification}] Processo terminou inesperadamente")
                    break
                
                try:
                    line = process.stdout.readline()
                    if line:
                        self.log(f"[Túnel {device.identification}] {line.strip()}")
                        for padrao in all_patterns:
                            match = re.search(padrao, line, re.IGNORECASE)
                            if match:
                                url = match.group(0)
                                self.log(f"✅ URL encontrada: {url}")
                                break
                        if url:
                            break
                except:
                    pass
                
                time.sleep(0.2)

            if not url:
                self.log(f"⏰ [{device.identification}] Nenhuma URL capturada em {timeout}s.")
                process.terminate()
                process.wait(2)
                if process.poll() is None:
                    process.kill()
                return None, None

            self.log(f"🌐 [{device.identification}] Túnel estabelecido: {url}")
            return process, url

        except Exception as e:
            self.log(f"❌ [{device.identification}] Erro ao iniciar túnel: {e}")
            return None, None

    def _executar_tunel_ngrok(self, device, comando):
        try:
            creationflags = 0
            if platform.system() == "Windows":
                creationflags = subprocess.CREATE_NO_WINDOW
            
            process = subprocess.Popen(
                comando,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1,
                creationflags=creationflags
            )
            
            time.sleep(3)
            
            url = None
            start = time.time()
            timeout = 30
            
            ngrok_api_urls = [
                "http://localhost:4040/api/tunnels",
                "http://127.0.0.1:4040/api/tunnels"
            ]
            
            while time.time() - start < timeout:
                if process.poll() is not None:
                    self.log(f"⚠️ [{device.identification}] ngrok terminou inesperadamente")
                    break
                
                for api_url in ngrok_api_urls:
                    try:
                        resp = requests.get(api_url, timeout=2)
                        if resp.status_code == 200:
                            data = resp.json()
                            for tunnel in data.get("tunnels", []):
                                if tunnel.get("proto") == "https":
                                    url = tunnel.get("public_url")
                                    if url:
                                        self.log(f"✅ URL encontrada: {url}")
                                        return process, url
                    except:
                        pass
                
                time.sleep(1)
            
            if not url:
                self.log(f"⏰ [{device.identification}] Nenhuma URL do ngrok capturada.")
                process.terminate()
                process.wait(2)
                if process.poll() is None:
                    process.kill()
                return None, None
            
            return process, url

        except Exception as e:
            self.log(f"❌ [{device.identification}] Erro ao iniciar ngrok: {e}")
            return None, None

    # ========== PUBLICAR ==========
    def publicar_serveo(self, device):
        self.log(f"[{device.identification}] Iniciando publicação com fallback automático...")
        
        process, url, provedor_usado = self.iniciar_tunel_com_fallback(device)
        
        if not process or not url:
            self.log(f"❌ [{device.identification}] Falha ao estabelecer túnel com qualquer provedor")
            return False
        
        self.log(f"✅ [{device.identification}] Túnel estabelecido com {provedor_usado}")
        self.log(f"   URL: {url}")
        
        # Verifica se já tem uma URL igual e se atualizou recentemente
        if device.tunnel_url == url:
            time_since_update = time.time() - device.last_api_update
            if time_since_update < 300:  # 5 minutos
                self.log(f"⏭️ [{device.identification}] URL igual e atualizada há {time_since_update:.0f}s, pulando")
                return True
        
        self.log(f"🔍 Verificando dispositivo novamente antes de enviar...")
        acessivel, tipo, mensagem, dados = self.testar_url_completo(device, url)
        
        if not acessivel:
            self.log(f"❌ [{device.identification}] Dispositivo não responde após estabelecer túnel!")
            self.log(f"   Mensagem: {mensagem}")
            process.terminate()
            return False
        
        self.log(f"✅ [{device.identification}] Dispositivo confirmado como acessível")
        self.log(f"   Tipo: {tipo}, {mensagem}")
        
        token = self.obter_token()
        if not token:
            self.log(f"❌ [{device.identification}] Não foi possível obter token")
            process.terminate()
            return False
        
        sucesso, mensagem = self.atualizar_dispositivo(token, device, url)
        
        if sucesso:
            self.active[device.device_id] = {
                "device": device,
                "process": process,
                "url": url,
                "running": True,
                "fail_count": 0,
                "last_url": url,
                "provider": provedor_usado,
                "last_check": time.time()
            }
            self.log(f"✅ [{device.identification}] Publicado com sucesso via {provedor_usado}!")
            if not self.running:
                self._iniciar_monitor()
            return True
        else:
            self.log(f"❌ [{device.identification}] Falha ao atualizar API: {mensagem}")
            process.terminate()
            return False

    # ========== MONITORAMENTO ==========
    def _monitorar(self):
        self.log("🔍 Monitoramento de túneis iniciado.")
        while not self.stop_event.is_set():
            for dev_id, info in list(self.active.items()):
                if not info["running"]:
                    continue
                
                device = info['device']
                url = info['url']
                
                now = time.time()
                # Verifica a cada 2 minutos, não com muita frequência
                if device.last_validated_url == url and (now - device.last_validation_time) < 120:
                    continue
                
                acessivel, tipo, mensagem, dados = self.testar_url_completo(device, url, tentativas=2, timeout=10)
                
                if acessivel:
                    if info["fail_count"] > 0:
                        info["fail_count"] = 0
                        self.log(f"✅ [{device.identification}] Dispositivo voltou a responder.")
                    device.last_validated_url = url
                    device.last_validation_time = now
                else:
                    info["fail_count"] += 1
                    self.log(f"⚠️ [{device.identification}] Dispositivo inacessível (falha {info['fail_count']}/3)")
                    self.log(f"   Mensagem: {mensagem}")

                    if info["fail_count"] >= 3:
                        self.log(f"🔄 [{device.identification}] Reiniciando túnel (3 falhas consecutivas).")
                        try:
                            info["process"].terminate()
                            info["process"].wait(2)
                            if info["process"].poll() is None:
                                info["process"].kill()
                        except:
                            pass

                        del self.active[dev_id]
                        
                        sucesso = self.publicar_serveo(device)
                        if sucesso:
                            self.log(f"✅ [{device.identification}] Reiniciado com sucesso.")
                        else:
                            self.log(f"❌ [{device.identification}] Falha ao reiniciar.")
                        break
                
                time.sleep(5)
            
            time.sleep(30)
        self.log("🔍 Monitoramento encerrado.")

    def _iniciar_monitor(self):
        if self.monitor_thread and self.monitor_thread.is_alive():
            return
        self.running = True
        self.stop_event.clear()
        self.monitor_thread = threading.Thread(target=self._monitorar, daemon=True)
        self.monitor_thread.start()

    # ========== MÉTODOS PÚBLICOS ==========
    def iniciar_publicacao(self, device):
        if device.device_id in self.active:
            self.log(f"⚠️ [{device.identification}] Já está publicado.")
            return False
        return self.publicar_serveo(device)

    def parar_publicacao(self, device_id):
        if device_id in self.active:
            info = self.active[device_id]
            try:
                info["process"].terminate()
            except:
                pass
            info["running"] = False
            del self.active[device_id]
            self.log(f"🛑 Publicação parada para {device_id}")
            return True
        return False

    def parar_todos(self):
        for dev_id in list(self.active.keys()):
            self.parar_publicacao(dev_id)
        self.running = False
        self.stop_event.set()
        if self.monitor_thread:
            self.monitor_thread.join(timeout=2)
        self.log("🛑 Todos os túneis parados.")

    def ping_dispositivo(self, device):
        if not device.tunnel_url:
            return False, "Dispositivo não publicado"
        try:
            resp = requests.get(f"{device.tunnel_url}/ping", timeout=5)
            return resp.status_code == 200, f"Ping OK (status {resp.status_code})"
        except Exception as e:
            return False, str(e)

    def sso_login(self, device, username=None, password=None):
        if not device.tunnel_url:
            return False, "Dispositivo não publicado"
        user = username or device.user_device
        pwd = password or device.password_device
        try:
            data = {"username": user, "password": pwd}
            resp = requests.post(f"{device.tunnel_url}/api/login", json=data, timeout=10)
            if resp.status_code == 200:
                try:
                    token = resp.json().get("token")
                    return True, f"SSO Login OK" + (f" (token: {token[:20]}...)" if token else "")
                except:
                    return True, "SSO Login OK"
            else:
                return False, f"Falha no SSO: status {resp.status_code}"
        except Exception as e:
            return False, f"Erro no SSO: {e}"

    def status_dispositivo(self, device):
        if not device.tunnel_url:
            return False, "Dispositivo não publicado"
        try:
            resp = requests.get(f"{device.tunnel_url}/api/status", timeout=10)
            if resp.status_code == 200:
                try:
                    return True, resp.json()
                except:
                    return True, resp.text
            else:
                return False, f"Status: {resp.status_code}"
        except Exception as e:
            return False, str(e)

# ================== INTERFACE GRÁFICA ==================
class TunnelGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("📡 Publicador de Dispositivos - Multi-Provider com Rate Limiting")
        self.root.geometry("1400x850")
        
        try:
            self.root.iconbitmap(default="icon.ico")
        except:
            pass

        self.api_config, self.devices = self.carregar_configuracao()
        self.publisher = None
        self.setup_styles()
        self.create_widgets()
        self.root.after(100, self.iniciar_automatico)

    def carregar_configuracao(self):
        if not os.path.exists(CONFIG_FILE):
            config_padrao = {
                "api_config": {
                    "login_url": "https://faceum-api.dtfaceum.com/api/user/login",
                    "device_url": "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice",
                    "username": "usuario@empresa.com.br",
                    "password": "SUA_SENHA_AQUI",
                    "update_on_url_change_only": True,
                    "max_retries": 3,
                    "retry_delay": 5,
                    "max_retry_delay": 60
                },
                "devices": []
            }
            with open(CONFIG_FILE, 'w') as f:
                json.dump(config_padrao, f, indent=2)

        try:
            with open(CONFIG_FILE, 'r') as f:
                data = json.load(f)
            api = APIConfig(**data.get("api_config", {}))
            devices = []
            for d in data.get("devices", []):
                if 'metodo' in d:
                    del d['metodo']
                if 'provider' not in d or not d.get('provider'):
                    d['provider'] = 'localhost.run'
                devices.append(DeviceConfig(**d))
            return api, devices
        except Exception as e:
            messagebox.showerror("Erro", f"Falha ao carregar: {e}")
            return APIConfig(), []

    def salvar_configuracao(self):
        try:
            data = {
                "api_config": asdict(self.api_config),
                "devices": [asdict(d) for d in self.devices]
            }
            with open(CONFIG_FILE, 'w') as f:
                json.dump(data, f, indent=2)
            return True
        except Exception as e:
            self.log(f"❌ Erro ao salvar: {e}")
            return False

    def setup_styles(self):
        style = ttk.Style()
        style.theme_use('clam')
        self.bg_color = "#f0f0f0"
        self.log_bg = "#2e2e2e"
        self.log_fg = "#00ff00"
        self.root.configure(bg=self.bg_color)

    def create_widgets(self):
        main = ttk.Frame(self.root, padding="10")
        main.grid(row=0, column=0, sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(1, weight=1)

        title = ttk.Frame(main)
        title.grid(row=0, column=0, columnspan=2, pady=(0,10))
        ttk.Label(title, text="📡 Publicador de Dispositivos - Multi-Provider", font=("Arial",16,"bold")).pack()
        ttk.Label(title, text="Rate Limiting | Backoff Exponencial | Cache de Validação", font=("Arial",10)).pack()

        self.create_api_frame(main)
        self.create_devices_frame(main)
        self.create_log_frame(main)
        self.create_controls_frame(main)

    def create_api_frame(self, parent):
        frame = ttk.LabelFrame(parent, text="🔑 API Faceum", padding="10")
        frame.grid(row=1, column=0, padx=(0,5), pady=5, sticky="nsew")
        labels = ["Login URL:", "Device URL:", "Usuário:", "Senha:", "Max Retries:", "Retry Delay:"]
        keys = ["login_url", "device_url", "username", "password", "max_retries", "retry_delay"]
        defaults = [
            "https://faceum-api.dtfaceum.com/api/user/login",
            "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice",
            "usuario@empresa.com.br",
            "SUA_SENHA_AQUI",
            "3",
            "5"
        ]
        self.api_entries = {}
        for i, (label, key, default) in enumerate(zip(labels, keys, defaults)):
            ttk.Label(frame, text=label).grid(row=i, column=0, sticky="w", pady=2)
            show = "*" if "senha" in label.lower() else ""
            widget = ttk.Entry(frame, width=40, show=show)
            widget.grid(row=i, column=1, pady=2, padx=(5,0))
            val = getattr(self.api_config, key, default)
            widget.insert(0, str(val))
            self.api_entries[key] = widget
        
        self.update_only_var = tk.BooleanVar(value=self.api_config.update_on_url_change_only)
        ttk.Checkbutton(frame, text="Atualizar API apenas quando URL mudar", 
                       variable=self.update_only_var).grid(row=6, column=0, columnspan=2, pady=5)
        
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=7, column=0, columnspan=2, pady=5)
        ttk.Button(btn_frame, text="💾 Salvar API", command=self.salvar_api).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="🆔 Testar API", command=self.testar_api).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="🔐 Gerar Chave SSH", command=self.gerar_chave_ssh).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="🔍 Status Provedores", command=self.status_provedores).pack(side="left", padx=5)

    def status_provedores(self):
        if not self.publisher:
            self.publisher = Publisher(self.api_config, self.devices, self.log)
        
        status = "📊 Status dos Provedores:\n\n"
        for provider, info in self.publisher.provider_status.items():
            status += f"• {provider}: {'✅ Funcionando' if info.get('working', True) else '❌ Problemático'}\n"
            if info.get('last_check'):
                status += f"  Última verificação: {time.strftime('%H:%M:%S', time.localtime(info['last_check']))}\n"
        
        # Mostra estatísticas de API
        status += "\n📊 Estatísticas da API:\n"
        total_updates = sum(d.api_update_count for d in self.devices)
        status += f"• Total de atualizações: {total_updates}\n"
        
        messagebox.showinfo("Status dos Provedores", status)

    def create_devices_frame(self, parent):
        frame = ttk.LabelFrame(parent, text="📱 Dispositivos", padding="10")
        frame.grid(row=2, column=0, columnspan=2, pady=5, sticky="nsew")
        tree_container = ttk.Frame(frame)
        tree_container.grid(row=0, column=0, sticky="nsew")
        tree_container.columnconfigure(0, weight=1)
        tree_container.rowconfigure(0, weight=1)

        columns = ("ID", "Identificação", "IP", "Porta", "Tipo", "Provedor", "Status", "URL", "Updates")
        self.tree = ttk.Treeview(tree_container, columns=columns, show="headings", height=8)
        for col in columns:
            self.tree.heading(col, text=col)
        self.tree.column("ID", width=80)
        self.tree.column("Identificação", width=120)
        self.tree.column("IP", width=100)
        self.tree.column("Porta", width=60)
        self.tree.column("Tipo", width=90)
        self.tree.column("Provedor", width=90)
        self.tree.column("Status", width=90)
        self.tree.column("URL", width=280)
        self.tree.column("Updates", width=60)

        vscroll = ttk.Scrollbar(tree_container, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vscroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vscroll.grid(row=0, column=1, sticky="ns")

        self.btn_container = ttk.Frame(tree_container)
        self.btn_container.grid(row=0, column=2, sticky="ns", padx=(5,0))
        self.tree.bind('<<TreeviewSelect>>', self.on_select)

        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        bottom = ttk.Frame(frame)
        bottom.grid(row=1, column=0, pady=10)
        ttk.Button(bottom, text="➕ Adicionar", command=self.adicionar).pack(side="left", padx=5)
        ttk.Button(bottom, text="✏️ Editar", command=self.editar).pack(side="left", padx=5)
        ttk.Button(bottom, text="🗑️ Remover", command=self.remover).pack(side="left", padx=5)
        ttk.Button(bottom, text="🔄 Atualizar", command=self.atualizar_lista).pack(side="left", padx=5)

        self.atualizar_lista()

    def on_select(self, event):
        self.update_side_buttons()

    def update_side_buttons(self):
        for w in self.btn_container.winfo_children():
            w.destroy()
        sel = self.tree.selection()
        if not sel:
            return
        values = self.tree.item(sel[0], "values")
        device_id = values[0]
        device = next((d for d in self.devices if d.device_id == device_id), None)
        if not device:
            return

        ttk.Button(self.btn_container, text="🔗 Ping", 
                  command=lambda: self.comunicar_ping(device)).pack(pady=2)
        ttk.Button(self.btn_container, text="🔑 SSO Login", 
                  command=lambda: self.comunicar_sso(device)).pack(pady=2)
        ttk.Button(self.btn_container, text="📊 Status", 
                  command=lambda: self.comunicar_status(device)).pack(pady=2)
        ttk.Button(self.btn_container, text="🔍 Validar Local", 
                  command=lambda: self.validar_local(device)).pack(pady=2)

        if device.tunnel_url:
            ttk.Button(self.btn_container, text="📋 Copiar URL", 
                      command=lambda: self.copiar_url(device)).pack(pady=2)
            ttk.Button(self.btn_container, text="🌐 Abrir URL", 
                      command=lambda: self.abrir_url(device)).pack(pady=2)
            ttk.Button(self.btn_container, text="🛑 Parar", 
                      command=lambda: self.parar_device(device)).pack(pady=2)
        else:
            ttk.Button(self.btn_container, text="🚀 Publicar", 
                      command=lambda: self.publicar(device)).pack(pady=2)

    # ========== COMUNICAÇÃO ==========
    def validar_local(self, device):
        if not device.tunnel_url:
            messagebox.showwarning("Aviso", "Dispositivo não publicado")
            return
        
        self.log(f"🔍 Validando localmente {device.identification}...")
        
        if not self.publisher:
            self.publisher = Publisher(self.api_config, self.devices, self.log)
        
        acessivel, tipo, mensagem, dados = self.publisher.testar_url_completo(device, device.tunnel_url)
        
        if acessivel:
            self.log(f"✅ {device.identification}: {tipo} validado!")
            self.log(f"   Mensagem: {mensagem}")
            msg = f"✅ {device.identification}\n\nTipo: {tipo}\nMensagem: {mensagem}"
            if dados:
                msg += f"\nDados: {json.dumps(dados, indent=2)[:500]}"
            messagebox.showinfo("Validação Local", msg)
        else:
            self.log(f"❌ {device.identification}: Falha na validação")
            self.log(f"   Mensagem: {mensagem}")
            messagebox.showerror("Validação Local", f"❌ {device.identification}\n\n{mensagem}")

    def comunicar_ping(self, device):
        if not self.publisher:
            self.publisher = Publisher(self.api_config, self.devices, self.log)
        self.log(f"🔍 Ping em {device.identification}...")
        sucesso, msg = self.publisher.ping_dispositivo(device)
        if sucesso:
            self.log(f"✅ {device.identification}: {msg}")
            messagebox.showinfo("Ping", f"✅ {device.identification}\n{msg}")
        else:
            self.log(f"❌ {device.identification}: {msg}")
            messagebox.showerror("Ping", f"❌ {device.identification}\n{msg}")

    def comunicar_sso(self, device):
        if not self.publisher:
            self.publisher = Publisher(self.api_config, self.devices, self.log)
        
        dialog = tk.Toplevel(self.root)
        dialog.title("🔑 SSO Login")
        dialog.geometry("400x200")
        dialog.transient(self.root)
        dialog.grab_set()

        ttk.Label(dialog, text=f"SSO Login para {device.identification}", font=("Arial",12,"bold")).pack(pady=10)
        
        frame = ttk.Frame(dialog)
        frame.pack(pady=10)
        ttk.Label(frame, text="Usuário:").grid(row=0, column=0, padx=5, pady=5)
        user_entry = ttk.Entry(frame, width=30)
        user_entry.grid(row=0, column=1, padx=5, pady=5)
        user_entry.insert(0, device.user_device)
        
        ttk.Label(frame, text="Senha:").grid(row=1, column=0, padx=5, pady=5)
        pass_entry = ttk.Entry(frame, width=30, show="*")
        pass_entry.grid(row=1, column=1, padx=5, pady=5)
        pass_entry.insert(0, device.password_device)

        def realizar_login():
            user = user_entry.get()
            pwd = pass_entry.get()
            dialog.destroy()
            self.log(f"🔑 SSO Login em {device.identification}...")
            sucesso, msg = self.publisher.sso_login(device, user, pwd)
            if sucesso:
                self.log(f"✅ {device.identification}: {msg}")
                messagebox.showinfo("SSO Login", f"✅ {device.identification}\n{msg}")
            else:
                self.log(f"❌ {device.identification}: {msg}")
                messagebox.showerror("SSO Login", f"❌ {device.identification}\n{msg}")

        ttk.Button(dialog, text="🔑 Login", command=realizar_login).pack(pady=10)

    def comunicar_status(self, device):
        if not self.publisher:
            self.publisher = Publisher(self.api_config, self.devices, self.log)
        
        self.log(f"📊 Obtendo status de {device.identification}...")
        sucesso, msg = self.publisher.status_dispositivo(device)
        if sucesso:
            self.log(f"📊 {device.identification}: Status OK")
            if isinstance(msg, dict):
                status_str = json.dumps(msg, indent=2)
                messagebox.showinfo("Status", f"✅ {device.identification}\n{status_str}")
            else:
                messagebox.showinfo("Status", f"✅ {device.identification}\n{msg}")
        else:
            self.log(f"❌ {device.identification}: {msg}")
            messagebox.showerror("Status", f"❌ {device.identification}\n{msg}")

    def copiar_url(self, device):
        self.root.clipboard_clear()
        self.root.clipboard_append(device.tunnel_url)
        self.log(f"📋 URL copiada: {device.tunnel_url}")

    def abrir_url(self, device):
        webbrowser.open(device.tunnel_url)

    def publicar(self, device):
        if not self.publisher:
            self.publisher = Publisher(self.api_config, self.devices, self.log)
        self.log(f"🚀 Publicando {device.identification}...")
        threading.Thread(target=self._publicar, args=(device,), daemon=True).start()

    def _publicar(self, device):
        sucesso = self.publisher.iniciar_publicacao(device)
        self.root.after(0, self.atualizar_lista)
        self.root.after(0, self.update_side_buttons)
        if sucesso:
            self.log(f"✅ {device.identification} publicado!")
        else:
            self.log(f"❌ Falha ao publicar {device.identification}")

    def parar_device(self, device):
        if self.publisher and self.publisher.parar_publicacao(device.device_id):
            self.atualizar_lista()
            self.update_side_buttons()
            self.log(f"🛑 {device.identification} parado.")

    def create_log_frame(self, parent):
        frame = ttk.LabelFrame(parent, text="📝 Log", padding="10")
        frame.grid(row=3, column=0, columnspan=2, pady=10, sticky="nsew")
        self.log_text = scrolledtext.ScrolledText(frame, height=10, bg="#2e2e2e", fg="#00ff00", font=("Consolas",9))
        self.log_text.grid(row=0, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        btn_frame = ttk.Frame(frame)
        btn_frame.grid(row=1, column=0, pady=5, sticky="e")
        ttk.Button(btn_frame, text="🗑️ Limpar", command=self.limpar_log).pack(side="left", padx=5)
        ttk.Button(btn_frame, text="📋 Copiar", command=self.copiar_log).pack(side="left", padx=5)

    def create_controls_frame(self, parent):
        controls = ttk.Frame(parent)
        controls.grid(row=4, column=0, columnspan=2, pady=10)
        ttk.Button(controls, text="🚀 Publicar Todos", command=self.publicar_todos).pack(side="left", padx=10, ipadx=10, ipady=5)
        ttk.Button(controls, text="🛑 Parar Todos", command=self.parar_todos).pack(side="left", padx=10, ipadx=10, ipady=5)
        ttk.Button(controls, text="💾 Salvar", command=self.salvar_tudo).pack(side="left", padx=10, ipadx=10, ipady=5)
        ttk.Button(controls, text="❌ Sair", command=self.root.quit).pack(side="left", padx=10, ipadx=10, ipady=5)

    def log(self, message):
        self.log_text.insert("end", message + "\n")
        self.log_text.see("end")

    def limpar_log(self):
        self.log_text.delete(1.0, "end")

    def copiar_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log_text.get(1.0, "end"))

    def salvar_api(self):
        self.api_config.login_url = self.api_entries["login_url"].get()
        self.api_config.device_url = self.api_entries["device_url"].get()
        self.api_config.username = self.api_entries["username"].get()
        self.api_config.password = self.api_entries["password"].get()
        self.api_config.update_on_url_change_only = self.update_only_var.get()
        try:
            self.api_config.max_retries = int(self.api_entries["max_retries"].get())
            self.api_config.retry_delay = int(self.api_entries["retry_delay"].get())
        except:
            pass
        self.salvar_configuracao()
        self.log("✅ Configuração API salva.")

    def testar_api(self):
        temp = Publisher(self.api_config, [], self.log)
        token = temp.obter_token()
        if token:
            self.log("✅ API OK")
            messagebox.showinfo("Sucesso", "Conexão API OK!")
        else:
            self.log("❌ Falha na API")
            messagebox.showerror("Erro", "Falha na API")

    def gerar_chave_ssh(self):
        self.log("🔐 Gerando chave SSH...")
        temp_pub = Publisher(self.api_config, [], self.log)
        if temp_pub.gerar_chave_ssh_auto():
            messagebox.showinfo("Sucesso", "✅ Chave SSH gerada com sucesso!")
            self.log("✅ Chave SSH gerada com sucesso!")
        else:
            messagebox.showerror("Erro", "❌ Falha ao gerar chave SSH.\nVerifique se o OpenSSH está instalado.")
            self.log("❌ Falha ao gerar chave SSH.")

    def adicionar(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("➕ Adicionar Dispositivo")
        dialog.geometry("600x780")
        dialog.transient(self.root)
        dialog.grab_set()

        fields = [
            ("ID do Dispositivo:", "device_id"),
            ("Identificação:", "identification"),
            ("IP Local:", "local_ip"),
            ("Porta Local:", "local_port"),
            ("Tipo (0=Controladora,1=Intelbras):", "device_type"),
            ("Provedor Principal:", "provider"),
            ("Provedores Fallback (separados por vírgula):", "fallback_providers"),
            ("Usuário:", "user_device"),
            ("Senha:", "password_device"),
            ("Nº Série AFD:", "afd_serial_number"),
            ("Latitude:", "latitude"),
            ("Longitude:", "longitude"),
            ("Fuso Horário:", "timezone"),
        ]
        defaults = {
            "user_device": "admin",
            "password_device": "admin",
            "device_type": "0",
            "provider": "localhost.run",
            "fallback_providers": "ngrok,serveo",
            "latitude": "-11.150352",
            "longitude": "-50.170807",
            "timezone": "America/Sao_Paulo",
        }
        entries = {}
        for i, (label, key) in enumerate(fields):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky="w", padx=10, pady=3)
            widget = ttk.Entry(dialog, show="*" if "senha" in label.lower() else "")
            widget.grid(row=i, column=1, sticky="ew", padx=10, pady=3)
            if key in defaults:
                widget.insert(0, defaults[key])
            entries[key] = widget
        dialog.columnconfigure(1, weight=1)

        def salvar():
            try:
                fallback_str = entries["fallback_providers"].get().strip()
                fallback_list = [p.strip() for p in fallback_str.split(",") if p.strip()] if fallback_str else []
                
                device = DeviceConfig(
                    device_id=entries["device_id"].get(),
                    identification=entries["identification"].get(),
                    local_ip=entries["local_ip"].get(),
                    local_port=entries["local_port"].get(),
                    device_type=int(entries["device_type"].get() or 0),
                    provider=entries["provider"].get() or "localhost.run",
                    fallback_providers=fallback_list,
                    user_device=entries["user_device"].get(),
                    password_device=entries["password_device"].get(),
                    afd_serial_number=int(entries["afd_serial_number"].get() or 0),
                    latitude=float(entries["latitude"].get()),
                    longitude=float(entries["longitude"].get()),
                    timezone=entries["timezone"].get()
                )
                self.devices.append(device)
                self.salvar_configuracao()
                self.atualizar_lista()
                self.log(f"✅ Dispositivo {device.identification} adicionado.")
                dialog.destroy()
            except Exception as e:
                messagebox.showerror("Erro", str(e))

        ttk.Button(dialog, text="💾 Salvar", command=salvar).grid(row=len(fields), column=0, columnspan=2, pady=20)

    def editar(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showwarning("Aviso", "Selecione um dispositivo")
            return
        device_id = self.tree.item(sel[0], "values")[0]
        device = next((d for d in self.devices if d.device_id == device_id), None)
        if not device:
            return

        dialog = tk.Toplevel(self.root)
        dialog.title("✏️ Editar Dispositivo")
        dialog.geometry("600x780")
        dialog.transient(self.root)
        dialog.grab_set()

        fields = [
            ("ID do Dispositivo:", "device_id"),
            ("Identificação:", "identification"),
            ("IP Local:", "local_ip"),
            ("Porta Local:", "local_port"),
            ("Tipo (0=Controladora,1=Intelbras):", "device_type"),
            ("Provedor Principal:", "provider"),
            ("Provedores Fallback (separados por vírgula):", "fallback_providers"),
            ("Usuário:", "user_device"),
            ("Senha:", "password_device"),
            ("Nº Série AFD:", "afd_serial_number"),
            ("Latitude:", "latitude"),
            ("Longitude:", "longitude"),
            ("Fuso Horário:", "timezone"),
        ]
        entries = {}
        for i, (label, key) in enumerate(fields):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky="w", padx=10, pady=3)
            widget = ttk.Entry(dialog, show="*" if "senha" in label.lower() else "")
            widget.grid(row=i, column=1, sticky="ew", padx=10, pady=3)
            if key == "fallback_providers":
                val = ",".join(device.fallback_providers) if device.fallback_providers else ""
                widget.insert(0, val)
            else:
                val = getattr(device, key)
                if val is None:
                    val = ""
                widget.insert(0, str(val))
            entries[key] = widget
        dialog.columnconfigure(1, weight=1)

        def salvar():
            try:
                fallback_str = entries["fallback_providers"].get().strip()
                fallback_list = [p.strip() for p in fallback_str.split(",") if p.strip()] if fallback_str else []
                
                device.device_id = entries["device_id"].get()
                device.identification = entries["identification"].get()
                device.local_ip = entries["local_ip"].get()
                device.local_port = entries["local_port"].get()
                device.device_type = int(entries["device_type"].get() or 0)
                device.provider = entries["provider"].get() or "localhost.run"
                device.fallback_providers = fallback_list
                device.user_device = entries["user_device"].get()
                device.password_device = entries["password_device"].get()
                device.afd_serial_number = int(entries["afd_serial_number"].get() or 0)
                device.latitude = float(entries["latitude"].get())
                device.longitude = float(entries["longitude"].get())
                device.timezone = entries["timezone"].get()
                self.salvar_configuracao()
                self.atualizar_lista()
                self.log(f"✅ {device.identification} atualizado.")
                dialog.destroy()
            except Exception as e:
                messagebox.showerror("Erro", str(e))

        ttk.Button(dialog, text="💾 Salvar", command=salvar).grid(row=len(fields), column=0, columnspan=2, pady=20)

    def remover(self):
        sel = self.tree.selection()
        if not sel:
            return
        device_id = self.tree.item(sel[0], "values")[0]
        device = next((d for d in self.devices if d.device_id == device_id), None)
        if device and messagebox.askyesno("Confirmar", f"Remover {device.identification}?"):
            if self.publisher:
                self.publisher.parar_publicacao(device_id)
            self.devices = [d for d in self.devices if d.device_id != device_id]
            self.salvar_configuracao()
            self.atualizar_lista()
            self.log(f"🗑️ {device.identification} removido.")

    def atualizar_lista(self):
        for item in self.tree.get_children():
            self.tree.delete(item)
        for d in self.devices:
            status = "✅ Ativo" if d.tunnel_url else "⏹️ Parado"
            url = d.tunnel_url or "Nenhum"
            provider = d.provider or "localhost.run"
            tipo = "Controladora" if d.device_type == 0 else "Intelbras"
            updates = d.api_update_count
            self.tree.insert("", "end", values=(
                d.device_id, d.identification, d.local_ip, d.local_port,
                tipo, provider, status, url, updates
            ))
        self.update_side_buttons()

    def publicar_todos(self):
        if not self.devices:
            self.log("ℹ️ Nenhum dispositivo.")
            return
        if not messagebox.askyesno("Confirmar", "Publicar todos os dispositivos?"):
            return

        if not self.publisher:
            self.publisher = Publisher(self.api_config, self.devices, self.log)

        for d in self.devices:
            self.log(f"🚀 Agendando publicação de {d.identification}...")
            threading.Thread(target=self._publicar, args=(d,), daemon=True).start()
            time.sleep(5)  # Delay entre dispositivos

        self.log(f"📦 {len(self.devices)} dispositivos agendados.")

    def parar_todos(self):
        if self.publisher:
            self.publisher.parar_todos()
            for d in self.devices:
                d.tunnel_url = None
            self.atualizar_lista()
            self.log("🛑 Todos os dispositivos parados.")
        else:
            messagebox.showwarning("Aviso", "Nenhuma publicação ativa.")

    def salvar_tudo(self):
        self.salvar_api()
        self.salvar_configuracao()
        self.log("💾 Configurações salvas.")
        messagebox.showinfo("Sucesso", "Configurações salvas!")

    def iniciar_automatico(self):
        temp_pub = Publisher(self.api_config, [], self.log)
        ssh_key = os.path.expanduser("~/.ssh/id_rsa")
        if not os.path.exists(ssh_key):
            self.log("🔑 Gerando chave SSH automaticamente...")
            temp_pub.gerar_chave_ssh_auto()
        
        if self.devices:
            self.log("🚀 Iniciando publicações automáticas...")
            self.publicar_todos()
        else:
            self.log("ℹ️ Nenhum dispositivo configurado.")

    def run(self):
        self.root.mainloop()

if __name__ == "__main__":
    app = TunnelGUI()
    app.run()
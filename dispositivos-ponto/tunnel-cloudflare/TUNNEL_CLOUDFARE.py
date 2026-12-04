import requests
import subprocess
import threading
import re
import os
import time
import json
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext
from dataclasses import dataclass, asdict
from typing import List, Optional
import webbrowser
import socket
import platform
import shutil

CONFIG_FILE = "tunnel_config.json"

# ================== DADOS DE EXEMPLO ==================
DEFAULT_DEVICES = [
    {
        "device_id": "0001ControlID",
        "identification": "Controladora 01",
        "local_ip": "127.0.0.1",
        "local_port": "80",
        "user_device": "admin",
        "password_device": "admin",
        "latitude": -11.150352,
        "longitude": -50.170807,
        "timezone": "America/Sao_Paulo",
        "afd_serial_number": 1,
        "device_type": 0
    },
    {
        "device_id": "0002controlid2",
        "identification": "Controladora 02",
        "local_ip": "127.0.0.1",
        "local_port": "80",
        "user_device": "admin",
        "password_device": "admin",
        "latitude": -11.150352,
        "longitude": -50.170807,
        "timezone": "America/Sao_Paulo",
        "afd_serial_number": 2,
        "device_type": 0
    }
]

@dataclass
class DeviceConfig:
    device_id: str
    identification: str
    local_ip: str
    local_port: str
    user_device: str = "admin"
    password_device: str = "admin"
    latitude: float = -11.150352
    longitude: float = -50.170807
    timezone: str = "America/Sao_Paulo"
    tunnel_url: Optional[str] = None
    afd_serial_number: int = 0
    device_type: int = 0

@dataclass
class APIConfig:
    login_url: str = "https://faceum-api.dtfaceum.com/api/user/login"
    device_url: str = "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice"
    username: str = ""
    password: str = ""

class CloudflareInstaller:
    def __init__(self, log_callback=None):
        self.log_callback = log_callback
        self.system = platform.system()
        self.cloudflared_path = None
        
    def log(self, message):
        if self.log_callback:
            self.log_callback(message)
        else:
            print(message)
    
    def get_cloudflared_path(self):
        if self.cloudflared_path:
            return self.cloudflared_path
            
        paths = []
        
        if self.system == "Windows":
            paths = [
                os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Cloudflare', 'cloudflared.exe'),
                os.path.join(os.environ.get('APPDATA', ''), 'Cloudflare', 'cloudflared.exe'),
                os.path.join(os.path.expanduser('~'), 'cloudflared.exe'),
                "cloudflared.exe",
                "cloudflared"
            ]
        elif self.system == "Linux":
            paths = [
                os.path.expanduser("~/.local/bin/cloudflared"),
                "/usr/local/bin/cloudflared",
                "/usr/bin/cloudflared",
                "cloudflared"
            ]
        elif self.system == "Darwin":
            paths = [
                "/opt/homebrew/bin/cloudflared",
                "/usr/local/bin/cloudflared",
                os.path.expanduser("~/.local/bin/cloudflared"),
                "cloudflared"
            ]
        
        for path in paths:
            try:
                if os.path.exists(path):
                    result = subprocess.run([path, '--version'], capture_output=True, timeout=5)
                    if result.returncode == 0:
                        self.cloudflared_path = path
                        self.log(f"✅ Cloudflared encontrado em: {path}")
                        return path
            except:
                continue
        
        try:
            path = shutil.which("cloudflared")
            if path:
                self.cloudflared_path = path
                self.log(f"✅ Cloudflared encontrado no PATH: {path}")
                return path
        except:
            pass
        
        return None
    
    def verificar_e_instalar(self):
        self.log("🔍 Verificando Cloudflare Tunnel...")
        
        path = self.get_cloudflared_path()
        if path:
            self.log(f"✅ Cloudflare Tunnel já instalado em: {path}")
            return True
        
        self.log("⚠️ Cloudflare Tunnel não encontrado. Por favor, instale manualmente:")
        self.log("📥 Baixe de: https://github.com/cloudflare/cloudflared/releases")
        self.log("ou use: winget install cloudflare.cloudflared")
        return False

class TunnelManager:
    def __init__(self, api_config: APIConfig, devices: List[DeviceConfig], log_callback=None):
        self.api_config = api_config
        self.devices = devices
        self.log_callback = log_callback
        self.cloudflare_installer = CloudflareInstaller(log_callback)
        self.system = platform.system()  # ADICIONADO
        self.active_tunnels = {}
        self.cached_token = None
        self.token_expiry = 0
        self.monitoring = False
        self.monitor_thread = None
        self.periodic_update_thread = None
        self.reboot_interval = 6 * 3600
        self.check_interval = 30
        self.last_reboot_time = time.time()
        self.update_interval = 60
        self.failure_count = {}
        self.stop_event = threading.Event()
        self.url_verified = {}
        self.cloudflared_path = None
        
    def log(self, message):
        timestamp = time.strftime("%H:%M:%S")
        log_message = f"[{timestamp}] {message}"
        if self.log_callback:
            self.log_callback(log_message)
        else:
            print(log_message)
    
    def _determine_device_type(self, device_config: DeviceConfig) -> int:
        iud_lower = device_config.device_id.lower()
        if "controlid" in iud_lower:
            return 0
        elif "intelbras" in iud_lower:
            return 1
        else:
            return device_config.device_type
    
    def _is_controlid(self, device_config: DeviceConfig) -> bool:
        iud_lower = device_config.device_id.lower()
        return "controlid" in iud_lower
    
    def obter_token_com_cache(self, force_refresh=False):
        now = time.time()
        if not force_refresh and self.cached_token and now < self.token_expiry:
            self.log("🔑 Usando token em cache")
            return self.cached_token
        
        self.log("🔑 Obtendo novo token da API...")
        try:
            resp = requests.post(
                self.api_config.login_url,
                json={"username": self.api_config.username, "password": self.api_config.password},
                timeout=10
            )
            resp.raise_for_status()
            
            token = resp.headers.get("Authorization")
            if not token:
                try:
                    data = resp.json()
                    token = data.get("token") or data.get("access_token") or data.get("Authorization")
                except:
                    pass
            
            if not token:
                raise Exception("Token não encontrado na resposta")
            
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
            self.log(f"❌ Erro ao obter token: {e}")
            return None
    
    def testar_login_relogio(self, device_config: DeviceConfig, via_tunnel=False) -> bool:
        if not self._is_controlid(device_config):
            self.log(f"ℹ️ {device_config.identification} é Intelbras - pulando teste de login")
            return True
        
        if via_tunnel and device_config.tunnel_url:
            base_url = device_config.tunnel_url.rstrip('/')
            self.log(f"🔐 Testando login ControlID via túnel {base_url}...")
        else:
            base_url = f"http://{device_config.local_ip}:{device_config.local_port}"
            self.log(f"🔐 Testando login ControlID diretamente {base_url}...")
        
        url = f"{base_url}/login.fcgi"
        
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7,en-GB;q=0.6",
            "Connection": "keep-alive",
            "Content-Type": "application/json",
            "Origin": base_url,
            "Referer": f"{base_url}/auth/login",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        
        payload = {
            "login": device_config.user_device,
            "password": device_config.password_device
        }
        
        try:
            self.log(f"📡 Enviando login para {url}")
            
            response = requests.post(url, json=payload, headers=headers, timeout=10, verify=False)
            self.log(f"📡 Resposta: {response.status_code}")
            
            if response.status_code == 200:
                self.log(f"✅ Login ControlID bem-sucedido!")
                return True
            else:
                self.log(f"❌ Login ControlID falhou: status {response.status_code}")
                if response.text:
                    self.log(f"   Resposta: {response.text[:200]}")
                return False
                
        except requests.exceptions.ConnectionError:
            self.log(f"❌ Não foi possível conectar a {base_url}")
            return False
        except requests.exceptions.Timeout:
            self.log(f"⏰ Timeout ao tentar login em {base_url}")
            return False
        except Exception as e:
            self.log(f"❌ Erro ao testar login: {e}")
            return False
    
    def testar_url_tunnel(self, device_config: DeviceConfig) -> bool:
        if not device_config.tunnel_url:
            self.log(f"❌ {device_config.identification}: Sem URL para testar")
            return False
        
        url = device_config.tunnel_url
        self.log(f"🔍 Testando túnel {url}...")
        
        # Só testa URLs trycloudflare.com
        if not ".trycloudflare.com" in url:
            self.log(f"⚠️ URL não é trycloudflare.com: {url}")
            return False
        
        # Testa HTTP primeiro
        urls_to_test = [
            url.replace('https://', 'http://'),
            url
        ]
        
        for test_url in urls_to_test:
            try:
                self.log(f"📡 Testando {test_url}...")
                response = requests.get(test_url, timeout=15, allow_redirects=True, verify=False)
                self.log(f"📡 Tunnel GET: {response.status_code}")
                
                if response.status_code < 500:
                    self.log(f"✅ Túnel está respondendo (status {response.status_code})")
                    return True
                else:
                    self.log(f"⚠️ Túnel retornou status {response.status_code}")
            except requests.exceptions.Timeout:
                self.log(f"⏰ Timeout ao testar {test_url}")
            except requests.exceptions.SSLError:
                self.log(f"🔒 Erro SSL em {test_url}")
            except requests.exceptions.ConnectionError as e:
                self.log(f"🔌 Erro de conexão em {test_url}: {str(e)[:50]}")
            except Exception as e:
                self.log(f"❌ Erro ao testar {test_url}: {e}")
        
        self.log(f"❌ Falha ao testar túnel em todas as tentativas")
        return False
    
    def verificar_antes_publicar(self, device_config: DeviceConfig) -> bool:
        """Verifica se o túnel está funcionando antes de publicar na API"""
        if not device_config.tunnel_url:
            self.log(f"❌ {device_config.identification}: Sem URL para testar")
            return False
        
        # Verifica se é trycloudflare.com
        if not ".trycloudflare.com" in device_config.tunnel_url:
            self.log(f"⚠️ URL não é trycloudflare.com: {device_config.tunnel_url}")
            return False
        
        self.log(f"🔍 Verificando {device_config.identification} antes de publicar...")
        
        # 1. Verifica se o relógio está respondendo diretamente
        relogio_ok = self.testar_login_relogio(device_config, via_tunnel=False)
        if not relogio_ok:
            self.log(f"❌ Relógio não está respondendo diretamente")
            return False
        
        # 2. Verifica se o túnel está respondendo
        if not self.testar_url_tunnel(device_config):
            self.log(f"❌ Túnel não está respondendo")
            return False
        
        # 3. Verifica login via túnel (apenas para ControlID)
        if self._is_controlid(device_config):
            login_via_tunnel = self.testar_login_relogio(device_config, via_tunnel=True)
            if not login_via_tunnel:
                self.log(f"❌ Login via túnel falhou")
                return False
        
        self.log(f"✅ {device_config.identification} verificado com sucesso!")
        return True
    
    def atualizar_dispositivo(self, token: str, device_config: DeviceConfig, novo_ip: str):
        device_id = device_config.device_id
        
        # Verifica se já foi verificado recentemente
        if device_id in self.url_verified and self.url_verified[device_id] == novo_ip:
            if time.time() - self.url_verified.get(f"{device_id}_time", 0) < 300:
                self.log(f"⏭️ Pulando (verificado há <5min)")
                return True
        
        # VERIFICA ANTES DE PUBLICAR
        if not self.verificar_antes_publicar(device_config):
            self.log(f"❌ Verificação falhou. Não vou publicar {device_config.identification}.")
            return False
        
        device_type = self._determine_device_type(device_config)
        
        device_data = {
            "iud": device_config.device_id,
            "facialRecognitionDeviceType": device_type,
            "afdSerialNumber": device_config.afd_serial_number,
            "ip": novo_ip,
            "identification": device_config.identification,
            "userDevice": device_config.user_device,
            "passwordDevice": device_config.password_device,
            "fixedGeolocation": {
                "latitude": device_config.latitude,
                "longitude": device_config.longitude
            },
            "timezone": device_config.timezone
        }
        
        headers = {
            "Authorization": token,
            "Content-Type": "application/json",
            "Accept": "application/json"
        }
        
        try:
            self.log(f"🔄 Publicando {device_config.identification} na API com URL {novo_ip}")
            
            resp = requests.put(
                self.api_config.device_url, 
                json=device_data, 
                headers=headers, 
                timeout=30
            )
            
            self.log(f"📡 PUT Response: {resp.status_code}")
            
            if resp.status_code == 404:
                self.log(f"⚠️ Dispositivo não encontrado, criando...")
                resp = requests.post(
                    self.api_config.device_url, 
                    json=device_data, 
                    headers=headers, 
                    timeout=30
                )
                self.log(f"📡 POST Response: {resp.status_code}")
            
            if resp.status_code >= 400:
                self.log(f"❌ Erro na API: {resp.status_code}")
                if resp.text:
                    self.log(f"   Resposta: {resp.text[:500]}")
                return False
            
            self.log(f"✅ {device_config.identification} publicado na API com sucesso!")
            device_config.tunnel_url = novo_ip
            
            self.url_verified[device_id] = novo_ip
            self.url_verified[f"{device_id}_time"] = time.time()
            
            return True
            
        except requests.exceptions.Timeout:
            self.log(f"⏰ Timeout ao publicar na API")
            return False
        except Exception as e:
            self.log(f"❌ Erro ao publicar na API: {e}")
            return False
    
    def iniciar_cloudflared_tunnel(self, device_config: DeviceConfig):
        """Inicia túnel usando Cloudflare Tunnel"""
        port = int(device_config.local_port)
        ip = device_config.local_ip
        
        cloudflared = self.cloudflare_installer.get_cloudflared_path()
        if not cloudflared:
            self.log("❌ Cloudflared não encontrado")
            return None
        
        self.log(f"🚀 Iniciando Cloudflare Tunnel para {device_config.identification}...")
        self.log(f"📡 Conectando {ip}:{port} → Cloudflare")
        
        comando = [
            cloudflared, "tunnel",
            "--url", f"http://{ip}:{port}"
        ]
        
        try:
            if self.system == "Windows":
                creationflags = subprocess.CREATE_NO_WINDOW
            else:
                creationflags = 0
            
            process = subprocess.Popen(
                comando,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1,
                creationflags=creationflags
            )
            
            self.log("✅ Cloudflare Tunnel iniciado")
            return process
            
        except Exception as e:
            self.log(f"❌ Erro no Cloudflare Tunnel: {e}")
            return None
    
    def monitorar_tunnel(self, process, device_config: DeviceConfig, url_event: threading.Event):
        ultimo_ip = None
        start_time = time.time()
        timeout = 90
        
        self.log(f"👀 Monitorando {device_config.identification}...")
        
        while time.time() - start_time < timeout:
            if process.poll() is not None:
                self.log(f"⚠️ Processo Cloudflare terminou")
                break
                
            try:
                linha = process.stdout.readline()
                if not linha:
                    time.sleep(0.1)
                    continue
                    
                self.log(f"[{device_config.identification}] {linha.strip()}")
                
                # CAPTURA APENAS URLs trycloudflare.com
                padrao = r'https?://[a-zA-Z0-9-]+\.trycloudflare\.com'
                matches = re.findall(padrao, linha)
                
                for url in matches:
                    if url and url != ultimo_ip:
                        if not url.startswith('http'):
                            url = 'https://' + url
                        
                        # IGNORA URLs que não sejam trycloudflare.com
                        if not url.endswith('.trycloudflare.com'):
                            self.log(f"⚠️ URL ignorada (não é trycloudflare.com): {url}")
                            continue
                        
                        self.log(f"🌐 URL capturada: {url}")
                        
                        ultimo_ip = url
                        device_config.tunnel_url = url
                        self.failure_count[device_config.device_id] = 0
                        url_event.set()
                        
                        self.log(f"⏳ Aguardando 15s para estabilização...")
                        time.sleep(15)
                        
                        # VERIFICA ANTES DE PUBLICAR
                        if self.verificar_antes_publicar(device_config):
                            self.log(f"✅ {device_config.identification} verificado! Publicando...")
                            
                            token = self.obter_token_com_cache()
                            if token:
                                for tentativa in range(3):
                                    if self.atualizar_dispositivo(token, device_config, url):
                                        self.log(f"✅ {device_config.identification} publicado com sucesso!")
                                        break
                                    self.log(f"⚠️ Tentativa {tentativa+1} de publicação falhou")
                                    time.sleep(5)
                            else:
                                self.log("❌ Falha ao obter token")
                        else:
                            self.log(f"❌ Verificação falhou. Não vou publicar {device_config.identification}.")
                        
                        if self.log_callback:
                            self.log_callback(f"TUNNEL_URL:{device_config.device_id}:{url}")
            except Exception as e:
                self.log(f"⚠️ Erro no monitoramento: {e}")
                time.sleep(1)
        
        if not url_event.is_set():
            self.log(f"⏰ Nenhuma URL capturada em {timeout}s")
            process.terminate()
            process.wait(timeout=2)
            if process.poll() is None:
                process.kill()
    
    def iniciar_tunnel(self, device_config: DeviceConfig):
        self.log(f"🔍 Testando relógio {device_config.local_ip}:{device_config.local_port}...")
        
        # Testa o relógio
        relogio_ok = self.testar_login_relogio(device_config, via_tunnel=False)
        if not relogio_ok:
            self.log(f"⚠️ Relógio não está respondendo, mas vamos tentar...")
        
        # Verifica Cloudflare
        if not self.cloudflare_installer.verificar_e_instalar():
            self.log("❌ Cloudflare Tunnel não disponível")
            return None
        
        # Inicia o túnel
        process = self.iniciar_cloudflared_tunnel(device_config)
        
        if not process:
            self.log(f"❌ Falha ao iniciar túnel para {device_config.identification}")
            return None
        
        url_event = threading.Event()
        monitor_thread = threading.Thread(
            target=self.monitorar_tunnel,
            args=(process, device_config, url_event),
            daemon=True
        )
        monitor_thread.start()
        
        self.active_tunnels[device_config.device_id] = {
            "process": process,
            "config": device_config,
            "thread": monitor_thread,
            "url_event": url_event
        }
        
        self.log(f"✅ Túnel para {device_config.identification} iniciado")
        return process
    
    def iniciar_todos_tuneis(self):
        self.log("🚀 Iniciando todos os túneis...")
        
        # Verifica Cloudflare
        if not self.cloudflare_installer.verificar_e_instalar():
            self.log("❌ Cloudflare Tunnel não disponível")
            return False
        
        # Inicia túneis para cada dispositivo
        for device in self.devices:
            self.iniciar_tunnel(device)
            time.sleep(3)
        
        self.log(f"✅ {len(self.devices)} túnel(s) iniciado(s)")
        self.start_monitoring()
        return True
    
    def start_monitoring(self):
        if self.monitoring:
            return
        self.monitoring = True
        self.stop_event.clear()
        self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self.monitor_thread.start()
        self.periodic_update_thread = threading.Thread(target=self._periodic_update_loop, daemon=True)
        self.periodic_update_thread.start()
        self.log("🔍 Monitoramento iniciado")
    
    def stop_monitoring(self):
        self.monitoring = False
        self.stop_event.set()
        if self.monitor_thread:
            self.monitor_thread.join(timeout=2)
        if self.periodic_update_thread:
            self.periodic_update_thread.join(timeout=2)
        self.log("🛑 Monitoramento parado")
    
    def _periodic_update_loop(self):
        self.log(f"🕒 Atualização a cada {self.update_interval}s")
        while not self.stop_event.is_set():
            time.sleep(self.update_interval)
            if self.stop_event.is_set():
                break
            self.log("⏰ Atualização periódica...")
            self.atualizar_todos_dispositivos()
    
    def _monitor_loop(self):
        while not self.stop_event.is_set():
            try:
                for device_id, tunnel_info in list(self.active_tunnels.items()):
                    process = tunnel_info["process"]
                    device_config = tunnel_info["config"]
                    
                    if process.poll() is not None:
                        self.log(f"⚠️ Túnel {device_config.identification} caiu")
                        self._restart_tunnel(device_config)
                        continue
                    
                    if device_config.tunnel_url and device_config.tunnel_url != "Nenhum túnel ativo":
                        if device_id in self.url_verified:
                            if time.time() - self.url_verified.get(f"{device_id}_time", 0) > 300:
                                # Verifica se ainda está funcionando
                                if not self.verificar_antes_publicar(device_config):
                                    self.log(f"⚠️ Túnel {device_config.identification} falhou na verificação")
                                    self._restart_tunnel(device_config)
                                    continue
                
                if self.reboot_interval > 0 and (time.time() - self.last_reboot_time) >= self.reboot_interval:
                    self.log("🔄 Reboot periódico")
                    self._reboot_all_tunnels()
                    self.last_reboot_time = time.time()
                
                time.sleep(self.check_interval)
            except Exception as e:
                self.log(f"❌ Erro no monitoramento: {e}")
                time.sleep(10)
    
    def _restart_tunnel(self, device_config: DeviceConfig):
        device_id = device_config.device_id
        self.failure_count[device_id] = self.failure_count.get(device_id, 0) + 1
        wait = min(60, 10 * (2 ** (self.failure_count[device_id] - 1)))
        self.log(f"⏳ Aguardando {wait}s...")
        time.sleep(wait)
        
        self.parar_tunnel(device_id)
        time.sleep(2)
        self.iniciar_tunnel(device_config)
    
    def _reboot_all_tunnels(self):
        for device_id in list(self.active_tunnels.keys()):
            device_config = self.active_tunnels[device_id]["config"]
            self._restart_tunnel(device_config)
    
    def parar_tunnel(self, device_id):
        if device_id in self.active_tunnels:
            process = self.active_tunnels[device_id]["process"]
            process.terminate()
            process.wait(timeout=2)
            if process.poll() is None:
                process.kill()
            del self.active_tunnels[device_id]
            self.log(f"🛑 Túnel {device_id} parado")
            return True
        return False
    
    def parar_todos_tuneis(self):
        self.log("🛑 Parando todos os túneis...")
        self.stop_monitoring()
        for device_id in list(self.active_tunnels.keys()):
            self.parar_tunnel(device_id)
        self.log("✅ Todos os túneis parados")
    
    def atualizar_todos_dispositivos(self):
        if not self.active_tunnels:
            return
        
        token = self.obter_token_com_cache()
        if not token:
            self.log("❌ Sem token")
            return
        
        for device_id in list(self.active_tunnels.keys()):
            tunnel_info = self.active_tunnels.get(device_id)
            if not tunnel_info:
                continue
            device_config = tunnel_info["config"]
            if device_config.tunnel_url and device_config.tunnel_url != "Nenhum túnel ativo":
                if device_id in self.url_verified:
                    if time.time() - self.url_verified.get(f"{device_id}_time", 0) < 300:
                        continue
                
                # Verifica antes de atualizar
                if self.verificar_antes_publicar(device_config):
                    for tentativa in range(3):
                        if self.atualizar_dispositivo(token, device_config, device_config.tunnel_url):
                            break
                        self.log(f"⚠️ Tentativa {tentativa+1} falhou para {device_config.identification}")
                        time.sleep(5)
                        if tentativa == 2:
                            self.cached_token = None
                else:
                    self.log(f"⚠️ {device_config.identification} falhou na verificação, pulando atualização")

# ================== FUNÇÕES DE CONFIGURAÇÃO ==================
def carregar_configuracao() -> tuple[APIConfig, List[DeviceConfig]]:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            api_config = APIConfig(
                login_url=data.get("api_config", {}).get("login_url", "https://faceum-api.dtfaceum.com/api/user/login"),
                device_url=data.get("api_config", {}).get("device_url", "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice"),
                username=data.get("api_config", {}).get("username", "usuario@empresa.com.br"),
                password=data.get("api_config", {}).get("password", "SUA_SENHA_AQUI")
            )
            
            devices = []
            for device_data in data.get("devices", []):
                device = DeviceConfig(
                    device_id=device_data.get("device_id", ""),
                    identification=device_data.get("identification", ""),
                    local_ip=device_data.get("local_ip", "127.0.0.1"),
                    local_port=device_data.get("local_port", "80"),
                    user_device=device_data.get("user_device", "admin"),
                    password_device=device_data.get("password_device", "admin"),
                    latitude=device_data.get("latitude", -11.150352),
                    longitude=device_data.get("longitude", -50.170807),
                    timezone=device_data.get("timezone", "America/Sao_Paulo"),
                    tunnel_url=device_data.get("tunnel_url"),
                    afd_serial_number=device_data.get("afd_serial_number", 0),
                    device_type=device_data.get("device_type", 0)
                )
                devices.append(device)
            
            print(f"✅ Carregados {len(devices)} dispositivos")
            return api_config, devices
        except Exception as e:
            print(f"❌ Erro ao carregar: {e}")
    
    print("📝 Criando configuração com dados de exemplo...")
    api_config = APIConfig(
        login_url="https://faceum-api.dtfaceum.com/api/user/login",
        device_url="https://faceum-api.dtfaceum.com/api/facialRecognitionDevice",
        username="usuario@empresa.com.br",
        password="SUA_SENHA_AQUI"
    )
    
    devices = []
    for dev_data in DEFAULT_DEVICES:
        device = DeviceConfig(**dev_data)
        devices.append(device)
    
    salvar_configuracao(api_config, devices)
    print(f"✅ Criados {len(devices)} dispositivos de exemplo")
    
    return api_config, devices

def salvar_configuracao(api_config: APIConfig, devices: List[DeviceConfig]):
    try:
        data = {
            "api_config": asdict(api_config),
            "devices": [asdict(device) for device in devices]
        }
        with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        print(f"✅ Configuração salva")
        return True
    except Exception as e:
        print(f"❌ Erro ao salvar: {e}")
        return False

# ================== INTERFACE GRÁFICA ==================
class TunnelGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("🚀 Gerenciador de Túneis - Cloudflare")
        self.root.geometry("1300x700")
        
        self.api_config, self.devices = carregar_configuracao()
        self.manager = None
        
        self.log_text = None
        self.devices_tree = None
        self.buttons_container = None
        self.api_entries = {}
        
        self.setup_styles()
        self.create_widgets()
        
        self.root.after(3000, self.iniciar_automatico)
    
    def iniciar_automatico(self):
        if self.devices:
            self.log_message(f"🚀 Iniciando {len(self.devices)} túneis automaticamente...")
            self.iniciar_todos_tuneis(confirmar=False)
        else:
            self.log_message("ℹ️ Nenhum dispositivo configurado.")
    
    def setup_styles(self):
        style = ttk.Style()
        style.theme_use('clam')
        self.bg_color = "#f0f0f0"
        self.log_bg = "#2e2e2e"
        self.log_fg = "#00ff00"
        self.root.configure(bg=self.bg_color)
    
    def create_widgets(self):
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main_frame.columnconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=1)
        main_frame.rowconfigure(1, weight=1)
        
        title_frame = ttk.Frame(main_frame)
        title_frame.grid(row=0, column=0, columnspan=2, pady=(0,10), sticky=(tk.W,tk.E))
        ttk.Label(title_frame, text="🚀 Gerenciador de Túneis - Cloudflare",
                 font=("Arial",16,"bold")).pack()
        ttk.Label(title_frame, text=f"Gerencie múltiplos túneis Cloudflare - {len(self.devices)} dispositivo(s)",
                 font=("Arial",10)).pack()
        
        self.create_api_config_frame(main_frame)
        self.create_devices_frame(main_frame)
        self.create_log_frame(main_frame)
        self.create_controls_frame(main_frame)
    
    def create_api_config_frame(self, parent):
        api_frame = ttk.LabelFrame(parent, text="🔑 Configuração da API", padding="10")
        api_frame.grid(row=1, column=0, padx=(0,5), pady=5, sticky=(tk.W,tk.E,tk.N,tk.S))
        
        labels = ["Login URL:", "Device URL:", "Usuário:", "Senha:"]
        entries = ["login_url", "device_url", "username", "password"]
        defaults = [
            self.api_config.login_url,
            self.api_config.device_url,
            self.api_config.username,
            self.api_config.password
        ]
        self.api_entries = {}
        for i, (label, entry, default) in enumerate(zip(labels, entries, defaults)):
            ttk.Label(api_frame, text=label).grid(row=i, column=0, sticky=tk.W, pady=2)
            widget = ttk.Entry(api_frame, width=40, show="*" if entry=="password" else "")
            widget.grid(row=i, column=1, pady=2, padx=(5,0))
            if default:
                widget.insert(0, default)
            self.api_entries[entry] = widget
        
        btn_frame = ttk.Frame(api_frame)
        btn_frame.grid(row=4, column=0, columnspan=2, pady=10)
        ttk.Button(btn_frame, text="💾 Salvar API", command=self.salvar_config_api).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="🆔 Testar API", command=self.testar_conexao_api).pack(side=tk.LEFT, padx=5)
        ttk.Button(btn_frame, text="🔍 Diagnóstico", command=self.diagnosticar_portas).pack(side=tk.LEFT, padx=5)
    
    def create_devices_frame(self, parent):
        devices_frame = ttk.LabelFrame(parent, text="📱 Dispositivos", padding="10")
        devices_frame.grid(row=1, column=1, padx=(5,0), pady=5, sticky=(tk.W,tk.E,tk.N,tk.S))
        
        tree_container = ttk.Frame(devices_frame)
        tree_container.grid(row=0, column=0, sticky=(tk.W,tk.E,tk.N,tk.S))
        tree_container.columnconfigure(0, weight=1)
        tree_container.rowconfigure(0, weight=1)
        
        columns = ("ID", "Identificação", "IP", "Porta", "AFD", "Tipo", "Status", "URL")
        self.devices_tree = ttk.Treeview(tree_container, columns=columns, show="headings", height=8)
        for col in columns:
            self.devices_tree.heading(col, text=col)
        self.devices_tree.column("ID", width=100)
        self.devices_tree.column("Identificação", width=150)
        self.devices_tree.column("IP", width=120)
        self.devices_tree.column("Porta", width=60)
        self.devices_tree.column("AFD", width=60)
        self.devices_tree.column("Tipo", width=80)
        self.devices_tree.column("Status", width=100)
        self.devices_tree.column("URL", width=250)
        
        v_scroll = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self.devices_tree.yview)
        self.devices_tree.configure(yscrollcommand=v_scroll.set)
        self.devices_tree.grid(row=0, column=0, sticky=(tk.W,tk.E,tk.N,tk.S))
        v_scroll.grid(row=0, column=1, sticky=(tk.N,tk.S))
        
        self.buttons_container = ttk.Frame(tree_container)
        self.buttons_container.grid(row=0, column=2, sticky=(tk.N), padx=(5,0))
        self.devices_tree.bind('<<TreeviewSelect>>', self.on_tree_select)
        
        devices_frame.columnconfigure(0, weight=1)
        devices_frame.rowconfigure(0, weight=1)
        
        bottom_buttons = ttk.Frame(devices_frame)
        bottom_buttons.grid(row=1, column=0, pady=10, sticky=(tk.W,tk.E))
        ttk.Button(bottom_buttons, text="➕ Adicionar", command=self.adicionar_dispositivo).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_buttons, text="✏️ Editar", command=self.editar_dispositivo).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_buttons, text="🗑️ Remover", command=self.remover_dispositivo).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_buttons, text="🔄 Atualizar", command=self.atualizar_lista_dispositivos).pack(side=tk.LEFT, padx=5)
        
        self.atualizar_lista_dispositivos()
    
    def on_tree_select(self, event):
        self.update_side_buttons()
    
    def update_side_buttons(self):
        if not self.buttons_container:
            return
            
        for widget in self.buttons_container.winfo_children():
            widget.destroy()
        
        selection = self.devices_tree.selection()
        if not selection:
            return
        
        item = selection[0]
        values = self.devices_tree.item(item, "values")
        if not values:
            return
            
        device_id = values[0]
        device = next((d for d in self.devices if d.device_id == device_id), None)
        if not device:
            return
        
        is_controlid = "ControlID" in values[5] if len(values) > 5 else False
        
        if device.tunnel_url and device.tunnel_url != "Nenhum túnel ativo":
            ttk.Button(self.buttons_container, text="📋 Copiar URL", width=12,
                       command=lambda d=device: self.copiar_url_dispositivo(d)).pack(pady=2)
            ttk.Button(self.buttons_container, text="🌐 Abrir URL", width=12,
                       command=lambda d=device: self.abrir_url_dispositivo(d)).pack(pady=2)
            ttk.Button(self.buttons_container, text="🛑 Parar", width=12,
                       command=lambda d=device: self.parar_tunnel_dispositivo(d)).pack(pady=2)
            ttk.Button(self.buttons_container, text="🔗 Verificar", width=12,
                       command=lambda d=device: self.verificar_url_dispositivo(d)).pack(pady=2)
        else:
            ttk.Button(self.buttons_container, text="🚀 Iniciar", width=12,
                       command=lambda d=device: self.iniciar_tunnel_dispositivo(d)).pack(pady=2)
        
        if is_controlid:
            ttk.Button(self.buttons_container, text="🔐 Testar Login", width=12,
                       command=lambda d=device: self.testar_login_dispositivo(d)).pack(pady=2)
    
    def verificar_url_dispositivo(self, device):
        if device.tunnel_url and device.tunnel_url != "Nenhum túnel ativo":
            self.log_message(f"🔍 Verificando URL de {device.identification}...")
            if self.manager:
                if self.manager.verificar_antes_publicar(device):
                    self.log_message(f"✅ URL/Login OK: {device.tunnel_url}")
                    messagebox.showinfo("Sucesso", f"URL e login verificados!\n{device.tunnel_url}")
                else:
                    self.log_message(f"❌ URL/Login falhou")
                    messagebox.showerror("Erro", f"URL ou login falhou!\n{device.tunnel_url}")
    
    def testar_login_dispositivo(self, device):
        if not self.manager:
            self.log_message(f"❌ Manager não iniciado")
            return
        
        if not self.manager._is_controlid(device):
            self.log_message(f"ℹ️ {device.identification} é Intelbras - não requer teste de login")
            messagebox.showinfo("Info", f"{device.identification} é Intelbras.\nNão requer teste de login.")
            return
        
        self.log_message(f"🔐 Testando login ControlID para {device.identification}...")
        
        self.log_message(f"📡 Testando login direto no relógio...")
        if self.manager.testar_login_relogio(device, via_tunnel=False):
            self.log_message(f"✅ Login direto OK para {device.identification}")
        else:
            self.log_message(f"❌ Login direto falhou para {device.identification}")
        
        if device.tunnel_url and device.tunnel_url != "Nenhum túnel ativo":
            self.log_message(f"📡 Testando login via túnel...")
            if self.manager.testar_login_relogio(device, via_tunnel=True):
                self.log_message(f"✅ Login via túnel OK para {device.identification}")
                messagebox.showinfo("Sucesso", f"Login ControlID via túnel OK!\n{device.tunnel_url}")
            else:
                self.log_message(f"❌ Login via túnel falhou para {device.identification}")
                messagebox.showerror("Erro", f"Login ControlID via túnel falhou!\n{device.tunnel_url}")
        else:
            self.log_message(f"⚠️ Sem URL para testar via túnel")
    
    def copiar_url_dispositivo(self, device):
        if device.tunnel_url and device.tunnel_url != "Nenhum túnel ativo":
            self.root.clipboard_clear()
            self.root.clipboard_append(device.tunnel_url)
            self.log_message(f"📋 URL copiada: {device.tunnel_url}")
            messagebox.showinfo("URL Copiada", f"URL copiada:\n{device.tunnel_url}")
    
    def abrir_url_dispositivo(self, device):
        if device.tunnel_url and device.tunnel_url != "Nenhum túnel ativo":
            webbrowser.open(device.tunnel_url)
            self.log_message(f"🌐 Abrindo: {device.tunnel_url}")
    
    def testar_conexao_dispositivo(self, device):
        self.log_message(f"🔗 Testando {device.identification}...")
        
        try:
            url = f"http://{device.local_ip}:{device.local_port}"
            response = requests.get(url, timeout=5)
            self.log_message(f"📡 HTTP: {response.status_code}")
        except Exception as e:
            self.log_message(f"❌ HTTP: {e}")
        
        if self.manager and self.manager._is_controlid(device):
            self.testar_login_dispositivo(device)
        else:
            self.log_message(f"ℹ️ {device.identification} é Intelbras - login não testado")
    
    def iniciar_tunnel_dispositivo(self, device):
        if not self.manager:
            self.manager = TunnelManager(self.api_config, self.devices, self.log_message)
        self.log_message(f"🚀 Iniciando túnel para {device.identification}...")
        threading.Thread(target=lambda: self.manager.iniciar_tunnel(device) and self.atualizar_lista_dispositivos(), daemon=True).start()
    
    def parar_tunnel_dispositivo(self, device):
        if not self.manager:
            messagebox.showwarning("Aviso", "Nenhum manager ativo")
            return
        if messagebox.askyesno("Confirmar", f"Parar túnel de '{device.identification}'?"):
            if self.manager.parar_tunnel(device.device_id):
                device.tunnel_url = None
                self.atualizar_lista_dispositivos()
                self.update_side_buttons()
                self.log_message(f"🛑 Túnel {device.identification} parado")
    
    def create_log_frame(self, parent):
        log_frame = ttk.LabelFrame(parent, text="📝 Log do Sistema", padding="10")
        log_frame.grid(row=2, column=0, columnspan=2, pady=10, sticky=(tk.W,tk.E,tk.N,tk.S))
        
        self.log_text = scrolledtext.ScrolledText(log_frame, height=10, bg=self.log_bg, fg=self.log_fg, font=("Consolas",9))
        self.log_text.grid(row=0, column=0, sticky=(tk.W,tk.E,tk.N,tk.S))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        
        log_buttons = ttk.Frame(log_frame)
        log_buttons.grid(row=1, column=0, pady=5, sticky=tk.E)
        ttk.Button(log_buttons, text="🗑️ Limpar", command=self.limpar_log).pack(side=tk.LEFT, padx=5)
        ttk.Button(log_buttons, text="📋 Copiar", command=self.copiar_log).pack(side=tk.LEFT, padx=5)
    
    def create_controls_frame(self, parent):
        controls = ttk.Frame(parent)
        controls.grid(row=3, column=0, columnspan=2, pady=10)
        
        ttk.Button(controls, text="🚀 Iniciar Todos", 
                  command=lambda: self.iniciar_todos_tuneis(confirmar=True)).pack(side=tk.LEFT, padx=10, ipadx=20, ipady=10)
        ttk.Button(controls, text="🛑 Parar Todos", 
                  command=self.parar_todos_tuneis).pack(side=tk.LEFT, padx=10, ipadx=20, ipady=10)
        ttk.Button(controls, text="💾 Salvar Tudo", 
                  command=self.salvar_tudo).pack(side=tk.LEFT, padx=10, ipadx=20, ipady=10)
        ttk.Button(controls, text="🔍 Verificar URLs", 
                  command=self.verificar_todas_urls).pack(side=tk.LEFT, padx=10, ipadx=20, ipady=10)
        ttk.Button(controls, text="❌ Sair", 
                  command=self.root.quit).pack(side=tk.LEFT, padx=10, ipadx=20, ipady=10)
    
    def diagnosticar_portas(self):
        self.log_message("🔍 DIAGNÓSTICO DE PORTAS...")
        pm = PortManager(self.log_message)
        
        ips = pm.get_local_ips()
        self.log_message(f"📡 IPs Locais: {', '.join(ips)}")
        
        for device in self.devices:
            self.log_message(f"\n🔍 Verificando {device.identification}:")
            port = int(device.local_port)
            ip = device.local_ip
            
            if pm.check_port_available(port, ip):
                self.log_message(f"✅ Dispositivo {ip}:{port} está respondendo")
            else:
                self.log_message(f"❌ Dispositivo {ip}:{port} não responde")
                self.log_message(f"💡 Verifique se o dispositivo está ligado e na mesma rede")
        
        self.log_message("✅ DIAGNÓSTICO CONCLUÍDO")
    
    def verificar_todas_urls(self):
        self.log_message("🔍 Verificando todas as URLs...")
        if not self.manager:
            self.log_message("❌ Manager não iniciado")
            return
        
        for device in self.devices:
            if device.tunnel_url and device.tunnel_url != "Nenhum túnel ativo":
                if self.manager.verificar_antes_publicar(device):
                    self.log_message(f"✅ {device.identification}: OK")
                else:
                    self.log_message(f"❌ {device.identification}: FALHOU")
            else:
                self.log_message(f"⚠️ {device.identification}: Sem URL")
    
    def log_message(self, message):
        if self.log_text:
            self.log_text.insert(tk.END, message + "\n")
            self.log_text.see(tk.END)
            self.root.update_idletasks()
        
        if message.startswith("TUNNEL_URL:"):
            parts = message.split(":")
            if len(parts) >= 3:
                device_id = parts[1]
                url = ":".join(parts[2:])
                self.atualizar_url_dispositivo(device_id, url)
                self.update_side_buttons()
    
    def atualizar_url_dispositivo(self, device_id, url):
        if not self.devices_tree:
            return
            
        for item in self.devices_tree.get_children():
            values = list(self.devices_tree.item(item, "values"))
            if values and values[0] == device_id:
                values[6] = "✅ Ativo"
                values[7] = url
                self.devices_tree.item(item, values=tuple(values))
                for d in self.devices:
                    if d.device_id == device_id:
                        d.tunnel_url = url
                        break
                break
    
    def salvar_config_api(self):
        self.api_config.login_url = self.api_entries["login_url"].get()
        self.api_config.device_url = self.api_entries["device_url"].get()
        self.api_config.username = self.api_entries["username"].get()
        self.api_config.password = self.api_entries["password"].get()
        salvar_configuracao(self.api_config, self.devices)
        self.log_message("✅ Configuração salva")
        messagebox.showinfo("Sucesso", "Configuração salva!")
    
    def testar_conexao_api(self):
        self.log_message("🔑 Testando API...")
        temp = TunnelManager(self.api_config, [], self.log_message)
        token = temp.obter_token_com_cache()
        if token:
            self.log_message("✅ API OK!")
            messagebox.showinfo("Sucesso", "Conexão com API OK!")
        else:
            self.log_message("❌ API falhou")
            messagebox.showerror("Erro", "Falha na conexão com API")
    
    def adicionar_dispositivo(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("➕ Adicionar Dispositivo")
        dialog.geometry("550x650")
        dialog.transient(self.root)
        dialog.grab_set()

        fields = [
            ("ID do Dispositivo:", "device_id"),
            ("Identificação:", "identification"),
            ("IP Local:", "local_ip"),
            ("Porta Local:", "local_port"),
            ("Usuário:", "user_device"),
            ("Senha:", "password_device"),
            ("Nº Série AFD:", "afd_serial_number"),
            ("Tipo (0=Controladora,1=Intelbras):", "device_type"),
            ("Latitude:", "latitude"),
            ("Longitude:", "longitude"),
            ("Fuso Horário:", "timezone")
        ]
        defaults = {
            "user_device": "admin",
            "password_device": "admin",
            "device_type": "0",
            "latitude": "-11.150352",
            "longitude": "-50.170807",
            "timezone": "America/Sao_Paulo",
            "local_ip": "127.0.0.1",
            "local_port": "80"
        }
        entries = {}
        for i, (label, field) in enumerate(fields):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky=tk.W, padx=10, pady=5)
            widget = ttk.Entry(dialog, show="*" if field=="password_device" else "")
            widget.grid(row=i, column=1, sticky=(tk.W,tk.E), padx=10, pady=5)
            if field in defaults:
                widget.insert(0, defaults[field])
            entries[field] = widget
        dialog.columnconfigure(1, weight=1)

        def salvar():
            try:
                device = DeviceConfig(
                    device_id=entries["device_id"].get(),
                    identification=entries["identification"].get(),
                    local_ip=entries["local_ip"].get(),
                    local_port=entries["local_port"].get(),
                    user_device=entries["user_device"].get(),
                    password_device=entries["password_device"].get(),
                    afd_serial_number=int(entries["afd_serial_number"].get() or 0),
                    device_type=int(entries["device_type"].get() or 0),
                    latitude=float(entries["latitude"].get()),
                    longitude=float(entries["longitude"].get()),
                    timezone=entries["timezone"].get()
                )
                self.devices.append(device)
                self.atualizar_lista_dispositivos()
                salvar_configuracao(self.api_config, self.devices)
                self.log_message(f"✅ Dispositivo {device.identification} adicionado")
                dialog.destroy()
            except Exception as e:
                messagebox.showerror("Erro", f"Erro: {e}")

        ttk.Button(dialog, text="💾 Salvar", command=salvar).grid(row=len(fields), column=0, columnspan=2, pady=20)
    
    def editar_dispositivo(self):
        sel = self.devices_tree.selection()
        if not sel:
            messagebox.showwarning("Aviso", "Selecione um dispositivo")
            return
        device_id = self.devices_tree.item(sel[0], "values")[0]
        device = next((d for d in self.devices if d.device_id == device_id), None)
        if not device:
            return
        
        dialog = tk.Toplevel(self.root)
        dialog.title("✏️ Editar Dispositivo")
        dialog.geometry("550x650")
        dialog.transient(self.root)
        dialog.grab_set()
        
        fields = [
            ("ID do Dispositivo:", "device_id"),
            ("Identificação:", "identification"),
            ("IP Local:", "local_ip"),
            ("Porta Local:", "local_port"),
            ("Usuário:", "user_device"),
            ("Senha:", "password_device"),
            ("Nº Série AFD:", "afd_serial_number"),
            ("Tipo (0=Controladora,1=Intelbras):", "device_type"),
            ("Latitude:", "latitude"),
            ("Longitude:", "longitude"),
            ("Fuso Horário:", "timezone")
        ]
        entries = {}
        for i, (label, field) in enumerate(fields):
            ttk.Label(dialog, text=label).grid(row=i, column=0, sticky=tk.W, padx=10, pady=5)
            widget = ttk.Entry(dialog, show="*" if field=="password_device" else "")
            widget.grid(row=i, column=1, sticky=(tk.W,tk.E), padx=10, pady=5)
            val = str(getattr(device, field))
            widget.insert(0, val)
            entries[field] = widget
        dialog.columnconfigure(1, weight=1)
        
        def salvar():
            try:
                device.device_id = entries["device_id"].get()
                device.identification = entries["identification"].get()
                device.local_ip = entries["local_ip"].get()
                device.local_port = entries["local_port"].get()
                device.user_device = entries["user_device"].get()
                device.password_device = entries["password_device"].get()
                device.afd_serial_number = int(entries["afd_serial_number"].get() or 0)
                device.device_type = int(entries["device_type"].get() or 0)
                device.latitude = float(entries["latitude"].get())
                device.longitude = float(entries["longitude"].get())
                device.timezone = entries["timezone"].get()
                self.atualizar_lista_dispositivos()
                salvar_configuracao(self.api_config, self.devices)
                self.log_message(f"✅ Dispositivo {device.identification} atualizado")
                dialog.destroy()
            except Exception as e:
                messagebox.showerror("Erro", f"Erro: {e}")
        
        ttk.Button(dialog, text="💾 Salvar", command=salvar).grid(row=len(fields), column=0, columnspan=2, pady=20)
    
    def remover_dispositivo(self):
        sel = self.devices_tree.selection()
        if not sel:
            messagebox.showwarning("Aviso", "Selecione um dispositivo")
            return
        device_id = self.devices_tree.item(sel[0], "values")[0]
        device = next((d for d in self.devices if d.device_id == device_id), None)
        if device and messagebox.askyesno("Confirmar", f"Remover {device.identification}?"):
            self.devices = [d for d in self.devices if d.device_id != device_id]
            if self.manager:
                self.manager.parar_tunnel(device_id)
            self.atualizar_lista_dispositivos()
            salvar_configuracao(self.api_config, self.devices)
            self.log_message(f"🗑️ Dispositivo {device.identification} removido")
    
    def atualizar_lista_dispositivos(self):
        if not self.devices_tree:
            return
            
        for item in self.devices_tree.get_children():
            self.devices_tree.delete(item)
        
        for d in self.devices:
            status = "✅ Ativo" if d.tunnel_url and d.tunnel_url != "Nenhum túnel ativo" else "⏹️ Parado"
            url = d.tunnel_url if d.tunnel_url else "Nenhum túnel ativo"
            tipo = "ControlID" if "controlid" in d.device_id.lower() else "Intelbras"
            self.devices_tree.insert("", tk.END, values=(
                d.device_id, d.identification, d.local_ip, d.local_port,
                d.afd_serial_number, tipo, status, url
            ))
        
        self.update_side_buttons()
        if self.log_text:
            self.log_text.insert(tk.END, f"🔄 Lista atualizada: {len(self.devices)} dispositivo(s)\n")
            self.log_text.see(tk.END)
    
    def limpar_log(self):
        if self.log_text:
            self.log_text.delete(1.0, tk.END)
    
    def copiar_log(self):
        if self.log_text:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.log_text.get(1.0, tk.END))
            self.log_message("📋 Log copiado")
    
    def iniciar_todos_tuneis(self, confirmar=True):
        if not self.devices:
            if confirmar:
                messagebox.showwarning("Aviso", "Nenhum dispositivo")
            else:
                self.log_message("ℹ️ Nenhum dispositivo para iniciar.")
            return

        if confirmar and not messagebox.askyesno("Confirmar", f"Iniciar túneis para {len(self.devices)} dispositivo(s)?"):
            return

        if confirmar:
            self.salvar_config_api()

        self.manager = TunnelManager(self.api_config, self.devices, self.log_message)
        threading.Thread(target=self.manager.iniciar_todos_tuneis, daemon=True).start()
        self.log_message(f"🚀 Iniciando {len(self.devices)} túnel(s)...")
    
    def parar_todos_tuneis(self):
        if self.manager:
            if messagebox.askyesno("Confirmar", "Parar todos os túneis?"):
                self.manager.parar_todos_tuneis()
                self.manager = None
                for d in self.devices:
                    d.tunnel_url = None
                self.atualizar_lista_dispositivos()
                self.log_message("🛑 Todos os túneis parados")
        else:
            messagebox.showwarning("Aviso", "Nenhum túnel em execução")
    
    def salvar_tudo(self):
        self.salvar_config_api()
        salvar_configuracao(self.api_config, self.devices)
        self.log_message("💾 Configurações salvas")
        messagebox.showinfo("Sucesso", "Configurações salvas!")
    
    def run(self):
        self.root.mainloop()

def main():
    app = TunnelGUI()
    app.run()

if __name__ == "__main__":
    main()
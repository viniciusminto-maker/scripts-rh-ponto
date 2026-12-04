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
import sys
import winreg
import random
import string
import socket
import tempfile
import shutil

CONFIG_FILE = "tunnel_config.json"
STARTUP_NAME = "TunnelManager"
LT_TOKEN_FILE = "SEU_TOKEN_AQUI"
NGROK_AUTH_TOKEN = ""  # Coloque seu token do ngrok aqui (opcional, mas recomendado)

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
    last_sent_url: Optional[str] = None
    tunnel_token: str = ""
    tunnel_method: str = "ngrok"  # ngrok ou localtunnel

@dataclass
class APIConfig:
    login_url: str = "https://faceum-api.dtfaceum.com/api/user/login"
    device_url: str = "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice"
    username: str = ""
    password: str = ""
    run_hidden: bool = False
    auto_startup: bool = False

class TunnelManager:
    def __init__(self, api_config: APIConfig, devices: List[DeviceConfig], log_callback=None):
        self.api_config = api_config
        self.devices = devices
        self.log_callback = log_callback
        self.active_tunnels = {}
        self.cached_token = None
        self.token_expiry = 0
        self.monitoring = False
        self.monitor_thread = None
        self.update_interval = 60
        self.ngrok_process = None
        
        # Garantir tokens para dispositivos
        for device in self.devices:
            if device.last_sent_url is None:
                device.last_sent_url = device.tunnel_url
            
            if not device.tunnel_token:
                token = self.carregar_token(device.device_id)
                if not token:
                    token = self.gerar_token()
                    self.salvar_token(device.device_id, token)
                device.tunnel_token = token
        
        # Verificar dependências
        self.verificar_dependencias()
    
    def gerar_token(self):
        return ''.join(random.choices(string.ascii_lowercase + string.digits, k=20))
    
    def salvar_token(self, device_id: str, token: str):
        tokens = {}
        if os.path.exists(LT_TOKEN_FILE):
            with open(LT_TOKEN_FILE, 'r') as f:
                tokens = json.load(f)
        tokens[device_id] = token
        with open(LT_TOKEN_FILE, 'w') as f:
            json.dump(tokens, f)
    
    def carregar_token(self, device_id: str) -> str:
        if os.path.exists(LT_TOKEN_FILE):
            with open(LT_TOKEN_FILE, 'r') as f:
                tokens = json.load(f)
                return tokens.get(device_id, "")
        return ""
    
    def verificar_dependencias(self):
        """Verifica e instala dependências necessárias"""
        # Verificar Node.js
        if not self.verificar_nodejs():
            self.log("⚠️ Node.js não encontrado. Tentando instalar...")
            if not self.instalar_nodejs():
                self.log("❌ Falha ao instalar Node.js. Usando ngrok fallback...")
        
        # Verificar ngrok
        self.ngrok_path = self.encontrar_ngrok()
        if not self.ngrok_path:
            self.log("📦 Baixando ngrok...")
            self.ngrok_path = self.baixar_ngrok()
    
    def verificar_nodejs(self):
        """Verifica se Node.js está instalado"""
        try:
            result = subprocess.run(["node", "--version"], capture_output=True, timeout=5)
            return result.returncode == 0
        except:
            return False
    
    def instalar_nodejs(self):
        """Baixa e instala Node.js automaticamente"""
        try:
            self.log("⬇️ Baixando Node.js...")
            node_url = "https://nodejs.org/dist/v20.10.0/node-v20.10.0-x64.msi"
            node_installer = os.path.join(tempfile.gettempdir(), "node_installer.msi")
            
            # Download
            response = requests.get(node_url, stream=True)
            with open(node_installer, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            
            self.log("📦 Instalando Node.js...")
            # Instalação silenciosa
            subprocess.run(["msiexec", "/i", node_installer, "/quiet", "/norestart"], 
                          timeout=120)
            time.sleep(5)
            
            # Limpar
            os.remove(node_installer)
            
            self.log("✅ Node.js instalado! Reinicie o programa.")
            return True
        except Exception as e:
            self.log(f"❌ Erro instalar Node.js: {e}")
            return False
    
    def encontrar_ngrok(self):
        """Procura ngrok no sistema"""
        # Verificar se está no PATH
        ngrok_path = shutil.which("ngrok")
        if ngrok_path:
            return ngrok_path
        
        # Verificar na pasta do programa
        local_ngrok = os.path.join(os.path.dirname(sys.executable), "ngrok.exe")
        if os.path.exists(local_ngrok):
            return local_ngrok
        
        return None
    
    def baixar_ngrok(self):
        """Baixa ngrok.exe"""
        try:
            import urllib.request
            import zipfile
            
            self.log("⬇️ Baixando ngrok...")
            ngrok_url = "https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-windows-amd64.zip"
            zip_path = os.path.join(tempfile.gettempdir(), "ngrok.zip")
            extract_path = os.path.dirname(sys.executable)
            
            # Download
            urllib.request.urlretrieve(ngrok_url, zip_path)
            
            # Extrair
            with zipfile.ZipFile(zip_path, 'r') as zip_ref:
                zip_ref.extractall(extract_path)
            
            # Limpar
            os.remove(zip_path)
            
            ngrok_exe = os.path.join(extract_path, "ngrok.exe")
            self.log("✅ ngrok baixado com sucesso!")
            
            # Configurar autenticação se token fornecido
            if NGROK_AUTH_TOKEN:
                subprocess.run([ngrok_exe, "config", "add-authtoken", NGROK_AUTH_TOKEN], 
                             capture_output=True)
            
            return ngrok_exe
        except Exception as e:
            self.log(f"❌ Erro baixar ngrok: {e}")
            return None
    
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
    
    def obter_token_api(self, force_refresh=False):
        now = time.time()
        if not force_refresh and self.cached_token and now < self.token_expiry:
            return self.cached_token
        
        self.log("🔑 Autenticando na API...")
        try:
            resp = requests.post(
                self.api_config.login_url,
                json={"username": self.api_config.username, "password": self.api_config.password},
                timeout=30
            )
            resp.raise_for_status()
            token = resp.headers.get("Authorization")
            if not token:
                raise Exception("Token não encontrado")
            
            expires_in = 3000
            self.cached_token = token
            self.token_expiry = now + expires_in - 60
            self.log(f"✅ Autenticado com sucesso")
            return token
        except Exception as e:
            self.log(f"❌ Erro na autenticação: {e}")
            return None
    
    def testar_url(self, url: str, timeout: int = 10) -> bool:
        if not url:
            return False
        try:
            response = requests.get(url, timeout=timeout)
            return response.status_code < 500
        except:
            return False
    
    def atualizar_dispositivo(self, token: str, device_config: DeviceConfig, url: str):
        device_type = self._determine_device_type(device_config)
        device_data = {
            "iud": device_config.device_id,
            "facialRecognitionDeviceType": device_type,
            "afdSerialNumber": device_config.afd_serial_number,
            "ip": url,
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
            "Content-Type": "application/json"
        }
        
        try:
            self.log(f"📤 Atualizando {device_config.identification} na API...")
            
            resp = requests.put(
                self.api_config.device_url, 
                json=device_data, 
                headers=headers, 
                timeout=30
            )
            
            if resp.status_code == 404:
                self.log(f"📝 Registrando novo dispositivo...")
                resp = requests.post(
                    self.api_config.device_url, 
                    json=device_data, 
                    headers=headers, 
                    timeout=30
                )
            
            resp.raise_for_status()
            self.log(f"✅ {device_config.identification} atualizado!")
            self.log(f"   URL: {url}")
            device_config.last_sent_url = url
            device_config.tunnel_url = url
            return True
            
        except Exception as e:
            self.log(f"❌ Erro na atualização: {e}")
            return False
    
    def iniciar_tunnel_ngrok(self, device_config: DeviceConfig):
        """Inicia túnel usando ngrok"""
        if not self.ngrok_path:
            self.log("❌ ngrok não disponível")
            return None
        
        # Nome do túnel baseado no token do dispositivo
        tunnel_name = device_config.tunnel_token[:20]
        url_fixa = f"https://{tunnel_name}.ngrok.io"  # URL será atualizada depois
        
        self.log(f"\n{'='*50}")
        self.log(f"🚀 Iniciando {device_config.identification} com ngrok")
        self.log(f"   Local: {device_config.local_ip}:{device_config.local_port}")
        
        try:
            # Configurar para rodar sem janela
            startupinfo = None
            creationflags = 0
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                creationflags = subprocess.CREATE_NO_WINDOW
            
            # Iniciar ngrok
            process = subprocess.Popen(
                [self.ngrok_path, "http", device_config.local_port, 
                 "--host-header", "rewrite"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                startupinfo=startupinfo,
                creationflags=creationflags
            )
            
            # Aguardar e obter URL
            def aguardar_tunnel():
                time.sleep(5)
                
                # Tentar obter URL da API do ngrok
                for tentativa in range(10):
                    try:
                        resp = requests.get("http://localhost:4040/api/tunnels", timeout=5)
                        if resp.status_code == 200:
                            data = resp.json()
                            if data.get('tunnels'):
                                url = data['tunnels'][0]['public_url']
                                self.log(f"✅ Túnel ngrok ativo: {url}")
                                device_config.tunnel_url = url
                                
                                if self.log_callback:
                                    self.log_callback(f"TUNNEL_URL:{device_config.device_id}:{url}")
                                
                                api_token = self.obter_token_api()
                                if api_token:
                                    self.atualizar_dispositivo(api_token, device_config, url)
                                return
                    except:
                        pass
                    
                    self.log(f"⏳ Aguardando ngrok... ({tentativa+1}/10)")
                    time.sleep(3)
                
                self.log(f"⚠️ Não foi possível obter URL do ngrok")
            
            wait_thread = threading.Thread(target=aguardar_tunnel, daemon=True)
            wait_thread.start()
            
            self.active_tunnels[device_config.device_id] = {
                "process": process,
                "config": device_config,
                "wait_thread": wait_thread,
                "type": "ngrok"
            }
            
            return process
            
        except Exception as e:
            self.log(f"❌ Erro ao iniciar ngrok: {e}")
            return None
    
    def iniciar_tunnel_localtunnel(self, device_config: DeviceConfig):
        """Inicia túnel usando localtunnel"""
        try:
            # Verificar se npx existe
            subprocess.run(["npx", "--version"], capture_output=True, check=True)
        except:
            self.log("⚠️ npx não disponível, usando ngrok...")
            return self.iniciar_tunnel_ngrok(device_config)
        
        subdomain = device_config.tunnel_token[:30]
        url_fixa = f"https://{subdomain}.loca.lt"
        
        self.log(f"\n{'='*50}")
        self.log(f"🚀 Iniciando {device_config.identification}")
        self.log(f"   URL fixa: {url_fixa}")
        self.log(f"   Local: {device_config.local_ip}:{device_config.local_port}")
        
        comando = ["npx", "lt", "--port", device_config.local_port, "--subdomain", subdomain]
        
        try:
            startupinfo = None
            creationflags = 0
            if sys.platform == "win32":
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                creationflags = subprocess.CREATE_NO_WINDOW
            
            process = subprocess.Popen(
                comando,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                bufsize=1,
                startupinfo=startupinfo,
                creationflags=creationflags
            )
            
            def aguardar_tunnel():
                time.sleep(5)
                
                for tentativa in range(8):
                    if self.testar_url(url_fixa):
                        self.log(f"✅ Túnel ativo: {url_fixa}")
                        device_config.tunnel_url = url_fixa
                        
                        if self.log_callback:
                            self.log_callback(f"TUNNEL_URL:{device_config.device_id}:{url_fixa}")
                        
                        api_token = self.obter_token_api()
                        if api_token:
                            self.atualizar_dispositivo(api_token, device_config, url_fixa)
                        return
                    else:
                        self.log(f"⏳ Aguardando túnel... ({tentativa+1}/8)")
                        time.sleep(3)
                
                self.log(f"⚠️ LocalTunnel falhou, tentando ngrok...")
                self.parar_tunnel(device_config.device_id)
                time.sleep(2)
                self.iniciar_tunnel_ngrok(device_config)
            
            wait_thread = threading.Thread(target=aguardar_tunnel, daemon=True)
            wait_thread.start()
            
            self.active_tunnels[device_config.device_id] = {
                "process": process,
                "config": device_config,
                "wait_thread": wait_thread,
                "type": "localtunnel"
            }
            
            return process
            
        except Exception as e:
            self.log(f"❌ Erro ao iniciar localtunnel: {e}")
            return self.iniciar_tunnel_ngrok(device_config)
    
    def iniciar_todos_tuneis(self):
        self.log(f"\n{'🚀'*30}")
        self.log(f"Iniciando {len(self.devices)} dispositivo(s)...")
        
        for device in self.devices:
            # Tentar localtunnel primeiro, se falhar usa ngrok
            if device.tunnel_method == "ngrok":
                self.iniciar_tunnel_ngrok(device)
            else:
                self.iniciar_tunnel_localtunnel(device)
            time.sleep(3)
        
        self.log(f"\n✅ {len(self.devices)} túnel(s) processado(s)")
        self.start_monitoring()
        return True
    
    def start_monitoring(self):
        if self.monitoring:
            return
        self.monitoring = True
        self.monitor_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self.monitor_thread.start()
        self.log("🔍 Monitoramento iniciado")
    
    def stop_monitoring(self):
        self.monitoring = False
    
    def _monitor_loop(self):
        while self.monitoring:
            try:
                for device_id, tunnel_info in list(self.active_tunnels.items()):
                    process = tunnel_info["process"]
                    device_config = tunnel_info["config"]
                    
                    if process.poll() is not None:
                        self.log(f"⚠️ Túnel {device_config.identification} caiu. Reiniciando...")
                        self._restart_tunnel(device_config)
                        continue
                    
                    if device_config.tunnel_url:
                        if not self.testar_url(device_config.tunnel_url):
                            self.log(f"⚠️ {device_config.identification}: offline, reiniciando...")
                            self._restart_tunnel(device_config)
                
                time.sleep(30)
            except Exception as e:
                self.log(f"❌ Erro monitoramento: {e}")
                time.sleep(10)
    
    def _restart_tunnel(self, device_config: DeviceConfig):
        self.parar_tunnel(device_config.device_id)
        time.sleep(3)
        if device_config.tunnel_method == "ngrok":
            self.iniciar_tunnel_ngrok(device_config)
        else:
            self.iniciar_tunnel_localtunnel(device_config)
    
    def parar_tunnel(self, device_id):
        if device_id in self.active_tunnels:
            try:
                self.active_tunnels[device_id]["process"].terminate()
                self.active_tunnels[device_id]["process"].kill()
            except:
                pass
            del self.active_tunnels[device_id]
            self.log(f"🛑 {device_id} parado")
            return True
        return False
    
    def parar_todos_tuneis(self):
        self.log("🛑 Parando todos os túneis...")
        self.stop_monitoring()
        for device_id in list(self.active_tunnels.keys()):
            self.parar_tunnel(device_id)
        self.log("✅ Todos os túneis parados")

class TunnelGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("🚀 Gerenciador de Túneis v2.0")
        self.root.geometry("1400x750")
        
        self.api_config, self.devices = self.carregar_configuracao()
        self.manager = None
        
        self.setup_styles()
        self.create_widgets()
        
        # Iniciar automaticamente se configurado
        if self.api_config.run_hidden:
            self.root.withdraw()
            self.root.after(1000, self.iniciar_automatico)
        else:
            self.root.after(1000, self.iniciar_automatico)
        
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
    
    def carregar_configuracao(self):
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, 'r') as f:
                    data = json.load(f)
                
                api_config = APIConfig(
                    login_url=data.get("api_config", {}).get("login_url", "https://faceum-api.dtfaceum.com/api/user/login"),
                    device_url=data.get("api_config", {}).get("device_url", "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice"),
                    username=data.get("api_config", {}).get("username", ""),
                    password=data.get("api_config", {}).get("password", ""),
                    run_hidden=data.get("api_config", {}).get("run_hidden", False),
                    auto_startup=data.get("api_config", {}).get("auto_startup", False)
                )
                
                devices = []
                for device_data in data.get("devices", []):
                    device = DeviceConfig(
                        device_id=device_data.get("device_id", ""),
                        identification=device_data.get("identification", ""),
                        local_ip=device_data.get("local_ip", ""),
                        local_port=str(device_data.get("local_port", "")),
                        user_device=device_data.get("user_device", "admin"),
                        password_device=device_data.get("password_device", "admin"),
                        latitude=device_data.get("latitude", -11.150352),
                        longitude=device_data.get("longitude", -50.170807),
                        timezone=device_data.get("timezone", "America/Sao_Paulo"),
                        tunnel_url=device_data.get("tunnel_url"),
                        afd_serial_number=device_data.get("afd_serial_number", 0),
                        device_type=device_data.get("device_type", 0),
                        last_sent_url=device_data.get("last_sent_url"),
                        tunnel_token=device_data.get("tunnel_token", ""),
                        tunnel_method=device_data.get("tunnel_method", "ngrok")
                    )
                    devices.append(device)
                
                return api_config, devices
            except Exception as e:
                print(f"Erro: {e}")
        return APIConfig(), []
    
    def on_closing(self):
        if self.manager:
            self.manager.parar_todos_tuneis()
        self.root.destroy()
    
    def iniciar_automatico(self):
        if self.devices:
            self.log_message("🚀 Iniciando túneis automaticamente...")
            self.iniciar_todos_tuneis()
    
    def setup_styles(self):
        self.log_bg = "#2e2e2e"
        self.log_fg = "#00ff00"
        self.root.configure(bg="#f0f0f0")
    
    def create_widgets(self):
        main_frame = ttk.Frame(self.root, padding="10")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        main_frame.columnconfigure(0, weight=1)
        main_frame.columnconfigure(1, weight=1)
        main_frame.rowconfigure(1, weight=1)
        
        # API Config
        api_frame = ttk.LabelFrame(main_frame, text="🔑 Configuração da API", padding="10")
        api_frame.grid(row=1, column=0, padx=(0,5), pady=5, sticky=(tk.W,tk.E,tk.N,tk.S))
        
        labels = ["Login URL:", "Device URL:", "Usuário:", "Senha:"]
        entries = ["login_url", "device_url", "username", "password"]
        defaults = [
            "https://faceum-api.dtfaceum.com/api/user/login",
            "https://faceum-api.dtfaceum.com/api/facialRecognitionDevice",
            "usuario@empresa.com.br",
            "SUA_SENHA_AQUI"
        ]
        self.api_entries = {}
        for i, (label, entry, default) in enumerate(zip(labels, entries, defaults)):
            ttk.Label(api_frame, text=label).grid(row=i, column=0, sticky=tk.W, pady=2)
            widget = ttk.Entry(api_frame, width=40, show="*" if entry=="password" else "")
            widget.grid(row=i, column=1, pady=2, padx=(5,0))
            widget.insert(0, getattr(self.api_config, entry, default))
            self.api_entries[entry] = widget
        
        row_offset = len(labels)
        self.run_hidden_var = tk.BooleanVar(value=self.api_config.run_hidden)
        ttk.Checkbutton(api_frame, text="Rodar oculto", variable=self.run_hidden_var).grid(row=row_offset, column=0, columnspan=2, sticky=tk.W)
        
        self.auto_startup_var = tk.BooleanVar(value=self.api_config.auto_startup)
        ttk.Checkbutton(api_frame, text="Iniciar com Windows", variable=self.auto_startup_var).grid(row=row_offset+1, column=0, columnspan=2, sticky=tk.W)
        
        ttk.Button(api_frame, text="💾 Salvar", command=self.salvar_config_api).grid(row=row_offset+2, column=0, columnspan=2, pady=10)
        ttk.Button(api_frame, text="🆔 Testar API", command=self.testar_conexao_api).grid(row=row_offset+3, column=0, columnspan=2, pady=5)
        
        ttk.Label(api_frame, text="ℹ️ Usando ngrok + localtunnel fallback", foreground="blue").grid(row=row_offset+4, column=0, columnspan=2, pady=5)
        
        # Devices
        devices_frame = ttk.LabelFrame(main_frame, text="📱 Dispositivos", padding="10")
        devices_frame.grid(row=1, column=1, padx=(5,0), pady=5, sticky=(tk.W,tk.E,tk.N,tk.S))
        
        tree_container = ttk.Frame(devices_frame)
        tree_container.grid(row=0, column=0, sticky=(tk.W,tk.E,tk.N,tk.S))
        tree_container.columnconfigure(0, weight=1)
        tree_container.rowconfigure(0, weight=1)
        
        columns = ("ID", "Nome", "IP", "Porta", "Método", "Status", "URL")
        self.devices_tree = ttk.Treeview(tree_container, columns=columns, show="headings", height=8)
        for col in columns:
            self.devices_tree.heading(col, text=col)
        self.devices_tree.column("ID", width=100)
        self.devices_tree.column("Nome", width=150)
        self.devices_tree.column("IP", width=100)
        self.devices_tree.column("Porta", width=60)
        self.devices_tree.column("Método", width=80)
        self.devices_tree.column("Status", width=80)
        self.devices_tree.column("URL", width=300)
        
        v_scroll = ttk.Scrollbar(tree_container, orient=tk.VERTICAL, command=self.devices_tree.yview)
        self.devices_tree.configure(yscrollcommand=v_scroll.set)
        self.devices_tree.grid(row=0, column=0, sticky=(tk.W,tk.E,tk.N,tk.S))
        v_scroll.grid(row=0, column=1, sticky=(tk.N,tk.S))
        
        devices_frame.columnconfigure(0, weight=1)
        devices_frame.rowconfigure(0, weight=1)
        
        bottom_buttons = ttk.Frame(devices_frame)
        bottom_buttons.grid(row=1, column=0, pady=10)
        ttk.Button(bottom_buttons, text="➕ Adicionar", command=self.adicionar_dispositivo).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_buttons, text="✏️ Editar", command=self.editar_dispositivo).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_buttons, text="🗑️ Remover", command=self.remover_dispositivo).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom_buttons, text="🔄 Atualizar", command=self.atualizar_lista_dispositivos).pack(side=tk.LEFT, padx=5)
        
        # Log
        log_frame = ttk.LabelFrame(main_frame, text="📝 Log", padding="10")
        log_frame.grid(row=2, column=0, columnspan=2, pady=10, sticky=(tk.W,tk.E,tk.N,tk.S))
        self.log_text = scrolledtext.ScrolledText(log_frame, height=10, bg=self.log_bg, fg=self.log_fg, font=("Consolas",9))
        self.log_text.grid(row=0, column=0, sticky=(tk.W,tk.E,tk.N,tk.S))
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        
        log_buttons = ttk.Frame(log_frame)
        log_buttons.grid(row=1, column=0, pady=5)
        ttk.Button(log_buttons, text="🗑️ Limpar", command=self.limpar_log).pack(side=tk.LEFT, padx=5)
        ttk.Button(log_buttons, text="📋 Copiar", command=self.copiar_log).pack(side=tk.LEFT, padx=5)
        
        # Controles
        controls = ttk.Frame(main_frame)
        controls.grid(row=3, column=0, columnspan=2, pady=10)
        ttk.Button(controls, text="🚀 Iniciar Todos", command=self.iniciar_todos_tuneis).pack(side=tk.LEFT, padx=10, ipadx=20)
        ttk.Button(controls, text="🛑 Parar Todos", command=self.parar_todos_tuneis).pack(side=tk.LEFT, padx=10, ipadx=20)
        ttk.Button(controls, text="💾 Salvar Tudo", command=self.salvar_tudo).pack(side=tk.LEFT, padx=10, ipadx=20)
        ttk.Button(controls, text="❌ Sair", command=self.root.quit).pack(side=tk.LEFT, padx=10, ipadx=20)
        
        self.atualizar_lista_dispositivos()
    
    def log_message(self, message):
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        
        if "TUNNEL_URL:" in message:
            parts = message.split(":")
            if len(parts) >= 3:
                device_id = parts[1]
                url = ":".join(parts[2:])
                self.atualizar_url_dispositivo(device_id, url)
    
    def atualizar_url_dispositivo(self, device_id, url):
        for item in self.devices_tree.get_children():
            values = list(self.devices_tree.item(item, "values"))
            if values and values[0] == device_id:
                values[5] = "✅ Ativo"
                values[6] = url[:50] + "..." if len(url) > 50 else url
                self.devices_tree.item(item, values=tuple(values))
                for d in self.devices:
                    if d.device_id == device_id:
                        d.tunnel_url = url
                        break
                break
    
    def atualizar_lista_dispositivos(self):
        for item in self.devices_tree.get_children():
            self.devices_tree.delete(item)
        
        for d in self.devices:
            status = "✅ Ativo" if d.tunnel_url else "⏹️ Parado"
            url_display = d.tunnel_url[:50] + "..." if d.tunnel_url and len(d.tunnel_url) > 50 else (d.tunnel_url or "-")
            
            self.devices_tree.insert("", tk.END, values=(
                d.device_id, d.identification, d.local_ip, d.local_port,
                d.tunnel_method, status, url_display
            ))
    
    def salvar_config_api(self):
        self.api_config.login_url = self.api_entries["login_url"].get()
        self.api_config.device_url = self.api_entries["device_url"].get()
        self.api_config.username = self.api_entries["username"].get()
        self.api_config.password = self.api_entries["password"].get()
        self.api_config.run_hidden = self.run_hidden_var.get()
        self.api_config.auto_startup = self.auto_startup_var.get()
        
        data = {
            "api_config": {
                "login_url": self.api_config.login_url,
                "device_url": self.api_config.device_url,
                "username": self.api_config.username,
                "password": self.api_config.password,
                "run_hidden": self.api_config.run_hidden,
                "auto_startup": self.api_config.auto_startup
            },
            "devices": [asdict(device) for device in self.devices]
        }
        
        with open(CONFIG_FILE, 'w') as f:
            json.dump(data, f, indent=2)
        
        self.log_message("✅ Configuração salva")
        messagebox.showinfo("Sucesso", "Configuração salva!")
    
    def testar_conexao_api(self):
        temp = TunnelManager(self.api_config, [], self.log_message)
        token = temp.obter_token_api()
        if token:
            self.log_message("✅ API conectada!")
            messagebox.showinfo("Sucesso", "API conectada!")
        else:
            self.log_message("❌ Falha na API")
            messagebox.showerror("Erro", "Falha na API")
    
    def adicionar_dispositivo(self):
        dialog = tk.Toplevel(self.root)
        dialog.title("Adicionar Dispositivo")
        dialog.geometry("500x500")
        dialog.transient(self.root)
        dialog.grab_set()
        
        fields = [
            ("ID do Dispositivo:", "device_id"),
            ("Nome/Identificação:", "identification"),
            ("IP Local:", "local_ip"),
            ("Porta Local:", "local_port"),
        ]
        entries = {}
        for i, (label, field) in enumerate(fields):
            ttk.Label(dialog, text=label).grid(row=i, column=0, padx=10, pady=5, sticky=tk.W)
            widget = ttk.Entry(dialog, width=40)
            widget.grid(row=i, column=1, padx=10, pady=5)
            entries[field] = widget
        
        # Método do túnel
        ttk.Label(dialog, text="Método do Túnel:").grid(row=len(fields), column=0, padx=10, pady=5, sticky=tk.W)
        method_var = tk.StringVar(value="ngrok")
        method_combo = ttk.Combobox(dialog, textvariable=method_var, values=["ngrok", "localtunnel"], width=37)
        method_combo.grid(row=len(fields), column=1, padx=10, pady=5)
        
        info_text = """💡 IMPORTANTE:
• ngrok: Mais estável, requer download automático
• localtunnel: URLs fixas, requer Node.js
• O sistema tentará localtunnel primeiro, se falhar usará ngrok"""
        
        ttk.Label(dialog, text=info_text, foreground="blue", justify=tk.LEFT).grid(
            row=len(fields)+1, column=0, columnspan=2, padx=10, pady=10, sticky=tk.W)
        
        def salvar():
            device = DeviceConfig(
                device_id=entries["device_id"].get(),
                identification=entries["identification"].get(),
                local_ip=entries["local_ip"].get(),
                local_port=entries["local_port"].get(),
                tunnel_method=method_var.get()
            )
            self.devices.append(device)
            self.atualizar_lista_dispositivos()
            self.salvar_config_api()
            self.log_message(f"✅ {device.identification} adicionado")
            dialog.destroy()
        
        ttk.Button(dialog, text="💾 Salvar", command=salvar).grid(row=len(fields)+2, column=0, columnspan=2, pady=20)
    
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
        dialog.title("Editar Dispositivo")
        dialog.geometry("500x500")
        dialog.transient(self.root)
        dialog.grab_set()
        
        fields = [
            ("ID do Dispositivo:", "device_id"),
            ("Nome/Identificação:", "identification"),
            ("IP Local:", "local_ip"),
            ("Porta Local:", "local_port"),
        ]
        entries = {}
        for i, (label, field) in enumerate(fields):
            ttk.Label(dialog, text=label).grid(row=i, column=0, padx=10, pady=5, sticky=tk.W)
            widget = ttk.Entry(dialog, width=40)
            widget.grid(row=i, column=1, padx=10, pady=5)
            widget.insert(0, str(getattr(device, field)))
            entries[field] = widget
        
        # Método do túnel
        ttk.Label(dialog, text="Método do Túnel:").grid(row=len(fields), column=0, padx=10, pady=5, sticky=tk.W)
        method_var = tk.StringVar(value=device.tunnel_method)
        method_combo = ttk.Combobox(dialog, textvariable=method_var, values=["ngrok", "localtunnel"], width=37)
        method_combo.grid(row=len(fields), column=1, padx=10, pady=5)
        
        def salvar():
            device.device_id = entries["device_id"].get()
            device.identification = entries["identification"].get()
            device.local_ip = entries["local_ip"].get()
            device.local_port = entries["local_port"].get()
            device.tunnel_method = method_var.get()
            self.atualizar_lista_dispositivos()
            self.salvar_config_api()
            self.log_message(f"✅ {device.identification} atualizado")
            dialog.destroy()
        
        ttk.Button(dialog, text="💾 Salvar", command=salvar).grid(row=len(fields)+2, column=0, columnspan=2, pady=20)
    
    def remover_dispositivo(self):
        sel = self.devices_tree.selection()
        if not sel:
            return
        device_id = self.devices_tree.item(sel[0], "values")[0]
        device = next((d for d in self.devices if d.device_id == device_id), None)
        if device and messagebox.askyesno("Confirmar", f"Remover {device.identification}?"):
            self.devices = [d for d in self.devices if d.device_id != device_id]
            if self.manager:
                self.manager.parar_tunnel(device_id)
            self.atualizar_lista_dispositivos()
            self.salvar_config_api()
            self.log_message(f"🗑️ {device.identification} removido")
    
    def limpar_log(self):
        self.log_text.delete(1.0, tk.END)
    
    def copiar_log(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.log_text.get(1.0, tk.END))
        self.log_message("📋 Log copiado")
    
    def iniciar_todos_tuneis(self):
        if not self.devices:
            messagebox.showwarning("Aviso", "Nenhum dispositivo configurado")
            return
        
        self.salvar_config_api()
        self.manager = TunnelManager(self.api_config, self.devices, self.log_message)
        threading.Thread(target=self.manager.iniciar_todos_tuneis, daemon=True).start()
    
    def parar_todos_tuneis(self):
        if self.manager and messagebox.askyesno("Confirmar", "Parar todos os túneis?"):
            self.manager.parar_todos_tuneis()
            self.manager = None
            for d in self.devices:
                d.tunnel_url = None
            self.atualizar_lista_dispositivos()
    
    def salvar_tudo(self):
        self.salvar_config_api()
        messagebox.showinfo("Sucesso", "Configurações salvas!")
    
    def run(self):
        self.root.mainloop()

def main():
    app = TunnelGUI()
    app.run()

if __name__ == "__main__":
    main()
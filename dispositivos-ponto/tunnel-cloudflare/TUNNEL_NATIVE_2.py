import subprocess
import threading
import re
import time
import os

def iniciar_cloudflare_tunnel(ip, porta):
    """Inicia Cloudflare Tunnel do jeito certo"""
    
    # Verifica se cloudflared está instalado
    cloudflared_path = None
    possiveis_paths = [
        "cloudflared",
        "cloudflared.exe",
        os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Cloudflare', 'cloudflared.exe'),
        os.path.join(os.environ.get('APPDATA', ''), 'Cloudflare', 'cloudflared.exe'),
    ]
    
    for path in possiveis_paths:
        try:
            result = subprocess.run([path, '--version'], capture_output=True, timeout=5)
            if result.returncode == 0:
                cloudflared_path = path
                print(f"✅ Cloudflared encontrado: {path}")
                break
        except:
            continue
    
    if not cloudflared_path:
        print("❌ Cloudflared não encontrado")
        return None
    
    # COMANDO CORRETO: tunnel --url (sem access)
    comando = [
        cloudflared_path, "tunnel",
        "--url", f"http://{ip}:{porta}"
    ]
    
    print(f"🚀 Iniciando Cloudflare Tunnel para {ip}:{porta}...")
    print(f"📡 Comando: {' '.join(comando)}")
    
    try:
        process = subprocess.Popen(
            comando,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            bufsize=1
        )
        
        # Monitora a saída para capturar a URL
        def monitorar():
            url_capturada = None
            while True:
                linha = process.stdout.readline()
                if not linha:
                    break
                print(f"[Cloudflare] {linha.strip()}")
                
                # Procura pela URL
                match = re.search(r'https?://[a-zA-Z0-9-]+\.trycloudflare\.com', linha)
                if match:
                    url_capturada = match.group()
                    print(f"🌐 URL capturada: {url_capturada}")
                    return url_capturada
            
            return None
        
        # Inicia thread de monitoramento
        thread = threading.Thread(target=monitorar, daemon=True)
        thread.start()
        
        return process
        
    except Exception as e:
        print(f"❌ Erro: {e}")
        return None

# ================== TESTE ==================
if __name__ == "__main__":
    print("🚀 Iniciando Cloudflare Tunnel...")
    
    # Seu IP e porta
    IP = "127.0.0.1"
    PORTA = "80"
    
    process = iniciar_cloudflare_tunnel(IP, PORTA)
    
    if process:
        print("✅ Túnel iniciado! Aguarde a URL...")
        print("Pressione Ctrl+C para parar")
        
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("🛑 Parando túnel...")
            process.terminate()
            process.wait(timeout=5)
            print("✅ Túnel parado")
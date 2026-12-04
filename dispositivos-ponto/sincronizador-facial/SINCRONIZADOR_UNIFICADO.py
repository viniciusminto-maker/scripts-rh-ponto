#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SINCRONIZADOR UNIFICADO  <->  MyDhas
Um único app para os dois protocolos de equipamento, nas duas direções:

Equipamentos suportados (campo "tipo" no config):
  - controlid : REP_01 etc.  -> login.fcgi / export_afd.fcgi / create_objects / user_set_image
  - aiface    : EVO (facial)  -> POST /api (login, getalllog, setuserinfo c/ face base64)
  - auto      : tenta controlid; se não responder, aiface

AÇÃO 1 — Enviar Cadastros + Fotos  (MyDhas -> equipamentos)
  1) login MyDhas
  2) varre pessoas (/api/person/getById) -> nome, cpf, imagePath
  3) baixa a foto (/api/getCdnResource)
  4) cadastra no equipamento (com foto):
       controlid: create_or_modify_objects(users)+create_objects(c_users)+user_set_image.fcgi
       aiface   : setuserinfo {..., "face": <jpeg base64>}

AÇÃO 2 — Executar Ponto  (equipamentos -> MyDhas)
  1) extrai batidas (AFD do controlid, ou getalllog do aiface convertido em AFD 671)
  2) login MyDhas + import-clocking

Config: sincronizador_config.json
Interface no estilo do CONTROL_ID_MYDHAS.exe (abas Dispositivos / MyDhas / Log).
"""

import os
import re
import sys
import json
import base64
import hashlib
import queue
import threading
import subprocess
import urllib.parse
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime, timedelta


def mes_fechado_anterior():
    """Período do mês fechado anterior: dia 1 00:00 até o último dia 23:59:59."""
    hoje = datetime.now()
    fim = hoje.replace(day=1) - timedelta(days=1)       # último dia do mês passado
    ini = fim.replace(day=1)
    return (ini.strftime("%Y-%m-%dT00:00:00"), fim.strftime("%Y-%m-%dT23:59:59"))

import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# pasta base: ao lado do .exe quando compilado, senão ao lado do .py
if getattr(sys, "frozen", False):
    PASTA = os.path.dirname(sys.executable)
else:
    PASTA = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(PASTA, "sincronizador_config.json")
SAIDA = os.path.join(PASTA, "public", "afd")
os.makedirs(SAIDA, exist_ok=True)

# config padrão: se não existir ao lado do exe, cria um modelo na 1ª execução
_CONFIG_DEFAULT = {
    "devices": [
        {"id": "device_1", "description": "REP_01", "tipo": "controlid",
         "ip": "http://127.0.0.1", "user": "admin", "password": "admin"},
        {"id": "device_2", "description": "EVO", "tipo": "aiface",
         "ip": "https://seu-tunel.ngrok-free.dev", "user": "admin", "password": "12345"},
        {"id": "device_3", "description": "Intelbras", "tipo": "rpc2",
         "ip": "http://127.0.0.1", "user": "admin", "password": "SUA_SENHA_AQUI"},
    ],
    "mydhas": {"username": "", "password": "", "company": "", "tenantId": ""},
    "import": {"start_date": "2026-08-01T00:00:00", "end_date": "2026-08-31T23:59:59",
               "keep_clocking": True, "keep_activities": True, "keep_schedules": True,
               "keep_turnarounds": True, "keep_allowances": True, "keep_parameters": True},
    "auto_sync": {"enabled": True, "interval_minutes": 30, "interval_hours": 1,
                  "run_on_start": True, "run_ponto": True, "run_cadastros": False,
                  "periodo": "mes_atual"},
    "general": {"batch_size": 1, "pause_between": 0.3, "timeout": 15,
                "max_id_scan": 2000, "max_consecutive_fails": 30},
}
if not os.path.exists(CONFIG_PATH):
    try:
        json.dump(_CONFIG_DEFAULT, open(CONFIG_PATH, "w", encoding="utf-8"),
                  indent=2, ensure_ascii=False)
    except Exception:
        pass

VERSION = "2026-12-02 build"   # visível no título/log p/ confirmar qual .exe está rodando
TIMEOUT = (6, 60)
# API de DADOS: login por Tenant ID -> token Bearer (header Authorization)
MYDHAS = "https://app.mydhas.com.br:8080/api"
# Proxy das FOTOS: login por Empresa -> cookie de sessão (getCdnResource)
MEU_BANCO = "https://app.mydhas.com.br/api"
HEADERS = {"ngrok-skip-browser-warning": "true", "User-Agent": "empresaSync/1.0"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# ====================================================================
# CRC-16 Modbus + geração de AFD 671 (para o ponto do AiFace)
# ====================================================================
def crc16_modbus(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def crc_hex(payload: str) -> str:
    return format(crc16_modbus(payload.encode("latin-1")), "04X")


def crc16_kermit(data: bytes) -> int:
    """CRC-16/KERMIT (CCITT-TRUE), exigido pela Portaria 671. '123456789' -> 0x2189."""
    crc = 0x0000
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0x8408 if crc & 1 else crc >> 1
    return crc & 0xFFFF


def crc_hex_671(payload: str) -> str:
    return format(crc16_kermit(payload.encode("latin-1")), "04X")


def _dh_671(dt):
    """Campo DH (24 chars): AAAA-MM-ddThh:mm:00-0300 (fuso sem dois-pontos)."""
    return dt.strftime("%Y-%m-%dT%H:%M:00") + "-0300"


# Prefixo fixo do cabeçalho 1510 (extraído de um AFD real do REP_01: NSR+tipo+
# empregador zerado + "ControliD" + serial). Formato que o .exe importa com sucesso.
HEADER1510_PREFIXO = ("0000000001100000000000000000000000000ControliD"
                      + " " * 141 + "06613665520293897")   # 204 chars


def montar_header_1510(data_ini_ddmmaaaa, data_fim_ddmmaaaa):
    """Cabeçalho tipo 1 (Portaria 1510)."""
    ger = datetime.now().strftime("%d%m%Y")
    hora = datetime.now().strftime("%H%M")
    h = HEADER1510_PREFIXO + data_ini_ddmmaaaa + data_fim_ddmmaaaa + ger + hora
    return h + crc_hex(h)


def montar_trailer_1510(qtd_tipo3):
    """Trailer tipo 9 (Portaria 1510): NSR + 5 contadores(9) + '9'."""
    return "999999999" + "000000000" + f"{qtd_tipo3:09d}" + "000000000" * 3 + "9"


def linha_tipo3_1510(nsr, dt, ident):
    """Marcação tipo 3 (1510): NSR(9)+3+DDMMAAAA(8)+HHMM(4)+PIS(12)+CRC(4)."""
    payload = (f"{nsr:09d}3{dt.strftime('%d%m%Y')}{dt.strftime('%H%M')}"
               f"{str(ident)[-12:].rjust(12, '0')}")
    return payload + crc_hex(payload)


def gerar_afd_1510(punches, desc):
    """Gera AFD no formato Portaria 1510 (o que o MyDhas/.exe aceita)."""
    punches = sorted(punches, key=lambda p: p[0])
    if not punches:
        return None, 0
    d_ini = punches[0][0].strftime("%d%m%Y")
    d_fim = punches[-1][0].strftime("%d%m%Y")
    linhas = [montar_header_1510(d_ini, d_fim)]
    for i, (dt, ident) in enumerate(punches, 1):
        linhas.append(linha_tipo3_1510(i, dt, ident))
    linhas.append(montar_trailer_1510(len(punches)))
    nome = os.path.join(SAIDA, f"AFD_{desc}_{datetime.now():%Y%m%d_%H%M%S}.txt")
    # newline="" evita a tradução automática de \n -> \r\n (que geraria \r\r\n
    # e faz o MyDhas recusar o arquivo com "Failed to import clocking").
    with open(nome, "w", encoding="latin-1", newline="") as f:
        f.write("\r\n".join(linhas) + "\r\n")
    return nome, len(punches)


# ====================================================================
# AFD Portaria 671/2021  (leiaute "004") — formato que o MyDhas aceita
# ====================================================================
def montar_header_671(d_ini, d_fim, emp=None):
    """Cabeçalho tipo 1 (671). 302 chars (298 + CRC-16/KERMIT)."""
    emp = emp or {}
    cnpj = re.sub(r"[^0-9]", "", str(emp.get("cnpj", "")))[:14].rjust(14, "0")
    razao = str(emp.get("razao", "EMPREGADOR"))[:150].ljust(150)
    serial = re.sub(r"[^0-9]", "", str(emp.get("serial", "")))[:17].rjust(17, "0")
    fab = re.sub(r"[^0-9]", "", str(emp.get("fab_cnpj", "")))[:14].rjust(14, "0")
    modelo = str(emp.get("modelo", "REP_C"))[:30].ljust(30)
    corpo = (
        "000000000"            # 1  NSR
        "1"                    # 2  tipo
        "1"                    # 3  id empregador = CNPJ
        + cnpj                 # 4  CNPJ (14)
        + "00000000000000"     # 5  CNO/CAEPF (14)
        + razao                # 6  razão social (150)
        + serial               # 7  nº fabricação REP-C (17)
        + d_ini                # 8  data inicial (10, AAAA-MM-dd)
        + d_fim                # 9  data final (10)
        + _dh_671(datetime.now())  # 10 data/hora geração (24)
        + "004"                # 11 versão do leiaute
        + "1"                  # 12 id fabricante = CNPJ
        + fab                  # 13 CNPJ fabricante (14)
        + modelo               # 14 modelo (30)
    )
    return corpo + crc_hex_671(corpo)


def linha_tipo3_671(nsr, dt, ident):
    """Marcação tipo 3 (671): NSR(9)+'3'+DH(24)+CPF(12)+CRC(4) = 50 chars."""
    cpf12 = re.sub(r"[^0-9]", "", str(ident))[-12:].rjust(12, "0")
    corpo = f"{nsr:09d}3{_dh_671(dt)}{cpf12}"
    return corpo + crc_hex_671(corpo)


def montar_trailer_671(qtd3):
    """Trailer tipo 9 (671): 999999999 + contadores tipos 2,3,4,5,6,7 + '9' = 64."""
    return "999999999" + "000000000" + f"{qtd3:09d}" + "000000000" * 4 + "9"


def gerar_afd_671(punches, desc, emp=None):
    """Gera AFD no formato Portaria 671 (leiaute 004) a partir das batidas."""
    punches = sorted(punches, key=lambda p: p[0])
    if not punches:
        return None, 0
    d_ini = punches[0][0].strftime("%Y-%m-%d")
    d_fim = punches[-1][0].strftime("%Y-%m-%d")
    linhas = [montar_header_671(d_ini, d_fim, emp)]
    for i, (dt, ident) in enumerate(punches, 1):
        linhas.append(linha_tipo3_671(i, dt, ident))
    linhas.append(montar_trailer_671(len(punches)))
    nome = os.path.join(SAIDA, f"AFD_{desc}_{datetime.now():%Y%m%d_%H%M%S}.txt")
    with open(nome, "w", encoding="latin-1", newline="") as f:
        f.write("\r\n".join(linhas) + "\r\n")
    return nome, len(punches)


def preparar_foto_aiface(jpeg, max_bytes=200000, max_dim=800):
    """Prepara a foto para o EVO. Se já cabe, manda a ORIGINAL sem recomprimir
    (recompressão agressiva degradava o rosto e o detector de face recusava).
    Só redimensiona/comprime quando a imagem é realmente grande."""
    try:
        from PIL import Image
        from io import BytesIO
    except ImportError:
        return jpeg, False  # sem Pillow: manda original
    try:
        im = Image.open(BytesIO(jpeg))
        w, h = im.size
        if max(w, h) <= max_dim and len(jpeg) <= max_bytes:
            return jpeg, True          # já está boa: preserva qualidade total
        im = im.convert("RGB")
        if max(w, h) > max_dim:
            r = max_dim / max(w, h)
            im = im.resize((max(1, int(w * r)), max(1, int(h * r))))
        q = 92
        buf = BytesIO()
        while q >= 40:
            buf = BytesIO()
            im.save(buf, "JPEG", quality=q)
            if buf.tell() <= max_bytes:
                break
            q -= 8
        return buf.getvalue(), True
    except Exception:
        return jpeg, False


def parece_html(resp):
    ct = resp.headers.get("Content-Type", "").lower()
    ini = resp.content[:200].lstrip().lower()
    return "text/html" in ct or ini.startswith(b"<!doctype html") or ini.startswith(b"<html")


def ids_do_afd(texto):
    ids = set()
    for l in texto.splitlines():
        l = l.strip()
        if len(l) < 20 or l[9:10] != "3":
            continue
        e671 = len(l) >= 50 and l[20:21] == "T"
        ids.add((l[34:46] if e671 else l[22:34]).lstrip("0") or "0")
    return sorted(i for i in ids if i.isdigit())


def datas_do_afd(texto):
    """Menor e maior data das marcações (para startDate/endDate do import)."""
    datas = []
    for l in texto.splitlines():
        l = l.strip()
        if len(l) < 20 or l[9:10] != "3":
            continue
        try:
            if len(l) >= 50 and l[20:21] == "T":     # 671: ISO em [10:29]
                datas.append(datetime.strptime(l[10:29], "%Y-%m-%dT%H:%M:%S"))
            else:                                    # 1510: DDMMAAAA[10:18]+HHMM[18:22]
                datas.append(datetime.strptime(l[10:22], "%d%m%Y%H%M"))
        except ValueError:
            continue
    if not datas:
        return None, None
    return (min(datas).strftime("%Y-%m-%dT00:00:00"),
            max(datas).strftime("%Y-%m-%dT23:59:59"))


def novo_http():
    s = requests.Session(); s.headers.update(HEADERS); s.verify = False
    return s


# ====================================================================
# MYDHAS
# ====================================================================
class MyDhasAPI:
    def __init__(self, log):
        self.s = requests.Session()        # DADOS (:8080, Bearer) — sem cookies
        self.s_cdn = requests.Session()    # FOTOS (host antigo, cookie) — isolada
        self.log = log
        self.ok = False
        self.token = None        # Bearer dos dados (API :8080)
        self.fotos_ok = False    # cookie de sessão p/ fotos (host antigo)

    def _h(self):
        # chamadas de DADOS (host :8080) com o token Bearer
        h = {"accept": "*/*", "User-Agent": UA,
             "referer": "https://app.mydhas.com.br/suporte/registers/person"}
        if self.token:
            h["Authorization"] = self.token
        return h

    def _h_cdn(self):
        # chamadas de FOTOS (host antigo) usam o cookie de sessão, SEM Bearer
        return {"accept": "*/*", "User-Agent": UA,
                "referer": "https://app.mydhas.com.br/suporte/registers/person"}

    def _login_dados(self):
        """Login da API de DADOS (:8080) por Tenant ID -> token Bearer.
        OBS: o servidor mantém 1 sessão por usuário, então este login INVALIDA
        a sessão de fotos (cookie) e vice-versa."""
        cfg = self._cfg
        tenant = cfg.get("tenantId", cfg.get("tenant", ""))
        try:
            tenant = int(str(tenant).strip())
        except Exception:
            tenant = str(tenant).strip()
        try:
            r = self.s.post(f"{MYDHAS}/login", json={
                "username": cfg["username"], "password": cfg["password"],
                "tenantId": tenant},
                headers={"Content-Type": "application/json"}, timeout=TIMEOUT)
            auth = r.headers.get("Authorization") or r.headers.get("authorization")
            if r.status_code == 200 and auth:
                self.token = auth if auth.lower().startswith("bearer ") else f"Bearer {auth}"
                self.fotos_ok = False      # login de dados derruba a sessão de fotos
                return True
            self.log(f"❌ Login de dados (Tenant ID) falhou: {r.status_code} {r.text[:80]}")
        except Exception as e:
            self.log(f"❌ Erro login de dados MyDhas: {e}")
        self.token = None
        return False

    def _ensure_fotos(self):
        """Garante a sessão de FOTOS (host antigo, cookie via Empresa), sob demanda.
        É feita só quando a primeira foto vai ser baixada, DEPOIS dos dados, porque
        este login invalida o token de dados."""
        if self.fotos_ok:
            return True
        comp = str(self._cfg.get("company", "") or "").strip()
        if not comp:
            return False
        try:
            rc = self.s_cdn.post(f"{MEU_BANCO}/login", json={
                "username": self._cfg["username"], "password": self._cfg["password"],
                "company": comp, "rememberLogin": True},
                headers={"Content-Type": "application/json"}, timeout=TIMEOUT)
            self.fotos_ok = (rc.status_code == 200)
            if self.fotos_ok:
                self.token = None          # login de fotos derruba o token de dados
            else:
                self.log(f"   ⚠️ Login de fotos (Empresa) falhou: {rc.status_code}")
        except Exception as e:
            self.log(f"   ⚠️ Login de fotos (Empresa) falhou: {e}")
        return self.fotos_ok

    def login(self, cfg):
        self.log("🔑 Login MyDhas...")
        self._cfg = dict(cfg)
        self.token = None
        self.fotos_ok = False
        try:
            self.ok = self._login_dados()
        except Exception as e:
            self.ok = False
            self.log(f"❌ Erro login de dados MyDhas: {e}")
        self.log("✅ MyDhas OK" if self.ok else "❌ MyDhas falhou")
        return self.ok

    def pessoa(self, pid):
        try:
            r = self.s.get(f"{MYDHAS}/person/getById", params={"id": pid},
                           headers=self._h(), timeout=TIMEOUT)
            if r.status_code == 200:
                d = r.json()
                return d.get("userData", d) if isinstance(d, dict) else None
        except Exception:
            return None
        return None

    def _listar_users(self):
        """Pagina /user (COLLAB) na API nova e devolve a lista bruta de colaboradores.
        Trata o formato novo ({content, page}) e o antigo ({usersData:{content}})."""
        todos, page = [], 0
        # ACTIVE (não ACTIVE_IN_PERIOD): inclui recém-admitidos; só exclui demitidos.
        params = {"employeeStatus": "ACTIVE", "type": "COLLAB", "page": 0}
        while page < 500:
            try:
                params["page"] = page
                r = self.s.get(f"{MYDHAS}/user", params=params, headers=self._h(), timeout=TIMEOUT)
                # token pode ter sido invalidado (ex.: por um login de fotos anterior) -> refaz
                if r.status_code in (401, 403) and getattr(self, "_cfg", None) and self._login_dados():
                    r = self.s.get(f"{MYDHAS}/user", params=params, headers=self._h(), timeout=TIMEOUT)
                if r.status_code != 200:
                    if page == 0:
                        self.log(f"   ⚠️ /user -> {r.status_code} {r.text[:80]}")
                    break
                j = r.json() or {}
                content = j.get("content")
                if content is None:                      # compat formato antigo
                    content = (j.get("usersData", {}) or {}).get("content", []) or []
                meta = j.get("page") or {}
            except Exception as e:
                self.log(f"   ⚠️ erro /user pág {page}: {str(e)[:60]}")
                break
            if not content:
                break
            todos.extend(content)
            page += 1
            total_pages = meta.get("totalPages")
            if total_pages is not None and page >= total_pages:
                break
        return todos

    def mapa_cpf_id(self):
        """Mapeia CPF(normalizado, sem zeros à esquerda) -> id interno do MyDhas.
        É o 'id' que o MyDhas espera em employeeIds no import."""
        mapa = {}
        for u in self._listar_users():
            cpf = re.sub(r"[^0-9]", "", str(u.get("cpf", "")))
            uid = u.get("id")
            if cpf and uid is not None:
                mapa[cpf.lstrip("0")] = uid
        self.log(f"👥 {len(mapa)} colaborador(es) no MyDhas (mapa CPF→id).")
        return mapa

    def varrer_pessoas(self, max_id, max_fails):
        """Lista pessoas via /user paginado (API nova). Os parâmetros max_id/max_fails
        são mantidos por compatibilidade de assinatura; a varredura agora é por páginas."""
        self.log("🔎 Listando pessoas no MyDhas (/user)...")
        usuarios = []
        for u in self._listar_users():
            cpf = re.sub(r"[^0-9]", "", str(u.get("cpf", "")))
            usuarios.append({"id": u.get("id"),
                             "nome": u.get("name") or f"Usuário {u.get('id')}",
                             "cpf": cpf if len(cpf) == 11 else "",
                             "imagePath": u.get("imagePath")})
        self.log(f"📊 {len(usuarios)} pessoa(s) encontrada(s).")
        return usuarios

    def baixar_foto(self, image_path):
        if not image_path:
            return None
        if not self._ensure_fotos():
            return None
        try:
            url = (f"{MEU_BANCO}/getCdnResource?url="
                   f"{urllib.parse.quote(image_path, safe='')}&_t={int(datetime.now().timestamp())}")
            r = self.s_cdn.get(url, headers={**self._h_cdn(), "Cache-Control": "no-cache"}, timeout=TIMEOUT)
            if r.status_code != 200:
                return None
            c = r.content
            if c.startswith(b"\xff\xd8\xff") or c.startswith(b"\x89PNG"):
                return c
            txt = c.decode("utf-8", "ignore").strip()
            if txt.startswith("{"):
                d = json.loads(txt)
                for campo in ("blob", "image", "data", "base64", "content", "file"):
                    v = d.get(campo)
                    if isinstance(v, str):
                        if v.startswith("data:image"):
                            v = v.split(",", 1)[1]
                        try:
                            b = base64.b64decode(v)
                            if b.startswith(b"\xff\xd8\xff") or b.startswith(b"\x89PNG"):
                                return b
                        except Exception:
                            pass
        except Exception as e:
            self.log(f"   ❌ Erro baixar foto: {e}")
        return None

    def import_afd(self, afd_path, employee_ids, imp):
        if not self.ok:
            return False
        # Igual à tela do MyDhas: 'employeeIds' num ÚNICO campo separado por vírgula.
        campos = [("employeeIds", ",".join(str(i) for i in employee_ids))]
        campos += [
            ("keepClocking", str(imp.get("keep_clocking", True)).lower()),
            ("keepActivities", str(imp.get("keep_activities", True)).lower()),
            ("keepSchedules", str(imp.get("keep_schedules", True)).lower()),
            ("keepTurnarounds", str(imp.get("keep_turnarounds", True)).lower()),
            ("keepAllowances", str(imp.get("keep_allowances", True)).lower()),
            ("keepParameters", str(imp.get("keep_parameters", True)).lower()),
            ("startDate", imp.get("start_date")),
            ("endDate", imp.get("end_date")),
            ("importFromFile", "true"),
            ("importFromEquipment", "false"),
        ]
        # import-clocking fica no HOST ANTIGO (/api) e autentica pela SESSÃO
        # (cookie do login por Empresa), NÃO pelo token Bearer.
        if not self._ensure_fotos():
            self.log("   ❌ Sem sessão (Empresa) para importar. Preencha 'Empresa' no MyDhas.")
            return False
        self.log(f"📤 Import MyDhas [{VERSION}]: {os.path.basename(afd_path)} "
                 f"({len(employee_ids)} func.)...")

        def _post():
            with open(afd_path, "rb") as fh:
                return self.s_cdn.post(f"{MEU_BANCO}/import-clocking", data=campos,
                                       files={"files": (os.path.basename(afd_path), fh, "text/plain")},
                                       headers=self._h_cdn(), timeout=(6, 120))

        import time
        r = _post()
        if r.status_code in (401, 403):   # sessão expirada -> refaz login de Empresa e repete
            self.fotos_ok = False
            if self._ensure_fotos():
                r = _post()
        # 409: o MyDhas já está rodando uma importação -> espera e tenta de novo
        tent = 0
        while r.status_code == 409 and "IMPORT_ALREADY_RUNNING" in r.text and tent < 6:
            tent += 1
            self.log(f"   ⏳ Importação já em andamento no MyDhas; aguardando ({tent}/6)...")
            time.sleep(10)
            r = _post()
        if 200 <= r.status_code < 300:   # 200 = ok; 202 = aceito e processando em 2º plano
            self.log(f"✅ Importado! {r.text[:200]}"); return True
        self.log(f"❌ Falha import ({r.status_code}): {r.text[:200]}"); return False


# ====================================================================
# ENVIO DE CADASTROS + FOTOS  (MyDhas -> equipamento)
# ====================================================================
def _detectar_tipo(device, log):
    tipo = str(device.get("tipo", "controlid")).lower()
    if tipo != "auto":
        return tipo
    base = str(device.get("ip", "")).rstrip("/")
    user = device.get("user", "admin"); pw = device.get("password", "admin")
    # 1) Control iD (login.fcgi)
    try:
        r = novo_http().post(f"{base}/login.fcgi",
                             json={"login": user, "password": pw}, timeout=TIMEOUT)
        if r.status_code == 200 and not parece_html(r) and r.json().get("session"):
            return "controlid"
    except Exception:
        pass
    # 2) RPC2 (Intelbras/Dahua)
    try:
        if RPC2(base, log).login(user, pw):
            return "rpc2"
    except Exception:
        pass
    # 3) AiFace (EVO) por padrão
    return "aiface"


def enviar_cadastros(device, usuarios, mydhas, log):
    desc = device.get("description", device.get("id", "?"))
    base = str(device.get("ip", "")).rstrip("/")
    tipo = _detectar_tipo(device, log)
    log(f"   tipo detectado: {tipo}")
    if tipo in ("aiface", "evo", "facial"):
        return _enviar_aiface(base, device, usuarios, mydhas, log)
    if tipo in ("rpc2", "intelbras", "dahua"):
        return _enviar_rpc2(base, device, usuarios, mydhas, log)
    return _enviar_controlid(base, device, usuarios, mydhas, log)


def _enviar_controlid(base, device, usuarios, mydhas, log):
    s = novo_http()
    r = s.post(f"{base}/login.fcgi", json={"login": device.get("user", "admin"),
               "password": device.get("password", "admin")}, timeout=TIMEOUT)
    session = (r.json() or {}).get("session")
    if not session:
        raise RuntimeError("login.fcgi sem session")
    P = {"session": session}
    ok = fotos = 0
    for u in usuarios:
        if not u["cpf"]:
            continue
        uid = int(u["cpf"])
        try:
            # cria o usuário; se já existir (create falha), atualiza via modify_objects.
            rc = s.post(f"{base}/create_objects.fcgi", params=P,
                        json={"object": "users", "values": [{"id": uid, "name": u["nome"],
                              "registration": u["cpf"]}]}, timeout=TIMEOUT)
            if rc.status_code != 200:
                s.post(f"{base}/modify_objects.fcgi", params=P,
                       json={"object": "users",
                             "values": {"name": u["nome"], "registration": u["cpf"]},
                             "where": {"users": {"id": uid}}}, timeout=TIMEOUT)
            # vínculo c_users (CPF); ignora se já existir
            s.post(f"{base}/create_objects.fcgi", params=P,
                   json={"object": "c_users", "values": [{"user_id": uid, "cpf": u["cpf"]}]},
                   timeout=TIMEOUT)
            ok += 1
        except Exception as e:
            log(f"   ❌ {u['nome'][:25]}: {e}"); continue
        foto = mydhas.baixar_foto(u.get("imagePath"))
        if foto:
            try:
                rf = s.post(f"{base}/user_set_image.fcgi",
                            params={**P, "user_id": uid,
                                    "timestamp": int(datetime.now().timestamp()), "match": 0},
                            data=foto,
                            headers={"Content-Type": "application/octet-stream", "User-Agent": UA},
                            timeout=TIMEOUT)
                j = rf.json() if rf.text.strip().startswith("{") else {}
                if rf.status_code == 200 and j.get("success", True):
                    fotos += 1
                else:
                    log(f"   ⚠️ foto {u['nome'][:20]}: {rf.text[:80]}")
            except Exception as e:
                log(f"   ⚠️ foto {u['nome'][:20]}: {e}")
    log(f"   ✅ {ok} cadastro(s), {fotos} foto(s).")
    return ok, fotos


def _enviar_aiface(base, device, usuarios, mydhas, log):
    s = novo_http(); s.headers["Content-Type"] = "application/json"
    api = f"{base}/api"; pw = device.get("password", "12345")

    def cmd(p, tentativas=3):
        ult = None
        for _ in range(tentativas):
            r = s.post(api, data=json.dumps(p), timeout=(6, 120))
            if parece_html(r):            # aviso do ngrok / resposta intermitente -> repete
                ult = "resposta HTML (túnel/ngrok)"; continue
            return r.json()
        raise RuntimeError(ult or "falha repetida")

    d = cmd({"cmd": "login", "username": device.get("user", "admin"),
             "password": pw, "rememberMe": False})
    if not d.get("result"):
        raise RuntimeError(f"login recusado: {d}")

    # quantos usuários existem ANTES
    try:
        antes = cmd({"cmd": "getuserlist", "password": pw, "stn": 1}).get("count", "?")
    except Exception:
        antes = "?"

    sem_pil_avisado = False
    primeiro = True
    primeiro_face = True
    ok = fotos = 0
    for u in usuarios:
        # enrollid = CPF (casa com o Control iD e com o ponto); sem CPF usa o id do MyDhas
        if u.get("cpf"):
            enrollid = int(u["cpf"])
        else:
            enrollid = int(u["id"])
            log(f"   ⚠️ {u['nome'][:25]} sem CPF — usando id {enrollid}.")
        base_payload = {"password": pw, "cmd": "setuserinfo", "enrollid": enrollid,
                        "name": u["nome"], "departmant": "1", "shiftid": 0, "admin": 0,
                        "pwd": 0, "card": 0, "zoneid": 0, "groupid": 0, "verifymode": 0}
        foto = mydhas.baixar_foto(u.get("imagePath"))
        face_b64 = None
        if foto:
            foto2, reduzida = preparar_foto_aiface(foto)
            if not reduzida and not sem_pil_avisado:
                log("   ⚠️ Pillow não instalado — fotos grandes podem ser recusadas. "
                    "Instale com: pip install pillow")
                sem_pil_avisado = True
            face_b64 = base64.b64encode(foto2).decode("ascii")
        try:
            # Este firmware NÃO atualiza a face de um usuário já existente (aceita com
            # result:true e ignora). A face só entra quando o usuário é CRIADO junto com
            # ela. Então, quando há foto, apagamos e recriamos — igual ao fluxo manual
            # (add_member) que funciona.
            if face_b64:
                cmd({"cmd": "deleteusers", "list": [enrollid], "password": pw})
            # MODO 1: cadastro com a face JUNTO (como o add_member do próprio EVO)
            payload = dict(base_payload)
            if face_b64:
                payload["face"] = face_b64
            r = cmd(payload)
            if primeiro:
                log(f"   (resposta bruta 1º setuserinfo: {r})")
                primeiro = False
            criado = bool(r.get("result"))
            face_ok = criado and bool(face_b64)      # modo 1 pode já ter gravado a face
            if not criado and r.get("msg") == "file is too big" and face_b64:
                r = cmd(base_payload)                # cria ao menos o usuário, sem foto
                criado = bool(r.get("result"))
                face_ok = False
            if not criado:
                log(f"   ❌ {u['nome'][:25]}: {r}")
                continue
            ok += 1
            # MODO 2 (fallback): só se o Modo 1 NÃO gravou a face. Uma 2ª chamada de
            # setuserinfo só com enrollid+face, neste firmware, SOBRESCREVE o registro
            # recém-criado e apaga a foto — por isso só usamos quando o Modo 1 falhou.
            if face_b64 and not face_ok:
                rf = cmd({"password": pw, "cmd": "setuserinfo",
                          "enrollid": enrollid, "face": face_b64})
                if primeiro_face:
                    log(f"   (foto enviada: {len(foto2)} bytes; resposta crua face "
                        f"enrollid={enrollid}: {rf})")
                    primeiro_face = False
                if rf.get("result"):
                    face_ok = True
                elif rf.get("msg") == "file is too big":
                    log(f"   ⚠️ {u['nome'][:25]}: foto grande demais p/ a face.")
                else:
                    log(f"   ⚠️ face {u['nome'][:20]}: {rf}")
            elif face_b64 and primeiro_face:
                log(f"   (cadastro+foto: {len(foto2)} bytes enviados; resposta do EVO: {r})")
                primeiro_face = False
            if face_ok:
                fotos += 1
        except Exception as e:
            log(f"   ❌ {u['nome'][:25]}: {str(e)[:80]}")

    # quantos usuários existem DEPOIS (verificação real no equipamento)
    try:
        depois = cmd({"cmd": "getuserlist", "password": pw, "stn": 1}).get("count", "?")
    except Exception:
        depois = "?"
    log(f"   📊 Usuários no EVO: antes={antes}  depois={depois}  (enviados ok={ok})")
    log(f"   ✅ {ok} cadastro(s), {fotos} foto(s).")
    return ok, fotos


# ====================================================================
# CORRIGIR IDs NO AIFACE  (apaga ID errado -> recria por CPF)
# ====================================================================
def corrigir_ids_aiface(device, usuarios, mydhas, log):
    base = str(device.get("ip", "")).rstrip("/")
    pw = device.get("password", "12345")
    api = f"{base}/api"
    s = novo_http(); s.headers["Content-Type"] = "application/json"

    def cmd(p, tentativas=3):
        ult = None
        for _ in range(tentativas):
            r = s.post(api, data=json.dumps(p), timeout=(6, 120))
            if parece_html(r):
                ult = "HTML (ngrok)"; continue
            return r.json()
        raise RuntimeError(ult or "falha")

    if not cmd({"cmd": "login", "username": device.get("user", "admin"),
                "password": pw, "rememberMe": False}).get("result"):
        raise RuntimeError("login recusado")

    def listar():
        todos, stn = [], 1
        for _ in range(1000):
            d = cmd({"cmd": "getuserlist", "password": pw, "stn": stn})
            if not d.get("result"):
                break
            recs = d.get("record", []) or []
            todos.extend(recs)
            to, count = d.get("to"), d.get("count")
            if not recs or (to and count and to >= count):
                break
            stn = (to or stn + len(recs)) + 1
        return todos

    def norm(nome):
        return " ".join(str(nome or "").split()).strip().lower()

    # estado ANTES de qualquer alteração
    antes = listar()
    log(f"   📋 {len(antes)} usuário(s) no EVO (antes).")

    # 1) RECRIA/ATUALIZA primeiro todos os cadastros corretos por CPF.
    #    Fazendo isso ANTES de apagar, nenhuma pessoa é perdida se o envio falhar
    #    (queda de rede/ngrok, foto grande, etc.).
    ok, fotos = _enviar_aiface(base, device, usuarios, mydhas, log)

    # 2) Relê o que REALMENTE existe agora no equipamento.
    atuais = listar()
    ids_atuais = {str(u.get("id", "")) for u in atuais}

    # id canônico que o equipamento REALMENTE grava para um CPF: o firmware
    # usa enrollid numérico, então o zero à esquerda cai -> str(int(cpf)).
    # Isso é consistente com o casamento do ponto, que usa cpf.lstrip("0").
    def canon_cpf(cpf):
        cpf = str(cpf or "").strip()
        return str(int(cpf)) if cpf.isdigit() and 1 <= len(cpf) <= 11 else None

    id_por_nome, ids_cpf_validos = {}, set()
    for u in usuarios:
        cid = canon_cpf(u.get("cpf"))
        if cid:
            id_por_nome.setdefault(norm(u.get("nome")), cid)
            ids_cpf_validos.add(cid)

    # 3) Apaga SÓ os IDs antigos cujo cadastro correto por CPF JÁ está
    #    confirmado no equipamento. Quem não tem substituto garantido é
    #    MANTIDO (nunca apagamos alguém que não será recriado). Usar o id
    #    canônico trata CPF com zero à esquerda sem ficar apagando/recriando.
    apagar, mantidos = [], []
    for u in antes:
        idv = str(u.get("id", ""))
        if idv in ids_cpf_validos:
            continue  # já está com o id de CPF correto (inclui zero à esquerda)
        cid = id_por_nome.get(norm(u.get("name")))
        if cid and cid in ids_atuais and cid != idv:
            apagar.append(idv)          # gêmeo por CPF presente -> seguro apagar
        else:
            mantidos.append(u)          # sem substituto confirmado -> NÃO apaga

    if apagar:
        apagados = 0
        for i in range(0, len(apagar), 50):
            lote = apagar[i:i + 50]
            r = cmd({"cmd": "deleteusers", "list": lote, "password": pw})
            if r.get("result"):
                apagados += len(lote)
            else:
                log(f"   ⚠️ lote não apagou: {r.get('msg', r)}")
        log(f"   🗑️ {apagados} ID(s) antigo(s) migrado(s) p/ CPF e apagado(s).")
    else:
        log("   ✅ Nenhum ID antigo precisou ser apagado.")

    if mantidos:
        nomes = ", ".join(sorted({str(u.get('name', '?'))[:20] for u in mantidos}))[:300]
        log(f"   ⚠️ {len(mantidos)} cadastro(s) com ID fora do padrão MANTIDO(s) "
            f"(sem CPF correspondente no MyDhas) — revise manual: {nomes}")

    return ok, fotos


# ====================================================================
# INTELBRAS / DAHUA  (protocolo RPC2)
# ====================================================================
def _md5u(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest().upper()


class RPC2:
    """Cliente mínimo do RPC2 (Intelbras/Dahua) com login por desafio MD5."""
    def __init__(self, base, log):
        self.base = base.rstrip("/")
        self.log = log
        self.s = novo_http()
        self.s.headers["Content-Type"] = "application/json"
        self.session = None
        self._id = 0

    def _call(self, method, params=None, object_=None, url=None):
        self._id += 1
        payload = {"method": method, "params": params, "id": self._id}
        if self.session is not None:
            payload["session"] = self.session
        if object_ is not None:
            payload["object"] = object_
        r = self.s.post(url or f"{self.base}/RPC2", data=json.dumps(payload), timeout=TIMEOUT)
        if parece_html(r):
            raise RuntimeError("resposta HTML (túnel/destino errado)")
        return r.json()

    def login(self, user, pw):
        # passo 1 — pega realm/random
        d = self._call("global.login",
                       {"userName": user, "password": "", "clientType": "Web3.0",
                        "loginType": "Direct", "authorityType": "Default"},
                       url=f"{self.base}/RPC2_Login")
        self.session = d.get("session")
        p = d.get("params", {}) or {}
        realm, random = p.get("realm", ""), p.get("random", "")
        enc = p.get("encryption", "Default")
        # passo 2 — hash do desafio
        a1 = _md5u(f"{user}:{realm}:{pw}")
        hash_ = _md5u(f"{user}:{random}:{a1}")
        d2 = self._call("global.login",
                        {"userName": user, "password": hash_, "clientType": "Web3.0",
                         "loginType": "Direct", "authorityType": "Default",
                         "passwordType": enc},
                        url=f"{self.base}/RPC2_Login")
        if not d2.get("result"):
            raise RuntimeError(f"login RPC2 recusado: {d2.get('error', d2)}")
        self.session = d2.get("session", self.session)
        return True

    def buscar_registros(self, dias=60):
        """Lê AccessControlCardRec (batidas) dos últimos N dias."""
        fim = datetime.utcnow()
        ini = fim - timedelta(days=dias)
        di = ini.strftime("%Y-%m-%dT%H:%M:%SZ")
        dfim = fim.strftime("%Y-%m-%dT%H:%M:%SZ")

        obj = self._call("RecordFinder.factory.create",
                         {"name": "AccessControlCardRec"}).get("result")
        if not obj:
            raise RuntimeError("não criou RecordFinder")
        self._call("RecordFinder.startFind",
                   {"condition": {"Order": "Descent",
                                  "StartTimeRealUTC": di, "EndTimeRealUTC": dfim}},
                   object_=obj)
        szp = self._call("RecordFinder.getQuerySize", None, object_=obj).get("params", {})
        total = szp.get("count", szp.get("Size", 0)) or 0
        self.log(f"   registros no período: {total}")

        regs, buscados = [], 0
        while buscados < total:
            d = self._call("RecordFinder.doFind", {"count": 100}, object_=obj)
            pr = d.get("params", {}) or {}
            itens = pr.get("records") or pr.get("items") or []
            if not itens:
                # fallback doSeekFind
                d = self._call("RecordFinder.doSeekFind",
                               {"offset": buscados, "count": 100}, object_=obj)
                pr = d.get("params", {}) or {}
                itens = pr.get("records") or pr.get("items") or []
            if not itens:
                break
            regs.extend(itens)
            buscados += len(itens)
        try:
            self._call("RecordFinder.stopFind", None, object_=obj)
        except Exception:
            pass
        return regs


def _ponto_rpc2(base, user, pw, desc, log):
    cli = RPC2(base, log)
    log("🔑 RPC2 global.login ...")
    cli.login(user, pw)
    log("✅ login OK, lendo batidas (AccessControlCardRec)...")
    registros = cli.buscar_registros(dias=60)
    if registros:
        log(f"   (1º registro cru: {registros[0]})")

    punches, ignorados = [], 0
    for r in registros:
        ident = _primeiro(r, ("UserID", "CardNo", "CardName", "UserId"))
        # tempo: epoch (CreateTime) ou string (Time) ou UTC
        t = None
        if r.get("CreateTime"):
            try:
                t = datetime.fromtimestamp(int(r["CreateTime"]))
            except Exception:
                t = None
        if t is None:
            ts = _primeiro(r, ("Time", "TimeLocal", "CreateTimeLocal", "TimeRealUTC"))
            t = _parse_dt(str(ts)) if ts else None
        if ident is None or t is None:
            ignorados += 1
            continue
        sident = re.sub(r"[^0-9]", "", str(ident))
        if not sident:
            ignorados += 1
            continue
        ident_afd = sident.zfill(11) if len(sident) <= 11 else sident
        punches.append((t, ident_afd))

    if ignorados:
        log(f"   ⚠️ {ignorados} registro(s) sem id/hora válidos.")
    if not punches:
        raise RuntimeError("login OK, mas nenhuma batida válida no período.")
    nome, qtd = gerar_afd_671(punches, desc)
    log(f"✅ AFD 1510 gerado: {qtd} batida(s) de {len(registros)} registro(s).")
    return nome, open(nome, encoding="latin-1").read()


# ====================================================================
# EXTRAÇÃO DE PONTO  (equipamento -> AFD)
# ====================================================================
def extrair_ponto(device, log):
    desc = device.get("description", device.get("id", "?"))
    base = str(device.get("ip", "")).rstrip("/")
    tipo = str(device.get("tipo", "controlid")).lower()
    user = device.get("user", "admin"); pw = device.get("password", "admin")
    if tipo == "auto":
        tipo = _detectar_tipo(device, log)
        log(f"   tipo detectado: {tipo}")
    if tipo in ("aiface", "evo", "facial"):
        return _ponto_aiface(base, user, pw, desc, log)
    if tipo in ("rpc2", "intelbras", "dahua"):
        return _ponto_rpc2(base, user, pw, desc, log)
    return _ponto_controlid(base, user, pw, desc, log)


def _ponto_controlid(base, user, pw, desc, log):
    s = novo_http()
    log("🔑 login.fcgi ...")
    r = s.post(f"{base}/login.fcgi", json={"login": user, "password": pw}, timeout=TIMEOUT)
    if r.status_code == 404 or parece_html(r):
        raise RuntimeError("não é protocolo Control iD (404/HTML)")
    session = (r.json() or {}).get("session")
    if not session:
        raise RuntimeError("login sem session")
    log("✅ login OK, export_afd.fcgi ...")
    r = s.post(f"{base}/export_afd.fcgi", params={"session": session}, json={}, timeout=TIMEOUT)
    if r.status_code != 200 or not r.content or parece_html(r):
        raise RuntimeError(f"export_afd falhou ({r.status_code})")
    nome = os.path.join(SAIDA, f"AFD_{desc}_{datetime.now():%Y%m%d_%H%M%S}.txt")
    with open(nome, "wb") as f:
        f.write(r.content)
    return nome, r.content.decode("latin-1", "replace")


def _ponto_aiface(base, user, pw, desc, log):
    s = novo_http(); s.headers["Content-Type"] = "application/json"
    api = f"{base}/api"

    def cmd(p):
        r = s.post(api, data=json.dumps(p), timeout=TIMEOUT)
        if parece_html(r):
            raise RuntimeError("resposta HTML (túnel/destino errado)")
        return r.json()

    log("🔑 /api cmd=login ...")
    if not cmd({"cmd": "login", "username": user, "password": pw, "rememberMe": False}).get("result"):
        raise RuntimeError("login recusado")
    log("✅ login OK, baixando batidas...")

    registros = _coletar_logs_aiface(cmd, pw, log)
    if registros:
        log(f"   (1º registro cru: {registros[0]})")

    # TODAS as batidas vão para o AFD. IDs com <11 díg. ganham zeros à esquerda
    # (recupera CPF que começa com 0). O que não tiver id/hora válidos é listado.
    punches = []
    ignorados = []
    for r in registros:
        ident = _primeiro(r, ("enrollid", "userid", "id", "user", "pin"))
        t = _primeiro(r, ("time", "datetime", "logtime", "clock", "checktime", "date"))
        if ident is None or not t:
            ignorados.append((ident, r.get("name", ""), t, "sem id/hora"))
            continue
        sident = str(ident).strip()
        if not sident.isdigit():
            ignorados.append((ident, r.get("name", ""), t, "ID não numérico"))
            continue
        dt = _parse_dt(str(t))
        if not dt:
            ignorados.append((ident, r.get("name", ""), t, "data inválida"))
            continue
        ident_afd = sident.zfill(11) if len(sident) <= 11 else sident
        punches.append((dt, ident_afd))

    if ignorados:
        log(f"   ⚠️ {len(ignorados)} registro(s) sem id/hora válidos (fora do AFD):")
        for idd, nome_u, hora, motivo in ignorados:
            log(f"      - id={idd} nome='{nome_u}' hora={hora}  → {motivo}")
    if not punches:
        raise RuntimeError("nenhuma batida com id/data válidos retornada pelo equipamento.")
    nome, qtd = gerar_afd_671(punches, desc)
    log(f"✅ AFD 1510 gerado: {qtd} batida(s) de {len(registros)} registro(s).")
    return nome, open(nome, encoding="latin-1").read()


def _enviar_rpc2(base, device, usuarios, mydhas, log):
    """Cadastra usuários + fotos num equipamento Intelbras/Dahua (RPC2)."""
    cli = RPC2(base, log)
    cli.login(device.get("user", "admin"), device.get("password", ""))

    ok = fotos = 0
    for u in usuarios:
        if not u.get("cpf"):
            continue
        uid = u["cpf"]                      # UserID = CPF (casa com o ponto)
        try:
            d = cli._call("AccessUser.insertMulti", {"UserList": [{
                "UserID": uid, "UserName": u["nome"], "CitizenIDNo": u["cpf"],
                "UserType": 0, "Authority": 2, "Doors": [0], "TimeSections": [255],
                "ValidFrom": "2020-01-01 00:00:00", "ValidTo": "2037-12-31 23:59:59"}]})
            if d.get("result") or (d.get("error", {}) or {}).get("code") in (None,):
                ok += 1
        except Exception as e:
            log(f"   ❌ {u['nome'][:25]}: {str(e)[:70]}"); continue
        foto = mydhas.baixar_foto(u.get("imagePath"))
        if foto:
            foto2, _ = preparar_foto_aiface(foto)
            b64 = base64.b64encode(foto2).decode("ascii")
            try:
                rf = cli._call("AccessFace.insertMulti",
                               {"FaceList": [{"UserID": uid, "PhotoData": [b64], "FaceData": [""]}]})
                if rf.get("result"):
                    fotos += 1
            except Exception as e:
                log(f"   ⚠️ foto {u['nome'][:20]}: {str(e)[:60]}")
    log(f"   ✅ {ok} cadastro(s), {fotos} foto(s).")
    return ok, fotos


def _primeiro(d, chaves):
    for k in chaves:
        if k in d and d[k] not in (None, ""):
            return d[k]
    return None


def _parse_dt(t):
    t = str(t).strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S",
                "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M"):
        try:
            return datetime.strptime(t[:19], fmt)
        except ValueError:
            continue
    # epoch (segundos)
    if t.isdigit() and len(t) >= 10:
        try:
            return datetime.fromtimestamp(int(t[:10]))
        except Exception:
            return None
    return None


def _coletar_logs_aiface(cmd, pw, log):
    """Busca o histórico de batidas do AiFace. Comando confirmado: getlog (index)."""
    # 1) getlog — paginado por 'index' (histórico armazenado) — CONFIRMADO
    regs, index, vistos = [], 0, set()
    for _ in range(5000):
        d = cmd({"cmd": "getlog", "password": pw, "index": index})
        if not d.get("result"):
            break
        recs = d.get("record", []) or []
        if not recs:
            break
        regs.extend(recs)
        count, to = d.get("count"), d.get("to")
        if count is not None and to is not None and to >= count:
            break
        novo = (to if to is not None else index + len(recs))
        if novo in vistos:        # trava anti-loop
            break
        vistos.add(novo); index = novo
    if regs:
        log(f"   getlog: {len(regs)} registro(s).")
        return regs

    # 2) fallbacks (firmwares diferentes): getalllog / getnewlog por 'stn'
    for base_cmd in ("getalllog", "getnewlog"):
        regs, stn, ok = [], 1, False
        for _ in range(5000):
            d = cmd({"cmd": base_cmd, "password": pw, "stn": stn})
            if not d.get("result"):
                break
            ok = True
            recs = d.get("record", []) or []
            regs.extend(recs)
            to, count = d.get("to"), d.get("count")
            if not recs or (to and count and to >= count):
                break
            stn = (to or stn + len(recs)) + 1
        if ok and regs:
            log(f"   {base_cmd}: {len(regs)} registro(s).")
            return regs
    return []


# ====================================================================
# GUI
# ====================================================================
# nomes amigáveis <-> tipos técnicos
TIPO_LABEL = {"aiface": "EVO", "controlid": "CONTROL ID", "rpc2": "INTELBRAS", "auto": "AUTO"}
LABEL_TIPO = {v: k for k, v in TIPO_LABEL.items()}


def tipo_para_label(t):
    return TIPO_LABEL.get(str(t).lower(), str(t).upper())


def label_para_tipo(lb):
    return LABEL_TIPO.get(str(lb).strip().upper(), str(lb).strip().lower())


class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.cfg, self.devices, self.running = {}, [], False
        root.title(f"🔄 Sincronizador Unificado <-> MyDhas   —   {VERSION}")
        root.geometry("1120x730"); root.minsize(980, 650)
        self._ui(); self._load(); self._poll()

    def _ui(self):
        top = ttk.Frame(self.root, padding=10); top.pack(fill="x")
        ttk.Label(top, text="Sincronizador Unificado ↔ MyDhas",
                  font=("Segoe UI", 15, "bold")).pack(side="left")
        self.b_cad = ttk.Button(top, text="👤 Enviar Cadastros + Fotos", command=self._run_cad)
        self.b_cad.pack(side="right", padx=4)
        self.b_fix = ttk.Button(top, text="🔧 Corrigir IDs (CPF)", command=self._run_fix)
        self.b_fix.pack(side="right", padx=4)
        self.b_pon = ttk.Button(top, text="▶️ Executar Ponto", command=self._run_pon)
        self.b_pon.pack(side="right", padx=4)
        ttk.Button(top, text="🚀 Agendar (iniciar com Windows)", command=self._servico_oculto).pack(side="right", padx=4)
        ttk.Button(top, text="🔄 Recarregar", command=self._load).pack(side="right", padx=4)

        nb = ttk.Notebook(self.root); nb.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        tab_d = ttk.Frame(nb, padding=8); nb.add(tab_d, text="📡 Dispositivos")
        cols = ("desc", "tipo", "ip", "status")
        self.tree = ttk.Treeview(tab_d, columns=cols, show="headings", height=8)
        for c, t, w in [("desc", "Descrição", 170), ("tipo", "Tipo", 90),
                        ("ip", "IP / URL", 430), ("status", "Status", 330)]:
            self.tree.heading(c, text=t); self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True)
        for tag, cor in [("ok", "#1a7f37"), ("erro", "#c0392b"), ("aviso", "#b8860b")]:
            self.tree.tag_configure(tag, foreground=cor)
        self.tree.bind("<<TreeviewSelect>>", self._dev_sel)
        ttk.Label(tab_d, text="Selecione para rodar as ações (nenhum = todos) ou para editar abaixo.",
                  foreground="#666").pack(anchor="w", pady=(6, 2))

        # --- Formulário de cadastro de equipamento ---
        form = ttk.LabelFrame(tab_d, text="Cadastro de equipamento", padding=8)
        form.pack(fill="x", pady=(6, 0))
        self.f_desc = tk.StringVar(); self.f_tipo = tk.StringVar(value="EVO")
        self.f_ip = tk.StringVar(); self.f_user = tk.StringVar(value="admin")
        self.f_pass = tk.StringVar(); self.f_edit_iid = None

        ttk.Label(form, text="Descrição:").grid(row=0, column=0, sticky="e", padx=4, pady=3)
        ttk.Entry(form, textvariable=self.f_desc, width=22).grid(row=0, column=1, sticky="w")
        ttk.Label(form, text="Tipo:").grid(row=0, column=2, sticky="e", padx=4)
        ttk.Combobox(form, textvariable=self.f_tipo, width=12, state="readonly",
                     values=["EVO", "CONTROL ID", "INTELBRAS", "AUTO"]).grid(row=0, column=3, sticky="w")
        ttk.Label(form, text="IP / URL:").grid(row=1, column=0, sticky="e", padx=4, pady=3)
        ttk.Entry(form, textvariable=self.f_ip, width=42).grid(row=1, column=1, columnspan=3, sticky="w")
        ttk.Label(form, text="Usuário:").grid(row=2, column=0, sticky="e", padx=4, pady=3)
        ttk.Entry(form, textvariable=self.f_user, width=22).grid(row=2, column=1, sticky="w")
        ttk.Label(form, text="Senha:").grid(row=2, column=2, sticky="e", padx=4)
        ttk.Entry(form, textvariable=self.f_pass, width=14).grid(row=2, column=3, sticky="w")

        bar = ttk.Frame(form); bar.grid(row=3, column=0, columnspan=4, sticky="w", pady=(6, 0))
        ttk.Button(bar, text="➕ Novo/Limpar", command=self._dev_limpar).pack(side="left", padx=3)
        ttk.Button(bar, text="💾 Salvar equipamento", command=self._dev_salvar).pack(side="left", padx=3)
        ttk.Button(bar, text="🗑️ Excluir", command=self._dev_excluir).pack(side="left", padx=3)

        tab_m = ttk.Frame(nb, padding=12); nb.add(tab_m, text="🔑 MyDhas")
        self.m_user = tk.StringVar(); self.m_pass = tk.StringVar()
        self.m_comp = tk.StringVar(); self.m_tenant = tk.StringVar()
        campos = [("Usuário", self.m_user, ""),
                  ("Senha", self.m_pass, "•"),
                  ("Tenant ID", self.m_tenant, ""),
                  ("Empresa", self.m_comp, "")]
        for i, (lb, var, sh) in enumerate(campos):
            ttk.Label(tab_m, text=lb + ":").grid(row=i, column=0, sticky="e", padx=6, pady=6)
            ttk.Entry(tab_m, textvariable=var, show=sh, width=45).grid(row=i, column=1, sticky="w")
        ttk.Label(tab_m, text="Tenant ID = login dos dados (obrigatório) · Empresa = login das fotos",
                  foreground="#888").grid(row=4, column=1, sticky="w", pady=(0, 2))
        ttk.Button(tab_m, text="💾 Salvar MyDhas", command=self._save_mydhas).grid(
            row=5, column=1, sticky="w", pady=10)

        # --- Período do ponto ---
        per = ttk.LabelFrame(tab_m, text="Período do ponto (import)", padding=8)
        per.grid(row=6, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self.periodo = tk.StringVar(value="mes_atual")
        opts = [("Mês fechado anterior", "mes_fechado"),
                ("Mês atual", "mes_atual"),
                ("Período das próprias batidas", "batidas"),
                ("Personalizado", "custom")]
        for i, (lb, val) in enumerate(opts):
            ttk.Radiobutton(per, text=lb, value=val, variable=self.periodo,
                            command=self._per_toggle).grid(row=i, column=0, sticky="w")
        ttk.Label(per, text="De:").grid(row=0, column=1, sticky="e", padx=(16, 2))
        self.per_ini = tk.StringVar(value=datetime.now().strftime("%Y-%m-01"))
        self.e_ini = ttk.Entry(per, textvariable=self.per_ini, width=12, state="disabled")
        self.e_ini.grid(row=0, column=2, sticky="w")
        ttk.Label(per, text="Até:").grid(row=1, column=1, sticky="e", padx=(16, 2))
        self.per_fim = tk.StringVar(value=datetime.now().strftime("%Y-%m-%d"))
        self.e_fim = ttk.Entry(per, textvariable=self.per_fim, width=12, state="disabled")
        self.e_fim.grid(row=1, column=2, sticky="w")
        ttk.Label(per, text="(formato AAAA-MM-DD)", foreground="#666").grid(
            row=2, column=1, columnspan=2, sticky="w")

        ttk.Label(tab_m, text="Opções de ponto (keep*) e varredura (max_id_scan) vêm do config.",
                  foreground="#666").grid(row=7, column=0, columnspan=2, sticky="w", pady=8)

        tab_l = ttk.Frame(nb, padding=8); nb.add(tab_l, text="📋 Log")
        self.log = tk.Text(tab_l, bg="#0d1117", fg="#d1d5da", insertbackground="#d1d5da",
                           font=("Consolas", 10), wrap="word", relief="flat")
        self.log.pack(fill="both", expand=True, side="left")
        sb = ttk.Scrollbar(tab_l, command=self.log.yview); sb.pack(side="right", fill="y")
        self.log.config(yscrollcommand=sb.set)
        for tag, cor in [("ok", "#3fb950"), ("erro", "#f85149"),
                         ("aviso", "#d29922"), ("info", "#58a6ff")]:
            self.log.tag_config(tag, foreground=cor)

        self.status = ttk.Label(self.root, text="Pronto", anchor="w", relief="sunken", padding=4)
        self.status.pack(fill="x", side="bottom")

    def _L(self, msg, tag=""):
        self.q.put((msg, tag))

    def _poll(self):
        try:
            while True:
                msg, tag = self.q.get_nowait()
                self.log.insert("end", f"[{datetime.now():%H:%M:%S}] ", "info")
                self.log.insert("end", msg + "\n", tag); self.log.see("end")
        except queue.Empty:
            pass
        self.root.after(120, self._poll)

    def _load(self):
        self.tree.delete(*self.tree.get_children())
        if not os.path.exists(CONFIG_PATH):
            messagebox.showerror("Erro", f"Não achei:\n{CONFIG_PATH}"); return
        self.cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
        self.devices = self.cfg.get("devices", [])
        md = self.cfg.get("mydhas", {})
        self.m_user.set(md.get("username", "")); self.m_pass.set(md.get("password", ""))
        self.m_comp.set(md.get("company", "")); self.m_tenant.set(str(md.get("tenantId", "") or ""))
        for d in self.devices:
            d["_iid"] = self.tree.insert("", "end", values=(
                d.get("description", d.get("id", "?")), tipo_para_label(d.get("tipo", "controlid")),
                d.get("ip", ""), "—"))
        self._L(f"Config: {len(self.devices)} dispositivo(s).", "info")

    def _salvar_config(self):
        # remove chaves internas (_iid) antes de gravar
        limpos = []
        for d in self.devices:
            limpos.append({k: v for k, v in d.items() if not k.startswith("_")})
        self.cfg["devices"] = limpos
        json.dump(self.cfg, open(CONFIG_PATH, "w", encoding="utf-8"),
                  indent=2, ensure_ascii=False)

    def _dev_sel(self, _evt=None):
        sel = self.tree.selection()
        if len(sel) != 1:
            return
        d = next((x for x in self.devices if x.get("_iid") == sel[0]), None)
        if not d:
            return
        self.f_edit_iid = sel[0]
        self.f_desc.set(d.get("description", "")); self.f_tipo.set(tipo_para_label(d.get("tipo", "aiface")))
        self.f_ip.set(d.get("ip", "")); self.f_user.set(d.get("user", "admin"))
        self.f_pass.set(d.get("password", ""))

    def _dev_limpar(self):
        self.f_edit_iid = None
        self.f_desc.set(""); self.f_tipo.set("EVO"); self.f_ip.set("")
        self.f_user.set("admin"); self.f_pass.set("")
        self.tree.selection_remove(self.tree.selection())

    def _dev_salvar(self):
        desc = self.f_desc.get().strip(); ip = self.f_ip.get().strip()
        if not desc or not ip:
            messagebox.showwarning("Aviso", "Preencha Descrição e IP/URL."); return
        dados = {"description": desc, "tipo": label_para_tipo(self.f_tipo.get()), "ip": ip,
                 "user": self.f_user.get().strip() or "admin", "password": self.f_pass.get()}
        if self.f_edit_iid:   # editando existente
            d = next((x for x in self.devices if x.get("_iid") == self.f_edit_iid), None)
            if d:
                d.update(dados)
        else:                 # novo
            dados["id"] = f"device_{len(self.devices) + 1}"
            self.devices.append(dados)
        self._salvar_config()
        self._load()
        self._L(f"💾 Equipamento '{desc}' salvo.", "ok")
        self._dev_limpar()

    def _dev_excluir(self):
        if not self.f_edit_iid:
            messagebox.showinfo("Aviso", "Selecione um equipamento na lista."); return
        d = next((x for x in self.devices if x.get("_iid") == self.f_edit_iid), None)
        if d and messagebox.askyesno("Confirmar", f"Excluir '{d.get('description')}'?"):
            self.devices.remove(d)
            self._salvar_config(); self._load()
            self._L("🗑️ Equipamento excluído.", "aviso")
            self._dev_limpar()

    TAREFA_OCULTA = "MyDhas_Facial_Device_30min"

    def _startup_dir(self):
        return os.path.join(os.environ.get("APPDATA", ""),
                            r"Microsoft\Windows\Start Menu\Programs\Startup")

    def _atalho_startup(self):
        return os.path.join(self._startup_dir(), "MyDhasFacialDevice.lnk")

    def _alvo_service(self):
        """(target, args, workdir) para rodar o serviço contínuo sem janela."""
        if getattr(sys, "frozen", False):
            return sys.executable, "--service", os.path.dirname(sys.executable)
        return (self._pythonw(),
                f'"{os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py")}" --service', PASTA)

    def _criar_atalho_startup(self):
        """Cria o atalho .lnk na pasta Inicializar (via WScript.Shell do PowerShell)."""
        target, args, workdir = self._alvo_service()
        lnk = self._atalho_startup()
        ps = (
            "$W=New-Object -ComObject WScript.Shell;"
            f"$s=$W.CreateShortcut('{lnk}');"
            f"$s.TargetPath='{target}';"
            f"$s.Arguments='{args}';"
            f"$s.WorkingDirectory='{workdir}';"
            "$s.WindowStyle=7;$s.Save()"
        )
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True)
        return r.returncode == 0, (r.stderr or "")

    def _servico_oculto(self):
        lnk = self._atalho_startup()
        if os.path.exists(lnk):
            if messagebox.askyesno("Agendar",
                                   "O serviço já inicia junto com o Windows.\n\nRemover?"):
                try:
                    os.remove(lnk)
                    if self._tarefa_existe(self.TAREFA_OCULTA):
                        self._remover_tarefa(self.TAREFA_OCULTA)
                    self._L("🗑️ Removido da inicialização do Windows.", "aviso")
                    messagebox.showinfo("Agendar", "Pronto. Não inicia mais com o Windows.")
                except Exception as e:
                    messagebox.showerror("Erro", str(e))
            return
        if not messagebox.askyesno(
                "Agendar",
                "Fazer o serviço INICIAR AUTOMATICAMENTE ao ligar o PC?\n\n"
                "Vou criar um atalho na pasta Inicializar do Windows que roda a\n"
                "sincronização em segundo plano (sem janela). Já começa a rodar agora."):
            return
        try:
            os.makedirs(self._startup_dir(), exist_ok=True)
        except Exception:
            pass
        ok, err = self._criar_atalho_startup()
        if not ok:
            self._L(f"❌ Falha ao agendar: {err[:160]}", "erro")
            messagebox.showerror(
                "Erro", "Não consegui criar o atalho de inicialização.\n\n" + err[:200])
            return
        target, args, workdir = self._alvo_service()
        try:                                   # começa já, em segundo plano
            subprocess.Popen(f'"{target}" {args}', cwd=workdir, shell=True)
        except Exception:
            pass
        if self._tarefa_existe(self.TAREFA_OCULTA):   # remove agendamento antigo p/ não duplicar
            self._remover_tarefa(self.TAREFA_OCULTA)
        self._L("🚀 Agendado: inicia com o Windows e roda em segundo plano.", "ok")
        messagebox.showinfo(
            "Agendar",
            "Pronto! O serviço vai iniciar sozinho sempre que o PC ligar\n"
            "(atalho na pasta Inicializar) e já está rodando agora.\n"
            "Log em servico_log.txt.")

    def _pythonw(self):
        cand = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        return cand if os.path.exists(cand) else "pythonw"

    def _tarefa_existe(self, nome):
        try:
            r = subprocess.run(["schtasks", "/Query", "/TN", nome],
                               capture_output=True, text=True)
            return r.returncode == 0
        except Exception:
            return False

    def _comando_once(self):
        """Comando que roda 1 ciclo sem janela — usa o próprio exe se compilado."""
        if getattr(sys, "frozen", False):
            return f'"{sys.executable}" --once'
        script = os.path.join(PASTA, "SINCRONIZADOR_UNIFICADO.py")
        return f'"{self._pythonw()}" "{script}" --once'

    def _criar_tarefa_oculta(self):
        tr = self._comando_once()
        cmd = ["schtasks", "/Create", "/TN", self.TAREFA_OCULTA, "/TR", tr,
               "/SC", "MINUTE", "/MO", "30", "/RL", "LIMITED", "/F"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0:
                subprocess.run(["schtasks", "/Run", "/TN", self.TAREFA_OCULTA],
                               capture_output=True, text=True)
                self._L("🛠️ Serviço oculto criado: roda a cada 30 min (sem janela).", "ok")
                messagebox.showinfo("Serviço oculto",
                                    "Criado! Roda a cada 30 minutos em segundo plano.\n"
                                    "Log em servico_log.txt.")
            else:
                self._L(f"❌ Falha ao criar agendamento: {r.stderr.strip()[:160]}", "erro")
                messagebox.showerror("Erro", "Não foi possível criar.\n"
                                     "Tente abrir o app como Administrador.\n\n"
                                     + r.stderr.strip()[:200])
        except Exception as e:
            self._L(f"❌ {e}", "erro")

    def _remover_tarefa(self, nome):
        try:
            subprocess.run(["schtasks", "/End", "/TN", nome], capture_output=True, text=True)
            r = subprocess.run(["schtasks", "/Delete", "/TN", nome, "/F"],
                               capture_output=True, text=True)
            if r.returncode == 0:
                self._L("🗑️ Serviço oculto removido.", "aviso")
                messagebox.showinfo("Serviço oculto", "Agendamento removido.")
            else:
                messagebox.showerror("Erro", r.stderr.strip()[:200])
        except Exception as e:
            self._L(f"❌ {e}", "erro")

    def _per_toggle(self):
        st = "normal" if self.periodo.get() == "custom" else "disabled"
        self.e_ini.config(state=st); self.e_fim.config(state=st)

    def _periodo_datas(self, texto_afd):
        """Retorna (start_iso, end_iso) conforme a opção escolhida na aba MyDhas."""
        modo = self.periodo.get()
        if modo == "mes_fechado":
            return mes_fechado_anterior()
        if modo == "mes_atual":
            hoje = datetime.now()
            return (hoje.strftime("%Y-%m-01T00:00:00"),
                    hoje.strftime("%Y-%m-%dT23:59:59"))
        if modo == "batidas":
            di, dfim = datas_do_afd(texto_afd)
            if di and dfim:
                return di, dfim
            return mes_fechado_anterior()
        # custom
        try:
            di = datetime.strptime(self.per_ini.get().strip(), "%Y-%m-%d").strftime("%Y-%m-%dT00:00:00")
            dfim = datetime.strptime(self.per_fim.get().strip(), "%Y-%m-%d").strftime("%Y-%m-%dT23:59:59")
            return di, dfim
        except ValueError:
            self._L("   ⚠️ Datas personalizadas inválidas; usando mês fechado.", "aviso")
            return mes_fechado_anterior()

    def _save_mydhas(self):
        self.cfg.setdefault("mydhas", {}).update(
            username=self.m_user.get(), password=self.m_pass.get(),
            company=self.m_comp.get(), tenantId=self.m_tenant.get().strip())
        json.dump(self.cfg, open(CONFIG_PATH, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        self._L("💾 MyDhas salvo.", "ok")

    def _row(self, iid, txt, tag):
        if iid:
            self.root.after(0, lambda: (self.tree.set(iid, "status", txt),
                                        self.tree.item(iid, tags=(tag,))))

    def _alvos(self):
        sel = self.tree.selection()
        if sel:
            return [d for d in self.devices if d.get("_iid") in sel]
        return list(self.devices)

    def _run_cad(self):
        self._start(self._alvos(), "cadastros")

    def _run_fix(self):
        self._start(self._alvos(), "corrigir")

    def _run_pon(self):
        self._start(self._alvos(), "ponto")

    def _start(self, lista, modo):
        if self.running or not lista:
            return
        self.running = True
        self.b_cad.config(state="disabled"); self.b_pon.config(state="disabled")
        self.b_fix.config(state="disabled")
        self.status.config(text=f"Executando ({modo})...")
        threading.Thread(target=self._work, args=(lista, modo), daemon=True).start()

    def _work(self, lista, modo):
        md = MyDhasAPI(self._L)
        logged = md.login(self.cfg.get("mydhas", {}))
        gen = self.cfg.get("general", {})
        imp = self.cfg.get("import", {})

        if modo in ("cadastros", "corrigir"):
            if not logged:
                self._L("❌ Sem MyDhas, não dá pra buscar cadastros.", "erro")
                return self.root.after(0, self._done)
            usuarios = md.varrer_pessoas(gen.get("max_id_scan", 2000),
                                         gen.get("max_consecutive_fails", 30))
            for d in lista:
                desc = d.get("description", d.get("id", "?")); iid = d.get("_iid")
                tipo = str(d.get("tipo", "controlid")).lower()
                titulo = "🔧" if modo == "corrigir" else "👤"
                self._L("=" * 52, "info"); self._L(f"{titulo} {desc}", "info")
                self._row(iid, "corrigindo..." if modo == "corrigir" else "enviando...", "aviso")
                try:
                    if modo == "corrigir" and tipo in ("aiface", "evo", "facial", "auto"):
                        if tipo == "auto" and _detectar_tipo(d, self._L) != "aiface":
                            self._L("   (não é AiFace — corrigir IDs só vale pro EVO)", "aviso")
                            self._row(iid, "N/A (não AiFace)", "aviso"); continue
                        ok, fotos = corrigir_ids_aiface(d, usuarios, md, self._L)
                    elif modo == "corrigir":
                        self._L("   (corrigir IDs só se aplica ao EVO/AiFace)", "aviso")
                        self._row(iid, "N/A (não AiFace)", "aviso"); continue
                    else:
                        ok, fotos = enviar_cadastros(d, usuarios, md, self._L)
                    self._row(iid, f"OK — {ok} cad / {fotos} fotos", "ok")
                except requests.exceptions.ConnectTimeout:
                    self._L("❌ Timeout — offline/fora da rede.", "erro")
                    self._row(iid, "offline / rede", "erro")
                except Exception as e:
                    self._L(f"❌ {str(e)[:140]}", "erro")
                    self._row(iid, "falha envio", "erro")
        else:
            mapa = md.mapa_cpf_id() if logged else {}
            for d in lista:
                desc = d.get("description", d.get("id", "?")); iid = d.get("_iid")
                self._L("=" * 52, "info"); self._L(f"▶️ {desc}", "info")
                self._row(iid, "extraindo...", "aviso")
                try:
                    afd_path, texto = extrair_ponto(d, self._L)
                except requests.exceptions.ConnectTimeout:
                    self._L("❌ Timeout — offline/fora da rede.", "erro")
                    self._row(iid, "offline / rede", "erro"); continue
                except Exception as e:
                    self._L(f"❌ Extração: {str(e)[:140]}", "erro")
                    self._row(iid, "falha extração", "erro"); continue

                cpfs = ids_do_afd(texto)          # CPFs presentes no AFD (sem zeros à esq.)
                # employeeIds = ID INTERNO do MyDhas (não o CPF!)
                emp_ids, sem_match = [], []
                for c in cpfs:
                    uid = mapa.get(c.lstrip("0"))
                    (emp_ids.append(uid) if uid is not None else sem_match.append(c))
                self._L(f"📄 {os.path.basename(afd_path)} — {len(cpfs)} CPF(s); "
                        f"{len(emp_ids)} casado(s) no MyDhas.", "ok")
                if sem_match:
                    self._L(f"   ⚠️ sem colaborador no MyDhas (CPF): {', '.join(sem_match[:10])}", "aviso")
                if not logged:
                    self._row(iid, "AFD OK / MyDhas off", "aviso"); continue
                if not emp_ids:
                    self._L("   ❌ Nenhum CPF do AFD casou com colaborador do MyDhas.", "erro")
                    self._row(iid, "sem match de CPF", "erro"); continue
                # período conforme opção na aba MyDhas
                imp_run = dict(imp)
                di, dfim = self._periodo_datas(texto)
                imp_run["start_date"], imp_run["end_date"] = di, dfim
                self._L(f"   período ({self.periodo.get()}): {di[:10]} a {dfim[:10]}", "info")
                if md.import_afd(afd_path, emp_ids, imp_run):
                    self._row(iid, f"OK — {len(emp_ids)} func.", "ok")
                else:
                    self._row(iid, "falha import", "erro")

        self._L("🏁 Fim.", "info")
        self.root.after(0, self._done)

    def _done(self):
        self.running = False
        self.b_cad.config(state="normal"); self.b_pon.config(state="normal")
        self.b_fix.config(state="normal")
        self.status.config(text="Pronto")


LOG_SERVICO = os.path.join(PASTA, "servico_log.txt")


def _log_arquivo(msg, tag=""):
    linha = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    try:
        print(linha, flush=True)
    except Exception:
        pass
    try:
        with open(LOG_SERVICO, "a", encoding="utf-8") as f:
            f.write(linha + "\n")
    except Exception:
        pass


def ciclo_headless(log=_log_arquivo):
    """Um ciclo de sincronização sem interface (usado por --once e --service)."""
    cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
    aut = cfg.get("auto_sync", {})
    gen = cfg.get("general", {})
    imp = cfg.get("import", {})
    devices = cfg.get("devices", [])

    md = MyDhasAPI(log)
    if not md.login(cfg.get("mydhas", {})):
        log("❌ Login MyDhas falhou."); return

    if aut.get("run_cadastros", False):
        usuarios = md.varrer_pessoas(gen.get("max_id_scan", 2000),
                                     gen.get("max_consecutive_fails", 30))
        for d in devices:
            desc = d.get("description", "?")
            try:
                ok, fotos = enviar_cadastros(d, usuarios, md, log)
                log(f"   {desc}: {ok} cad / {fotos} fotos")
            except Exception as e:
                log(f"   ❌ {desc}: {str(e)[:120]}")

    if aut.get("run_ponto", True):
        mapa = md.mapa_cpf_id()
        for d in devices:
            desc = d.get("description", "?")
            try:
                afd_path, texto = extrair_ponto(d, log)
            except Exception as e:
                log(f"   ❌ {desc} extração: {str(e)[:120]}"); continue
            cpfs = ids_do_afd(texto)
            emp = [mapa[c.lstrip("0")] for c in cpfs if c.lstrip("0") in mapa]
            if not emp:
                log(f"   ⚠️ {desc}: nenhum CPF casou."); continue
            modo = aut.get("periodo", "mes_atual")
            if modo == "mes_fechado":
                di, dfim = mes_fechado_anterior()
            elif modo == "batidas":
                d2, f2 = datas_do_afd(texto)
                mf = mes_fechado_anterior()
                di, dfim = (d2 or mf[0]), (f2 or mf[1])
            elif modo == "custom":
                di, dfim = imp.get("start_date"), imp.get("end_date")
            else:
                h = datetime.now()
                di, dfim = h.strftime("%Y-%m-01T00:00:00"), h.strftime("%Y-%m-%dT23:59:59")
            imp_run = dict(imp); imp_run["start_date"], imp_run["end_date"] = di, dfim
            log(f"   {desc}: {len(emp)} func, período {di[:10]} a {dfim[:10]}")
            try:
                md.import_afd(afd_path, emp, imp_run)
            except Exception as e:
                log(f"   ❌ {desc} import: {str(e)[:120]}")


def _intervalo_seg(aut):
    """Intervalo do serviço em segundos: usa interval_minutes, senão interval_hours, senão 30 min."""
    if aut.get("interval_minutes"):
        return max(1, int(aut["interval_minutes"])) * 60
    if aut.get("interval_hours"):
        return max(1, int(aut["interval_hours"])) * 3600
    return 1800


def main_servico():
    """Loop contínuo (modo --service)."""
    import time
    _log_arquivo("🟢 Serviço iniciado.")
    cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
    intervalo = _intervalo_seg(cfg.get("auto_sync", {}))
    try:
        ciclo_headless()
    except Exception as e:
        _log_arquivo(f"❌ {e}")
    while True:
        time.sleep(intervalo)
        try:
            cfg = json.load(open(CONFIG_PATH, encoding="utf-8"))
            if not cfg.get("auto_sync", {}).get("enabled", True):
                _log_arquivo("⏸️ auto_sync off. Encerrando."); break
            intervalo = _intervalo_seg(cfg["auto_sync"])
            ciclo_headless()
        except Exception as e:
            _log_arquivo(f"❌ {e}")


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("clam")
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    if "--once" in sys.argv:
        _log_arquivo("▶️ Ciclo único (--once)...")
        try:
            ciclo_headless()
        except Exception as e:
            _log_arquivo(f"❌ {e}")
        _log_arquivo("🏁 Fim do ciclo único.")
    elif "--service" in sys.argv:
        main_servico()
    else:
        main()

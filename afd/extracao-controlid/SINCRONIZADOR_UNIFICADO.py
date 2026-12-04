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
import json
import base64
import queue
import threading
import urllib.parse
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime

import requests
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PASTA = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(PASTA, "sincronizador_config.json")
SAIDA = os.path.join(PASTA, "public", "afd")
os.makedirs(SAIDA, exist_ok=True)

TIMEOUT = (6, 60)
MYDHAS = "https://app.mydhas.com.br/api"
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


HEADER_BASE = ("000000000110000000000000000000000000000ControliD"
               + " " * 141 + "06613665520293617"
               + "0000-00-00" + "0000-00-00" + "0000-00-00T00:00:00-0300"
               + "003108238299000129" + " " * 30)


def montar_header(data_ini, data_fim):
    ger = datetime.now().strftime("%Y-%m-%dT%H:%M:%S-0300")
    h = HEADER_BASE[:206] + data_ini + data_fim + ger + HEADER_BASE[250:]
    return h + crc_hex(h)


def montar_trailer(qtd):
    return "999999999" + "000000000" + f"{qtd:09d}" + "000000000" * 4 + "9"


def linha_tipo3(nsr, ts_iso, ident):
    payload = f"{nsr:09d}3{ts_iso}{str(ident)[-12:].rjust(12, '0')}"
    return payload + crc_hex(payload)


def gerar_afd_671(punches, desc):
    punches = sorted(punches, key=lambda p: p[0])
    if not punches:
        return None, 0
    linhas = [montar_header(punches[0][0].strftime("%Y-%m-%d"),
                            punches[-1][0].strftime("%Y-%m-%d"))]
    for i, (dt, ident) in enumerate(punches, 1):
        linhas.append(linha_tipo3(i, dt.strftime("%Y-%m-%dT%H:%M:%S-0300"), ident))
    linhas.append(montar_trailer(len(punches)))
    nome = os.path.join(SAIDA, f"AFD_{desc}_{datetime.now():%Y%m%d_%H%M%S}.txt")
    with open(nome, "w", encoding="latin-1", newline="\r\n") as f:
        f.write("\r\n".join(linhas) + "\r\n")
    return nome, len(punches)


def preparar_foto_aiface(jpeg, max_bytes=45000, max_dim=480):
    """Redimensiona/comprime a foto para caber no limite do EVO (file is too big)."""
    try:
        from PIL import Image
        from io import BytesIO
    except ImportError:
        return jpeg, False  # sem Pillow: manda original (pode ser recusada se grande)
    try:
        from io import BytesIO
        im = Image.open(BytesIO(jpeg)).convert("RGB")
        w, h = im.size
        if max(w, h) > max_dim:
            r = max_dim / max(w, h)
            im = im.resize((max(1, int(w * r)), max(1, int(h * r))))
        q = 85
        buf = BytesIO()
        while q >= 30:
            buf = BytesIO()
            im.save(buf, "JPEG", quality=q)
            if buf.tell() <= max_bytes:
                break
            q -= 10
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
        ids.add((l[34:46] if l[10:11] == "2" else l[22:34]).lstrip("0") or "0")
    return sorted(i for i in ids if i.isdigit())


def novo_http():
    s = requests.Session(); s.headers.update(HEADERS); s.verify = False
    return s


# ====================================================================
# MYDHAS
# ====================================================================
class MyDhasAPI:
    def __init__(self, log):
        self.s = requests.Session()
        self.log = log
        self.ok = False

    def _h(self):
        return {"accept": "*/*", "User-Agent": UA,
                "referer": "https://app.mydhas.com.br/suporte/registers/person"}

    def login(self, cfg):
        self.log("🔑 Login MyDhas...")
        try:
            r = self.s.post(f"{MYDHAS}/login", json={
                "username": cfg["username"], "password": cfg["password"],
                "company": cfg["company"], "rememberLogin": True},
                headers={"Content-Type": "application/json"}, timeout=TIMEOUT)
            self.ok = (r.status_code == 200)
        except Exception as e:
            self.log(f"❌ Erro login MyDhas: {e}"); self.ok = False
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

    def varrer_pessoas(self, max_id, max_fails):
        self.log(f"🔎 Varrendo pessoas no MyDhas (1..{max_id})...")
        usuarios, fails = [], 0
        for pid in range(1, max_id + 1):
            u = self.pessoa(pid)
            if u is None:
                fails += 1
                if fails >= max_fails:
                    self.log(f"   ⏹️ {max_fails} falhas seguidas, parando em id={pid}.")
                    break
                continue
            fails = 0
            cpf = re.sub(r"[^0-9]", "", str(u.get("cpf", "")))
            usuarios.append({"id": pid, "nome": u.get("name", f"Usuário {pid}"),
                             "cpf": cpf if len(cpf) == 11 else "",
                             "imagePath": u.get("imagePath")})
        self.log(f"📊 {len(usuarios)} pessoa(s) encontrada(s).")
        return usuarios

    def baixar_foto(self, image_path):
        if not image_path:
            return None
        try:
            url = (f"{MYDHAS}/getCdnResource?url="
                   f"{urllib.parse.quote(image_path, safe='')}&_t={int(datetime.now().timestamp())}")
            r = self.s.get(url, headers={**self._h(), "Cache-Control": "no-cache"}, timeout=TIMEOUT)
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
        data = {"employeeIds": ",".join(str(i) for i in employee_ids),
                "keepClocking": str(imp.get("keep_clocking", True)).lower(),
                "keepActivities": str(imp.get("keep_activities", True)).lower(),
                "keepSchedules": str(imp.get("keep_schedules", True)).lower(),
                "keepTurnarounds": str(imp.get("keep_turnarounds", True)).lower(),
                "keepAllowances": str(imp.get("keep_allowances", True)).lower(),
                "keepParameters": str(imp.get("keep_parameters", True)).lower(),
                "startDate": imp.get("start_date"), "endDate": imp.get("end_date"),
                "importFromFile": "true", "importFromEquipment": "false"}
        self.log(f"📤 Import MyDhas: {os.path.basename(afd_path)} ({len(employee_ids)} func.)...")
        with open(afd_path, "rb") as fh:
            r = self.s.post(f"{MYDHAS}/import-clocking", data=data,
                            files={"files": (os.path.basename(afd_path), fh, "text/plain")},
                            timeout=(6, 120))
        if r.status_code == 200:
            self.log(f"✅ Importado! {r.text[:160]}"); return True
        self.log(f"❌ Falha import ({r.status_code}): {r.text[:160]}"); return False


# ====================================================================
# ENVIO DE CADASTROS + FOTOS  (MyDhas -> equipamento)
# ====================================================================
def _detectar_tipo(device, log):
    tipo = str(device.get("tipo", "controlid")).lower()
    if tipo != "auto":
        return tipo
    base = str(device.get("ip", "")).rstrip("/")
    try:
        r = novo_http().post(f"{base}/login.fcgi",
                             json={"login": device.get("user", "admin"),
                                   "password": device.get("password", "admin")}, timeout=TIMEOUT)
        if r.status_code == 200 and not parece_html(r) and r.json().get("session"):
            return "controlid"
    except Exception:
        pass
    return "aiface"


def enviar_cadastros(device, usuarios, mydhas, log):
    desc = device.get("description", device.get("id", "?"))
    base = str(device.get("ip", "")).rstrip("/")
    tipo = _detectar_tipo(device, log)
    log(f"   tipo detectado: {tipo}")
    if tipo in ("aiface", "evo", "facial"):
        return _enviar_aiface(base, device, usuarios, mydhas, log)
    return _enviar_controlid(base, device, usuarios, mydhas, log)


def _enviar_controlid(base, device, usuarios, mydhas, log):
    s = novo_http()
    r = s.post(f"{base}/login.fcgi", json={"login": device.get("user", "admin"),
               "password": device.get("password", "admin")}, timeout=TIMEOUT)
    session = (r.json() or {}).get("session")
    if not session:
        raise RuntimeError("login.fcgi sem session")
    ok = fotos = 0
    for u in usuarios:
        if not u["cpf"]:
            continue
        uid = int(u["cpf"])
        try:
            s.post(f"{base}/create_or_modify_objects.fcgi", params={"session": session},
                   json={"object": "users", "values": [{"id": uid, "name": u["nome"],
                         "registration": u["cpf"]}]}, timeout=TIMEOUT)
            s.post(f"{base}/create_objects.fcgi", params={"session": session},
                   json={"object": "c_users", "values": [{"user_id": uid, "cpf": u["cpf"]}]},
                   timeout=TIMEOUT)
            ok += 1
        except Exception as e:
            log(f"   ❌ {u['nome'][:25]}: {e}"); continue
        foto = mydhas.baixar_foto(u.get("imagePath"))
        if foto:
            try:
                rf = s.post(f"{base}/user_set_image.fcgi",
                            params={"session": session, "user_id": uid,
                                    "timestamp": int(datetime.now().timestamp()), "match": 0},
                            data=foto,
                            headers={"Content-Type": "application/octet-stream", "User-Agent": UA},
                            timeout=TIMEOUT)
                if rf.status_code == 200:
                    fotos += 1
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
    ok = fotos = 0
    for u in usuarios:
        # enrollid = CPF (casa com o Control iD e com o ponto); sem CPF usa o id do MyDhas
        if u.get("cpf"):
            enrollid = int(u["cpf"])
        else:
            enrollid = int(u["id"])
            log(f"   ⚠️ {u['nome'][:25]} sem CPF — usando id {enrollid}.")
        payload = {"password": pw, "cmd": "setuserinfo", "enrollid": enrollid,
                   "name": u["nome"], "departmant": "1", "shiftid": 0, "admin": 0,
                   "pwd": 0, "card": 0, "zoneid": 0, "groupid": 0, "verifymode": 0}
        foto = mydhas.baixar_foto(u.get("imagePath"))
        tem_foto = False
        if foto:
            foto2, reduzida = preparar_foto_aiface(foto)
            if not reduzida and not sem_pil_avisado:
                log("   ⚠️ Pillow não instalado — fotos grandes podem ser recusadas. "
                    "Instale com: pip install pillow")
                sem_pil_avisado = True
            payload["face"] = base64.b64encode(foto2).decode("ascii")
            tem_foto = True
        try:
            r = cmd(payload)
            if primeiro:
                log(f"   (resposta bruta 1º setuserinfo: {r})")
                primeiro = False
            if r.get("result"):
                ok += 1
                if tem_foto:
                    fotos += 1
            elif r.get("msg") == "file is too big" and tem_foto:
                # tenta de novo só com o usuário (sem foto) pra ao menos criar o cadastro
                payload.pop("face", None)
                r2 = cmd(payload)
                if r2.get("result"):
                    ok += 1
                    log(f"   ⚠️ {u['nome'][:25]}: foto grande demais, criado sem foto.")
                else:
                    log(f"   ❌ {u['nome'][:25]}: {r2}")
            else:
                log(f"   ❌ {u['nome'][:25]}: {r}")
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

    registros = []
    for base_cmd in ("getalllog", "getnewlog"):
        registros, stn, ok = [], 1, False
        for _ in range(1000):
            d = cmd({"cmd": base_cmd, "password": pw, "stn": stn})
            if not d.get("result"):
                break
            ok = True
            recs = d.get("record", []) or []
            registros.extend(recs)
            to, count = d.get("to"), d.get("count")
            if not recs or (to and count and to >= count):
                break
            stn = (to or stn + len(recs)) + 1
        if ok and registros:
            log(f"   {base_cmd}: {len(registros)} batida(s).")
            break

    punches = []
    for r in registros:
        ident = r.get("enrollid", r.get("userid", r.get("id")))
        t = r.get("time") or r.get("datetime") or r.get("logtime")
        if ident is None or not t:
            continue
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y/%m/%d %H:%M:%S"):
            try:
                punches.append((datetime.strptime(str(t)[:19], fmt), ident)); break
            except ValueError:
                continue
    if not punches:
        raise RuntimeError("login OK mas sem batidas (confira o comando de log)")
    nome, qtd = gerar_afd_671(punches, desc)
    log(f"✅ AFD 671 gerado: {qtd} batida(s).")
    return nome, open(nome, encoding="latin-1").read()


# ====================================================================
# GUI
# ====================================================================
class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.cfg, self.devices, self.running = {}, [], False
        root.title("🔄 Sincronizador Unificado <-> MyDhas")
        root.geometry("1120x730"); root.minsize(980, 650)
        self._ui(); self._load(); self._poll()

    def _ui(self):
        top = ttk.Frame(self.root, padding=10); top.pack(fill="x")
        ttk.Label(top, text="Sincronizador Unificado ↔ MyDhas",
                  font=("Segoe UI", 15, "bold")).pack(side="left")
        self.b_cad = ttk.Button(top, text="👤 Enviar Cadastros + Fotos", command=self._run_cad)
        self.b_cad.pack(side="right", padx=4)
        self.b_pon = ttk.Button(top, text="▶️ Executar Ponto", command=self._run_pon)
        self.b_pon.pack(side="right", padx=4)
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
        ttk.Label(tab_d, text="Selecione um ou mais dispositivos (ou nenhum = todos).",
                  foreground="#666").pack(anchor="w", pady=(6, 0))

        tab_m = ttk.Frame(nb, padding=12); nb.add(tab_m, text="🔑 MyDhas")
        self.m_user = tk.StringVar(); self.m_pass = tk.StringVar(); self.m_comp = tk.StringVar()
        for i, (lb, var, sh) in enumerate([("Usuário", self.m_user, ""),
                                           ("Senha", self.m_pass, "•"), ("Empresa", self.m_comp, "")]):
            ttk.Label(tab_m, text=lb + ":").grid(row=i, column=0, sticky="e", padx=6, pady=6)
            ttk.Entry(tab_m, textvariable=var, show=sh, width=45).grid(row=i, column=1, sticky="w")
        ttk.Button(tab_m, text="💾 Salvar MyDhas", command=self._save_mydhas).grid(
            row=3, column=1, sticky="w", pady=10)
        ttk.Label(tab_m, text="Período/opções de ponto e varredura (max_id_scan) vêm do config.",
                  foreground="#666").grid(row=4, column=0, columnspan=2, sticky="w", pady=6)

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
        self.m_comp.set(md.get("company", ""))
        for d in self.devices:
            d["_iid"] = self.tree.insert("", "end", values=(
                d.get("description", d.get("id", "?")), d.get("tipo", "controlid"),
                d.get("ip", ""), "—"))
        self._L(f"Config: {len(self.devices)} dispositivo(s).", "info")

    def _save_mydhas(self):
        self.cfg.setdefault("mydhas", {}).update(
            username=self.m_user.get(), password=self.m_pass.get(), company=self.m_comp.get())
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

    def _run_pon(self):
        self._start(self._alvos(), "ponto")

    def _start(self, lista, modo):
        if self.running or not lista:
            return
        self.running = True
        self.b_cad.config(state="disabled"); self.b_pon.config(state="disabled")
        self.status.config(text=f"Executando ({modo})...")
        threading.Thread(target=self._work, args=(lista, modo), daemon=True).start()

    def _work(self, lista, modo):
        md = MyDhasAPI(self._L)
        logged = md.login(self.cfg.get("mydhas", {}))
        gen = self.cfg.get("general", {})
        imp = self.cfg.get("import", {})

        if modo == "cadastros":
            if not logged:
                self._L("❌ Sem MyDhas, não dá pra buscar cadastros.", "erro")
                return self.root.after(0, self._done)
            usuarios = md.varrer_pessoas(gen.get("max_id_scan", 2000),
                                         gen.get("max_consecutive_fails", 30))
            for d in lista:
                desc = d.get("description", d.get("id", "?")); iid = d.get("_iid")
                self._L("=" * 52, "info"); self._L(f"👤 {desc}", "info")
                self._row(iid, "enviando...", "aviso")
                try:
                    ok, fotos = enviar_cadastros(d, usuarios, md, self._L)
                    self._row(iid, f"OK — {ok} cad / {fotos} fotos", "ok")
                except requests.exceptions.ConnectTimeout:
                    self._L("❌ Timeout — offline/fora da rede.", "erro")
                    self._row(iid, "offline / rede", "erro")
                except Exception as e:
                    self._L(f"❌ {str(e)[:140]}", "erro")
                    self._row(iid, "falha envio", "erro")
        else:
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
                ids = ids_do_afd(texto)
                self._L(f"📄 {os.path.basename(afd_path)} — {len(ids)} func.", "ok")
                if not logged:
                    self._row(iid, "AFD OK / MyDhas off", "aviso"); continue
                if md.import_afd(afd_path, ids, imp):
                    self._row(iid, f"OK — {len(ids)} func.", "ok")
                else:
                    self._row(iid, "falha import", "erro")

        self._L("🏁 Fim.", "info")
        self.root.after(0, self._done)

    def _done(self):
        self.running = False
        self.b_cad.config(state="normal"); self.b_pon.config(state="normal")
        self.status.config(text="Pronto")


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("clam")
    except Exception:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

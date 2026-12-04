#!/usr/bin/env python3
"""
Testador de Dispositivos - Interface Gráfica (mesmo estilo do CONTROL_ID_MYDHAS.exe)

Replica o que o exe faz em cada equipamento:
  1) POST {ip}/login.fcgi     {"login":user,"password":pass}  -> session
  2) POST {ip}/export_afd.fcgi?session=...   (json={})        -> baixa AFD

Melhorias (ajustes pedidos):
  - Interface gráfica com abas (Dispositivos / Log), igual ao sincronizador
  - Timeout de CONEXÃO curto (não trava a tela em equipamento offline)
  - Roda em thread -> a janela nunca congela
  - Diagnóstico claro por equipamento:
       * rede/offline (timeout)      -> relógio desligado ou fora da rede
       * 404 / "Not found"           -> túnel apontando pro destino errado
       * HTML (aviso ngrok)          -> header anti-aviso
       * OK                          -> baixa e salva o AFD
"""

import os
import json
import threading
import queue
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

# (connect timeout, read timeout) -> conexão falha rápido; leitura pode demorar
TIMEOUT = (5, 25)

HEADERS = {
    "ngrok-skip-browser-warning": "true",
    "User-Agent": "empresaTeste/1.0",
}


def parece_html(resp):
    ct = resp.headers.get("Content-Type", "").lower()
    ini = resp.content[:200].lstrip().lower()
    return "text/html" in ct or ini.startswith(b"<!doctype html") or ini.startswith(b"<html")


class TestadorApp:
    def __init__(self, root):
        self.root = root
        self.log_queue = queue.Queue()
        self.devices = []
        self.running = False

        root.title("🧪 Testador Control iD → MyDhas")
        root.geometry("1100x700")
        root.minsize(900, 600)

        self._build_widgets()
        self._carregar_config()
        self._poll_log()

    # ---------------- UI ----------------
    def _build_widgets(self):
        topo = ttk.Frame(self.root, padding=10)
        topo.pack(fill="x")

        ttk.Label(topo, text="Testador de Dispositivos",
                  font=("Segoe UI", 15, "bold")).pack(side="left")

        self.btn_testar = ttk.Button(topo, text="▶️  Testar Todos",
                                     command=self._testar_todos)
        self.btn_testar.pack(side="right", padx=4)
        self.btn_testar_sel = ttk.Button(topo, text="Testar Selecionado",
                                         command=self._testar_selecionado)
        self.btn_testar_sel.pack(side="right", padx=4)
        ttk.Button(topo, text="🔄 Recarregar config",
                   command=self._carregar_config).pack(side="right", padx=4)

        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Aba Dispositivos
        tab_dev = ttk.Frame(nb, padding=8)
        nb.add(tab_dev, text="📡 Dispositivos")

        cols = ("desc", "ip", "user", "status")
        self.tree = ttk.Treeview(tab_dev, columns=cols, show="headings", height=8)
        for c, t, w in [("desc", "Descrição", 180), ("ip", "IP / URL", 430),
                        ("user", "Usuário", 110), ("status", "Status", 320)]:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.tag_configure("ok", foreground="#1a7f37")
        self.tree.tag_configure("erro", foreground="#c0392b")
        self.tree.tag_configure("aviso", foreground="#b8860b")

        # Aba Log
        tab_log = ttk.Frame(nb, padding=8)
        nb.add(tab_log, text="📋 Log")
        self.log_text = tk.Text(tab_log, bg="#0d1117", fg="#d1d5da",
                                insertbackground="#d1d5da", font=("Consolas", 10),
                                wrap="word", relief="flat")
        self.log_text.pack(fill="both", expand=True, side="left")
        sb = ttk.Scrollbar(tab_log, command=self.log_text.yview)
        sb.pack(side="right", fill="y")
        self.log_text.config(yscrollcommand=sb.set)
        for tag, cor in [("ok", "#3fb950"), ("erro", "#f85149"),
                         ("aviso", "#d29922"), ("info", "#58a6ff")]:
            self.log_text.tag_config(tag, foreground=cor)

        self.status_lbl = ttk.Label(self.root, text="Pronto", anchor="w",
                                    relief="sunken", padding=4)
        self.status_lbl.pack(fill="x", side="bottom")

    def _log(self, msg, tag=""):
        self.log_queue.put((msg, tag))

    def _poll_log(self):
        try:
            while True:
                msg, tag = self.log_queue.get_nowait()
                ts = datetime.now().strftime("%H:%M:%S")
                self.log_text.insert("end", f"[{ts}] ", "info")
                self.log_text.insert("end", msg + "\n", tag)
                self.log_text.see("end")
        except queue.Empty:
            pass
        self.root.after(120, self._poll_log)

    def _set_status_row(self, iid, texto, tag):
        self.tree.set(iid, "status", texto)
        self.tree.item(iid, tags=(tag,))

    # ---------------- Config ----------------
    def _carregar_config(self):
        self.tree.delete(*self.tree.get_children())
        if not os.path.exists(CONFIG_PATH):
            messagebox.showerror("Erro", f"Não achei:\n{CONFIG_PATH}")
            return
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception as e:
            messagebox.showerror("Erro", f"Config inválido:\n{e}")
            return
        self.devices = cfg.get("devices", [])
        for d in self.devices:
            iid = self.tree.insert("", "end", values=(
                d.get("description", d.get("id", "?")),
                d.get("ip", ""), d.get("user", ""), "—"))
            d["_iid"] = iid
        self._log(f"Config carregado: {len(self.devices)} dispositivo(s).", "info")

    # ---------------- Testes ----------------
    def _testar_todos(self):
        self._iniciar(self.devices)

    def _testar_selecionado(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Aviso", "Selecione um dispositivo na lista.")
            return
        escolhidos = [d for d in self.devices if d.get("_iid") in sel]
        self._iniciar(escolhidos)

    def _iniciar(self, lista):
        if self.running:
            return
        if not lista:
            return
        self.running = True
        self.btn_testar.config(state="disabled")
        self.btn_testar_sel.config(state="disabled")
        self.status_lbl.config(text="Testando...")
        threading.Thread(target=self._run, args=(lista,), daemon=True).start()

    def _run(self, lista):
        for d in lista:
            self._testar_device(d)
        self.log_queue.put(("🏁 Fim dos testes.", "info"))
        self.root.after(0, self._fim)

    def _fim(self):
        self.running = False
        self.btn_testar.config(state="normal")
        self.btn_testar_sel.config(state="normal")
        self.status_lbl.config(text="Pronto")

    def _testar_device(self, device):
        desc = device.get("description", device.get("id", "?"))
        base = str(device.get("ip", "")).rstrip("/")
        tipo = str(device.get("tipo", "controlid")).lower()
        iid = device.get("_iid")

        self._log("=" * 50, "info")
        self._log(f"▶️  {desc}  [{tipo}]  ->  {base}", "info")
        if iid:
            self.root.after(0, self._set_status_row, iid, "testando...", "aviso")

        if not base:
            self._log("❌ Sem IP/URL.", "erro")
            if iid:
                self.root.after(0, self._set_status_row, iid, "sem IP/URL", "erro")
            return

        if tipo in ("aiface", "evo", "facial"):
            self._testar_aiface(device, desc, base, iid)
        else:
            self._testar_controlid(device, desc, base, iid)

    # ---------- Control iD (login.fcgi + export_afd.fcgi) ----------
    def _testar_controlid(self, device, desc, base, iid):
        user = device.get("user", "admin")
        pw = device.get("password", "admin")

        s = requests.Session()
        s.headers.update(HEADERS)
        s.verify = False

        # 1) LOGIN
        try:
            self._log("🔑 login.fcgi ...")
            r = s.post(f"{base}/login.fcgi",
                       json={"login": user, "password": pw}, timeout=TIMEOUT)
        except requests.exceptions.ConnectTimeout:
            self._log("❌ Timeout de conexão — equipamento offline ou fora desta rede.", "erro")
            self._set_row(iid, "offline / rede", "erro")
            return
        except requests.exceptions.ConnectionError as e:
            self._log(f"❌ Sem conexão: {str(e)[:120]}", "erro")
            self._set_row(iid, "sem conexão", "erro")
            return
        except Exception as e:
            self._log(f"❌ Erro no login: {str(e)[:120]}", "erro")
            self._set_row(iid, "erro login", "erro")
            return

        self._log(f"   status={r.status_code}  content-type={r.headers.get('Content-Type','?')}")

        if r.status_code == 404 or r.content[:40].strip().lower() == b"not found":
            self._log("❌ 404 / 'Not found' — o túnel aponta pro destino/porta errada "
                      "(não é o servidor do equipamento).", "erro")
            self._set_row(iid, "404 destino errado", "erro")
            return
        if parece_html(r):
            self._log("⚠️ Resposta é HTML (aviso ngrok ou página web). Trecho: "
                      f"{r.text[:120]!r}", "aviso")
            self._set_row(iid, "HTML (aviso/web)", "aviso")
            return
        try:
            dados = r.json()
        except ValueError:
            self._log(f"❌ Resposta não é JSON: {r.text[:120]!r}", "erro")
            self._set_row(iid, "resposta inválida", "erro")
            return

        session = dados.get("session")
        if not session:
            self._log(f"❌ Login sem session: {dados}", "erro")
            self._set_row(iid, "login falhou", "erro")
            return
        self._log(f"   ✅ Login OK (session={str(session)[:10]}...)", "ok")

        # 2) EXPORT AFD
        try:
            self._log("📥 export_afd.fcgi ...")
            r = s.post(f"{base}/export_afd.fcgi",
                       params={"session": session}, json={}, timeout=TIMEOUT)
        except Exception as e:
            self._log(f"❌ Erro na exportação: {str(e)[:120]}", "erro")
            self._set_row(iid, "erro export", "erro")
            return

        self._log(f"   status={r.status_code}  bytes={len(r.content)}")
        if r.status_code == 200 and r.content and not parece_html(r):
            nome = os.path.join(SAIDA, f"TESTE_AFD_{desc}.txt")
            with open(nome, "wb") as f:
                f.write(r.content)
            self._log(f"   ✅ AFD exportado: {nome} ({len(r.content)} bytes)", "ok")
            self._set_row(iid, f"OK — {len(r.content)} bytes", "ok")
        else:
            self._log(f"❌ Falha na exportação. Trecho: {r.text[:120]!r}", "erro")
            self._set_row(iid, "falha export", "erro")

    # ---------- AiFace / EVO (POST /api com comandos JSON) ----------
    def _testar_aiface(self, device, desc, base, iid):
        user = device.get("user", "admin")
        pw = device.get("password", "12345")
        api = f"{base}/api"

        s = requests.Session()
        s.headers.update(HEADERS)
        s.headers["Content-Type"] = "application/json"
        s.verify = False

        def chamar(payload):
            r = s.post(api, data=json.dumps(payload), timeout=TIMEOUT)
            if parece_html(r):
                raise ValueError("resposta HTML (aviso ngrok / destino errado)")
            return r.json()

        # 1) LOGIN
        try:
            self._log("🔑 /api cmd=login ...")
            d = chamar({"cmd": "login", "username": user,
                        "password": pw, "rememberMe": False})
        except requests.exceptions.ConnectTimeout:
            self._log("❌ Timeout de conexão — equipamento offline ou fora desta rede.", "erro")
            self._set_row(iid, "offline / rede", "erro")
            return
        except requests.exceptions.ConnectionError as e:
            self._log(f"❌ Sem conexão: {str(e)[:120]}", "erro")
            self._set_row(iid, "sem conexão", "erro")
            return
        except Exception as e:
            self._log(f"❌ Erro no login: {str(e)[:120]}", "erro")
            self._set_row(iid, "erro login", "erro")
            return

        if not d.get("result"):
            self._log(f"❌ Login recusado: {d}", "erro")
            self._set_row(iid, "login recusado", "erro")
            return
        sn = d.get("sn", "?")
        self._log(f"   ✅ Login OK (SN={sn})", "ok")

        # 2) INFO DO EQUIPAMENTO
        try:
            info = chamar({"cmd": "reg", "password": pw}).get("devinfo", {})
            self._log(f"   📟 Modelo={info.get('modelname','?')} "
                      f"firmware={info.get('firmware','?')} "
                      f"usuarios={info.get('useduser','?')} "
                      f"batidas={info.get('usedlog','?')}", "info")
        except Exception as e:
            self._log(f"   ⚠️ reg falhou: {str(e)[:100]}", "aviso")

        # 3) BATIDAS / LOG (tenta getalllog, depois getnewlog)
        total = None
        for cmd in ("getalllog", "getnewlog"):
            try:
                self._log(f"📥 /api cmd={cmd} ...")
                d = chamar({"cmd": cmd, "password": pw, "stn": 1})
                if d.get("result"):
                    total = d.get("count", len(d.get("record", [])))
                    recs = d.get("record", [])
                    self._log(f"   ✅ {cmd}: {total} batida(s). Exemplo: "
                              f"{recs[0] if recs else '—'}", "ok")
                    # salva amostra
                    nome = os.path.join(SAIDA, f"TESTE_LOG_{desc}.json")
                    with open(nome, "w", encoding="utf-8") as f:
                        json.dump(d, f, ensure_ascii=False, indent=2)
                    self._log(f"   💾 salvo: {nome}", "ok")
                    break
                else:
                    self._log(f"   ⚠️ {cmd} sem result: {d}", "aviso")
            except Exception as e:
                self._log(f"   ⚠️ {cmd} erro: {str(e)[:100]}", "aviso")

        if total is not None:
            self._set_row(iid, f"OK — {total} batidas", "ok")
        else:
            self._set_row(iid, "login OK / log falhou", "aviso")

    def _set_row(self, iid, texto, tag):
        if iid:
            self.root.after(0, self._set_status_row, iid, texto, tag)


def main():
    root = tk.Tk()
    try:
        ttk.Style().theme_use("clam")
    except Exception:
        pass
    TestadorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()

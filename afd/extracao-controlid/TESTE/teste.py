import re
import csv
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext
from datetime import datetime

# Tenta importar camelot, senão usa pdfplumber
try:
    import camelot
    CAMELOT_AVAILABLE = True
except ImportError:
    CAMELOT_AVAILABLE = False
    import pdfplumber

# ============================================================
# 1. EXTRAIR DO PDF (usando camelot ou pdfplumber)
# ============================================================
def extrair_codigo_cpf_de_pdf(caminho_pdf, log_func=None):
    mapa = {}

    if CAMELOT_AVAILABLE:
        try:
            if log_func:
                log_func("Tentando extrair com camelot...")
            tables = camelot.read_pdf(caminho_pdf, pages='all', flavor='lattice')
            for table in tables:
                df = table.df
                # Procurar por colunas que contenham "Código", "Nome", "Matrícula"
                # Vamos assumir que a primeira linha é cabeçalho
                header = df.iloc[0].tolist() if not df.empty else []
                col_codigo = None
                col_nome = None
                col_matricula = None
                for i, col in enumerate(header):
                    col_lower = col.lower()
                    if 'código' in col_lower or 'codigo' in col_lower:
                        col_codigo = i
                    elif 'nome' in col_lower:
                        col_nome = i
                    elif 'matrícula' in col_lower or 'matricula' in col_lower:
                        col_matricula = i
                if col_codigo is not None and col_matricula is not None:
                    # Pular cabeçalho
                    for _, row in df.iloc[1:].iterrows():
                        codigo_str = str(row[col_codigo]).strip()
                        matricula_str = str(row[col_matricula]).strip()
                        if codigo_str.isdigit() and len(matricula_str) == 11 and matricula_str.isdigit():
                            try:
                                codigo = int(codigo_str)
                                mapa[codigo] = matricula_str
                            except ValueError:
                                continue
                else:
                    # Se não encontrou cabeçalho, tenta identificar pela posição
                    # Muitas vezes a tabela tem: Código, Nome, Matrícula
                    # Vamos assumir que a coluna 0 é código, coluna 1 nome, coluna 2 matrícula
                    for _, row in df.iterrows():
                        if len(row) >= 3:
                            codigo_str = str(row[0]).strip()
                            matricula_str = str(row[2]).strip()
                            if codigo_str.isdigit() and len(matricula_str) == 11 and matricula_str.isdigit():
                                try:
                                    codigo = int(codigo_str)
                                    mapa[codigo] = matricula_str
                                except ValueError:
                                    continue
            if log_func:
                log_func(f"camelot extraiu {len(mapa)} mapeamentos.")
            if mapa:
                return mapa
        except Exception as e:
            if log_func:
                log_func(f"camelot falhou: {e}")

    # Fallback: usar pdfplumber
    if log_func:
        log_func("Usando pdfplumber como fallback...")
    import pdfplumber
    texto_completo = ""
    with pdfplumber.open(caminho_pdf) as pdf:
        for page in pdf.pages:
            texto = page.extract_text()
            if texto:
                texto_completo += texto + "\n"

    # Padrão para lista de usuários: código + nome + CPF (11 dígitos)
    padrao_lista = re.compile(r'(\d{1,6})([A-Z\s]+?)(\d{11})', re.DOTALL)
    for m in padrao_lista.finditer(texto_completo):
        codigo_str = m.group(1).strip()
        cpf = m.group(3).strip()
        if codigo_str.isdigit() and len(cpf) == 11 and cpf.isdigit():
            try:
                codigo = int(codigo_str)
                mapa[codigo] = cpf
            except ValueError:
                continue

    if log_func:
        log_func(f"pdfplumber extraiu {len(mapa)} mapeamentos.")

    return mapa

# ============================================================
# O restante do código é igual ao anterior...
# ============================================================
def ler_cpf_pis(csv_file):
    cpf_para_pis = {}
    with open(csv_file, mode='r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        for row in reader:
            cpf = (row.get('cpf') or '').strip()
            pis = (row.get('pis') or '').strip()
            if cpf and pis:
                cpf_para_pis[cpf] = pis.zfill(11)
    return cpf_para_pis

def processar_671(linhas, mapa_codigo_cpf):
    cabecalho = None
    rodape = None
    novas_linhas = []
    total = 0
    substituidos = 0
    codigos_sem_cpf = set()

    for linha in linhas:
        linha = linha.rstrip('\r\n')
        if not linha:
            continue

        if linha.startswith("0000000001"):
            cabecalho = linha
            novas_linhas.append(linha)
            continue

        if linha.startswith("999999999"):
            rodape = linha
            novas_linhas.append(linha)
            continue

        if re.match(r'^\d{9}3', linha) and "-0300" in linha:
            pos = linha.find("-0300") + 5
            total += 1
            if pos > 0 and len(linha) >= pos + 16:
                campo = linha[pos:pos + 16]
                codigo_str = campo[:12]
                rash = campo[12:]
                try:
                    codigo = int(codigo_str)
                except ValueError:
                    codigo = None

                cpf = mapa_codigo_cpf.get(codigo) if codigo is not None else None
                if cpf:
                    cpf_12 = cpf.zfill(12)
                    novo_campo = cpf_12 + rash
                    nova_linha = linha[:pos] + novo_campo + linha[pos + 16:]
                    novas_linhas.append(nova_linha)
                    substituidos += 1
                    continue
                else:
                    codigos_sem_cpf.add(codigo)
            novas_linhas.append(linha)
        else:
            novas_linhas.append(linha)

    return cabecalho, novas_linhas, rodape, total, substituidos, codigos_sem_cpf

def gerar_1510(linhas_671, cpf_para_pis, cnpj="04409419584545",
                razao="Control iD iDFace"):
    registros = []
    cpfs_sem_pis = set()
    padrao_data = re.compile(r'(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):\d{2}')

    for linha in linhas_671:
        if linha.startswith("0000000001") or linha.startswith("999999999"):
            continue
        if "-0300" not in linha:
            continue

        m = padrao_data.search(linha)
        if not m:
            continue
        ano, mes, dia, hora, minuto = m.groups()
        data_ddmmaa = dia + mes + ano
        hora_hhmm = hora + minuto

        pos = linha.find("-0300") + 5
        if pos <= 0 or len(linha) < pos + 12:
            continue
        cpf_campo = linha[pos:pos + 12]
        cpf = cpf_campo.lstrip('0')
        if len(cpf) == 11 and cpf.isdigit():
            pis = cpf_para_pis.get(cpf)
            if pis:
                registros.append((data_ddmmaa, hora_hhmm, pis))
            else:
                cpfs_sem_pis.add(cpf)

    registros.sort(key=lambda x: x[0] + x[1])

    if not registros:
        return [], cpfs_sem_pis

    data_geracao = datetime.now().strftime("%d%m%Y")
    hora_geracao = datetime.now().strftime("%H%M")

    datas = [r[0] for r in registros]
    data_ini = min(datas)
    data_fim = max(datas)

    linhas_1510 = []

    cabecalho = (
        "000000000" + "1" + "1" +
        cnpj.zfill(14) + " " * 12 +
        razao.ljust(150)[:150] + " " * 17 +
        data_ini + data_fim + data_geracao + hora_geracao
    )
    cabecalho = cabecalho.ljust(232)
    linhas_1510.append(cabecalho)

    for i, (data, hora, pis) in enumerate(registros, 1):
        nsr = str(i).zfill(9)
        reg = nsr + "3" + data + hora + pis
        linhas_1510.append(reg)

    total_registros = len(registros)
    total_linhas = 1 + total_registros + 1
    rodape = str(total_linhas).zfill(9) + "9" + str(total_registros).zfill(9)
    rodape = rodape.ljust(34)
    linhas_1510.append(rodape)

    return linhas_1510, cpfs_sem_pis

# ============================================================
# Interface (igual à anterior)
# ============================================================
class App:
    def __init__(self, root):
        self.root = root
        root.title("Conversor AFD 671 (PDF direto)")
        root.geometry("800x650")

        self.pdf_path = tk.StringVar()
        self.afd_path = tk.StringVar()
        self.csv_path = tk.StringVar()
        self.saida_671_path = tk.StringVar()
        self.saida_1510_path = tk.StringVar()

        main_frame = tk.Frame(root, padx=10, pady=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(main_frame, text="1. PDF do relatório (Control iD):").grid(row=1, column=0, sticky='w', pady=2)
        tk.Entry(main_frame, textvariable=self.pdf_path, width=55).grid(row=1, column=1, sticky='w', padx=5)
        tk.Button(main_frame, text="Selecionar", command=self.selecionar_pdf).grid(row=1, column=2)

        tk.Label(main_frame, text="2. AFD 671 original (com códigos):").grid(row=2, column=0, sticky='w', pady=2)
        tk.Entry(main_frame, textvariable=self.afd_path, width=55).grid(row=2, column=1, sticky='w', padx=5)
        tk.Button(main_frame, text="Selecionar", command=self.selecionar_afd).grid(row=2, column=2)

        tk.Label(main_frame, text="3. CSV (CPF x PIS):").grid(row=3, column=0, sticky='w', pady=2)
        tk.Entry(main_frame, textvariable=self.csv_path, width=55).grid(row=3, column=1, sticky='w', padx=5)
        tk.Button(main_frame, text="Selecionar", command=self.selecionar_csv).grid(row=3, column=2)

        tk.Label(main_frame, text="4. Salvar AFD 671 modificado:").grid(row=4, column=0, sticky='w', pady=2)
        tk.Entry(main_frame, textvariable=self.saida_671_path, width=55).grid(row=4, column=1, sticky='w', padx=5)
        tk.Button(main_frame, text="Selecionar", command=self.selecionar_saida_671).grid(row=4, column=2)

        tk.Label(main_frame, text="5. Salvar AFD 1510:").grid(row=5, column=0, sticky='w', pady=2)
        tk.Entry(main_frame, textvariable=self.saida_1510_path, width=55).grid(row=5, column=1, sticky='w', padx=5)
        tk.Button(main_frame, text="Selecionar", command=self.selecionar_saida_1510).grid(row=5, column=2)

        tk.Button(main_frame, text="Processar", command=self.processar,
                  bg="lightblue", font=("Arial", 10, "bold")).grid(row=6, column=1, pady=15)

        self.log_area = scrolledtext.ScrolledText(main_frame, height=20, width=90)
        self.log_area.grid(row=7, column=0, columnspan=3, pady=5)

        self.log("Aguardando seleção de arquivos...")

    def log(self, msg):
        self.log_area.insert(tk.END, msg + "\n")
        self.log_area.see(tk.END)
        self.root.update()

    def selecionar_pdf(self):
        f = filedialog.askopenfilename(filetypes=[("Arquivos PDF", "*.pdf"), ("Todos", "*.*")])
        if f:
            self.pdf_path.set(f)

    def selecionar_afd(self):
        f = filedialog.askopenfilename(filetypes=[("Arquivos de texto", "*.txt")])
        if f:
            self.afd_path.set(f)

    def selecionar_csv(self):
        f = filedialog.askopenfilename(filetypes=[("Arquivos CSV", "*.csv")])
        if f:
            self.csv_path.set(f)

    def selecionar_saida_671(self):
        f = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Arquivos de texto", "*.txt")])
        if f:
            self.saida_671_path.set(f)

    def selecionar_saida_1510(self):
        f = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Arquivos de texto", "*.txt")])
        if f:
            self.saida_1510_path.set(f)

    def processar(self):
        if not all([self.pdf_path.get(), self.afd_path.get(), self.csv_path.get(),
                    self.saida_671_path.get(), self.saida_1510_path.get()]):
            messagebox.showerror("Erro", "Todos os campos devem ser preenchidos.")
            return

        try:
            self.log("Iniciando processamento...")

            # 1. Extrair do PDF
            self.log("Extraindo dados do PDF...")
            mapa_codigo_cpf = extrair_codigo_cpf_de_pdf(self.pdf_path.get(), self.log)

            if len(mapa_codigo_cpf) == 0:
                self.log("ERRO: Não foi possível extrair nenhum par código/CPF. Verifique o PDF.")
                messagebox.showerror("Erro", "Nenhum mapeamento encontrado.")
                return

            # 2. Ler CSV
            self.log("Lendo CSV...")
            cpf_para_pis = ler_cpf_pis(self.csv_path.get())
            self.log(f"Carregados {len(cpf_para_pis)} CPF -> PIS.")

            # 3. Processar AFD
            self.log("Lendo AFD 671...")
            with open(self.afd_path.get(), 'r', encoding='utf-8') as f:
                linhas_afd = f.readlines()
            cabecalho, novas_linhas, rodape, total, substituidos, codigos_sem_cpf = processar_671(
                linhas_afd, mapa_codigo_cpf
            )
            self.log(f"Processados {total} registros. Substituídos {substituidos}.")
            if codigos_sem_cpf:
                self.log(f"ATENÇÃO: {len(codigos_sem_cpf)} códigos sem CPF (linhas mantidas originais).")

            # 4. Salvar 671
            self.log("Salvando AFD 671...")
            with open(self.saida_671_path.get(), 'w', encoding='utf-8', newline='\r\n') as f:
                for linha in novas_linhas:
                    f.write(linha + "\n")
            self.log(f"Arquivo 671 salvo em: {self.saida_671_path.get()}")

            # 5. Gerar 1510
            self.log("Gerando AFD 1510...")
            linhas_1510, cpfs_sem_pis = gerar_1510(novas_linhas, cpf_para_pis)
            if not linhas_1510:
                messagebox.showwarning("Aviso", "Nenhum registro válido para 1510.")
                return
            with open(self.saida_1510_path.get(), 'w', encoding='utf-8', newline='\r\n') as f:
                for linha in linhas_1510:
                    f.write(linha + "\n")
            self.log(f"Arquivo 1510 salvo em: {self.saida_1510_path.get()} ({len(linhas_1510)-2} registros)")

            self.log("Processamento concluído!")
            messagebox.showinfo("Concluído", "Arquivos gerados com sucesso!")

        except Exception as e:
            self.log(f"ERRO: {e}")
            import traceback
            self.log(traceback.format_exc())
            messagebox.showerror("Erro", str(e))

if __name__ == "__main__":
    root = tk.Tk()
    app = App(root)
    root.mainloop()
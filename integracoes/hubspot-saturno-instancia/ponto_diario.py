import pyodbc
import pandas as pd
from openpyxl.styles import PatternFill, Font, Alignment
from openpyxl.utils import get_column_letter

credenciais = {
    'server': '127.0.0.1,1111',
    'database': 'MEU_BANCO',
    'username': 'empresa',
    'password': 'SUA_SENHA_AQUI'
}

print("Conectando ao banco de dados...")

dataini = input("Digite a data inicial (DDMMYYYY): ")
datafim = input("Digite a data final (DDMMYYYY): ")

converted_dataini = f"{dataini[4:8]}-{dataini[2:4]}-{dataini[0:2]}"
converted_datafim = f"{datafim[4:8]}-{datafim[2:4]}-{datafim[0:2]}"

try:
    conn = pyodbc.connect(
        'DRIVER={ODBC Driver 17 for SQL Server};'
        f'SERVER={credenciais["server"]};'
        f'DATABASE={credenciais["database"]};'
        f'UID={credenciais["username"]};'
        f'PWD={credenciais["password"]};'
    )

    print("Conectado com sucesso.")
    print("Executando procedure...")

    cursor = conn.cursor()
    cursor.execute(
        "EXEC REL_PONTO_DIARIO NULL, ?, ?",
        (converted_dataini, converted_datafim)
    )

    # Procura o primeiro resultset com colunas
    while cursor.description is None:
        if not cursor.nextset():
            raise Exception(
                "A procedure foi executada mas não retornou nenhum SELECT."
            )

    colunas = [col[0] for col in cursor.description]
    dados = cursor.fetchall()

    print(f"Linhas retornadas: {len(dados)}")

    df = pd.DataFrame.from_records(dados, columns=colunas)

    arquivo = f"Ponto_Diario_{dataini}_{datafim}.xlsx"

    with pd.ExcelWriter(arquivo, engine='openpyxl') as writer:
        df.to_excel(writer, sheet_name='Dados', index=False)
        workbook = writer.book
        worksheet = writer.sheets['Dados']

        # --- Estilos ---
        header_fill = PatternFill(start_color='4F4F4F', end_color='4F4F4F', fill_type='solid')
        header_font = Font(color='FFFFFF', bold=True)
        header_alignment = Alignment(horizontal='center', vertical='center')
        row_fill = PatternFill(start_color='D3D3D3', end_color='D3D3D3', fill_type='solid')

        # Cabeçalho
        for col_idx, col_name in enumerate(df.columns, start=1):
            cell = worksheet.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = header_alignment

        # Linhas alternadas
        for row_idx in range(2, len(df) + 2):
            if (row_idx - 2) % 2 == 0:
                for col_idx in range(1, len(df.columns) + 1):
                    cell = worksheet.cell(row=row_idx, column=col_idx)
                    cell.fill = row_fill

        # --- Ajuste de largura (versão segura com loop manual) ---
        for col_idx, col_name in enumerate(df.columns, start=1):
            # Inicializa com o comprimento do cabeçalho
            max_len = len(col_name)
            # Percorre todos os valores da coluna
            for valor in df[col_name]:
                try:
                    comprimento = len(str(valor))
                    if comprimento > max_len:
                        max_len = comprimento
                except:
                    pass  # ignora valores problemáticos
            # Aplica a largura com uma margem de 2 caracteres
            worksheet.column_dimensions[get_column_letter(col_idx)].width = max_len + 2

    print(f"Arquivo salvo com sucesso: {arquivo}")

    cursor.close()
    conn.close()

except Exception as e:
    print("Erro:")
    print(e)
    # Descomente a linha abaixo para ver o traceback completo
    # import traceback; traceback.print_exc()
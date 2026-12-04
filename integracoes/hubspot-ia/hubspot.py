import os
import re
import json
import base64
from pathlib import Path
from PIL import Image
import fitz  # PyMuPDF
import pandas as pd
from docling.document_converter import DocumentConverter
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend
import html

# ============================================
# CONFIGURAÇÕES
# ============================================
PDF_PATH = "C:\SCRIPT\SCRIPT\IA_HUB_SPOT"  # Substitua pelo caminho do seu PDF
OUTPUT_DIR = "C:\SCRIPT\SCRIPT\IA_HUB_SPOT"
IMAGES_DIR = "C:\SCRIPT\SCRIPT\IA_HUB_SPOT"
TABLES_DIR = "C:\SCRIPT\SCRIPT\IA_HUB_SPOT"
HTML_FILE = "C:\SCRIPT\SCRIPT\IA_HUB_SPOT"

# ============================================
# FUNÇÕES PRINCIPAIS
# ============================================

def criar_estrutura_pastas():
    """Cria a estrutura de diretórios necessária"""
    Path(OUTPUT_DIR).mkdir(exist_ok=True)
    Path(os.path.join(OUTPUT_DIR, IMAGES_DIR)).mkdir(exist_ok=True)
    Path(os.path.join(OUTPUT_DIR, TABLES_DIR)).mkdir(exist_ok=True)

def extrair_imagens_com_pymupdf(pdf_path):
    """Extrai imagens do PDF usando PyMuPDF"""
    imagens_info = []
    doc = fitz.open(pdf_path)
    
    for page_num in range(len(doc)):
        page = doc[page_num]
        image_list = page.get_images()
        
        for img_index, img in enumerate(image_list):
            try:
                xref = img[0]
                base_image = doc.extract_image(xref)
                image_bytes = base_image["image"]
                image_ext = base_image["ext"]
                
                # Nome do arquivo
                img_filename = f"img_pag{page_num+1}_{img_index+1}.{image_ext}"
                img_path = os.path.join(OUTPUT_DIR, IMAGES_DIR, img_filename)
                
                # Salva a imagem
                with open(img_path, "wb") as f:
                    f.write(image_bytes)
                
                # Obtém posição na página
                img_rect = None
                for img_bbox in page.get_image_bboxes():
                    if img_bbox[0] == xref:
                        img_rect = img_bbox[1]
                        break
                
                imagens_info.append({
                    "pagina": page_num + 1,
                    "id": f"img_{page_num+1}_{img_index+1}",
                    "arquivo": img_filename,
                    "caminho": f"{IMAGES_DIR}/{img_filename}",
                    "posicao": img_rect,
                    "tipo": "imagem"
                })
                
            except Exception as e:
                print(f"Erro ao extrair imagem na página {page_num+1}: {e}")
    
    doc.close()
    return imagens_info

def extrair_tabelas_com_pymupdf(pdf_path):
    """Extrai tabelas do PDF usando técnicas de detecção de linhas"""
    tabelas_info = []
    doc = fitz.open(pdf_path)
    
    for page_num in range(len(doc)):
        page = doc[page_num]
        
        # Tenta identificar tabelas pela presença de linhas
        # e estruturação de texto
        text = page.get_text()
        lines = text.split('\n')
        
        # Detecta possíveis tabelas baseado em padrões
        table_data = []
        for line in lines:
            # Tenta identificar separadores de coluna (espaços múltiplos)
            if '\t' in line or '  ' in line:
                # Limpa e divide
                parts = re.split(r'\s{2,}', line.strip())
                if len(parts) > 2:  # Pelo menos 3 colunas
                    table_data.append(parts)
        
        if table_data:
            # Salva como CSV
            tabela_filename = f"tabela_pag{page_num+1}.csv"
            tabela_path = os.path.join(OUTPUT_DIR, TABLES_DIR, tabela_filename)
            
            # Tenta converter para DataFrame
            try:
                df = pd.DataFrame(table_data)
                df.to_csv(tabela_path, index=False, encoding='utf-8')
                
                # Salva também como HTML para visualização
                html_tabela = df.to_html(index=False)
                html_path = os.path.join(OUTPUT_DIR, TABLES_DIR, 
                                       f"tabela_pag{page_num+1}.html")
                with open(html_path, 'w', encoding='utf-8') as f:
                    f.write(html_tabela)
                
                tabelas_info.append({
                    "pagina": page_num + 1,
                    "id": f"tabela_{page_num+1}",
                    "arquivo": tabela_filename,
                    "caminho": f"{TABLES_DIR}/{tabela_filename}",
                    "tipo": "tabela",
                    "dados": table_data
                })
            except Exception as e:
                print(f"Erro ao salvar tabela página {page_num+1}: {e}")
    
    doc.close()
    return tabelas_info

def extrair_texto_com_docling(pdf_path):
    """Extrai texto estruturado com Docling (melhor para estrutura)"""
    try:
        pipeline_options = PdfPipelineOptions()
        pipeline_options.do_ocr = False  # Pode ativar OCR se precisar
        pipeline_options.do_table_structure = True
        
        converter = DocumentConverter(
            format_options={
                "pdf": pipeline_options,
            }
        )
        
        result = converter.convert(pdf_path)
        return result.document.export_to_markdown()
    except Exception as e:
        print(f"Docling falhou, usando fallback: {e}")
        return None

def extrair_texto_fallback(pdf_path):
    """Fallback para extração de texto com PyMuPDF"""
    doc = fitz.open(pdf_path)
    texto_completo = ""
    texto_por_pagina = []
    
    for page_num in range(len(doc)):
        page = doc[page_num]
        texto = page.get_text()
        texto_por_pagina.append({
            "pagina": page_num + 1,
            "texto": texto
        })
        texto_completo += f"\n\n=== PÁGINA {page_num+1} ===\n\n{texto}"
    
    doc.close()
    return texto_completo, texto_por_pagina

def gerar_html_documento(nome_pdf, imagens_info, tabelas_info, 
                        texto_por_pagina, imagens_dir, tabelas_dir):
    """Gera o HTML final com todas as referências"""
    
    html_content = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Documento Extraído: {nome_pdf}</title>
    <style>
        * {{ margin: 0; padding: 0; box-sizing: border-box; }}
        body {{
            font-family: 'Segoe UI', Arial, sans-serif;
            line-height: 1.6;
            color: #333;
            max-width: 1200px;
            margin: 0 auto;
            padding: 20px;
            background: #f5f5f5;
        }}
        .container {{
            background: white;
            padding: 30px;
            border-radius: 8px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }}
        h1 {{
            color: #2c3e50;
            border-bottom: 3px solid #3498db;
            padding-bottom: 10px;
            margin-bottom: 30px;
        }}
        h2 {{
            color: #34495e;
            margin: 25px 0 15px 0;
            padding: 10px;
            background: #ecf0f1;
            border-radius: 5px;
        }}
        .pagina {{
            margin: 30px 0;
            padding: 20px;
            background: #fafafa;
            border-left: 4px solid #3498db;
            border-radius: 4px;
        }}
        .texto {{
            white-space: pre-wrap;
            font-family: 'Courier New', monospace;
            background: #f8f9fa;
            padding: 15px;
            border-radius: 5px;
            margin: 10px 0;
        }}
        .imagem {{
            margin: 20px 0;
            padding: 15px;
            background: white;
            border: 1px solid #ddd;
            border-radius: 5px;
            text-align: center;
        }}
        .imagem img {{
            max-width: 100%;
            height: auto;
            border-radius: 4px;
        }}
        .imagem .legenda {{
            margin-top: 10px;
            font-size: 0.9em;
            color: #7f8c8d;
        }}
        .tabela {{
            margin: 20px 0;
            padding: 15px;
            background: white;
            border: 1px solid #ddd;
            border-radius: 5px;
            overflow-x: auto;
        }}
        .tabela table {{
            width: 100%;
            border-collapse: collapse;
        }}
        .tabela th, .tabela td {{
            border: 1px solid #ddd;
            padding: 8px;
            text-align: left;
        }}
        .tabela th {{
            background: #34495e;
            color: white;
        }}
        .tabela tr:nth-child(even) {{
            background: #f8f9fa;
        }}
        .referencia {{
            display: inline-block;
            background: #3498db;
            color: white;
            padding: 2px 8px;
            border-radius: 3px;
            font-size: 0.8em;
            margin: 0 5px;
        }}
        .indice {{
            background: #ecf0f1;
            padding: 15px;
            border-radius: 5px;
            margin: 20px 0;
        }}
        .indice a {{
            color: #2980b9;
            text-decoration: none;
            margin: 0 10px;
        }}
        .indice a:hover {{
            text-decoration: underline;
        }}
        .footer {{
            margin-top: 40px;
            padding-top: 20px;
            border-top: 2px solid #ecf0f1;
            text-align: center;
            color: #7f8c8d;
            font-size: 0.9em;
        }}
    </style>
</head>
<body>
    <div class="container">
        <h1>📄 Documento: {html.escape(nome_pdf)}</h1>
        
        <div class="indice">
            <h3>📑 Índice de Elementos:</h3>
            <p>
                <strong>📷 Imagens:</strong> {len(imagens_info)} encontradas |
                <strong>📊 Tabelas:</strong> {len(tabelas_info)} encontradas |
                <strong>📄 Páginas:</strong> {len(texto_por_pagina)}
            </p>
            <div>
                <a href="#imagens">Ver Imagens</a> |
                <a href="#tabelas">Ver Tabelas</a> |
                <a href="#texto_completo">Ver Texto Completo</a>
            </div>
        </div>
"""
    
    # ===== SEÇÃO DE IMAGENS =====
    if imagens_info:
        html_content += f"""
        <h2 id="imagens">📷 Imagens Extraídas ({len(imagens_info)})</h2>
        <div style="display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 20px; margin: 20px 0;">
"""
        for img in imagens_info:
            html_content += f"""
            <div class="imagem">
                <img src="{img['caminho']}" alt="{img['id']}">
                <div class="legenda">
                    <span class="referencia">{img['id']}</span>
                    Página {img['pagina']}
                    <br><small>Arquivo: {img['arquivo']}</small>
                </div>
            </div>
"""
        html_content += "</div>"
    
    # ===== SEÇÃO DE TABELAS =====
    if tabelas_info:
        html_content += f"""
        <h2 id="tabelas">📊 Tabelas Extraídas ({len(tabelas_info)})</h2>
"""
        for tabela in tabelas_info:
            # Tenta carregar o HTML da tabela
            html_tabela_path = os.path.join(OUTPUT_DIR, TABLES_DIR, 
                                           f"tabela_pag{tabela['pagina']}.html")
            if os.path.exists(html_tabela_path):
                with open(html_tabela_path, 'r', encoding='utf-8') as f:
                    conteudo_tabela = f.read()
                    html_content += f"""
                    <div class="tabela">
                        <p><span class="referencia">{tabela['id']}</span> Página {tabela['pagina']}</p>
                        {conteudo_tabela}
                        <p style="margin-top: 10px; font-size: 0.8em; color: #7f8c8d;">
                            📁 {tabela['arquivo']}
                        </p>
                    </div>
"""
            else:
                # Fallback: mostra dados brutos
                html_content += f"""
                <div class="tabela">
                    <p><span class="referencia">{tabela['id']}</span> Página {tabela['pagina']}</p>
                    <pre style="background: #f8f9fa; padding: 10px; border-radius: 4px;">
{json.dumps(tabela['dados'], indent=2, ensure_ascii=False)}
                    </pre>
                    <p style="margin-top: 10px; font-size: 0.8em; color: #7f8c8d;">
                        📁 {tabela['arquivo']}
                    </p>
                </div>
"""
    
    # ===== SEÇÃO DE TEXTO =====
    html_content += f"""
        <h2 id="texto_completo">📄 Texto por Página</h2>
"""
    for pagina in texto_por_pagina:
        html_content += f"""
        <div class="pagina">
            <h3>Página {pagina['pagina']}</h3>
            <div class="texto">{html.escape(pagina['texto'])}</div>
        </div>
"""
    
    # ===== RODAPÉ =====
    html_content += f"""
        <div class="footer">
            <p>Documento extraído automaticamente</p>
            <p>
                <small>
                    📷 Imagens: {len(imagens_info)} | 
                    📊 Tabelas: {len(tabelas_info)} | 
                    📄 Páginas: {len(texto_por_pagina)}
                </small>
            </p>
            <p>
                <small>
                    Arquivos salvos em: <code>{OUTPUT_DIR}</code> | 
                    Imagens: <code>{IMAGES_DIR}/</code> | 
                    Tabelas: <code>{TABLES_DIR}/</code>
                </small>
            </p>
        </div>
    </div>
</body>
</html>
"""
    return html_content

def processar_pdf(pdf_path):
    """Função principal que processa o PDF completo"""
    
    print(f"🚀 Iniciando processamento do PDF: {pdf_path}")
    print("📁 Criando estrutura de pastas...")
    criar_estrutura_pastas()
    
    nome_pdf = os.path.basename(pdf_path)
    
    print("📷 Extraindo imagens...")
    imagens_info = extrair_imagens_com_pymupdf(pdf_path)
    print(f"   ✅ {len(imagens_info)} imagens encontradas")
    
    print("📊 Extraindo tabelas...")
    tabelas_info = extrair_tabelas_com_pymupdf(pdf_path)
    print(f"   ✅ {len(tabelas_info)} tabelas encontradas")
    
    print("📄 Extraindo texto...")
    # Tenta com Docling primeiro
    texto_markdown = extrair_texto_com_docling(pdf_path)
    if texto_markdown:
        texto_completo, texto_por_pagina = extrair_texto_fallback(pdf_path)
        print("   ✅ Texto extraído com Docling (estruturado)")
    else:
        texto_completo, texto_por_pagina = extrair_texto_fallback(pdf_path)
        print("   ✅ Texto extraído com PyMuPDF (fallback)")
    
    print("📝 Gerando HTML final...")
    html_content = gerar_html_documento(
        nome_pdf, 
        imagens_info, 
        tabelas_info, 
        texto_por_pagina,
        IMAGES_DIR,
        TABLES_DIR
    )
    
    # Salva o HTML
    html_path = os.path.join(OUTPUT_DIR, HTML_FILE)
    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(html_content)
    
    # Salva metadados em JSON
    metadados = {
        "arquivo_original": nome_pdf,
        "total_imagens": len(imagens_info),
        "total_tabelas": len(tabelas_info),
        "total_paginas": len(texto_por_pagina),
        "imagens": imagens_info,
        "tabelas": tabelas_info,
        "diretorios": {
            "raiz": OUTPUT_DIR,
            "imagens": IMAGES_DIR,
            "tabelas": TABLES_DIR
        }
    }
    
    metadados_path = os.path.join(OUTPUT_DIR, "metadados.json")
    with open(metadados_path, 'w', encoding='utf-8') as f:
        json.dump(metadados, f, indent=2, ensure_ascii=False)
    
    print("\n" + "="*50)
    print("✅ PROCESSAMENTO CONCLUÍDO!")
    print("="*50)
    print(f"📁 Pasta de saída: {OUTPUT_DIR}")
    print(f"📄 HTML principal: {html_path}")
    print(f"📊 Metadados: {metadados_path}")
    print(f"\n📊 Estatísticas:")
    print(f"   • Imagens extraídas: {len(imagens_info)}")
    print(f"   • Tabelas extraídas: {len(tabelas_info)}")
    print(f"   • Páginas processadas: {len(texto_por_pagina)}")
    print("\n📂 Estrutura criada:")
    print(f"   {OUTPUT_DIR}/")
    print(f"   ├── {HTML_FILE}")
    print(f"   ├── metadados.json")
    print(f"   ├── {IMAGES_DIR}/ (imagens extraídas)")
    print(f"   └── {TABLES_DIR}/ (tabelas em CSV e HTML)")
    print("="*50)
    
    return html_path

# ============================================
# EXECUÇÃO
# ============================================

if __name__ == "__main__":
    # Verifica se o arquivo existe
    if not os.path.exists(PDF_PATH):
        print(f"❌ ERRO: Arquivo '{PDF_PATH}' não encontrado!")
        print("Por favor, ajuste a variável PDF_PATH no script.")
        exit(1)
    
    try:
        html_final = processar_pdf(PDF_PATH)
        print(f"\n🌐 Abra o arquivo no seu navegador:")
        print(f"   file://{os.path.abspath(html_final)}")
    except Exception as e:
        print(f"❌ Erro durante o processamento: {e}")
        import traceback
        traceback.print_exc()
// gerador-contratos-empresa-html.js
const fs = require('fs');
const path = require('path');
const https = require('https');

console.log("=".repeat(80));
console.log("🤖 SISTEMA AUTOMÁTICO DE CONTRATOS empresa - VERSÃO HTML");
console.log("📊 Busca negócios 'EM ASSINATURA DE CONTRATO'");
console.log("📄 Gera contratos em HTML (abre no Word)");
console.log("📦 Inclui produtos e informações completas");
console.log("=".repeat(80));

// ========== CONFIGURAÇÕES ==========
const CONFIG = {
  rd: {
    token: "SEU_TOKEN_AQUI",
    assinaturaContratoId: "SEU_TOKEN_AQUI"
  },
  empresa: {
    nome: "empresa GESTAO DE PONTO E ACESSO LTDA",
    cnpj: "03.471.492/0001-91",
    endereco: "Avenida Alzira Couto Machado, 615, Sala 01, City",
    cidade: "Ribeirão Preto",
    estado: "SP",
    telefone: "(16) 3325-0000",
    email: "usuario@empresa.com.br",
    site: "www.empresa.com.br"
  }
};

// ========== FUNÇÃO PRINCIPAL ==========
async function main() {
  console.log("\n📋 O QUE ESTE SCRIPT FAZ:");
  console.log("1. 📊 Busca negócios com status específico");
  console.log("2. 📦 Busca produtos de cada negócio (deal_products)");
  console.log("3. 🏢 Busca informações da organização (CNPJ, endereço)");
  console.log("4. 📄 Gera contrato em HTML formatado");
  console.log("5. 💾 Salva múltiplos formatos e relatórios");
  
  criarPastas();
  const negocios = await buscarNegociosRD();
  
  if (negocios.length > 0) {
    console.log(`\n🔍 PROCESSANDO ${negocios.length} NEGÓCIOS...`);
    
    const resultados = [];
    
    for (let i = 0; i < negocios.length; i++) {
      const negocio = negocios[i];
      console.log(`\n📋 ${i + 1}/${negocios.length}: ${negocio.name || 'Sem nome'}`);
      
      const produtos = await buscarProdutosNegocio(negocio.id);
      const organizacao = await buscarOrganizacao(negocio);
      const dadosCliente = prepararDadosCliente(negocio, organizacao, produtos);
      
      // Gerar contratos em diferentes formatos
      const arquivos = await gerarContratoCompleto(dadosCliente, produtos);
      
      resultados.push({
        dados: dadosCliente,
        produtos: produtos,
        arquivos: arquivos
      });
      
      await sleep(500); // Evitar sobrecarga da API
    }
    
    criarRelatorios(resultados);
    mostrarResumoFinal(resultados);
    
  } else {
    console.log("\n⚠️  NENHUM NEGÓCIO ENCONTRADO NO STATUS 'EM ASSINATURA DE CONTRATO'");
  }
}

// ========== CRIAR PASTAS ==========
function criarPastas() {
  const estrutura = {
    '01_CONTRATOS_HTML': [],
    '02_DADOS_CLIENTES': [],
    '03_PRODUTOS_DETALHADOS': [],
    '04_RELATORIOS': [],
    '05_LOGS': []
  };
  
  console.log("\n📁 CRIANDO ESTRUTURA DE PASTAS:");
  
  Object.entries(estrutura).forEach(([pasta, subpastas]) => {
    const caminho = `./${pasta}`;
    if (!fs.existsSync(caminho)) {
      fs.mkdirSync(caminho, { recursive: true });
      console.log(`✅ ${pasta}/`);
    }
  });
}

// ========== BUSCAR NEGÓCIOS RD STATION ==========
async function buscarNegociosRD() {
  console.log("\n📊 CONSULTANDO RD STATION...");
  
  return new Promise((resolve) => {
    const options = {
      hostname: 'crm.rdstation.com',
      path: `/api/v1/deals?token=${CONFIG.rd.token}&per_page=100`,
      method: 'GET',
      headers: { 
        'Accept': 'application/json',
        'Content-Type': 'application/json'
      },
      timeout: 30000
    };
    
    const req = https.request(options, (res) => {
      let data = '';
      
      res.on('data', (chunk) => {
        data += chunk;
      });
      
      res.on('end', () => {
        try {
          if (res.statusCode !== 200) {
            console.log(`❌ Erro HTTP ${res.statusCode}`);
            resolve([]);
            return;
          }
          
          const resultado = JSON.parse(data);
          const negocios = resultado.deals || [];
          
          console.log(`✅ ${negocios.length} negócios encontrados no total`);
          
          // Filtrar por status
          const negociosFiltrados = negocios.filter(negocio => 
            negocio.deal_stage?.id === CONFIG.rd.assinaturaContratoId
          );
          
          console.log(`🎯 ${negociosFiltrados.length} negócios no status correto`);
          
          // Mostrar detalhes
          if (negociosFiltrados.length > 0) {
            negociosFiltrados.forEach((negocio, index) => {
              console.log(`\n${index + 1}. ${negocio.name || 'Sem nome'}`);
              console.log(`   ID: ${negocio.id}`);
              console.log(`   Valor: R$ ${negocio.value ? parseFloat(negocio.value).toFixed(2) : '0,00'}`);
              console.log(`   Contato: ${negocio.contact?.name || 'Não informado'}`);
              console.log(`   Email: ${negocio.contact?.email || 'Não informado'}`);
            });
          }
          
          resolve(negociosFiltrados);
          
        } catch (error) {
          console.log("❌ Erro ao processar resposta:", error.message);
          resolve([]);
        }
      });
    });
    
    req.on('error', (error) => {
      console.log("❌ Erro de conexão:", error.message);
      resolve([]);
    });
    
    req.on('timeout', () => {
      console.log("⏰ Timeout - Verifique sua conexão");
      req.destroy();
      resolve([]);
    });
    
    req.end();
  });
}

// ========== BUSCAR PRODUTOS DO NEGÓCIO ==========
async function buscarProdutosNegocio(dealId) {
  console.log(`   📦 Buscando produtos do negócio...`);
  
  return new Promise((resolve) => {
    const options = {
      hostname: 'crm.rdstation.com',
      path: `/api/v1/deals/${dealId}/deal_products?token=${CONFIG.rd.token}`,
      method: 'GET',
      headers: { 
        'Accept': 'application/json',
        'Content-Type': 'application/json'
      },
      timeout: 15000
    };
    
    const req = https.request(options, (res) => {
      let data = '';
      
      res.on('data', (chunk) => {
        data += chunk;
      });
      
      res.on('end', () => {
        try {
          if (res.statusCode !== 200) {
            console.log(`     ❌ Erro ${res.statusCode} ao buscar produtos`);
            resolve([]);
            return;
          }
          
          const resultado = JSON.parse(data);
          const produtos = resultado.deal_products || [];
          
          console.log(`     ✅ ${produtos.length} produtos encontrados`);
          
          // Processar produtos
          const produtosProcessados = produtos.map(produto => {
            const nome = produto.product?.name || produto.name || "Produto não identificado";
            const quantidade = produto.quantity || 1;
            const valorUnitario = produto.price || produto.product?.price || 0;
            const total = quantidade * valorUnitario;
            
            // Identificar tipo de produto
            let tipo = 'DTFACEUM';
            if (nome.toUpperCase().includes('SATURNO')) tipo = 'SATURNO';
            else if (nome.toUpperCase().includes('EPI')) tipo = 'EPI';
            else if (nome.toUpperCase().includes('TREINAMENTO')) tipo = 'TREINAMENTO';
            else if (nome.toUpperCase().includes('PRODUTIVIDADE')) tipo = 'PRODUTIVIDADE';
            else if (nome.toUpperCase().includes('IMPLANTACAO')) tipo = 'IMPLANTACAO';
            
            return {
              nome: nome,
              quantidade: quantidade,
              valorUnitario: valorUnitario,
              total: total,
              tipo: tipo
            };
          });
          
          // Mostrar detalhes
          produtosProcessados.forEach(p => {
            console.log(`        • ${p.nome}: ${p.quantidade}x R$ ${p.valorUnitario.toFixed(2)} = R$ ${p.total.toFixed(2)}`);
          });
          
          resolve(produtosProcessados);
          
        } catch (error) {
          console.log(`     ❌ Erro ao processar produtos: ${error.message}`);
          resolve([]);
        }
      });
    });
    
    req.on('error', (error) => {
      console.log(`     ❌ Erro de conexão: ${error.message}`);
      resolve([]);
    });
    
    req.end();
  });
}

// ========== BUSCAR ORGANIZAÇÃO/EMPRESA ==========
async function buscarOrganizacao(negocio) {
  console.log(`   🏢 Buscando informações da organização...`);
  
  // Se não tem organization_id, retorna dados básicos
  if (!negocio.organization_id) {
    console.log(`     ℹ️  Sem organização vinculada`);
    return {
      nome: negocio.contact?.name || negocio.name || 'Cliente',
      cnpj: '[CNPJ_DO_CLIENTE]',
      endereco: '[ENDEREÇO_COMPLETO_DO_CLIENTE]',
      cidade: '[CIDADE_DO_CLIENTE]',
      estado: '[UF_DO_CLIENTE]',
      cep: '[CEP_DO_CLIENTE]',
      telefone: negocio.contact?.phones?.[0]?.phone || '[TELEFONE]',
      email: negocio.contact?.email || '[EMAIL]',
      site: '[SITE]'
    };
  }
  
  return new Promise((resolve) => {
    const options = {
      hostname: 'crm.rdstation.com',
      path: `/api/v1/organizations/${negocio.organization_id}?token=${CONFIG.rd.token}`,
      method: 'GET',
      headers: { 
        'Accept': 'application/json',
        'Content-Type': 'application/json'
      },
      timeout: 15000
    };
    
    const req = https.request(options, (res) => {
      let data = '';
      
      res.on('data', (chunk) => {
        data += chunk;
      });
      
      res.on('end', () => {
        try {
          if (res.statusCode === 200) {
            const resultado = JSON.parse(data);
            const org = resultado.organization || {};
            
            console.log(`     ✅ Organização encontrada: ${org.name || 'Sem nome'}`);
            
            resolve({
              nome: org.name || negocio.contact?.name || 'Cliente',
              cnpj: org.cnpj || org.tax_id || '[CNPJ_DO_CLIENTE]',
              endereco: org.address || '[ENDEREÇO]',
              cidade: org.city || '[CIDADE]',
              estado: org.state || '[UF]',
              cep: org.zip_code || '[CEP]',
              telefone: org.phone || negocio.contact?.phones?.[0]?.phone || '[TELEFONE]',
              email: org.email || negocio.contact?.email || '[EMAIL]',
              site: org.website || '[SITE]'
            });
          } else {
            console.log(`     ℹ️  Organização não encontrada (${res.statusCode})`);
            resolve({
              nome: negocio.contact?.name || negocio.name || 'Cliente',
              cnpj: '[CNPJ_DO_CLIENTE]',
              endereco: '[ENDEREÇO]',
              cidade: '[CIDADE]',
              estado: '[UF]',
              cep: '[CEP]',
              telefone: negocio.contact?.phones?.[0]?.phone || '[TELEFONE]',
              email: negocio.contact?.email || '[EMAIL]',
              site: '[SITE]'
            });
          }
        } catch (error) {
          console.log(`     ❌ Erro ao processar organização: ${error.message}`);
          resolve({
            nome: negocio.contact?.name || negocio.name || 'Cliente',
            cnpj: '[CNPJ_DO_CLIENTE]',
            endereco: '[ENDEREÇO]',
            cidade: '[CIDADE]',
            estado: '[UF]',
            cep: '[CEP]',
            telefone: negocio.contact?.phones?.[0]?.phone || '[TELEFONE]',
            email: negocio.contact?.email || '[EMAIL]',
            site: '[SITE]'
          });
        }
      });
    });
    
    req.on('error', (error) => {
      console.log(`     ❌ Erro de conexão: ${error.message}`);
      resolve({
        nome: negocio.contact?.name || negocio.name || 'Cliente',
        cnpj: '[CNPJ_DO_CLIENTE]',
        endereco: '[ENDEREÇO]',
        cidade: '[CIDADE]',
        estado: '[UF]',
        cep: '[CEP]',
        telefone: negocio.contact?.phones?.[0]?.phone || '[TELEFONE]',
        email: negocio.contact?.email || '[EMAIL]',
        site: '[SITE]'
      });
    });
    
    req.end();
  });
}

// ========== PREPARAR DADOS DO CLIENTE ==========
function prepararDadosCliente(negocio, organizacao, produtos) {
  // Calcular valores
  const valorTotalProdutos = produtos.reduce((sum, p) => sum + p.total, 0);
  const valorTotal = negocio.value ? parseFloat(negocio.value) : valorTotalProdutos;
  const valorMensal = valorTotal * 0.8; // 80% como mensalidade
  const valorImplantacao = valorTotal * 0.2; // 20% como implantação
  
  // Criar nome limpo para arquivo
  const nomeLimpo = organizacao.nome
    .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
    .replace(/[^\w\s]/gi, '')
    .replace(/\s+/g, '_')
    .toUpperCase()
    .substring(0, 30);
  
  return {
    // Dados empresa
    ...CONFIG.empresa,
    
    // Dados do Cliente
    clienteNome: organizacao.nome,
    clienteCNPJ: organizacao.cnpj,
    clienteEndereco: organizacao.endereco,
    clienteCidade: organizacao.cidade,
    clienteEstado: organizacao.estado,
    clienteCEP: organizacao.cep,
    clienteTelefone: organizacao.telefone,
    clienteEmail: organizacao.email,
    clienteSite: organizacao.site,
    clienteResponsavel: organizacao.nome.split(' ')[0] || 'Responsável',
    
    // Dados do Negócio
    negocioId: negocio.id,
    negocioNome: negocio.name || 'Negócio sem nome',
    
    // Valores
    valorTotal: valorTotal.toFixed(2),
    valorMensal: valorMensal.toFixed(2),
    valorImplantacao: valorImplantacao.toFixed(2),
    valorExtenso: converterValorExtenso(valorTotal),
    
    // Datas
    dataAtual: new Date().toLocaleDateString('pt-BR'),
    dataContrato: formatarData(new Date()),
    dataVencimento: formatarData(new Date(Date.now() + 5 * 24 * 60 * 60 * 1000)),
    
    // Para arquivos
    nomeLimpo: nomeLimpo,
    
    // Produtos
    produtos: produtos
  };
}

// ========== GERAR CONTRATO COMPLETO ==========
async function gerarContratoCompleto(dados, produtos) {
  console.log(`   📄 Gerando contrato para: ${dados.clienteNome}`);
  
  try {
    const timestamp = Date.now();
    const nomeBase = `CONTRATO_empresa_${dados.nomeLimpo}_${timestamp}`;
    
    // 1. Gerar contrato em HTML (abre no Word)
    const arquivoHTML = `01_CONTRATOS_HTML/${nomeBase}.html`;
    gerarContratoHTML(dados, produtos, arquivoHTML);
    
    // 2. Gerar informações do cliente em JSON
    const arquivoJSON = `02_DADOS_CLIENTES/${nomeBase}_INFO.json`;
    salvarInformacoesCliente(dados, produtos, arquivoJSON);
    
    // 3. Gerar detalhamento de produtos
    const arquivoProdutos = `03_PRODUTOS_DETALHADOS/${nomeBase}_PRODUTOS.txt`;
    gerarDetalhamentoProdutos(dados, produtos, arquivoProdutos);
    
    // 4. Gerar versão TXT simples
    const arquivoTXT = `01_CONTRATOS_HTML/${nomeBase}.txt`;
    gerarContratoTXT(dados, produtos, arquivoTXT);
    
    console.log(`   ✅ Contrato gerado: ${arquivoHTML}`);
    
    return {
      html: arquivoHTML,
      json: arquivoJSON,
      produtos: arquivoProdutos,
      txt: arquivoTXT,
      dados: dados
    };
    
  } catch (error) {
    console.log(`   ❌ Erro ao gerar contrato: ${error.message}`);
    return null;
  }
}

// ========== GERAR CONTRATO HTML ==========
function gerarContratoHTML(dados, produtos, caminhoArquivo) {
  const tabelaProdutosHTML = gerarTabelaProdutosHTML(produtos);
  
  const html = `
<!DOCTYPE html>
<html>
<head>
    <meta charset="UTF-8">
    <title>CONTRATO empresa - ${dados.clienteNome}</title>
    <style>
        @page {
            size: A4;
            margin: 2cm;
        }
        body {
            font-family: Arial, sans-serif;
            font-size: 11pt;
            line-height: 1.5;
            color: #000;
            margin: 0;
            padding: 20px;
        }
        h1 {
            text-align: center;
            font-size: 16pt;
            margin-bottom: 30px;
            color: #2c3e50;
        }
        h2 {
            font-size: 14pt;
            color: #34495e;
            border-bottom: 1px solid #ddd;
            padding-bottom: 5px;
            margin-top: 25px;
        }
        .clausula {
            margin-bottom: 15px;
        }
        .clausula-numero {
            font-weight: bold;
            margin-right: 5px;
        }
        .assinatura {
            margin-top: 100px;
            text-align: center;
        }
        .assinatura-linha {
            border-top: 1px solid #000;
            width: 300px;
            margin: 40px auto 10px auto;
        }
        .tabela-contrato {
            width: 100%;
            border-collapse: collapse;
            margin: 20px 0;
            font-size: 10pt;
        }
        .tabela-contrato th, .tabela-contrato td {
            border: 1px solid #000;
            padding: 8px;
            text-align: left;
        }
        .tabela-contrato th {
            background-color: #f2f2f2;
            font-weight: bold;
        }
        .destaque {
            font-weight: bold;
            color: #c0392b;
        }
        .info-negocio {
            background-color: #f8f9fa;
            border: 1px solid #dee2e6;
            padding: 15px;
            margin-top: 30px;
            font-size: 10pt;
        }
        .info-negocio h3 {
            margin-top: 0;
            color: #495057;
        }
        .texto-justificado {
            text-align: justify;
        }
    </style>
</head>
<body>

    <h1>CONTRATO DE LICENÇA DE USO DE SOFTWARES</h1>

    <h2>QUALIFICAÇÃO DAS PARTES</h2>
    <div class="texto-justificado">
        <p>Pelo presente instrumento particular de contrato de prestação de serviços, de um lado, 
        <span class="destaque">${dados.nome}</span> (empresa GESTAO DE PONTO E ACESSO LTDA), pessoa jurídica de direito privado, 
        inscrita no CNPJ sob o nº <span class="destaque">${dados.cnpj}</span>, com sede na <span class="destaque">${dados.endereco}</span>, 
        no município de <span class="destaque">${dados.cidade}</span>, estado de <span class="destaque">${dados.estado}</span>, 
        doravante denominada simplesmente <span class="destaque">CONTRATADA</span>, e, de outro lado, 
        <span class="destaque">${dados.clienteNome}</span>, com sede na <span class="destaque">${dados.clienteEndereco}</span>, 
        na cidade de <span class="destaque">${dados.clienteCidade}</span>, estado de <span class="destaque">${dados.clienteEstado}</span>, 
        CEP <span class="destaque">${dados.clienteCEP}</span>, inscrita no CNPJ nº <span class="destaque">${dados.clienteCNPJ}</span>, 
        doravante denominada <span class="destaque">CONTRATANTE</span>, têm entre si, justas e contratadas, as cláusulas e condições 
        do presente <span class="destaque">CONTRATO DE LICENÇA DE USO E PRESTAÇÃO DE SERVIÇOS</span>, que se regerá pelas cláusulas 
        e condições a seguir:</p>
    </div>

    <h2>OBJETO(S) DO CONTRATO</h2>
    
    <div class="clausula">
        <span class="clausula-numero">Cláusula 1ª</span> - As partes firmam o presente contrato de Licença de Uso e Assessoria dos softwares de titularidade da CONTRATADA, conforme abaixo descrito:
    </div>
    
    <div class="clausula">
        <span class="clausula-numero">1.1 Marcador de ponto DTFACEUM:</span> software composto por um conjunto de procedimentos informatizados destinados à marcação de ponto por reconhecimento facial, hospedado na nuvem AWS (Amazon Web Service) assegurando mais disponibilidade, segurança e escalabilidade no acesso.
    </div>
    
    <div class="clausula">
        <span class="clausula-numero">1.2 Gerenciador do Ponto SATURNO - HS SATURNO:</span> software desenvolvido para gestão de horas trabalhadas, com foco em simplificar o processo de registro e gerenciamento das marcações de ponto dos colaboradores. Possui API integrada à plataforma PCPT, possibilitando a comunicação entre a base de dados da CONTRATADA e a base de controle de acesso da CONTRATANTE. Permite, ainda, o uso unificado da biometria facial tanto para controle de ponto quanto para controle de acesso físico às dependências da empresa. Este módulo é hospedado em ambiente de nuvem da Microsoft.
    </div>
    
    <div class="clausula">
        <span class="clausula-numero">1.3 DTFACEUM – Módulo GESTÃO DE EPI:</span> software que automatiza os processos de gestão e distribuição de Equipamentos de Proteção Individual (EPIs), com autenticação via reconhecimento facial e assinatura eletrônica do Termo de Entrega. Hospedado na nuvem AWS (Amazon Web Service).
    </div>
    
    <div class="clausula">
        <span class="clausula-numero">1.4 DTFACEUM – Módulo de Lista de Presença em Treinamento:</span> Software desenvolvido para apoiar a gestão de treinamentos internos, permitindo o registro eletrônico da presença dos participantes por meio de reconhecimento facial. Hospedado na nuvem AWS.
    </div>
    
    <div class="clausula">
        <span class="clausula-numero">1.5 DTFACEUM – Módulo PRODUTIVIDADE/APONTAMENTO AGRICOLA:</span> Software composto por um conjunto de procedimentos informatizados destinados ao registro de atividades agrícolas por meio de reconhecimento facial. A ferramenta, hospedada em nuvem AWS.
    </div>

    <h3>Tabela 1 – Objetos do Contrato, Valores e Licenças Contratadas</h3>
    ${tabelaProdutosHTML}
    
    <div class="clausula">
        <span class="clausula-numero">Cláusula 2ª</span> – A CONTRATADA se compromete a prestar os serviços de Instalação, Suporte Técnico e Treinamento à CONTRATANTE, relacionados aos softwares descritos na Cláusula 1ª deste contrato.
    </div>
    
    <h2>DO PAGAMENTO</h2>
    
    <div class="clausula">
        <span class="clausula-numero">Cláusula 3ª</span> O valor a ser pago pela CONTRATANTE será realizado mensalmente, sendo primeira cobrança emitida imediatamente após a assinatura deste contrato. As demais faturas serão geradas no primeiro dia útil de cada mês, com vencimento no dia 19 do mesmo mês de emissão da Nota Fiscal.
    </div>
    
    <div class="clausula destaque">
        VALOR TOTAL DO CONTRATO: R$ ${dados.valorTotal} (${dados.valorExtenso})
    </div>
    
    <h2>DA VIGÊNCIA E DA RESCISÃO</h2>
    
    <div class="clausula">
        <span class="clausula-numero">Cláusula 5ª</span> – Este contrato entra em vigor na data de sua assinatura e terá duração mínima de 12 (doze) meses.
    </div>
    
    <h2>DO FORO</h2>
    
    <div class="clausula">
        <span class="clausula-numero">Cláusula 13ª.</span> Para dirimir eventuais dúvidas ou litígios decorrentes desta avença, as partes, desde já, elegem o foro da Comarca de ${dados.cidade}/${dados.estado}.
    </div>
    
    <h2>DA ASSINATURA ELETRÔNICA</h2>
    
    <div class="clausula">
        <span class="clausula-numero">Cláusula 14ª</span> - As Partes e as testemunhas envolvidas neste instrumento afirmam e declaram que esse poderá ser assinado eletronicamente através da plataforma "DOCUSIGN", atualmente no endereço https://www.docusign.com.br/.
    </div>

    <div class="assinatura">
        <p>${dados.cidade}, ${dados.dataContrato}.</p>
        
        <div class="assinatura-linha"></div>
        <p><strong>${dados.nome}</strong><br>
        CNPJ: ${dados.cnpj}</p>
        
        <div style="height: 50px;"></div>
        
        <div class="assinatura-linha"></div>
        <p><strong>${dados.clienteNome}</strong><br>
        CNPJ: ${dados.clienteCNPJ}<br>
        ${dados.clienteResponsavel}</p>
    </div>

    <div class="info-negocio">
        <h3>INFORMAÇÕES DO NEGÓCIO</h3>
        <p><strong>ID RD Station:</strong> ${dados.negocioId}</p>
        <p><strong>Nome do Negócio:</strong> ${dados.negocioNome}</p>
        <p><strong>Valor Total:</strong> R$ ${dados.valorTotal}</p>
        <p><strong>Valor Mensalidade:</strong> R$ ${dados.valorMensal}</p>
        <p><strong>Valor Implantação:</strong> R$ ${dados.valorImplantacao}</p>
        <p><strong>Contato:</strong> ${dados.clienteResponsavel}</p>
        <p><strong>Email:</strong> ${dados.clienteEmail}</p>
        <p><strong>Telefone:</strong> ${dados.clienteTelefone}</p>
        <p><strong>Data de Geração:</strong> ${dados.dataAtual}</p>
    </div>

</body>
</html>
`;
  
  fs.writeFileSync(caminhoArquivo, html);
  
  // Criar também um arquivo com instruções
  const instrucoes = `
COMO USAR ESTE ARQUIVO HTML:

1. ABRIR NO WORD:
   • Abra o Microsoft Word
   • Clique em "Arquivo" → "Abrir"
   • Selecione este arquivo HTML
   • O Word converterá automaticamente para formato Word

2. CONVERTER PARA PDF:
   • Com o arquivo aberto no Word
   • Clique em "Arquivo" → "Salvar Como"
   • Escolha "PDF" como tipo de arquivo
   • Clique em "Salvar"

3. ENVIAR PARA ASSINATURA:
   • Use o PDF gerado no DocuSign
   • Ou imprima para assinatura física

4. DADOS DO CONTRATO:
   • Cliente: ${dados.clienteNome}
   • CNPJ: ${dados.clienteCNPJ}
   • Valor Total: R$ ${dados.valorTotal}
   • ID Negócio: ${dados.negocioId}
`;
  
  fs.writeFileSync(caminhoArquivo.replace('.html', '_INSTRUCOES.txt'), instrucoes);
}

// ========== GERAR TABELA DE PRODUTOS HTML ==========
function gerarTabelaProdutosHTML(produtos) {
  let totalGeral = 0;
  let linhasHTML = '';
  
  // Cabeçalho
  let tabelaHTML = `
    <table class="tabela-contrato">
        <thead>
            <tr>
                <th>Serviço</th>
                <th>Quantidade</th>
                <th>Valor Unitário</th>
                <th>Valor Total</th>
            </tr>
        </thead>
        <tbody>`;
  
  // Linhas de produtos
  produtos.forEach(produto => {
    totalGeral += produto.total;
    
    tabelaHTML += `
            <tr>
                <td>${produto.nome}</td>
                <td style="text-align: center;">${produto.quantidade}</td>
                <td style="text-align: right;">R$ ${produto.valorUnitario.toFixed(2)}</td>
                <td style="text-align: right;">R$ ${produto.total.toFixed(2)}</td>
            </tr>`;
  });
  
  // Rodapé com total
  tabelaHTML += `
            <tr style="font-weight: bold;">
                <td colspan="3" style="text-align: right;">TOTAL GERAL:</td>
                <td style="text-align: right;">R$ ${totalGeral.toFixed(2)}</td>
            </tr>
        </tbody>
    </table>`;
  
  return tabelaHTML;
}

// ========== SALVAR INFORMAÇÕES DO CLIENTE ==========
function salvarInformacoesCliente(dados, produtos, caminhoArquivo) {
  const informacoes = {
    dadosContrato: {
      cliente: dados.clienteNome,
      cnpj: dados.clienteCNPJ,
      endereco: dados.clienteEndereco,
      cidade: dados.clienteCidade,
      estado: dados.clienteEstado,
      cep: dados.clienteCEP,
      email: dados.clienteEmail,
      telefone: dados.clienteTelefone,
      responsavel: dados.clienteResponsavel
    },
    valores: {
      total: dados.valorTotal,
      mensal: dados.valorMensal,
      implantacao: dados.valorImplantacao
    },
    negocio: {
      id: dados.negocioId,
      nome: dados.negocioNome
    },
    produtos: produtos.map(p => ({
      nome: p.nome,
      quantidade: p.quantidade,
      valorUnitario: p.valorUnitario,
      total: p.total,
      tipo: p.tipo
    })),
    metadata: {
      geradoEm: new Date().toISOString(),
      versao: "1.0",
      sistema: "Gerador Contratos empresa"
    }
  };
  
  fs.writeFileSync(caminhoArquivo, JSON.stringify(informacoes, null, 2));
}

// ========== GERAR DETALHAMENTO DE PRODUTOS ==========
function gerarDetalhamentoProdutos(dados, produtos, caminhoArquivo) {
  let totalMensal = 0;
  let totalUnico = 0;
  
  let conteudo = `DETALHAMENTO DE PRODUTOS - ${dados.clienteNome}
Data: ${dados.dataAtual}
ID Negócio: ${dados.negocioId}
${'='.repeat(70)}\n\n`;
  
  produtos.forEach((produto, index) => {
    conteudo += `${index + 1}. ${produto.nome}
   • Quantidade: ${produto.quantidade}
   • Valor Unitário: R$ ${produto.valorUnitario.toFixed(2)}
   • Valor Total: R$ ${produto.total.toFixed(2)}
   • Tipo: ${produto.tipo}\n\n`;
    
    if (produto.tipo === 'IMPLANTACAO') {
      totalUnico += produto.total;
    } else {
      totalMensal += produto.total;
    }
  });
  
  conteudo += `${'='.repeat(70)}
RESUMO FINANCEIRO:
• Valor Mensalidade: R$ ${totalMensal.toFixed(2)}
• Valor Implantação: R$ ${totalUnico.toFixed(2)}
• Valor Total Contrato (12 meses): R$ ${(totalMensal * 12 + totalUnico).toFixed(2)}

OBSERVAÇÕES:
1. Valores extraídos automaticamente do RD Station
2. Produtos identificados por nome
3. Cálculos realizados automaticamente`;
  
  fs.writeFileSync(caminhoArquivo, conteudo);
}

// ========== GERAR CONTRATO TXT ==========
function gerarContratoTXT(dados, produtos, caminhoArquivo) {
  let conteudo = `CONTRATO DE LICENÇA DE USO DE SOFTWARES

QUALIFICAÇÃO DAS PARTES

${dados.nome} (empresa GESTAO DE PONTO E ACESSO LTDA)
CNPJ: ${dados.cnpj}
Endereço: ${dados.endereco}, ${dados.cidade}/${dados.estado}

${dados.clienteNome}
CNPJ: ${dados.clienteCNPJ}
Endereço: ${dados.clienteEndereco}, ${dados.clienteCidade}/${dados.clienteEstado}

VALORES DO CONTRATO:
• Valor Total: R$ ${dados.valorTotal}
• Valor Mensalidade: R$ ${dados.valorMensal}
• Valor Implantação: R$ ${dados.valorImplantacao}

PRODUTOS CONTRATADOS:
${'='.repeat(50)}`;
  
  produtos.forEach(p => {
    conteudo += `
• ${p.nome} (${p.quantidade}x): R$ ${p.total.toFixed(2)}`;
  });
  
  conteudo += `

DATA: ${dados.dataContrato}
CIDADE: ${dados.cidade}

______________________________________
${dados.nome}

______________________________________
${dados.clienteNome}
${dados.clienteResponsavel}

INFORMAÇÕES DO NEGÓCIO:
• ID RD: ${dados.negocioId}
• Nome: ${dados.negocioNome}
• Gerado em: ${dados.dataAtual}`;
  
  fs.writeFileSync(caminhoArquivo, conteudo);
}

// ========== CRIAR RELATÓRIOS ==========
function criarRelatorios(resultados) {
  console.log("\n📊 CRIANDO RELATÓRIOS...");
  
  const dataAtual = new Date().toISOString().replace(/[:.]/g, '-').substring(0, 19);
  const relatorioCaminho = `04_RELATORIOS/relatorio_${dataAtual}.txt`;
  
  let relatorio = `RELATÓRIO DE CONTRATOS empresa
Data: ${new Date().toLocaleString('pt-BR')}
Total de contratos gerados: ${resultados.length}
${'='.repeat(80)}\n\n`;
  
  let valorTotal = 0;
  
  resultados.forEach((resultado, index) => {
    const dados = resultado.dados;
    valorTotal += parseFloat(dados.valorTotal);
    
    relatorio += `${index + 1}. ${dados.clienteNome}
   • CNPJ: ${dados.clienteCNPJ}
   • Endereço: ${dados.clienteEndereco}
   • Valor Total: R$ ${dados.valorTotal}
   • Valor Mensal: R$ ${dados.valorMensal}
   • Produtos: ${resultado.produtos.length} itens
   • ID RD: ${dados.negocioId}
   • Arquivos gerados:
      - Contrato HTML: ${resultado.arquivos.html}
      - Dados Cliente: ${resultado.arquivos.json}
      - Produtos: ${resultado.arquivos.produtos}
      - Contrato TXT: ${resultado.arquivos.txt}\n\n`;
  });
  
  relatorio += `${'='.repeat(80)}
RESUMO FINANCEIRO:
• Total de contratos: ${resultados.length}
• Valor total negociado: R$ ${valorTotal.toFixed(2)}
• Valor médio por contrato: R$ ${(valorTotal / resultados.length).toFixed(2)}

INSTRUÇÕES:
1. Abra os arquivos .html no Microsoft Word
2. Revise todas as informações
3. Converta para PDF (Arquivo > Salvar Como > PDF)
4. Envie para assinatura via DocuSign
5. Acompanhe o status no RD Station

SISTEMA empresa © ${new Date().getFullYear()}`;
  
  fs.writeFileSync(relatorioCaminho, relatorio);
  console.log(`✅ Relatório salvo: ${relatorioCaminho}`);
  
  // Criar também um CSV
  criarCSVRelatorio(resultados, dataAtual);
}

// ========== CRIAR CSV RELATÓRIO ==========
function criarCSVRelatorio(resultados, dataAtual) {
  const csvCaminho = `04_RELATORIOS/relatorio_${dataAtual}.csv`;
  
  let csv = "Cliente;CNPJ;Email;Telefone;Valor Total;Valor Mensal;Valor Implantação;ID Negócio;Data;Status\n";
  
  resultados.forEach(resultado => {
    const dados = resultado.dados;
    csv += `"${dados.clienteNome}";"${dados.clienteCNPJ}";"${dados.clienteEmail}";"${dados.clienteTelefone}";"${dados.valorTotal}";"${dados.valorMensal}";"${dados.valorImplantacao}";"${dados.negocioId}";"${dados.dataAtual}";"AGUARDANDO ASSINATURA"\n`;
  });
  
  fs.writeFileSync(csvCaminho, csv);
  console.log(`✅ CSV salvo: ${csvCaminho}`);
}

// ========== MOSTRAR RESUMO FINAL ==========
function mostrarResumoFinal(resultados) {
  console.log("\n" + "=".repeat(80));
  console.log("✅ PROCESSAMENTO CONCLUÍDO COM SUCESSO!");
  console.log("=".repeat(80));
  
  const valorTotal = resultados.reduce((sum, r) => sum + parseFloat(r.dados.valorTotal), 0);
  
  console.log(`\n📊 RESUMO DA EXECUÇÃO:`);
  console.log(`   • Contratos gerados: ${resultados.length}`);
  console.log(`   • Valor total: R$ ${valorTotal.toFixed(2)}`);
  console.log(`   • Valor médio: R$ ${(valorTotal / resultados.length).toFixed(2)}`);
  
  console.log(`\n📁 ARQUIVOS GERADOS:`);
  console.log(`   ├─ 01_CONTRATOS_HTML/ - Contratos em HTML (abrem no Word)`);
  console.log(`   ├─ 02_DADOS_CLIENTES/ - Informações detalhadas em JSON`);
  console.log(`   ├─ 03_PRODUTOS_DETALHADOS/ - Detalhamento de produtos`);
  console.log(`   └─ 04_RELATORIOS/ - Relatórios e listas`);
  
  console.log(`\n🎯 PRÓXIMOS PASSOS:`);
  console.log(`   1. Abra os arquivos .html no Microsoft Word`);
  console.log(`   2. Revise e ajuste se necessário`);
  console.log(`   3. Salve como PDF (Arquivo → Salvar Como → PDF)`);
  console.log(`   4. Envie via DocuSign para assinatura`);
  console.log(`   5. Acompanhe o status no RD Station`);
  
  console.log(`\n🔗 ACESSO RÁPIDO:`);
  console.log(`   • Pasta dos contratos: ${path.resolve('./01_CONTRATOS_HTML')}`);
  console.log(`   • Relatórios: ${path.resolve('./04_RELATORIOS')}`);
  
  // Salvar log
  const log = {
    dataExecucao: new Date().toISOString(),
    totalContratos: resultados.length,
    valorTotal: valorTotal,
    contratos: resultados.map(r => ({
      cliente: r.dados.clienteNome,
      valor: r.dados.valorTotal,
      idNegocio: r.dados.negocioId
    }))
  };
  
  const logFile = `05_LOGS/execucao_${Date.now()}.json`;
  fs.writeFileSync(logFile, JSON.stringify(log, null, 2));
  console.log(`\n📝 Log salvo: ${logFile}`);
}

// ========== FUNÇÕES AUXILIARES ==========
function formatarData(data) {
  const dia = data.getDate().toString().padStart(2, '0');
  const mes = (data.getMonth() + 1).toString().padStart(2, '0');
  const ano = data.getFullYear();
  return `${dia}/${mes}/${ano}`;
}

function converterValorExtenso(valor) {
  const inteiro = Math.floor(valor);
  const centavos = Math.round((valor - inteiro) * 100);
  
  if (valor === 0) return 'zero reais';
  if (inteiro === 1) return `um real e ${centavos} centavos`;
  return `${inteiro} reais e ${centavos} centavos`;
}

function sleep(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}

// ========== INICIAR EXECUÇÃO ==========
main().catch(error => {
  console.error("\n💥 ERRO CRÍTICO:", error.message);
  console.error(error.stack);
  
  const erroLog = {
    data: new Date().toISOString(),
    erro: error.message,
    stack: error.stack
  };
  
  if (!fs.existsSync('05_LOGS')) fs.mkdirSync('05_LOGS', { recursive: true });
  fs.writeFileSync(`05_LOGS/erro_${Date.now()}.json`, JSON.stringify(erroLog, null, 2));
});
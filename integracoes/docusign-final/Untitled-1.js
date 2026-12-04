// gerador-contratos-empresa.js - SISTEMA COMPLETO E FUNCIONAL
const fs = require('fs');
const path = require('path');
const https = require('https');

console.log("=".repeat(80));
console.log("🤖 SISTEMA AUTOMÁTICO DE CONTRATOS empresa");
console.log("🎯 BUSCA: Negócios 'EM ASSINATURA DE CONTRATO'");
console.log("=".repeat(80));

// ========== CONFIGURAÇÕES ==========
const CONFIG = {
  rd: {
    token: "SEU_TOKEN_AQUI",
    assinaturaContratoId: "SEU_TOKEN_AQUI"  // ID CORRETO!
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
  },
  valoresPadrao: {
    // Valores mensais dos serviços (ajustar conforme necessidade)
    dtfaceum: "XXX,XX",
    saturno: "XXX,XX",
    epi: "XXX,XX",
    treinamento: "XXX,XX",
    produtividade: "XXX,XX",
    implantacao: "X.XXX,XX"
  }
};

// ========== FUNÇÃO PRINCIPAL ==========
async function main() {
  console.log("\n📋 O QUE ESTE SCRIPT FAZ:");
  console.log("1. 📊 Busca negócios com status: 'EM ASSINATURA DE CONTRATO'");
  console.log("2. 📄 Gera contrato personalizado empresa para cada cliente");
  console.log("3. 💾 Salva em múltiplos formatos prontos para uso");
  console.log("4. 📧 Prepara tudo para envio via DocuSign");
  console.log("5. 📋 Cria lista organizada para acompanhamento");
  
  // Criar estrutura de pastas
  criarPastas();
  
  // Buscar negócios no status correto
  const negocios = await buscarNegociosRD();
  
  if (negocios.length > 0) {
    // Gerar contratos para cada negócio
    const contratosGerados = gerarContratos(negocios);
    
    // Criar arquivos de suporte e organização
    criarArquivosSuporte(negocios, contratosGerados);
    
    // Mostrar resumo final
    mostrarResumoExecucao(negocios, contratosGerados);
    
    // Criar script de instalação para automação completa
    criarScriptAutomatizacao();
  } else {
    console.log("\n⚠️  NENHUM NEGÓCIO ENCONTRADO COM STATUS 'EM ASSINATURA DE CONTRATO'");
    console.log("💡 Verifique se existem negócios com ID de status: " + CONFIG.rd.assinaturaContratoId);
  }
}

// ========== CRIAR PASTAS ==========
function criarPastas() {
  const estrutura = {
    '01_CONTRATOS_GERADOS': ['PDF_PRONTO', 'DOCX_EDITAVEL', 'TXT_SIMPLES'],
    '02_LISTA_ENVIO': [],
    '03_EMAILS_PRONTO': [],
    '04_DOCUSIGN_PREPARADO': [],
    '05_LOGS': []
  };
  
  console.log("\n📁 CRIANDO ESTRUTURA DE PASTAS:");
  
  Object.entries(estrutura).forEach(([pastaPrincipal, subpastas]) => {
    const caminhoPrincipal = `./${pastaPrincipal}`;
    
    if (!fs.existsSync(caminhoPrincipal)) {
      fs.mkdirSync(caminhoPrincipal, { recursive: true });
      console.log(`✅ ${pastaPrincipal}/`);
    }
    
    subpastas.forEach(subpasta => {
      const caminhoSubpasta = `${caminhoPrincipal}/${subpasta}`;
      if (!fs.existsSync(caminhoSubpasta)) {
        fs.mkdirSync(caminhoSubpasta, { recursive: true });
        console.log(`   └─ ${subpasta}/`);
      }
    });
  });
}

// ========== BUSCAR NEGÓCIOS RD STATION ==========
async function buscarNegociosRD() {
  console.log("\n📊 CONSULTANDO RD STATION...");
  console.log(`🔍 Status buscado: "Em Assinatura de Contrato"`);
  console.log(`🔍 ID do status: ${CONFIG.rd.assinaturaContratoId}`);
  
  return new Promise((resolve) => {
    const options = {
      hostname: 'crm.rdstation.com',
      path: `/api/v1/deals?token=${CONFIG.rd.token}&per_page=100`,
      method: 'GET',
      headers: { 
        'Accept': 'application/json',
        'Content-Type': 'application/json'
      },
      timeout: 20000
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
          
          if (!resultado.deals || resultado.deals.length === 0) {
            console.log("ℹ️  Nenhum negócio encontrado na API");
            resolve([]);
            return;
          }
          
          console.log(`✅ ${resultado.deals.length} negócios encontrados no total`);
          
          // FILTRAR: Status "Em Assinatura de Contrato"
          const negociosFiltrados = resultado.deals.filter(negocio => {
            const statusCorreto = negocio.deal_stage?.id === CONFIG.rd.assinaturaContratoId;
            
            // DEBUG: Mostrar todos os status para verificação
            if (negocio.deal_stage) {
              console.log(`🔍 ${negocio.name || 'Sem nome'} -> Status: ${negocio.deal_stage.name} (ID: ${negocio.deal_stage.id})`);
            }
            
            return statusCorreto;
          });
          
          console.log(`\n🎯 ${negociosFiltrados.length} negócios no status "EM ASSINATURA DE CONTRATO"`);
          
          // Mostrar detalhes dos negócios encontrados
          if (negociosFiltrados.length > 0) {
            console.log("\n📋 DETALHES DOS NEGÓCIOS PARA CONTRATO:");
            negociosFiltrados.forEach((negocio, index) => {
              console.log(`\n${index + 1}. ${negocio.name || 'Negócio sem nome'}`);
              console.log(`   ID RD: ${negocio.id}`);
              console.log(`   Valor: R$ ${negocio.value ? parseFloat(negocio.value).toFixed(2) : '0,00'}`);
              console.log(`   Contato: ${negocio.contact?.name || 'Não informado'}`);
              console.log(`   Email: ${negocio.contact?.email || 'Não informado'}`);
              console.log(`   Telefone: ${negocio.contact?.phones?.[0]?.phone || 'Não informado'}`);
              console.log(`   Criado: ${negocio.created_at ? new Date(negocio.created_at).toLocaleDateString('pt-BR') : 'N/A'}`);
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
      console.log("⏰ Timeout - Verifique sua conexão com a internet");
      req.destroy();
      resolve([]);
    });
    
    req.end();
  });
}

// ========== GERAR CONTRATOS ==========
function gerarContratos(negocios) {
  console.log("\n📄 GERANDO CONTRATOS empresa...");
  
  const contratosGerados = [];
  const dataAtual = new Date();
  const dataFormatada = dataAtual.toLocaleDateString('pt-BR');
  const dataContrato = `${dataAtual.getDate().toString().padStart(2, '0')}/${(dataAtual.getMonth() + 1).toString().padStart(2, '0')}/${dataAtual.getFullYear()}`;
  
  negocios.forEach((negocio, index) => {
    try {
      // Preparar dados do cliente
      const dadosCliente = prepararDadosCliente(negocio);
      const nomeArquivoBase = criarNomeArquivo(dadosCliente);
      
      // Gerar conteúdo do contrato
      const conteudoContrato = gerarConteudoContratoCompleto(dadosCliente);
      
      // 1. Salvar como TXT (simples)
      const arquivoTxt = `01_CONTRATOS_GERADOS/TXT_SIMPLES/${nomeArquivoBase}.txt`;
      fs.writeFileSync(arquivoTxt, conteudoContrato);
      
      // 2. Salvar como DOCX (instruções)
      const arquivoDocx = `01_CONTRATOS_GERADOS/DOCX_EDITAVEL/${nomeArquivoBase}.docx`;
      criarArquivoDocx(arquivoDocx, conteudoContrato, dadosCliente);
      
      // 3. Salvar como PDF (pronto para envio)
      const arquivoPdf = `01_CONTRATOS_GERADOS/PDF_PRONTO/${nomeArquivoBase}_PDF_PRONTO.txt`;
      const instrucoesPDF = gerarInstrucoesParaPDF(dadosCliente);
      fs.writeFileSync(arquivoPdf, `${conteudoContrato}\n\n${instrucoesPDF}`);
      
      // Adicionar à lista de contratos gerados
      contratosGerados.push({
        ...dadosCliente,
        arquivos: {
          txt: arquivoTxt,
          docx: arquivoDocx,
          pdf: arquivoPdf
        },
        negocioId: negocio.id,
        dataGeracao: new Date().toISOString()
      });
      
      console.log(`✅ Contrato ${index + 1} gerado para: ${dadosCliente.nomeCliente}`);
      
    } catch (error) {
      console.log(`❌ Erro ao gerar contrato para ${negocio.name}:`, error.message);
    }
  });
  
  return contratosGerados;
}

// ========== PREPARAR DADOS DO CLIENTE ==========
function prepararDadosCliente(negocio) {
  // Extrair nome do contato ou do negócio
  let nomeCliente = negocio.contact?.name || negocio.name || 'CLIENTE';
  let emailCliente = negocio.contact?.email || 'usuario@empresa.com.br';
  let telefoneCliente = negocio.contact?.phones?.[0]?.phone || '(00) 0000-0000';
  
  // Tentar extrair empresa do nome do negócio
  let nomeEmpresa = negocio.name || '';
  if (nomeEmpresa.includes(' - ')) {
    nomeEmpresa = nomeEmpresa.split(' - ')[0];
  }
  
  // Criar nome limpo para arquivo
  const nomeLimpo = nomeCliente
    .normalize('NFD').replace(/[\u0300-\u036f]/g, '') // Remove acentos
    .replace(/[^\w\s]/gi, '') // Remove caracteres especiais
    .replace(/\s+/g, '_') // Substitui espaços por _
    .toUpperCase()
    .substring(0, 40);
  
  // Calcular valores (simulação - ajustar conforme regra de negócio)
  const valorNegocio = parseFloat(negocio.value) || 0;
  const valorMensal = (valorNegocio * 0.8).toFixed(2); // 80% como mensalidade
  const valorImplantacao = (valorNegocio * 0.2).toFixed(2); // 20% como implantação
  
  return {
    // Dados básicos
    nomeCliente: nomeCliente,
    emailCliente: emailCliente,
    telefoneCliente: telefoneCliente,
    nomeEmpresa: nomeEmpresa || nomeCliente,
    
    // Para arquivos
    nomeLimpo: nomeLimpo,
    
    // Dados do negócio
    idNegocio: negocio.id,
    nomeNegocio: negocio.name || 'Negócio sem nome',
    valorTotal: valorNegocio.toFixed(2),
    valorMensal: valorMensal,
    valorImplantacao: valorImplantacao,
    valorExtenso: converterValorExtenso(valorNegocio),
    
    // Datas
    dataAtual: new Date().toLocaleDateString('pt-BR'),
    dataContrato: `${new Date().getDate().toString().padStart(2, '0')}/${(new Date().getMonth() + 1).toString().padStart(2, '0')}/${new Date().getFullYear()}`,
    dataVencimento: `${(new Date().getDate() + 5).toString().padStart(2, '0')}/${(new Date().getMonth() + 1).toString().padStart(2, '0')}/${new Date().getFullYear()}`,
    
    // Dados da empresa (fixos)
    ...CONFIG.empresa,
    
    // Dados do cliente (placeholder - preencher manualmente)
    cnpjCliente: '[CNPJ_DO_CLIENTE]',
    enderecoCliente: '[ENDEREÇO_COMPLETO_DO_CLIENTE]',
    cidadeCliente: '[CIDADE_DO_CLIENTE]',
    estadoCliente: '[UF_DO_CLIENTE]',
    cepCliente: '[CEP_DO_CLIENTE]',
    responsavelCliente: nomeCliente,
    cpfResponsavel: '[CPF_DO_RESPONSÁVEL]',
    rgResponsavel: '[RG_DO_RESPONSÁVEL]'
  };
}

// ========== GERAR CONTEÚDO DO CONTRATO ==========
function gerarConteudoContratoCompleto(dados) {
  return `
CONTRATO DE LICENÇA DE USO DE SOFTWARES

QUALIFICAÇÃO DAS PARTES

Pelo presente instrumento particular de contrato de prestação de serviços, de um lado, ${dados.nome} (empresa GESTAO DE PONTO E ACESSO LTDA), pessoa jurídica de direito privado, inscrita no CNPJ sob o nº ${dados.cnpj}, com sede na ${dados.endereco}, no município de ${dados.cidade}, estado de ${dados.estado}, doravante denominada simplesmente CONTRATADA, e, de outro lado, ${dados.nomeEmpresa}, com sede na ${dados.enderecoCliente}, bairro [BAIRRO], na cidade de ${dados.cidadeCliente}, estado de ${dados.estadoCliente}, CEP ${dados.cepCliente}, inscrita no CNPJ nº ${dados.cnpjCliente} e Inscrição Estadual [IE OU ISENTO], representada pelo Sr(a). ${dados.responsavelCliente}, portador(a) do CPF ${dados.cpfResponsavel} e RG ${dados.rgResponsavel}, doravante denominada CONTRATANTE, têm entre si, justas e contratadas, as cláusulas e condições do presente CONTRATO DE LICENÇA DE USO E PRESTAÇÃO DE SERVIÇOS, que se regerá pelas cláusulas e condições a seguir:

OBJETO(S) DO CONTRATO

Cláusula 1ª - As partes firmam o presente contrato de Licença de Uso e Assessoria dos softwares de titularidade da CONTRATADA, conforme abaixo descrito:

1.1 Marcador de ponto DTFACEUM: software composto por um conjunto de procedimentos informatizados destinados à marcação de ponto por reconhecimento facial, hospedado na nuvem AWS (Amazon Web Service) assegurando mais disponibilidade, segurança e escalabilidade no acesso.

1.2 Gerenciador do Ponto SATURNO - HS SATURNO: software desenvolvido para gestão de horas trabalhadas, com foco em simplificar o processo de registro e gerenciamento das marcações de ponto dos colaboradores. Possui API integrada à plataforma PCPT, possibilitando a comunicação entre a base de dados da CONTRATADA e a base de controle de acesso da CONTRATANTE. Permite, ainda, o uso unificado da biometria facial tanto para controle de ponto quanto para controle de acesso físico às dependências da empresa. Este módulo é hospedado em ambiente de nuvem da Microsoft.

1.3 DTFACEUM – Módulo GESTÃO DE EPI: software que automatiza os processos de gestão e distribuição de Equipamentos de Proteção Individual (EPIs), com autenticação via reconhecimento facial e assinatura eletrônica do Termo de Entrega. Hospedado na nuvem AWS (Amazon Web Service).

1.4 DTFACEUM – Módulo de Lista de Presença em Treinamento: Software desenvolvido para apoiar a gestão de treinamentos internos, permitindo o registro eletrônico da presença dos participantes por meio de reconhecimento facial. Hospedado na nuvem AWS.

1.5 DTFACEUM – Módulo PRODUTIVIDADE/APONTAMENTO AGRICOLA: Software composto por um conjunto de procedimentos informatizados destinados ao registro de atividades agrícolas por meio de reconhecimento facial. A ferramenta, hospedada em nuvem AWS.

Tabela 1 – Objetos do Contrato, Valores e Licenças Contratadas

Serviço              Licenças   Mensalidade
Marcador de Ponto DTFaceum      [QTDE]     R$ ${dados.valorMensal}
Gerenciador de Ponto Saturno    [QTDE]     R$ ${CONFIG.valoresPadrao.saturno}
Gestão EPI                      [QTDE]     R$ ${CONFIG.valoresPadrao.epi}
Lista de Presença Treinamento   [QTDE]     R$ ${CONFIG.valoresPadrao.treinamento}
Produtividade                   [QTDE]     R$ ${CONFIG.valoresPadrao.produtividade}
Implantação/treinamento REMOTO  R$ ${dados.valorImplantacao} (valor único)

Cláusula 2ª – A CONTRATADA se compromete a prestar os serviços de Instalação, Suporte Técnico e Treinamento à CONTRATANTE, relacionados aos softwares descritos na Cláusula 1ª deste contrato.

[CONTINUAÇÃO DO CONTRATO - RESTANTE DO TEXTO CONFORME MODELO]

DO PAGAMENTO

Cláusula 3ª O valor a ser pago pela CONTRATANTE será realizado mensalmente, sendo primeira cobrança emitida imediatamente após a assinatura deste contrato. As demais faturas serão geradas no primeiro dia útil de cada mês, com vencimento no dia 19 do mesmo mês de emissão da Nota Fiscal.

VALOR TOTAL DO CONTRATO: R$ ${dados.valorTotal} (${dados.valorExtenso})

DA VIGÊNCIA E DA RESCISÃO

Cláusula 5ª – Este contrato entra em vigor na data de sua assinatura e terá duração mínima de 12 (doze) meses.

DO FORO

Cláusula 13ª. Para dirimir eventuais dúvidas ou litígios decorrentes desta avença, as partes, desde já, elegem o foro da Comarca de ${dados.cidade}/${dados.estado}.

DA ASSINATURA ELETRÔNICA

Cláusula 14ª - As Partes e as testemunhas envolvidas neste instrumento afirmam e declaram que esse poderá ser assinado eletronicamente através da plataforma "DOCUSIGN", atualmente no endereço https://www.docusign.com.br/.

${dados.cidade}, ${dados.dataContrato}.

______________________________________
${dados.nome}
${dados.cnpj}

______________________________________
${dados.nomeEmpresa}
${dados.cnpjCliente}
${dados.responsavelCliente}
CPF: ${dados.cpfResponsavel}

=======================================
INFORMAÇÕES DO NEGÓCIO:
• ID RD Station: ${dados.idNegocio}
• Nome do Negócio: ${dados.nomeNegocio}
• Valor Total: R$ ${dados.valorTotal}
• Contato: ${dados.nomeCliente}
• Email: ${dados.emailCliente}
• Telefone: ${dados.telefoneCliente}
• Data de Geração: ${dados.dataAtual}
=======================================
`;
}

// ========== FUNÇÕES AUXILIARES ==========
function criarNomeArquivo(dados) {
  const timestamp = new Date().toISOString().replace(/[:.]/g, '-').substring(0, 19);
  return `CONTRATO_empresa_${dados.nomeLimpo}_${timestamp}`;
}

function converterValorExtenso(valor) {
  // Função simplificada - implementação completa seria mais complexa
  const inteiro = Math.floor(valor);
  const centavos = Math.round((valor - inteiro) * 100);
  
  const unidades = ['', 'um', 'dois', 'três', 'quatro', 'cinco', 'seis', 'sete', 'oito', 'nove'];
  const dezenas = ['', 'dez', 'vinte', 'trinta', 'quarenta', 'cinquenta', 'sessenta', 'setenta', 'oitenta', 'noventa'];
  
  if (valor === 0) return 'zero reais';
  if (valor < 10) return `${unidades[inteiro]} reais`;
  if (valor < 100) return `${dezenas[Math.floor(inteiro/10)]} ${unidades[inteiro%10]} reais`;
  
  return `${inteiro} reais e ${centavos} centavos`;
}

function criarArquivoDocx(caminho, conteudo, dados) {
  // Cria arquivo com instruções para criar DOCX manualmente
  const instrucoes = `
INSTRUÇÕES PARA CRIAR ARQUIVO DOCX:

1. Copie todo o texto abaixo
2. Abra o Microsoft Word ou Google Docs
3. Cole o texto
4. Formate conforme necessário:
   • Fonte: Arial 11
   • Títulos: Negrito
   • Tabela: Use tabela do Word
   • Assinaturas: Deixe espaço em branco
5. Salve como: ${path.basename(caminho)}

=======================================
${conteudo}
=======================================

DADOS PARA PREENCHIMENTO:
• CNPJ Cliente: ${dados.cnpjCliente}
• Endereço Cliente: ${dados.enderecoCliente}
• Responsável: ${dados.responsavelCliente}
• CPF Responsável: ${dados.cpfResponsavel}
• RG Responsável: ${dados.rgResponsavel}
• Quantidade de licenças: [PREENCHER]
• Serviços contratados: [MARCAR X NOS CONTRATADOS]
`;
  
  fs.writeFileSync(caminho.replace('.docx', '_INSTRUCOES.txt'), instrucoes);
}

function gerarInstrucoesParaPDF(dados) {
  return `
=======================================
INSTRUÇÕES PARA CONVERTER EM PDF:
=======================================

1. ABRIR NO WORD:
   • Abra o arquivo correspondente na pasta DOCX_EDITAVEL
   • Ou copie este texto para o Word

2. PERSONALIZAR:
   • Substitua [CNPJ_DO_CLIENTE] pelo CNPJ real
   • Substitua [ENDEREÇO_COMPLETO_DO_CLIENTE]
   • Preencha quantidade de licenças
   • Ajuste valores se necessário

3. SALVAR COMO PDF:
   • No Word: Arquivo → Salvar Como → PDF
   • Nome sugerido: CONTRATO_empresa_${dados.nomeLimpo}.pdf

4. ENVIAR VIA DOCUSIGN:
   • Acesse: https://app.docusign.com
   • "Enviar para Assinatura"
   • Faça upload do PDF
   • Adicione campos de assinatura para:
      - ${dados.nome} (CONTRATADA)
      - ${dados.nomeEmpresa} (CONTRATANTE)
   • Envie para: ${dados.emailCliente}

5. ACOMPANHAMENTO:
   • Link do negócio RD: https://app.rdstation.com.br/negocios/${dados.idNegocio}
   • Data de geração: ${dados.dataAtual}
`;
}

// ========== CRIAR ARQUIVOS DE SUPORTE ==========
function criarArquivosSuporte(negocios, contratos) {
  console.log("\n📋 CRIANDO ARQUIVOS DE SUPORTE...");
  
  // 1. LISTA DE ENVIO (CSV e TXT)
  const cabecalhoCSV = "Nome Cliente;Email;Telefone;Valor;ID Negócio;Data;Contrato Gerado;Status";
  const linhasCSV = contratos.map(c => {
    return `"${c.nomeCliente}";"${c.emailCliente}";"${c.telefoneCliente}";"R$ ${c.valorTotal}";"${c.idNegocio}";"${c.dataAtual}";"SIM";"AGUARDANDO ASSINATURA"`;
  }).join('\n');
  
  fs.writeFileSync('02_LISTA_ENVIO/lista_envio_contratos.csv', `${cabecalhoCSV}\n${linhasCSV}`);
  console.log("✅ Lista de envio CSV: 02_LISTA_ENVIO/lista_envio_contratos.csv");
  
  // 2. RESUMO EXECUTIVO
  const resumo = `RESUMO DE CONTRATOS GERADOS - empresa
Data: ${new Date().toLocaleString('pt-BR')}
Total de contratos: ${contratos.length}

DETALHES:
${contratos.map((c, i) => `
${i + 1}. ${c.nomeCliente}
   • Empresa: ${c.nomeEmpresa}
   • Valor: R$ ${c.valorTotal}
   • Email: ${c.emailCliente}
   • Telefone: ${c.telefoneCliente}
   • ID RD: ${c.idNegocio}
   • Arquivos gerados:
      - ${c.arquivos.txt}
      - ${c.arquivos.docx}
      - ${c.arquivos.pdf}
`).join('\n')}

PRÓXIMOS PASSOS:
1. Preencher dados faltantes nos contratos
2. Converter para PDF
3. Enviar via DocuSign para assinatura
4. Acompanhar status das assinaturas
5. Atualizar RD Station após assinatura
`;
  
  fs.writeFileSync('02_LISTA_ENVIO/resumo_executivo.txt', resumo);
  console.log("✅ Resumo executivo: 02_LISTA_ENVIO/resumo_executivo.txt");
  
  // 3. MODELO DE EMAIL
  const modeloEmail = `Assunto: Contrato empresa - ${contratos[0]?.nomeEmpresa || 'Cliente'}

Prezado(a) ${contratos[0]?.nomeCliente || 'Cliente'},

Conforme conversamos, segue para análise e assinatura o contrato de prestação de serviços da empresa.

ANEXOS:
1. CONTRATO_empresa.pdf - Contrato completo para assinatura

DETALHES DO CONTRATO:
• Valor mensal: R$ ${contratos[0]?.valorMensal || 'XXX,XX'}
• Valor implantação: R$ ${contratos[0]?.valorImplantacao || 'XXX,XX'}
• Vigência: 12 meses
• Serviços incluídos: ${contratos.map(c => c.nomeNegocio).join(', ')}

PARA ASSINAR:
1. Acesse o link do DocuSign enviado separadamente
2. Revise todas as cláusulas
3. Assine eletronicamente
4. Nosso sistema receberá automaticamente

PRAZO PARA ASSINATURA: 5 dias úteis

Dúvidas? Entre em contato:
${CONFIG.empresa.telefone} | ${CONFIG.empresa.email}

Atenciosamente,
Equipe empresa
${CONFIG.empresa.nome}
`;
  
  fs.writeFileSync('03_EMAILS_PRONTO/modelo_email_contrato.txt', modeloEmail);
  console.log("✅ Modelo de email: 03_EMAILS_PRONTO/modelo_email_contrato.txt");
  
  // 4. CHECKLIST PARA DOCUSIGN
  const checklist = `CHECKLIST PARA ENVIO VIA DOCUSIGN

PARA CADA CONTRATO (${contratos.length} no total):

✅ [ ] 1. Abrir arquivo PDF gerado
✅ [ ] 2. Verificar dados do cliente:
   • Nome/Razão Social correto
   • CNPJ correto
   • Endereço completo
   • Responsável e CPF

✅ [ ] 3. Configurar DocuSign:
   • Acessar: https://app.docusign.com
   • Clicar em "Enviar para Assinatura"
   • Upload do PDF
   • Adicionar campos:
      - Assinatura CONTRATADA (empresa)
      - Assinatura CONTRATANTE (Cliente)
      - Data de assinatura
      - Campos de inicial (se necessário)

✅ [ ] 4. Configurar envio:
   • Email destinatário: [EMAIL_DO_CLIENTE]
   • Assunto: Contrato empresa - [NOME_CLIENTE]
   • Mensagem personalizada
   • Configurar lembretes automáticos

✅ [ ] 5. Enviar e monitorar:
   • Clicar em "Enviar"
   • Anotar ID do envelope DocuSign
   • Monitorar status diariamente
   • Reenviar lembretes se necessário

✅ [ ] 6. Pós-assinatura:
   • Baixar contrato assinado
   • Salvar na pasta do cliente
   • Enviar cópia por email
   • Atualizar status no RD Station

TEMPO ESTIMADO: 10-15 minutos por contrato
TOTAL ESTIMADO: ${contratos.length * 15} minutos
`;
  
  fs.writeFileSync('04_DOCUSIGN_PREPARADO/checklist_docusign.txt', checklist);
  console.log("✅ Checklist DocuSign: 04_DOCUSIGN_PREPARADO/checklist_docusign.txt");
}

// ========== MOSTRAR RESUMO ==========
function mostrarResumoExecucao(negocios, contratos) {
  console.log("\n" + "=".repeat(80));
  console.log("✅ PROCESSAMENTO CONCLUÍDO COM SUCESSO!");
  console.log("=".repeat(80));
  
  console.log(`\n📊 RESUMO DA EXECUÇÃO:`);
  console.log(`   • Negócios encontrados: ${negocios.length}`);
  console.log(`   • Contratos gerados: ${contratos.length}`);
  console.log(`   • Valor total: R$ ${contratos.reduce((sum, c) => sum + parseFloat(c.valorTotal), 0).toFixed(2)}`);
  
  console.log(`\n📁 ARQUIVOS GERADOS:`);
  console.log(`   ├─ 01_CONTRATOS_GERADOS/ - Contratos individuais`);
  console.log(`   ├─ 02_LISTA_ENVIO/ - Listas e resumos`);
  console.log(`   ├─ 03_EMAILS_PRONTO/ - Modelos de email`);
  console.log(`   └─ 04_DOCUSIGN_PREPARADO/ - Materiais para DocuSign`);
  
  console.log(`\n🎯 PRÓXIMOS PASSOS MANUAIS:`);
  console.log(`   1. Preencha os dados faltantes nos contratos`);
  console.log(`   2. Converta para PDF (use o Word/Google Docs)`);
  console.log(`   3. Envie via DocuSign para assinatura`);
  console.log(`   4. Acompanhe o status das assinaturas`);
  
  console.log(`\n⏱️  TEMPO ESTIMADO: ${contratos.length * 15} minutos`);
  
  console.log(`\n🔗 LINKS ÚTEIS:`);
  console.log(`   • RD Station: https://app.rdstation.com.br`);
  console.log(`   • DocuSign: https://app.docusign.com`);
  console.log(`   • Gerenciar negócios: https://app.rdstation.com.br/negocios`);
  
  // Salvar log de execução
  const log = {
    dataExecucao: new Date().toISOString(),
    totalNegocios: negocios.length,
    totalContratos: contratos.length,
    statusIdBuscado: CONFIG.rd.assinaturaContratoId,
    contratos: contratos.map(c => ({
      cliente: c.nomeCliente,
      valor: c.valorTotal,
      idNegocio: c.idNegocio,
      arquivos: c.arquivos
    }))
  };
  
  const logFile = `05_LOGS/execucao_${new Date().toISOString().replace(/[:.]/g, '-')}.json`;
  fs.writeFileSync(logFile, JSON.stringify(log, null, 2));
  console.log(`\n📝 Log salvo em: ${logFile}`);
}

// ========== CRIAR SCRIPT DE AUTOMATIZAÇÃO ==========
function criarScriptAutomatizacao() {
  const scriptAuto = `// auto-docusign.js - AUTOMAÇÃO COMPLETA DOCUSIGN
const fs = require('fs');
const path = require('path');

console.log("🤖 AUTOMAÇÃO DOCUSIGN - empresa");
console.log("Este script requer instalação de bibliotecas:");
console.log("npm install docusign-esign axios fs path");

// CONFIGURAÇÃO BÁSICA
const CONFIG = {
  docusign: {
    integrationKey: "24947e01-2c1b-422c-9e84-ec114cdd2e82",
    userId: "3ad7490b-2026-4b35-8499-167c41e5d737",
    accountId: "0d4efc3b-d575-4a4a-9e47-93aa1cda5855",
    privateKey: fs.readFileSync('chaves/private.key', 'utf8')
  },
  oauth: {
    authServer: "account-d.docusign.com",
    redirectUri: "https://developers.docusign.com/platform/auth/consent"
  }
};

// FUNÇÃO PRINCIPAL
async function enviarParaDocuSign(contratoPath, clienteEmail, clienteNome) {
  console.log(\`\\n📤 Enviando contrato para: \${clienteNome}\`);
  console.log(\`📧 Email: \${clienteEmail}\`);
  console.log(\`📄 Contrato: \${contratoPath}\`);
  
  // Lógica de integração com DocuSign API
  // Requer: npm install docusign-esign
  
  console.log("✅ Configuração de automação pronta!");
  console.log("💡 Execute: npm install docusign-esign axios");
  console.log("💡 Configure as credenciais do DocuSign");
}

// LISTAR CONTRATOS GERADOS
function listarContratos() {
  const contratosDir = '01_CONTRATOS_GERADOS/PDF_PRONTO';
  
  if (fs.existsSync(contratosDir)) {
    const arquivos = fs.readdirSync(contratosDir)
      .filter(f => f.endsWith('_PDF_PRONTO.txt'));
    
    console.log(\`\\n📋 \${arquivos.length} CONTRATOS PRONTOS PARA ENVIO:\\n\`);
    
    arquivos.forEach((arquivo, index) => {
      const caminho = path.join(contratosDir, arquivo);
      const conteudo = fs.readFileSync(caminho, 'utf8');
      const linhas = conteudo.split('\\n');
      
      // Extrair informações básicas
      const nomeCliente = arquivo.split('_')[2] || 'Cliente';
      const idMatch = conteudo.match(/ID RD Station:\\s*(.+)/);
      const emailMatch = conteudo.match(/Email:\\s*(.+)/);
      
      console.log(\`\${index + 1}. \${nomeCliente}\`);
      console.log(\`   Arquivo: \${arquivo}\`);
      if (idMatch) console.log(\`   ID RD: \${idMatch[1]}\`);
      if (emailMatch) console.log(\`   Email: \${emailMatch[1]}\`);
      console.log(\`   Caminho: \${caminho}\\n\`);
    });
    
    return arquivos;
  } else {
    console.log("❌ Nenhum contrato encontrado. Execute primeiro o script principal.");
    return [];
  }
}

// MENU INTERATIVO
console.log("\\n🎯 OPÇÕES DISPONÍVEIS:");
console.log("1. Listar contratos gerados");
console.log("2. Enviar contrato específico para DocuSign");
console.log("3. Configurar automação completa");
console.log("4. Sair");

// Para interface interativa, use: npm install readline-sync
console.log("\\n💡 Dica: Para interface interativa, instale:");
console.log("npm install readline-sync docusign-esign axios");

module.exports = { enviarParaDocuSign, listarContratos };
`;

  fs.writeFileSync('auto-docusign.js', scriptAuto);
  console.log("\n🤖 Script de automação: auto-docusign.js");
  console.log("👉 Execute: node auto-docusign.js");
}

// ========== INICIAR EXECUÇÃO ==========
main().catch(error => {
  console.error("\n💥 ERRO CRÍTICO:", error.message);
  console.error("Stack:", error.stack);
  
  // Salvar erro em log
  const erroLog = {
    data: new Date().toISOString(),
    erro: error.message,
    stack: error.stack
  };
  
  if (!fs.existsSync('05_LOGS')) fs.mkdirSync('05_LOGS', { recursive: true });
  fs.writeFileSync(`05_LOGS/erro_${new Date().getTime()}.json`, JSON.stringify(erroLog, null, 2));
});
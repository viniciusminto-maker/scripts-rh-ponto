// script-final.js - FUNCIONA SEM INSTALAR NADA
const fs = require('fs');
const path = require('path');
const https = require('https');
const crypto = require('crypto');
const readline = require('readline');

console.log("=".repeat(80));
console.log("🚀 INTEGRAÇÃO RD STATION + DOCUSIGN - VERSÃO SIMPLIFICADA");
console.log("=".repeat(80));

// ========== CONFIGURAÇÕES ==========
const CONFIG = {
  rd: {
    token: "SEU_TOKEN_AQUI",
    baseUrl: "https://crm.rdstation.com/api/v1/deals",
    finalizadoId: "SEU_TOKEN_AQUI"
  },
  docusign: {
    integrationKey: "24947e01-2c1b-422c-9e84-ec114cdd2e82",
    userId: "3ad7490b-2026-4b35-8499-167c41e5d737",
    accountId: "0d4efc3b-d575-4a4a-9e47-93aa1cda5855"
  }
};

// ========== FUNÇÃO PRINCIPAL ==========
async function main() {
  console.log("\n📋 O QUE ESTE SCRIPT FAZ:");
  console.log("1. 🔑 Gera chaves RSA automaticamente");
  console.log("2. 📄 Cria instruções para configurar DocuSign");
  console.log("3. 📊 Busca negócios do RD Station");
  console.log("4. 💾 Salva resultados em arquivos");
  console.log("5. 🎯 Gera links para envio manual");
  
  // 1. Criar estrutura de pastas
  criarPastas();
  
  // 2. Gerar chaves RSA
  gerarChaves();
  
  // 3. Criar instruções para DocuSign
  criarInstrucoesDocuSign();
  
  // 4. Buscar negócios do RD Station
  const negocios = await buscarNegociosRD();
  
  if (negocios.length > 0) {
    // 5. Criar arquivos para envio manual
    criarArquivosParaEnvio(negocios);
    
    // 6. Salvar log
    salvarLog(negocios);
    
    console.log("\n" + "=".repeat(80));
    console.log("✅ PROCESSAMENTO CONCLUÍDO!");
    console.log("=".repeat(80));
    console.log(`\n📊 ${negocios.length} negócios encontrados e processados.`);
    console.log(`📁 Resultados salvos na pasta 'resultados/'`);
  }
}

// ========== CRIAR PASTAS ==========
function criarPastas() {
  const pastas = ['resultados', 'documentos', 'chaves'];
  
  pastas.forEach(pasta => {
    if (!fs.existsSync(pasta)) {
      fs.mkdirSync(pasta, { recursive: true });
      console.log(`📁 Pasta criada: ${pasta}/`);
    }
  });
}

// ========== GERAR CHAVES RSA ==========
function gerarChaves() {
  console.log("\n🔑 GERANDO CHAVES RSA...");
  
  try {
    // Verificar se já existem
    if (fs.existsSync('chaves/private.key') && fs.existsSync('chaves/public.key')) {
      console.log("✅ Chaves já existem na pasta 'chaves/'");
      return;
    }
    
    // Gerar novas chaves
    const { publicKey, privateKey } = crypto.generateKeyPairSync('rsa', {
      modulusLength: 2048,
      publicKeyEncoding: { type: 'spki', format: 'pem' },
      privateKeyEncoding: { type: 'pkcs8', format: 'pem' }
    });
    
    // Salvar arquivos
    fs.writeFileSync('chaves/private.key', privateKey);
    fs.writeFileSync('chaves/public.key', publicKey);
    
    console.log("✅ private.key criado em: chaves/private.key");
    console.log("✅ public.key criado em: chaves/public.key");
    
  } catch (error) {
    console.log("❌ Erro ao gerar chaves:", error.message);
  }
}

// ========== CRIAR INSTRUÇÕES DOCUSIGN ==========
function criarInstrucoesDocuSign() {
  console.log("\n📄 CRIANDO INSTRUÇÕES PARA DOCUSIGN...");
  
  const instrucoes = `
🎯 COMO CONFIGURAR DOCUSIGN - PASSO A PASSO:

1. 🔐 ACESSE O DOCUSIGN ADMIN:
   • Abra: https://admindemo.docusign.com
   • Faça login com sua conta SANDBOX

2. 📋 ENCONTRE SUA APLICAÇÃO:
   • No menu lateral: Apps and Keys
   • Procure: 24947e01-2c1b-422c-9e84-ec114cdd2e82
   • OU crie nova: + Add App/Integration → Service Integration (JWT)

3. 🔑 ADICIONE A CHAVE RSA:
   • Role até "RSA Keypair"
   • Clique "Add RSA Key"
   • Abra o arquivo: chaves/public.key
   • Copie TODO o conteúdo
   • Cole no campo do DocuSign
   • Clique "ADD"

4. ✅ CONCEDA CONSENTIMENTO:
   • Abra esta URL no navegador:
   https://account-d.docusign.com/oauth/auth?response_type=code&scope=signature+impersonation&client_id=24947e01-2c1b-422c-9e84-ec114cdd2e82&redirect_uri=https://developers.docusign.com/platform/auth/consent
   
   • Faça login no DocuSign Sandbox
   • Clique "ACCEPT"
   • Aguarde "Consent Granted"

5. 🎯 SUAS CREDENCIAIS:
   • Integration Key: ${CONFIG.docusign.integrationKey}
   • User ID: ${CONFIG.docusign.userId}
   • Account ID: ${CONFIG.docusign.accountId}

6. 🔧 PRÓXIMOS PASSOS:
   • Execute: npm install docusign-esign axios
   • Use o código completo para automação
   • OU use os arquivos gerados para envio manual

📅 Gerado em: ${new Date().toLocaleString('pt-BR')}
  `;
  
  fs.writeFileSync('resultados/INSTRUCOES_DOCUSIGN.txt', instrucoes);
  console.log("✅ Instruções salvas em: resultados/INSTRUCOES_DOCUSIGN.txt");
}

// ========== BUSCAR NEGÓCIOS RD STATION ==========
async function buscarNegociosRD() {
  console.log("\n📊 BUSCANDO NEGÓCIOS NO RD STATION...");
  
  return new Promise((resolve) => {
    const options = {
      hostname: 'crm.rdstation.com',
      path: `/api/v1/deals?token=${CONFIG.rd.token}&per_page=50`,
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
          const resultado = JSON.parse(data);
          
          if (res.statusCode === 200 && resultado.deals && resultado.deals.length > 0) {
            console.log(`✅ ${resultado.deals.length} negócios encontrados`);
            
            // Filtrar: Finalizados E sem perda
            const negociosFiltrados = resultado.deals.filter(negocio => {
              const estaFinalizado = negocio.deal_stage?.id === CONFIG.rd.finalizadoId;
              const semPerda = !negocio.loss_reason || negocio.loss_reason === null;
              return estaFinalizado && semPerda;
            });
            
            console.log(`🔍 ${negociosFiltrados.length} finalizados sem perda`);
            
            // Mostrar alguns
            if (negociosFiltrados.length > 0) {
              console.log("\n📋 EXEMPLOS:");
              negociosFiltrados.slice(0, 3).forEach((negocio, i) => {
                console.log(`\n   ${i+1}. ${negocio.name || 'Sem nome'}`);
                console.log(`      ID: ${negocio.id}`);
                console.log(`      Contato: ${negocio.contact?.name || 'Não informado'}`);
                console.log(`      Email: ${negocio.contact?.email || 'Não informado'}`);
              });
            }
            
            resolve(negociosFiltrados);
            
          } else {
            console.log("ℹ️  Nenhum negócio encontrado");
            resolve([]);
          }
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

// ========== CRIAR ARQUIVOS PARA ENVIO MANUAL ==========
function criarArquivosParaEnvio(negocios) {
  console.log("\n📧 CRIANDO ARQUIVOS PARA ENVIO MANUAL...");
  
  // Arquivo com todos os negócios
  const conteudoNegocios = negocios.map((negocio, index) => {
    return `
${index + 1}. ${negocio.name || 'Negócio sem nome'}
   • ID: ${negocio.id}
   • Contato: ${negocio.contact?.name || 'Não informado'}
   • Email: ${negocio.contact?.email || 'Não informado'}
   • Valor: R$ ${negocio.value ? parseFloat(negocio.value).toFixed(2) : '0,00'}
   • Criado: ${negocio.created_at ? new Date(negocio.created_at).toLocaleDateString('pt-BR') : 'N/A'}
`;
  }).join('\n');
  
  const arquivoNegocios = `NEGÓCIOS FINALIZADOS SEM PERDA

Total: ${negocios.length} negócios
Data: ${new Date().toLocaleString('pt-BR')}

${conteudoNegocios}

🎯 AÇÕES RECOMENDADAS:
1. Para cada negócio acima, envie contrato para assinatura
2. Use o DocuSign manualmente: https://app.docusign.com
3. Ou automatize instalando as bibliotecas:
   npm install docusign-esign axios
`;
  
  fs.writeFileSync('resultados/NEGOCIOS_PARA_ENVIAR.txt', arquivoNegocios);
  console.log("✅ Lista de negócios salva em: resultados/NEGOCIOS_PARA_ENVIAR.txt");
  
  // Criar modelo de contrato
  const modeloContrato = `MODELO DE CONTRATO

CONTRATO DE PRESTAÇÃO DE SERVIÇOS

CONTRATANTE: [NOME DO CLIENTE]
EMAIL: [EMAIL DO CLIENTE]

CONTRATADO: [SUA EMPRESA]

REFERENTE AO NEGÓCIO: [NOME DO NEGÓCIO]
ID RD STATION: [ID DO NEGÓCIO]
VALOR: R$ [VALOR DO NEGÓCIO]

CLÁUSULAS:
1. O serviço será prestado conforme combinado.
2. O pagamento será realizado em até 30 dias.
3. Este contrato é válido por 12 meses.

ASSINATURAS:

___________________________
[NOME DO CLIENTE]
Data: __/__/____

___________________________
[REPRESENTANTE DA EMPRESA]
Data: __/__/____

Gerado automaticamente em: ${new Date().toLocaleString('pt-BR')}
`;
  
  fs.writeFileSync('documentos/MODELO_CONTRATO.txt', modeloContrato);
  console.log("✅ Modelo de contrato em: documentos/MODELO_CONTRATO.txt");
}

// ========== SALVAR LOG ==========
function salvarLog(negocios) {
  const timestamp = new Date().toISOString().replace(/[:.]/g, '-');
  const arquivo = `resultados/log_${timestamp}.json`;
  
  const dados = {
    dataProcessamento: new Date().toISOString(),
    totalNegocios: negocios.length,
    filtro: {
      estagio: CONFIG.rd.finalizadoId,
      condicao: "loss_reason = null"
    },
    negocios: negocios.map(n => ({
      id: n.id,
      nome: n.name,
      contatoNome: n.contact?.name,
      contatoEmail: n.contact?.email,
      valor: n.value,
      dataCriacao: n.created_at
    }))
  };
  
  fs.writeFileSync(arquivo, JSON.stringify(dados, null, 2));
  console.log(`💾 Log detalhado em: ${arquivo}`);
}

// ========== CRIAR SCRIPT DE INSTALAÇÃO ==========
function criarScriptInstalacao() {
  console.log("\n🔧 CRIANDO SCRIPT PARA INSTALAR DEPENDÊNCIAS...");
  
  const batContent = `@echo off
chcp 65001 > nul
cls
echo ========================================
echo 🤖 INSTALANDO DEPENDÊNCIAS NECESSÁRIAS
echo ========================================
echo.
echo 🚀 Este processo instalará:
echo    • docusign-esign
echo    • axios
echo.
echo 📦 Criando package.json...
echo.

echo {
echo   "name": "integracao-rd-docusign",
echo   "version": "1.0.0",
echo   "dependencies": {
echo     "docusign-esign": "^6.4.0",
echo     "axios": "^1.6.0"
echo   }
echo } > package.json

echo ✅ package.json criado!
echo.
echo 📥 Instalando pacotes com npm...
echo.

call npm install

echo.
echo ========================================
echo ✅ INSTALAÇÃO CONCLUÍDA!
echo ========================================
echo.
echo 🎯 AGORA EXECUTE:
echo    node script-completo.js
echo.
pause
`;
  
  fs.writeFileSync('INSTALAR_DEPENDENCIAS.bat', batContent);
  console.log("✅ Script de instalação: INSTALAR_DEPENDENCIAS.bat");
}

// ========== EXECUTAR ==========
main().catch(error => {
  console.error("\n💥 ERRO:", error.message);
});
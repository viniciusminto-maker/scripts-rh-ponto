# scripts-rh-ponto — integrações de ponto (relógios e ERPs)

Coleção de **integrações** usadas em projetos de ponto eletrônico e RH: coleta de **AFD**
de relógios/REP, sincronização com dispositivos de **reconhecimento facial** e conectores
com **ERPs e ferramentas externas** (HubSpot, DocuSign, RD Station, folha SMAR, e o
sistema de ponto via API).

> ⚠️ **Sem dados reais e sem segredos.** O repositório contém **apenas código-fonte**.
> Nenhuma credencial, token, base de clientes, CPF, arquivo AFD ou foto é versionada.
> Cada ferramenta traz um `config.example.*` com valores de exemplo — copie para o
> arquivo real (ex.: `config.ini`), preencha com os seus dados e **nunca** versione o real
> (já está no `.gitignore`).

## Tópicos

| Pasta | O que é |
|---|---|
| `afd/` | Geração e extração de **AFD** (Portaria MTP 671/2021) a partir de relógios/REP (ControlID, Intelbras, EVO) |
| `dispositivos-ponto/` | Integração com **dispositivos de ponto**: sincronização facial, status, gestão de aparelhos e túnel de acesso |
| `integracoes/` | Conectores com **ERPs e ferramentas**: HubSpot, DocuSign, RD Station, folha (SMAR) e o sistema de ponto via API |

## ERPs e dispositivos citados

Os nomes de produto/sistema são mantidos porque descrevem a integração: **HubSpot**,
**DocuSign**, **RD Station**, **SMAR**, **ControlID**, **Intelbras**, **EVO/AiFace** e o
ERP de ponto. Nomes de clientes e empresas foram removidos.

## Como usar

1. Entre na pasta da ferramenta desejada.
2. Copie o `config.example.*` para o nome real (ex.: `cp config.example.ini config.ini`).
3. Preencha as credenciais/host do **seu** ambiente.
4. Instale as dependências do script (Python: `requests`, `pyodbc`/`psycopg2`, `pandas` etc.; Node: ver `package.json`).

## Aviso

Projeto de uso interno publicado como portfólio técnico. Usuários, senhas, hosts e nomes
de base nos exemplos são fictícios.

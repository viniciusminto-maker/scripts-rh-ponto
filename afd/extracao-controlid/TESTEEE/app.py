import os
import json
import requests
from flask import Flask, request, jsonify, send_file, render_template
from io import BytesIO
import re

app = Flask(__name__)

# Armazena o cookie da sessão do MyDhas (apenas para este servidor)
mydhas_cookie = None

# ---------------------------
# Config SQL Server (MEU_BANCO)
# Ajuste SQL_SERVER para o endereço/instância real do banco.
# Pode sobrescrever via variáveis de ambiente sem editar o código.
# ---------------------------
SQL_SERVER = os.environ.get('SQL_SERVER', 'localhost,1433')
SQL_DATABASE = os.environ.get('SQL_DATABASE', 'MEU_BANCO')
SQL_USER = os.environ.get('SQL_USER', 'suporte')
SQL_PASSWORD = os.environ.get('SQL_PASSWORD', 'SUA_SENHA_AQUI')
SQL_DRIVER = os.environ.get('SQL_DRIVER', '{ODBC Driver 17 for SQL Server}')

# ---------------------------
# 1. Rota para página inicial (serve o HTML)
# ---------------------------
@app.route('/')
def index():
    return render_template('index.html')

# ---------------------------
# 2. Login no relógio
# ---------------------------
@app.route('/api/clock/login', methods=['POST'])
def clock_login():
    data = request.json
    base_url = data.get('baseUrl')
    login = data.get('login')
    password = data.get('password')
    
    if not base_url or not login or not password:
        return jsonify({'error': 'Faltam parâmetros'}), 400

    try:
        url = f"{base_url}/login.fcgi"
        resp = requests.post(url, json={'login': login, 'password': password}, timeout=10)
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ---------------------------
# 3. Baixar AFD do relógio
# ---------------------------
@app.route('/api/clock/download', methods=['POST'])
def clock_download():
    data = request.json
    base_url = data.get('baseUrl')
    session = data.get('session')
    
    if not base_url or not session:
        return jsonify({'error': 'Faltam parâmetros'}), 400

    try:
        # Tenta get_afd.fcgi primeiro
        url = f"{base_url}/get_afd.fcgi"
        resp = requests.post(url, json={'session': session}, timeout=30)
        if resp.status_code != 200:
            # Fallback para export_afd.fcgi
            url2 = f"{base_url}/export_afd.fcgi?session={session}&mode=671"
            resp = requests.post(url2, json={}, timeout=30)
        if resp.status_code != 200:
            return jsonify({'error': f'Falha ao baixar AFD: {resp.status_code}'}), resp.status_code
        
        # Retorna o conteúdo como arquivo
        return send_file(
            BytesIO(resp.content),
            mimetype='text/plain',
            as_attachment=True,
            download_name='AFD.txt'
        )
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ---------------------------
# 3b. Buscar funcionários (CPF, Nome) na base MEU_BANCO
# ---------------------------
@app.route('/api/sql/employees', methods=['GET'])
def sql_employees():
    try:
        import pyodbc
    except ImportError:
        return jsonify({'error': "pyodbc não instalado. Rode: pip install pyodbc"}), 500

    try:
        conn_str = (
            f"DRIVER={SQL_DRIVER};"
            f"SERVER={SQL_SERVER};"
            f"DATABASE={SQL_DATABASE};"
            f"UID={SQL_USER};"
            f"PWD={SQL_PASSWORD};"
            f"TrustServerCertificate=yes;"
        )
        conn = pyodbc.connect(conn_str, timeout=10)
        cursor = conn.cursor()
        cursor.execute("SELECT cpf, nome FROM DT_NEW_INT_SATURNO_FACEUM")
        rows = cursor.fetchall()
        employees = []
        for row in rows:
            cpf_raw = str(row[0] or '').strip()
            nome = str(row[1] or '').strip()
            # Mantém apenas dígitos e preenche com zeros à esquerda até 11 dígitos
            cpf_digits = re.sub(r'\D', '', cpf_raw).zfill(11)
            if not cpf_digits or not nome:
                continue
            employees.append({'cpf': cpf_digits, 'nome': nome})
        cursor.close()
        conn.close()
        return jsonify({'employees': employees, 'count': len(employees)})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ---------------------------
# 3c. Criar usuários no relógio (users + user_groups + c_users)
# ---------------------------
@app.route('/api/clock/create_users', methods=['POST'])
def clock_create_users():
    data = request.json
    base_url = data.get('baseUrl')
    session = data.get('session')
    employees = data.get('employees')  # [{cpf, nome}, ...]
    group_id = data.get('groupId', 1)

    if not base_url or not session or not employees:
        return jsonify({'error': 'Faltam parâmetros (baseUrl, session, employees)'}), 400

    url = f"{base_url}/create_objects.fcgi?session={session}"
    headers = {'Content-Type': 'application/json'}
    results = []

    for emp in employees:
        cpf_raw = str(emp.get('cpf', '')).strip()
        nome = str(emp.get('nome', '')).strip()
        cpf_digits = re.sub(r'\D', '', cpf_raw).zfill(11)

        if not cpf_digits or not nome:
            results.append({'cpf': cpf_raw, 'nome': nome, 'ok': False, 'error': 'CPF ou nome vazio'})
            continue

        try:
            user_id = int(cpf_digits)
        except ValueError:
            results.append({'cpf': cpf_raw, 'nome': nome, 'ok': False, 'error': 'CPF inválido para uso como id'})
            continue

        entry = {'cpf': cpf_digits, 'nome': nome, 'id': user_id, 'steps': {}}

        try:
            # 1) Cria o usuário
            payload_users = {
                "join": "LEFT",
                "object": "users",
                "fields": ["id", "name", "registration", "password", "salt",
                           "begin_time", "end_time", "user_type_id", "last_access"],
                "where": [],
                "order": ["name"],
                "values": [{
                    "id": user_id,
                    "name": nome,
                    "registration": cpf_digits,
                    "password": "",
                    "salt": "",
                    "panic_password": "",
                    "panic_salt": "",
                    "begin_time": 0,
                    "end_time": 0,
                    "user_type_id": None
                }]
            }
            r1 = requests.post(url, headers=headers, data=json.dumps(payload_users), timeout=15, verify=False)
            entry['steps']['users'] = {'status': r1.status_code, 'ok': r1.ok}

            # 2) Associa ao grupo
            payload_group = {
                "object": "user_groups",
                "values": [{"user_id": user_id, "group_id": group_id}]
            }
            r2 = requests.post(url, headers=headers, data=json.dumps(payload_group), timeout=15, verify=False)
            entry['steps']['user_groups'] = {'status': r2.status_code, 'ok': r2.ok}

            # 3) Associa o CPF
            payload_cpf = {
                "object": "c_users",
                "values": [{"user_id": user_id, "cpf": cpf_digits}]
            }
            r3 = requests.post(url, headers=headers, data=json.dumps(payload_cpf), timeout=15, verify=False)
            entry['steps']['c_users'] = {'status': r3.status_code, 'ok': r3.ok}

            entry['ok'] = r1.ok and r2.ok and r3.ok
        except Exception as e:
            entry['ok'] = False
            entry['error'] = str(e)

        results.append(entry)

    success_count = sum(1 for r in results if r.get('ok'))
    return jsonify({'results': results, 'success': success_count, 'total': len(results)})

# ---------------------------
# 4. Login no MyDhas (guarda cookie)
# ---------------------------
@app.route('/api/mydhas/login', methods=['POST'])
def mydhas_login():
    global mydhas_cookie
    data = request.json
    username = data.get('username')
    password = data.get('password')
    company = data.get('company')
    
    if not username or not password or not company:
        return jsonify({'error': 'Faltam parâmetros'}), 400

    try:
        url = 'https://app.mydhas.com.br/api/login'
        payload = {
            'username': username,
            'password': password,
            'company': company,
            'rememberLogin': True
        }
        # Faz a requisição sem seguir redirecionamentos para capturar o cookie
        resp = requests.post(url, json=payload, timeout=15)
        
        # Extrai o cookie do header Set-Cookie (pega o primeiro)
        set_cookie = resp.headers.get('Set-Cookie')
        if set_cookie:
            # Pega apenas a parte antes do ponto-e-vírgula (ex: session=...)
            cookie_part = set_cookie.split(';')[0]
            mydhas_cookie = cookie_part
        else:
            # Tenta extrair do corpo se houver
            pass
        
        # Retorna a resposta do login (pode conter dados do usuário)
        return jsonify(resp.json()), resp.status_code
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ---------------------------
# 5. Importar AFD para o MyDhas
# ---------------------------
@app.route('/api/mydhas/import', methods=['POST'])
def mydhas_import():
    global mydhas_cookie
    
    if not mydhas_cookie:
        return jsonify({'error': 'Não logado no MyDhas. Faça login primeiro.'}), 401
    
    # Extrai campos do formulário
    employee_ids = request.form.getlist('employeeIds') or request.form.get('employeeIds', '').split(',')
    # Filtra IDs vazios
    employee_ids = [e.strip() for e in employee_ids if e.strip()]
    
    keep_clocking = request.form.get('keepClocking', 'true')
    keep_activities = request.form.get('keepActivities', 'true')
    keep_schedules = request.form.get('keepSchedules', 'true')
    keep_turnarounds = request.form.get('keepTurnarounds', 'true')
    keep_allowances = request.form.get('keepAllowances', 'true')
    keep_parameters = request.form.get('keepParameters', 'true')
    start_date = request.form.get('startDate')
    end_date = request.form.get('endDate')
    
    # Arquivo AFD
    if 'files' not in request.files:
        return jsonify({'error': 'Arquivo AFD não enviado'}), 400
    file = request.files['files']
    if file.filename == '':
        return jsonify({'error': 'Nenhum arquivo selecionado'}), 400
    
    # Monta o FormData para enviar ao MyDhas
    files = {'files': (file.filename, file.stream, file.mimetype or 'text/plain')}
    data = {
        'employeeIds': employee_ids,
        'keepClocking': keep_clocking,
        'keepActivities': keep_activities,
        'keepSchedules': keep_schedules,
        'keepTurnarounds': keep_turnarounds,
        'keepAllowances': keep_allowances,
        'keepParameters': keep_parameters,
        'startDate': start_date,
        'endDate': end_date,
        'importFromFile': 'true',
        'importFromEquipment': 'false'
    }
    
    try:
        headers = {'Cookie': mydhas_cookie}
        url = 'https://app.mydhas.com.br/api/import-clocking'
        resp = requests.post(url, data=data, files=files, headers=headers, timeout=60)
        
        # Tenta interpretar a resposta
        try:
            response_data = resp.json()
        except:
            response_data = resp.text
        
        return jsonify({
            'status': resp.status_code,
            'data': response_data
        }), resp.status_code
    except Exception as e:
        return jsonify({'error': str(e)}), 500

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=3000, debug=True)
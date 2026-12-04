import requests
person = ["00000000000",  # exemplo: preencha com os CPFs a processar
]

url_login = "https://faceum-api.dtfaceum.com/api/user/login"

response = requests.post(
    url_login,
    json= {
  "username": "usuario@empresa.com.br","password": "SUA_SENHA_AQUI"},
    timeout=10,)
print(response.json())
token = response.headers.get("Authorization")
print(token)
url_colaborador = "https://faceum-api.dtfaceum.com/api/colaborador/edit"
for cpf in person:
 response = requests.post(
    url_colaborador,
    json= {"cpf": cpf,"deviceIuds": [],"deviceGroupIds": []},
    timeout=10,
    headers={"Authorization": token}
)
response.raise_for_status()
print(response.json())
import urllib.request, json

req = urllib.request.Request(
    'http://127.0.0.1:8000/auth/login',
    data=json.dumps({'username': 'admin', 'password': 'admin123'}).encode(),
    headers={'Content-Type': 'application/json'}
)
with urllib.request.urlopen(req) as resp:
    token = json.loads(resp.read())['access_token']

req2 = urllib.request.Request(
    'http://127.0.0.1:8000/data/detections?limit=10',
    headers={'Authorization': f'Bearer {token}'}
)
with urllib.request.urlopen(req2) as resp2:
    data = json.loads(resp2.read())

print("TOTAL DETECTIONS RETURNED:", len(data))
for d in data:
    print(f"[{d.get('type')}] account: {d.get('account')} | detail: {d.get('detail')} | person: {d.get('person')}")

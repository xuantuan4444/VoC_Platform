import sys, json, time, urllib.request
sys.path.insert(0, '.')

# Test 1: Single item ingest
data = json.dumps({'feedbacks': [{'feedback_id': 'test_01', 'source': 'shopee', 'raw_text': 'Giao hàng trễ quá', 'rating': 1, 'product_category': 'chăm sóc da', 'timestamp': '2026-07-09T10:00:00+07:00'}]}).encode('utf-8')
req = urllib.request.Request('http://localhost:8000/api/ingest', data=data, headers={'Content-Type': 'application/json'}, method='POST')
try:
    resp = json.loads(urllib.request.urlopen(req, timeout=30).read().decode('utf-8'))
    print("Single ingest OK:", resp.get('processed'), 'items')
except Exception as e:
    print("Single ingest FAIL:", type(e).__name__, str(e)[:100])

# Test 2: Health check
req2 = urllib.request.Request('http://localhost:8000/health')
resp2 = json.loads(urllib.request.urlopen(req2, timeout=5).read().decode('utf-8'))
print("Health:", resp2.get('status'), 'Engine:', resp2.get('execution_engine'))

# Test 3: Demo run with 30 items
print("\nRunning demo/run?limit=30 (this may take a few minutes)...")
data3 = json.dumps({}).encode('utf-8')
req3 = urllib.request.Request('http://localhost:8000/api/demo/run?limit=30', data=data3, headers={'Content-Type': 'application/json'}, method='POST')
try:
    t0 = time.time()
    resp3_raw = urllib.request.urlopen(req3, timeout=600).read().decode('utf-8')
    resp3 = json.loads(resp3_raw)
    elapsed = time.time() - t0
    print(f"Demo run OK: {resp3['processed']} feedbacks in {elapsed:.1f}s")
    print(f"Errors: {len(resp3.get('errors',[]))}")
    k = resp3.get('result', {}).get('dashboard_data', {}).get('kpis', {})
    print(f"KPIs: total={k.get('total_feedback')}, neg={k.get('negative_pct')}%, top={k.get('top_issue')}, alerts={k.get('open_alerts')}")
except Exception as e:
    print("Demo run FAIL:", type(e).__name__, str(e)[:200])

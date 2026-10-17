import json

r = json.load(open("/home/harsh/insta-crm/frontend/public/demo_data/detections.json"))
print(list(r[0].keys()))
print("with link:", sum(1 for x in r if x.get("link")))

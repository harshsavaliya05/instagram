import json

spec = json.load(open("/tmp/api.json"))
for p in spec["paths"]:
    methods = ",".join(m.upper() for m in spec["paths"][p])
    print(methods, p)

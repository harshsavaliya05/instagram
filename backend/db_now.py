import psycopg
c = psycopg.connect(dbname='insta_crm', user='postgres', password='REMOVED-SECRET', host='localhost', port=5432).cursor()
c.execute('select username, following, last_check, left(coalesce(last_activity,\'\'),70) from targets order by last_check desc nulls last')
print('== targets ==')
for r in c.fetchall():
    print(r)
c.execute('select m.name, t.username from monitor_targets mt join monitors m on m.id=mt.monitor_id join targets t on t.id=mt.target_id order by m.name, t.username')
print('== monitor_targets ==')
for r in c.fetchall():
    print(r)

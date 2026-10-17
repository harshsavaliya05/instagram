import psycopg
c = psycopg.connect(dbname='insta_crm', user='postgres', password='REMOVED-SECRET', host='localhost', port=5432).cursor()
c.execute('select id, created_at, tone, left(message,110) from logs order by id desc limit 14')
for r in c.fetchall():
    print(r)

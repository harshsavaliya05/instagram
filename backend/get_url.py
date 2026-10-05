import sys
sys.path.insert(0, '/home/harsh/insta-crm/backend')
from app.config import settings
from app.db import SessionLocal
from app.models import Target

db = SessionLocal()
t = db.query(Target).filter_by(username='kisnadiamondjewellery').first()
print('URL:', t.avatar_url if t else 'NONE')
db.close()

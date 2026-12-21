import time, json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import social

def reschedule(db,uid,ids,due):
 import publishing
 return publishing.reschedule(db,uid,ids,due)

def plan(x):
 topic=str(x['topic']).strip()[:300]; zone=ZoneInfo(x.get('zone','Asia/Dhaka')); start=datetime.fromisoformat(x['start']).date(); days=int(x.get('days',30)); hour=int(x.get('hour',18)); providers=x['providers']
 if not topic or not 1<=days<=30 or not 0<=hour<=23 or not isinstance(providers,list) or not providers or any(p not in social.PROVIDERS for p in providers): raise ValueError('Invalid plan')
 angles=['Introduction','Common mistakes','Quick tutorial','Myth vs fact','Case study','Practical tips','Frequently asked questions']
 return [{'title':f'{topic}: {angles[i%len(angles)]} ({i+1})','provider':providers[i%len(providers)],'due':int(datetime.combine(start+timedelta(days=i),datetime.min.time(),zone).replace(hour=hour).timestamp())} for i in range(days)]

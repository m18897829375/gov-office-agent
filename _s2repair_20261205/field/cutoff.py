from datetime import datetime, timedelta, timezone
import os
ZONE=timezone(timedelta(hours=8))
CLOSE=datetime(2026,12,5,22,0,tzinfo=ZONE)
# Only the manual next-day entry point supplies a new same-day deadline.
if os.environ.get('S2_FIELD_DAY_END'):
    proposed=datetime.fromisoformat(os.environ['S2_FIELD_DAY_END'])
    if (proposed.utcoffset()!=ZONE.utcoffset(None) or proposed.date()!=datetime.now(ZONE).date()
            or proposed.date()<=CLOSE.date()):
        raise ValueError('Continuation needs an explicit next-day Shanghai deadline')
    CLOSE=proposed
ADMIT_UNTIL=CLOSE-timedelta(minutes=10)
HARD_STOP=CLOSE-timedelta(minutes=2)
class StopAdmission(Exception): pass
def check_admission():
    if datetime.now(ZONE)>=ADMIT_UNTIL: raise StopAdmission('Shanghai 21:50 admission cutoff')
